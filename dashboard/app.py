"""QuantLake dashboard.  Run:  QL_HOME=/path/to/data streamlit run dashboard/app.py
Reads published warehouse measures and optional completed Colab research summaries."""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import duckdb
import pandas as pd
import plotly.express as px
import streamlit as st

from dashboard.findings import show_findings
from dashboard.overview import show_overview
from dashboard.presentation import apply_style, chart, facts, finding, header, section, short_number
from dashboard.research_page import show_research
from dashboard.warning_page import show_warnings
from quantlake import queries
from quantlake.config import Cfg
from quantlake.research import database_path

st.set_page_config(page_title="QuantLake | Market research", page_icon="📈", layout="wide")
apply_style()
root = Path.cwd()
real_data = root / "data-binance"
use_real = (
    not os.environ.get("QL_HOME") and not (root / "data/warehouse/quantlake.duckdb").is_file()
)
cfg = Cfg(
    root=real_data if use_real and (real_data / "warehouse/quantlake.duckdb").is_file() else None
)
if not cfg.db.is_file():
    st.info(
        "Choose an existing warehouse by setting QL_HOME to its data folder before starting Streamlit."
    )
    st.stop()


@st.cache_data(show_spinner=False, max_entries=160)
def read_query(sql, params, path, revision):
    with duckdb.connect(str(path), read_only=True) as reader:
        return reader.execute(sql, list(params)).df()


def q(sql, params=(), path=cfg.db):
    stamp = path.stat()
    return read_query(sql, params, path, (stamp.st_mtime_ns, stamp.st_size))


LIB = queries.load(cfg)
assets = {
    r.symbol: (r.base_asset, r.quote_asset)
    for r in q(
        "select distinct symbol, base_asset, quote_asset from dim_symbol order by symbol"
    ).itertuples()
}
if not assets:
    st.info("This warehouse has no trading pairs yet.")
    st.stop()
PAGES = {
    "Market Overview": ("Market data", ""),
    "Warehouse Findings": (
        "Decision support",
        "Explore measured patterns, risk forecasts and their source records.",
    ),
    "Early Warnings": (
        "Model research",
        "Can we warn of an unusually volatile hour, and how many alerts turn out to be right?",
    ),
    "Intraday Patterns": ("Market data", "Trading activity by weekday and UTC hour."),
    "Anomalies": ("Market data", "Unusual trading activity, ranked by severity."),
    "Funding and Volatility": (
        "Market data",
        "Futures funding rates and spot volatility around high funding events.",
    ),
    "Regimes": (
        "Market data",
        "Share of observed time spent in calm, active and stressed conditions.",
    ),
    "Signal Research": (
        "Model research",
        "Direction and volatility forecasts evaluated on later time periods.",
    ),
    "Leakage Audit": ("Model research", "Compare the naive and point-in-time model scores."),
    "SQL Research": (
        "SQL research",
        "Signal timing experiments and minute-by-minute checks against exchange candles.",
    ),
    "Performance Benchmark": (
        "Warehouse",
        "Query latency and disk usage for the same trade dataset.",
    ),
    "Data Quality and Lineage": (
        "Warehouse",
        "Inspect source files, rejected trades and historical instrument details.",
    ),
}
page_links = {name.lower().replace(" ", "-"): name for name in PAGES}
page_links.update({"findings": "Warehouse Findings", "warnings": "Early Warnings"})
initial_page = page_links.get(st.query_params.get("page"), "Market Overview")
NAV_ICONS = {
    "Market Overview": "candlestick_chart",
    "Warehouse Findings": "fact_check",
    "Early Warnings": "notifications",
    "Intraday Patterns": "grid_on",
    "Anomalies": "troubleshoot",
    "Funding and Volatility": "currency_exchange",
    "Regimes": "layers",
    "Signal Research": "ssid_chart",
    "Leakage Audit": "schedule",
    "SQL Research": "code",
    "Performance Benchmark": "speed",
    "Data Quality and Lineage": "account_tree",
}
page = st.sidebar.radio(
    "Workspace",
    list(PAGES),
    index=list(PAGES).index(initial_page),
    format_func=lambda name: f":material/{NAV_ICONS[name]}: {name}",
)
global_page = page in {"Regimes", "Leakage Audit", "Performance Benchmark"}
if not global_page:
    symbols = list(assets)
    saved = st.session_state.get("selected_symbol", "BTCUSDT")
    sym = st.sidebar.selectbox(
        "Trading pair", symbols, index=symbols.index(saved) if saved in symbols else 0
    )
    st.session_state.selected_symbol = sym
