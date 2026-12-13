import duckdb
import pandas as pd
import plotly.express as px
import streamlit as st

from dashboard.findings import show_rule
from dashboard.presentation import chart
from dashboard.warning_results import available_runs, load_results
from quantlake.warning_export import alert_examples


def model_name(code):
    if code == "prevalence":
        return "Historical event rate"
    parts = code.split("-")
    if len(parts) < 2:
        return code
    algo, scope, *rules = parts
    algorithm = {
        "tcn": "TCN",
        "gnn": "GNN",
        "lightgbm": "LightGBM",
        "logistic": "Logistic regression",
    }.get(algo, algo)
    inputs = {"own": "coin alone", "own_btc": "coin + BTC", "all": "all five coins"}.get(
        scope, scope
    )
    return f"{algorithm} · {inputs}" + (" + rules" if rules else "")


def show_alerts(row, weekly):
    st.subheader("How many warnings were right?")
    hits, alerts, events = int(row.correct_alerts), int(row.alerts), int(row.events)
    st.write(
        f"In {int(row.hours):,} evaluated hours, {events:,} were unusually volatile. "
        f"The model issued {alerts:,} warnings and {hits:,} were followed by a volatile hour."
    )
    a, b, c = st.columns(3)
    a.metric("Correct warnings", f"{hits:,}")
    b.metric("False alarms", f"{int(row.false_alerts):,}")
    c.metric("Volatile hours missed", f"{int(row.missed_events):,}")
    if alerts and events:
        st.write(
            f"{hits / alerts:.1%} of warnings were correct. They caught {hits / events:.1%} of all volatile hours. "
            f"The usual event rate for this coin and fold was {row.base_rate:.1%}."
        )
    st.caption(
        "Each model can issue up to ten alerts per coin per UTC week. The threshold is set before testing."
    )
    if not weekly.empty:
        view = weekly.sort_values("week").rename(
            columns={
                "correct_alerts": "Correct warnings",
                "false_alerts": "False alarms",
                "missed_events": "Missed events",
            }
        )
        chart(
            px.bar(
                view,
                x="week",
                y=["Correct warnings", "False alarms", "Missed events"],
                barmode="group",
                labels={"week": "UTC week beginning", "value": "Hours", "variable": "Outcome"},
            )
        )


def show_comparisons(scores, paired, symbol):
    st.subheader("Did other coins, the mined rules or the graph improve warnings?")
    pairs = [
        ("Adding mined rules", "lightgbm-own-rules", "lightgbm-own"),
        ("Adding Bitcoin", "tcn-own_btc-rules", "tcn-own-rules"),
        ("Adding the other coins", "tcn-all-rules", "tcn-own_btc-rules"),
        ("Using a neural network", "tcn-all-rules", "lightgbm-all-rules"),
        ("Using graph connections", "gnn-all-rules", "tcn-all-rules"),
    ]
    indexed = scores.set_index("variant")
    rows = []
    for label, new, reference in pairs:
        if new in indexed.index and reference in indexed.index:
            a, b = indexed.loc[new], indexed.loc[reference]
            rows.append(
                {
                    "Change": label,
                    "Model": model_name(new),
                    "Compared with": model_name(reference),
                    "Model error": a.brier,
                    "Reference error": b.brier,
                    "Difference": a.brier - b.brier,
                }
            )
    if not rows:
        st.info("No matched model comparisons in this selection.")
        return
    pick = st.selectbox("Compare one change", [r["Change"] for r in rows])
    result = next(r for r in rows if r["Change"] == pick)
    diff = result["Difference"]
    direction = "lower" if diff < 0 else "higher"
    if diff:
        st.write(
            f"For {symbol} in this fold, the probability error for {result['Model']} was "
            f"{abs(diff):.5f} {direction} than for {result['Compared with']}."
        )
    else:
        st.write(f"For {symbol} in this fold, both models had the same probability error.")
    if symbol == "BTCUSDT" and pick == "Adding Bitcoin":
        st.caption(
            "For Bitcoin, these two variants see the same coins. A difference here cannot show the value of another market."
        )
    st.dataframe(pd.DataFrame(rows), hide_index=True)
    st.caption(
        "Brier error measures the distance between a probability and what happened. Lower is better. "
        "A small advantage in one test fold may change in another period."
    )
    with st.expander("Paired evidence across all coins, folds and seeds"):
        st.caption(
            "These comparisons give each observed week equal weight. Negative differences favor the first model. "
            "The run reports a 95% week-resampling interval when at least eight weeks are present."
        )
        st.dataframe(paired, hide_index=True)