else:
    sym = None
if page != "Market Overview":
    group, description = PAGES[page]
    scope = "All pairs" if global_page else f"{assets[sym][0]} / {assets[sym][1]}"
    header(page, f"{group}  ·  {scope}", description)

if page == "Market Overview":
    show_overview(q, sym, assets)

elif page == "Warehouse Findings":
    show_findings(cfg.wh / "insights.duckdb", sym)

elif page == "Early Warnings":
    show_warnings(sym, cfg.wh / "insights.duckdb", root)

elif page == "Intraday Patterns":
    metrics = {
        "volume": f"Volume ({assets[sym][0]})",
        "avg_rv": "Mean realized variance",
        "avg_spread": "Mean spread estimate",
        "avg_trades": "Mean trade count",
    }
    metric = st.selectbox("Heatmap measure", list(metrics), format_func=metrics.get)
    df = q("select * from v_hour_weekday where symbol=? order by weekday,hour", (sym,))
    observed = df.dropna(subset=[metric])
    if observed.empty:
        st.info("No weekday and hour have a recorded value for this measure and pair.")
        st.stop()
    peak = observed.loc[observed[metric].idxmax()]
    question, meaning, value_format = {
        "volume": (
            "When did the most coins trade?",
            "Adds up the coins exchanged in this hour across the sample. A weekday that appears more often has more chances to accumulate volume.",
            lambda v: short_number(v) + " " + assets[sym][0],
        ),
        "avg_rv": (
            "When did prices move around the most?",
            "Adds up squared price changes between trades within each minute, then averages the minutes. Larger values mean more movement in either direction.",
            lambda v: f"{v:.3g}",
        ),
        "avg_spread": (
            "When was the estimated trading spread widest?",
            "Estimates the gap between buying and selling prices from candle highs and lows. A wider gap can make a quick buy and sell more expensive.",
            lambda v: f"{v:.3%}",
        ),
        "avg_trades": (
            "When did trades arrive most often?",
            "Counts aggregate-trade records per minute, then averages the minutes in each weekday and hour. Each record can group several fills.",
            lambda v: f"{v:,.1f}",
        ),
    }[metric]
    peak_meaning = {
        "volume": "the most coins traded",
        "avg_rv": "prices moved around the most",
        "avg_spread": "the estimated spread was widest",
        "avg_trades": "trades arrived most often",
    }[metric]
    finding(
        question,
        f"On {peak.weekday_name} at {int(peak.hour):02d}:00 UTC, {peak_meaning}.",
        f"{meaning} The middle reading across the {len(observed)} measured time slots was {value_format(observed[metric].median())}.",
        value_format(peak[metric]),
        metrics[metric],
    )
    with st.container(border=True):
        section("The trading week", "Darker squares have higher values")
        pv = df.pivot(index="weekday_name", columns="hour", values=metric).reindex(
            index=["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
            columns=range(24),
        )
        fig = px.imshow(
            pv,
            aspect="auto",
            color_continuous_scale=["#EEF4E8", "#9AC8A7", "#32866F", "#0A453D"],
            labels=dict(x="Hour of day (UTC)", y="", color=metrics[metric]),
        )
        fig.update_xaxes(dtick=2)
        plot_format = {
            "avg_spread": ".3%",
            "avg_rv": ".3g",
            "volume": ",.1f",
            "avg_trades": ",.1f",
        }[metric]
        fig.update_coloraxes(
            colorbar_title_text="", colorbar_tickformat=plot_format if metric != "volume" else ".2s"
        )
        fig.update_traces(
            hovertemplate="%{y} · %{x}:00 UTC<br>"
            + metrics[metric]
            + " %{z:"
            + plot_format
            + "}<extra></extra>"
        )
        chart(fig)

elif page == "Anomalies":
    df = q("select * from v_anomaly where symbol=? order by start_ts", (sym,))
    if len(df):
        event = df.nlargest(1, "severity").iloc[0]
        finding(
            "Which event stood out most?",
            f"The largest spike started on {event.start_ts:%d %b %Y at %H:%M} UTC.",
            f"Its busiest flagged minute traded {event.peak_volume:,.2f} {assets[sym][0]}. Severity compares unusual volume or price movement with recent minutes. The trade records can help you investigate the cause.",
            f"{event.severity:,.1f}",
            "Peak severity score",
        )
        facts(
            [
                (
                    "Flagged events",
                    f"{len(df):,}",
                    "Flags up to five minutes apart are grouped into one event.",
                ),
                (
                    "Longest event",
                    f"{df.duration_min.max():.0f} min",
                    "Time from its first to its last flagged minute, inclusive.",
                ),
                (
                    "Both methods flagged",
                    f"{int(df.method.eq('both').sum()):,}",
                    "Events picked up by both a recent-history check and Isolation Forest.",
                ),
            ]
        )
        with st.container(border=True):
            section("Event timeline", "Marker size shows peak volume")
            methods = df.assign(
                detector=df.method.replace(
                    {
                        "both": "Both methods",
                        "robust_z": "Recent-history check",
                        "iforest": "Isolation Forest",
                    }
                )
            )
            chart(
                px.scatter(
                    methods,
                    x="start_ts",
                    y="severity",
                    size="peak_volume",
                    color="detector",
                    hover_data=["duration_min"],
                    labels={
                        "start_ts": "Time (UTC)",
                        "severity": "Severity",
                        "detector": "Detector",
                        "duration_min": "Duration (minutes)",
                        "peak_volume": f"Peak volume ({assets[sym][0]})",
                    },
                )
            )
        with st.expander("Inspect the 50 highest-severity events"):
            st.dataframe(df.nlargest(50, "severity"), hide_index=True)
        focus = st.selectbox(
            "Inspect an event (UTC)",
            df.nlargest(50, "severity").start_ts.tolist(),
            format_func=lambda ts: ts.strftime("%d %b %Y %H:%M"),
        )
        chosen = df.loc[df.start_ts == focus].iloc[0]
        st.caption(
            f"This event spanned {int(chosen.duration_min):,} minutes. Its busiest flagged minute traded {chosen.peak_volume:,.2f} {assets[sym][0]}. The trace opens records from the busiest minute in the whole interval."
        )
        if st.button("Trace this event to trades"):
            stop = df.loc[df.start_ts == focus, "end_ts"].max() + pd.Timedelta(minutes=1)
            peak = q(
                """SELECT bar_ts,volume FROM v_bar WHERE symbol=? AND bar_ts>=? AND bar_ts<?
                        ORDER BY volume DESC,bar_ts LIMIT 1""",
                (sym, focus, stop),
            )
            if not peak.empty:
                minute = peak.bar_ts.iloc[0]
                st.caption(
                    f"First 30 aggregate-trade records from the busiest minute, {minute:%d %b %Y %H:%M} UTC."
                )
                st.dataframe(
                    q(
                        """SELECT f.event_ts,f.trade_id,f.price,f.qty,f.signed_qty FROM fact_trade f
                    JOIN dim_symbol d USING(symbol_key) WHERE d.symbol=? AND f.event_ts>=? AND f.event_ts<?
                    ORDER BY f.event_ts,f.trade_id LIMIT 30""",
                        (sym, minute, minute + pd.Timedelta(minutes=1)),
                    ),
                    hide_index=True,
                )
    else:
        st.info("No events were flagged for this pair.")

elif page == "Signal Research":
    model_names = {
        "logreg": "Logistic regression",
        "lgbm": "Gradient boosting",
        "har_rv": "HAR volatility model",
    }
    df = q(
        "select * from v_ic_by_regime where pipeline='pit' and symbol=? order by regime,algorithm",
        (sym,),
    )
    df["Model"] = df.algorithm.replace(model_names)
    scored = df.dropna(subset=["ic"])
    if not scored.empty:
        strongest = scored.loc[scored.ic.abs().idxmax()]
        direction = (
            "Higher scores tended to go with higher later returns."
            if strongest.ic > 0
            else "Higher scores tended to go with lower later returns."
            if strongest.ic < 0
            else "Scores showed no linear relationship with later returns."
        )
        finding(
            "Did the scores line up with later price moves?",
            f"The clearest relationship was in {strongest.regime} conditions.",
            f"{strongest.Model} had the largest correlation in either direction across the groups shown, using {int(strongest.n):,} scored returns. {direction} Values close to zero mean the link was weak.",
            f"{strongest.ic:+.3f}",
            "Score–return correlation · scale −1 to +1",
        )
    else:
        st.info(
            "No market condition has enough saved scores to measure the relationship for this pair."
        )
    with st.container(border=True):
        section("Score and return by market condition", "Only inputs available at decision time")
        chart(
            px.bar(
                df,
                x="regime",
                y="ic",
                color="Model",
                barmode="group",
                hover_data=["n"],
                labels={
                    "ic": "Score–return correlation",
                    "regime": "Market condition",
                    "n": "Scored returns",
                },
            )
        )
    folds, volatility = st.tabs(["Direction model folds", "Hourly volatility forecasts"])
    with folds:
        direction_folds = q(
            "select algorithm, fold, val_start, n_train, n_val, accuracy, auc, ic from v_model_fold where symbol=? and target='direction_ret' and pipeline='pit' order by algorithm, fold",
            (sym,),
        )
        st.caption(
            "Each fold trains on earlier dates and tests on later dates. Accuracy counts correct up/down calls. AUC measures how often an up move gets a higher score than a down move, with 0.5 as the chance level."
        )
        st.dataframe(
            direction_folds.assign(algorithm=direction_folds.algorithm.replace(model_names)).rename(
                columns={
                    "algorithm": "Model",
                    "fold": "Fold",
                    "val_start": "Test starts",
                    "n_train": "Training rows",
                    "n_val": "Test rows",
                    "accuracy": "Accuracy",
                    "auc": "AUC",
                    "ic": "Rank correlation",
                }
            ),
            hide_index=True,
        )
    with volatility:
        vol = q(
            "select algorithm, avg(r2) r2, avg(ic) rank_ic, count(*) folds from v_model_fold where target='log_rv_1h' and symbol=? group by 1 order by r2 desc nulls last",
            (sym,),
        )
        results = vol.dropna(subset=["r2"])
        if not results.empty:
            top = results.iloc[0]
            st.write(
                f"{model_names.get(top.algorithm, top.algorithm)} scored highest on average R² ({top.r2:.3f} over {int(top.folds)} folds). R² compares forecast error for next hour’s log variance with guessing the test-period mean. Higher is better and a negative score is worse than that reference."
            )
        st.dataframe(
            vol.assign(algorithm=vol.algorithm.replace(model_names)).rename(
                columns={
                    "algorithm": "Model",
                    "r2": "Mean R²",
                    "rank_ic": "Mean rank correlation",
                    "folds": "Folds",
                }
            ),
            hide_index=True,
        )
    with st.expander("What followed buying pressure in each market condition?"):
        returns = q(LIB["q13_return_by_regime"][1])
        selected = returns[returns.symbol == sym]
        for regime, group in selected.groupby("regime", sort=True):
            sides = group.set_index("ofi_positive")
            if True in sides.index and False in sides.index:
                buy, other = sides.loc[True], sides.loc[False]
                st.write(
                    f"In {regime} conditions, the average subsequent five-minute log return was "
                    f"{buy.mean_fwd_ret * 10000:+.2f} basis points after positive buying pressure "
                    f"({int(buy.n):,} observations) and {other.mean_fwd_ret * 10000:+.2f} otherwise "
                    f"({int(other.n):,} observations)."
                )
        st.caption(
            "Buying pressure means buyer-initiated volume exceeded seller-initiated volume in a minute. "
            "Each row averages the following five-minute log return after a one-minute delay. "
            "A nonpositive reading includes balanced minutes."
        )
        st.dataframe(
            selected.rename(
                columns={
                    "regime": "Market condition",
                    "ofi_positive": "Positive buying pressure",
                    "mean_fwd_ret": "Mean forward log return",
                    "n": "Observations",
                }
            ),
            hide_index=True,
        )

elif page == "Funding and Volatility":
    df = q("select funding_ts, funding_rate from v_funding where symbol=? order by 1", (sym,))
    events = q(LIB["q11_funding_event_window"][1])
    selected = events[events.symbol == sym].set_index("side")
    if {"before", "after"}.issubset(selected.index) and selected.minute_vol.notna().all():
        before, after = selected.loc["before"], selected.loc["after"]
        change = after.minute_vol - before.minute_vol
        move = "larger" if change > 0 else "smaller" if change < 0 else "the same size"
        finding(
            "Did spot prices move more after high funding?",
            f"One-minute moves were {move} in the following hour.",
            "SQL compared the hour before and after funding rates in the top tenth for this coin, including ties. Other news or trading activity could also explain the difference.",
            f"{change * 10000:+.2f} bp",
            "Change in one-minute volatility",
        )
        facts(
            [
                (
                    "Before funding",
                    f"{before.minute_vol:.3%}",
                    f"Typical one-minute move across {int(before.events):,} event windows.",
                ),
                (
                    "After funding",
                    f"{after.minute_vol:.3%}",
                    f"The same measure across {int(after.events):,} event windows.",
                ),
                (
                    "High funding cutoff",
                    f"{df.funding_rate.quantile(0.9):.4%}",
                    "Rates at or above this level qualified for the comparison.",
                ),
            ]
        )
    else:
        st.info("Both before and after observations are needed for this comparison.")
    with st.container(border=True):
        section("Funding rate history", sym)
        st.caption(
            "Funding is a periodic payment between futures traders. At a positive rate, traders betting on a price rise pay those betting on a fall. The chart shows each recorded rate."
        )
        fig = px.line(
            df,
            x="funding_ts",
            y="funding_rate",
            labels={"funding_ts": "Time (UTC)", "funding_rate": "Funding rate"},
        )
        fig.update_yaxes(tickformat=".3%")
        fig.add_hline(y=0, line_dash="dot", line_color="#687e76")
        chart(fig)
    with st.expander("Inspect the before and after measurements"):
        st.caption(
            "Typical movement is the root mean square of the one-minute spot returns. One basis point (bp) equals 0.01 percentage points."
        )
        st.dataframe(selected.reset_index(), hide_index=True)

elif page == "Regimes":
    df = q("select * from v_regime_share where regime <> 'unclassified' order by symbol,regime")
    stress = df[df.regime == "stressed"].dropna(subset=["share"])
    if not stress.empty:
        high = stress.loc[stress.share.idxmax()]
        finding(
            "Which market spent the most time under stress?",
            f"{high.symbol} had the highest share of stressed minutes.",
            f"{int(high.n_minutes):,} minutes for this pair fell into the group with the largest typical price swings. The labels describe past conditions. They were assigned using the whole historical sample.",
            f"{high.share:.1%}",
            "Of this pair’s recorded minutes",
        )
    with st.container(border=True):
        section("Time in each market condition", "Historical classification")
        fig = px.bar(
            df,
            x="symbol",
            y="share",
            color="regime",
            labels={"symbol": "Pair", "share": "Share of time", "regime": "Condition"},
            category_orders={"regime": ["calm", "active", "stressed"]},
            color_discrete_map={"calm": "#439979", "active": "#E4AC65", "stressed": "#975676"},
        )
        fig.update_yaxes(tickformat=".0%")
        chart(fig)
    definitions, transitions = st.tabs(["Regime definitions", "Transitions"])
    definitions.caption(
        "K-means grouped minutes by recent price movement, trading value and estimated spread over 15 minutes. Calm had the smallest typical swings, active was in the middle, and stressed had the largest. Unclassified minutes are omitted from the bars."
    )
    definitions.dataframe(q("select * from dim_liquidity_regime"), hide_index=True)
    changes = q(LIB["q12_regime_transitions"][1])
    if not changes.empty:
        common = changes.groupby(["from_regime", "to_regime"]).n.sum().sort_values(ascending=False)
        start, end = common.index[0]
        transitions.write(
            f"Across all pairs, {start} → {end} was the most frequent switch ({int(common.iloc[0]):,} of {int(common.sum()):,} changes). Staying in the same condition does not count as a switch."
        )
    transitions.dataframe(
        changes.rename(
            columns={"symbol": "Pair", "from_regime": "From", "to_regime": "To", "n": "Changes"}
        ),
        hide_index=True,
    )

elif page == "Leakage Audit":
    df = q("select * from v_leakage order by algorithm, pipeline")
    names = {"auc": "AUC", "rank_ic": "Rank correlation", "accuracy": "Accuracy"}
    plain = {
        "auc": "AUC measures how often an up move outranks a down move. Chance is 0.5.",
        "rank_ic": "Rank correlation measures whether higher scores go with higher future returns. Zero means no consistent ordering.",
        "accuracy": "Accuracy is the share of up/down calls the model got right.",
    }
    measure = st.selectbox("Model comparison", list(names), format_func=names.get)
    friendly = df.assign(
        Timing=df.pipeline.map({"naive": "Naive", "pit": "Point in time"}),
        Model=df.algorithm.replace({"logreg": "Logistic regression", "lgbm": "Gradient boosting"}),
    )
    paired = (
        friendly.pivot(index="Model", columns="pipeline", values=measure)
        .reindex(columns=["naive", "pit"])
        .dropna()
    )
    if not paired.empty:
        model = (paired.naive - paired.pit).abs().idxmax()
        pair = paired.loc[model]
        value = (lambda v: f"{v:.2%}") if measure == "accuracy" else (lambda v: f"{v:.3f}")
        difference = pair.pit - pair.naive
        change = "fell" if difference < 0 else "rose" if difference > 0 else "stayed the same"
        metric_name = names[measure] if measure == "auc" else names[measure].lower()
        finding(
            "What changed with realistic timing?",
            f"{model}’s {metric_name} {change}.",
            f"The average moved from {value(pair.naive)} with naive timing to {value(pair.pit)} using inputs available at decision time. {plain[measure]}",
            f"{difference * 100:+.2f} pp" if measure == "accuracy" else f"{difference:+.3f}",
            "Change in percentage points"
            if measure == "accuracy"
            else f"Change in {names[measure]}",
        )
    else:
        st.info("No model has both timing results for this measure.")
    with st.container(border=True):
        section("Scores with each timing rule", "Averages across test folds")
        fig = px.bar(
            friendly,
            x="Model",
            y=measure,
            color="Timing",
            barmode="group",
            labels=names,
            color_discrete_map={"Naive": "#BE7538", "Point in time": "#08785F"},
        )
        if measure == "auc":
            fig.add_hline(y=0.5, line_dash="dot", annotation_text="Chance ranking")
        if measure == "accuracy":
            fig.update_yaxes(tickformat=".0%")
        chart(fig)
        st.caption(
            "These runs change feature timing and the future return window. SQL Research holds the target window fixed."
        )
    metrics_tab, ratio, audit = st.tabs(
        ["Fold averages", "Rank correlation ratio", "Availability checks"]
    )
    metrics_tab.dataframe(df, hide_index=True)
    infl = df.pivot(index="algorithm", columns="pipeline", values="rank_ic").reindex(
        columns=["naive", "pit"]
    )
    infl["inflation_x"] = infl["naive"] / infl["pit"].replace(0, float("nan"))
    ratio.caption(
        "Dividing the naive rank correlation by the point-in-time correlation shows how many times as large it was. A value close to zero in the denominator makes this ratio unstable."
    )
    ratio.dataframe(infl)
    checks = q("select * from v_feature_audit order by feature_set")
    for row in checks.itertuples(index=False):
        audit.write(
            f"{row.feature_set} marked {int(row.violations):,} of {int(row.n_rows):,} rows as available before their minute candle had closed."
        )
    audit.dataframe(checks, hide_index=True)

elif page == "Performance Benchmark":
    bench = q("""SELECT table_name FROM information_schema.tables
                 WHERE table_name IN ('bench_result','bench_storage')""")
    if len(bench) < 2:
        st.info("No measured storage benchmark has been published in this warehouse.")
        st.stop()
    r = q("select * from bench_result")
    storage = q("select engine, bytes/1e9 as gigabytes from bench_storage order by engine")
    engine_names = {
        "duckdb_parquet": "DuckDB / Parquet",
        "sqlite_rowstore": "SQLite",
        "postgresql": "PostgreSQL",
    }
    r["Engine"] = r.engine.replace(engine_names)
    if not r.empty:
        lookup = st.selectbox("Which workload do you want to compare?", sorted(r["query"].unique()))
        times = r[r["query"] == lookup].dropna(subset=["seconds"]).sort_values("seconds")
        if len(times) >= 2 and times.seconds.min() > 0:
            first, last = times.iloc[0], times.iloc[-1]
            finding(
                "Which engine answered this query fastest?",
                f"{first.Engine} took {first.seconds:,.3f} seconds.",
                f"{last.Engine} took {last.seconds:,.3f} seconds for the same workload. These are the middle times from three saved runs on this machine.",
                f"{last.seconds / first.seconds:,.1f}×",
                "Longest time divided by shortest",
            )
    else:
        st.info("No query timings have been published in this warehouse.")
    if not storage.empty:
        items = [
            (
                "Storage · " + engine_names.get(item.engine, item.engine),
                f"{item.gigabytes:.2f} GB",
                "Trade Parquet files."
                if item.engine == "duckdb_parquet"
                else "Trade row store including its index.",
            )
            for item in storage.itertuples()
        ]
        if len(storage) == 2:
            gap = storage.gigabytes.max() - storage.gigabytes.min()
            items.append(
                ("Storage difference", f"{gap:.2f} GB", "For the benchmark trade data only.")
            )
        facts(items)
    with st.container(border=True):
        section("Timings across all workloads", "Further left means faster")
        fig = px.scatter(
            r,
            y="query",
            x="seconds",
            color="Engine",
            symbol="Engine",
            log_x=True,
            labels={"query": "", "seconds": "Seconds · logarithmic scale"},
        )
        fig.update_traces(
            marker_size=12, hovertemplate="%{y}<br>%{x:,.3f} seconds<extra>%{fullData.name}</extra>"
        )
        fig.update_xaxes(dtick=1)
        chart(fig)
        st.caption(
            "Equal horizontal steps multiply the time by ten on this scale. A single-day lookup tests a different access pattern from scanning trades for market-wide totals."
        )
    with st.expander("Inspect query timings and storage"):
        st.dataframe(r, hide_index=True)
        st.dataframe(storage, hide_index=True)

elif page == "SQL Research":
    show_research(database_path(cfg), sym)

else:
    batches = q("select * from v_dq_summary where symbol=? order by batch_key", (sym,))
    profiled = batches.dropna(subset=["rows_raw", "rows_rejected"])
    total, rejected = profiled.rows_raw.sum(), profiled.rows_rejected.sum()
    if total:
        conclusion = (
            f"{int(rejected):,} rows were set aside during cleaning."
            if rejected
            else "Every counted source row passed staging."
        )
        finding(
            "What happened when the source files were loaded?",
            conclusion,
            f"The warehouse checked {int(total):,} source rows across {len(profiled)} batches with recorded counts for {sym}. Trace a candle below to see which file contributed to it.",
            f"{int(rejected):,}",
            "Rejected source rows",
        )
    else:
        st.info("No source row counts have been published for this pair.")
    facts(
        [
            ("Source batches", f"{len(batches):,}", "Registered files for this trading pair."),
            (
                "Verified checksums",
                f"{int(batches.checksum_verified.sum()):,} / {len(batches):,}",
                "Downloaded files whose fingerprint matched the published fingerprint.",
            ),
            (
                "Rows accepted",
                f"{int(total - rejected):,}" if total else "—",
                "Across batches with both raw and rejected row counts.",
            ),
        ]
    )
    sources, issues, trace = st.tabs(["Source batches", "Quality checks", "Trace a candle"])
    with sources:
        st.dataframe(batches, hide_index=True)
        section("Instrument specification history")
        st.caption(
            "Tick size is the smallest price step. Step size is the smallest quantity step. The dates show when each stored version applies."
        )
        st.dataframe(
            q(
                "select symbol, tick_size, step_size, valid_from, valid_to, is_current, spec_history_inferred from dim_symbol where symbol=? order by valid_from",
                (sym,),
            ),
            hide_index=True,
        )
    with issues:
        section("Quarantine reasons")
        reasons = q(
            "select reason, count(*) rows from quarantine_trade where symbol=? group by 1 order by 2 desc",
            (sym,),
        )
        if reasons.empty:
            st.caption("There are no quarantined trade rows for this pair.")
        else:
            top = reasons.iloc[0]
            st.write(
                f"The most frequent recorded reason was {top.reason.replace('_', ' ')} ({int(top.rows):,} trades). These trades were kept separately so the cleaning decision can be checked."
            )
            st.dataframe(reasons, hide_index=True)
        section("Missing trade IDs")
        gaps = q(
            "select s.symbol, count(*) gap_records, sum(missing) missing_trade_ids from dq_trade_gap g join dim_symbol s using(symbol_key) where s.symbol=? group by 1",
            (sym,),
        )
        st.caption("The gap check looks for skipped numbers in the trade ID sequence.")
        if gaps.empty:
            st.caption("No trade ID gaps were recorded for this pair.")
        else:
            st.dataframe(gaps, hide_index=True)
    with trace:
        ts = st.text_input(
            "Candle opening time (UTC)",
            str(q("select min(bar_ts) t from v_bar where symbol=?", (sym,)).t[0]),
            key=f"lineage_{sym}",
        )
        parsed = pd.to_datetime(ts, errors="coerce", utc=True)
        if pd.isna(parsed):
            st.info("Enter a UTC date and time to find its source file.")
        else:
            record = q(
                "select * from v_lineage where symbol=? and bar_ts=?",
                (sym, parsed.tz_localize(None).to_pydatetime()),
            )
            if record.empty:
                st.info("No candle matched this pair and timestamp.")
            else:
                source = record.iloc[0]
                st.write(
                    f"The {source.bar_ts:%d %b %Y %H:%M} UTC candle links to batch {int(source.batch_key)}, from {source.file_name}. The checksum identifies that file and the load time shows when it entered the warehouse."
                )
                st.dataframe(record, hide_index=True)