def show_reliability(frame, row):
    st.subheader("How closely did predicted probabilities match what happened?")
    data = frame[frame.score == "probability"].sort_values("lower")
    if data.empty:
        st.info("No occupied probability bands are recorded for this selection.")
        return
    sample = data.loc[data.hours.idxmax()]
    st.write(
        f"The most common band contained {int(sample.hours):,} hours. The model gave them an average "
        f"{sample.mean_prediction:.1%} chance of high volatility. It happened in {sample.observed_frequency:.1%} of them."
    )
    fig = px.scatter(
        data,
        x="mean_prediction",
        y="observed_frequency",
        size="hours",
        hover_data=["hours"],
        labels={
            "mean_prediction": "Predicted probability",
            "observed_frequency": "Observed frequency",
        },
    )
    fig.add_shape(type="line", x0=0, x1=1, y0=0, y1=1, line=dict(dash="dot", color="#64776D"))
    fig.update_xaxes(range=[0, 1], tickformat=".0%")
    fig.update_yaxes(range=[0, 1], tickformat=".0%")
    chart(fig, height=320)
    st.caption(
        f"A point on the dotted line matches its predicted probability. Probability error moved from "
        f"{row.raw_brier:.4f} before calibration to {row.brier:.4f} after calibration. Lower is better."
    )


def show_patterns(data, symbol):
    st.subheader("Did an ordered pattern hold up in later months?")
    keys = ["first_coin", "first_event", "second_coin", "second_event"]
    rules = list(data[keys].drop_duplicates().itertuples(index=False, name=None))
    if not rules:
        st.info("No selected rule has a test record for this coin and fold.")
        return

    def label(rule):
        a, x, b, y = rule
        return f"{a} {x.replace('_', ' ')} → {b} {y.replace('_', ' ')}"

    rule = st.selectbox("Two consecutive hours", rules, format_func=label)
    for col, value in zip(keys, rule):
        data = data[data[col] == value]
    whole = data[data.period == "test"].set_index("direction")
    if "selected" in whole.index:
        r = whole.loc["selected"]
        st.write(
            f"The sequence occurred in {int(r.matches):,} of {int(r.hours):,} test hours. A volatile hour "
            f"for {symbol} followed {int(r.hits):,} times. Across all test hours, {int(r.events):,} were volatile."
        )
        if "reverse" in whole.index:
            reverse = whole.loc["reverse"]
            st.write(
                f"Reversing the order produced {int(reverse.hits):,} hits in {int(reverse.matches):,} matches."
            )
    months = data[data.period != "test"].sort_values(["period", "direction"])
    if not months.empty:
        selected = months[(months.direction == "selected") & (months.matches > 0)]
        if not selected.empty:
            above = int((selected.confidence > selected.base_rate).sum())
            st.caption(
                f"Risk after the sequence exceeded that month’s usual rate in {above} of {len(selected)} "
                "test months with matches. A handful of matches can move the rate substantially."
            )
        st.dataframe(
            months[
                [
                    "period",
                    "direction",
                    "hours",
                    "matches",
                    "hits",
                    "confidence",
                    "base_rate",
                    "lift",
                ]
            ].rename(
                columns={
                    "period": "Month",
                    "direction": "Event order",
                    "hours": "Eligible hours",
                    "matches": "Matches",
                    "hits": "Hits",
                    "confidence": "Risk after pattern",
                    "base_rate": "Usual risk",
                    "lift": "Lift",
                }
            ),
            hide_index=True,
        )


def show_warnings(symbol, insights, project):
    paths = available_runs(project)
    if not paths:
        st.html(
            '<div class="ql-run-state"><span aria-hidden="true"></span><div><strong>Five-coin warning models</strong>'
            "<p>Awaiting the first completed run in a local or synced results folder.</p></div></div>"
        )
        if insights.is_file():
            with duckdb.connect(str(insights), read_only=True) as db:
                dates = db.execute("SELECT test_start,end_day FROM split_dates").fetchone()
                st.caption(
                    f"Published warehouse study · {dates[0]:%d %b %Y} to "
                    f"{(pd.Timestamp(dates[1]) - pd.Timedelta(days=1)):%d %b %Y} UTC"
                )
                show_rule(db, symbol)
        with st.expander("Where will the new model results appear?"):
            st.write(
                "After training, sync My Drive/QuantLake/runs to this laptop. This page reads the "
                "completed study when you reopen it or check again."
            )
            st.button("Check for completed runs")
        return
    path = (
        paths[0]
        if len(paths) == 1
        else st.selectbox("Completed run", paths, format_func=lambda p: f"{p.name} · {p.parent}")
    )
    try:
        data = load_results(lambda name: (path / name).read_bytes())
    except FileNotFoundError:
        st.info(
            "A completed run was found. Its summary files are still missing locally. "
            "Refresh after the folder finishes syncing."
        )
        st.button("Check again")
        return
    except (OSError, ValueError, KeyError) as exc:
        st.error(f"Could not read the study in {path.name}. {exc}")
        return
    info = data["manifest"]
    coverage = info["coverage"]
    st.caption(
        f"Source warehouse build {coverage.get('source_build', 'unknown')} · "
        f"{coverage.get('paired_hours', 'unknown')} synchronized hours before splitting · UTC. "
        "High volatility means next-hour variance reached the coin’s training-period 80th percentile."
    )
    metrics = data["metrics"]
    available = metrics[(metrics.symbol == symbol) & (metrics.period == "full fold")]
    if available.empty:
        st.info(f"This run contains no test scores for {symbol}.")
        return
    fold = st.selectbox("Test fold", sorted(available.fold.unique()))
    available = available[available.fold == fold]
    weeks = metrics.loc[
        (metrics.symbol == symbol) & (metrics.fold == fold) & (metrics.period == "week"), "week"
    ].dropna()
    if not weeks.empty:
        st.caption(
            f"Evaluated UTC weeks beginning {weeks.min()} through {weeks.max()}. "
            "The first and last weeks may contain fewer than seven days."
        )
    seeds = sorted(set(available.seed) - {"fixed"})
    seed = st.selectbox("Neural seed", seeds) if seeds else "fixed"
    scores = available[available.seed.isin(["fixed", seed])]
    question = st.radio(
        "Study question",
        ["Alert outcomes", "Model comparisons", "Probability calibration", "Pattern stability"],
        horizontal=True,
    )
    if question == "Model comparisons":
        show_comparisons(scores, data["paired_comparisons"], symbol)
    elif question == "Pattern stability":
        rules = data["rule_stability"]
        show_patterns(rules[(rules.target == symbol) & (rules.fold == fold)], symbol)
    else:
        variants = scores.variant.tolist()
        variant = st.selectbox(
            "Warning model",
            variants,
            index=variants.index("lightgbm-all-rules") if "lightgbm-all-rules" in variants else 0,
            format_func=model_name,
        )
        row = scores[scores.variant == variant].iloc[0]

        def same_trial(frame):
            return frame[
                (frame.symbol == symbol)
                & (frame.fold == fold)
                & (frame.variant == variant)
                & (frame.seed == row.seed)
            ]

        if question == "Alert outcomes":
            show_alerts(row, same_trial(metrics[metrics.period == "week"]))
            cases = None
            parquet = path / "summary/predictions.parquet"
            if parquet.is_file():
                try:
                    cases = alert_examples(parquet, (symbol, int(fold), variant, str(row.seed)))
                except (OSError, duckdb.Error):
                    st.caption(
                        "Dated examples are unavailable while the predictions file is unreadable."
                    )
            if cases is not None and not cases.empty:
                with st.expander("Inspect dated warnings and missed events (UTC)"):
                    st.caption(
                        "The earliest two examples of each observed outcome are shown. Realized volatility "
                        "is the square root of the observed variance over the target hour."
                    )
                    sample = cases.assign(
                        risk=cases.probability.map("{:.1%}".format),
                        movement=cases.actual_variance.pow(0.5).map("{:.3%}".format),
                    )
                    st.dataframe(
                        sample[
                            [
                                "decision_ts",
                                "target_start",
                                "target_end",
                                "risk",
                                "movement",
                                "outcome",
                            ]
                        ].rename(
                            columns={
                                "decision_ts": "Decision (UTC)",
                                "target_start": "Future window starts",
                                "target_end": "Future window ends",
                                "risk": "Predicted risk",
                                "movement": "Realized volatility",
                                "outcome": "Outcome",
                            }
                        ),
                        hide_index=True,
                    )
        else:
            show_reliability(same_trial(data["reliability"]), row)
