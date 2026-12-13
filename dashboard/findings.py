"""Decision questions, observed effects, denominators and drill-through for the insight mart."""

from html import escape

import duckdb
import plotly.express as px
import streamlit as st

from dashboard.presentation import chart

QUESTIONS = [
    "Research brief",
    "When does trading concentrate?",
    "Which patterns precede high risk?",
    "Does deep learning improve forecasts?",
    "Did cleaning change measured risk?",
    "Did diversification help on bad Bitcoin days?",
    "Where did this number come from?",
]


def show_rule(db, symbol):
    result = db.execute("SELECT * FROM validated_rules WHERE symbol=?", [symbol]).fetchdf()
    if result.empty:
        st.info("No training rule passed the minimum coverage requirement for this pair.")
        return
    r = result.iloc[0]
    hits, matches, events, total = map(int, (r.hits, r.matches, r.events, r.opportunities))

    def bar(label, n, denom):
        freq = n / denom if denom else 0
        value = f"{freq:.1%}" if denom else "—"
        return (
            f'<div class="ql-rate"><div><strong>{label}</strong><b>{value}</b></div>'
            f'<progress aria-label="{label}" max="1" value="{freq}"></progress>'
            f"<small>{n:,} volatile hours / {denom:,} observations</small></div>"
        )

    st.html(
        '<article class="ql-rule"><div class="ql-rule-title"><div class="ql-overline">Next-hour volatility</div>'
        f"<h2>{escape(r.rule)}</h2><p>{escape(symbol)} · rule selected on training data and checked on later hours.</p></div>"
        '<div class="ql-rate-grid">'
        + bar("After the pattern", hits, matches)
        + bar("Without the pattern", events - hits, total - matches)
        + bar("All eligible hours", events, total)
        + "</div></article>"
    )
    if events:
        st.write(
            f"The pattern preceded **{hits:,} of {events:,} volatile hours** ({hits / events:.1%}). "
            f"{events - hits:,} volatile hours occurred without it."
        )
        if matches:
            st.caption(f"Lift was {r.lift:.2f}× the usual risk across all eligible hours.")
    st.caption(
        "Each bar runs from 0% to 100%. High volatility means next-hour variance reached the coin’s "
        "training-period 80th percentile. Small match counts make the observed rate uncertain."
    )


def research_brief(db, symbol):
    """Lead with measured results and give each finding a direct path to its evidence."""
    session = db.execute(
        "SELECT session_id,test_share,test_days FROM busiest_session WHERE symbol=? ORDER BY session_id LIMIT 1",
        [symbol],
    ).fetchone()
    rule = db.execute(
        "SELECT rule,hits,matches,base_rate FROM validated_rules WHERE symbol=?", [symbol]
    ).fetchone()
    model = db.execute(
        "SELECT model,test_loss,persistence_loss,forecasts FROM validation_choices WHERE symbol=?",
        [symbol],
    ).fetchone()
    if not any((session, rule, model)):
        st.info("No published research findings are available for this pair.")
        return

    def card(column, title, value, note, jump, button):
        with column.container(border=True):
            st.html(
                f'<div class="ql-brief-card"><div class="ql-overline">{escape(title)}</div>'
                f"<strong>{escape(value)}</strong><p>{escape(note)}</p></div>"
            )
            st.button(
                button,
                key=f"brief_{jump}",
                on_click=st.session_state.update,
                args=({"finding_question": QUESTIONS[jump]},),
            )

    columns = st.columns(3)
    if session:
        slot, share, days = session
        card(
            columns[0],
            "Trading activity",
            f"{8 * slot:02d}–{8 * slot + 8:02d} UTC",
            f"The busiest window in training accounted for {share:.1%} of daily turnover over {days} complete test days.",
            1,
            "Inspect sessions",
        )
    if rule:
        name, hits, matches, usual = rule
        card(
            columns[1],
            "Risk after a pattern",
            f"{hits / matches:.1%}" if matches else "No matches",
            f"{name}. A volatile hour followed {hits} of {matches} matches. Usual risk was {usual:.1%}.",
            2,
            "Inspect pattern",
        )
    if model:
        name, loss, baseline, n = model
        note = f"On {n:,} test hours, its variance loss was {loss:.3f}. Repeating the last hour scored {baseline:.3f}. Lower is better."
        card(columns[2], "Validation-selected model", name, note, 3, "Inspect forecasts")
    st.subheader("How often did the patterns hold across markets?")
    all_rules = db.execute("""SELECT symbol,rule,hits,matches,events,opportunities
        FROM validated_rules ORDER BY matches DESC,symbol""").fetchdf()
    if all_rules.empty:
        st.info("No rules met the training selection criteria.")
        return
    rows = []
    for r in all_rules.itertuples():
        after = f"{r.hits / r.matches:.1%}" if r.matches else "—"
        usual = f"{r.events / r.opportunities:.1%}" if r.opportunities else "—"
        rows.append(
            f'<tr aria-current="{str(r.symbol == symbol).lower()}"><th scope="row">{escape(r.symbol)}</th>'
            f"<td>{escape(r.rule)}</td><td>{int(r.hits)} / {int(r.matches)}</td><td>{after}</td><td>{usual}</td></tr>"
        )
    st.html(
        '<div class="ql-matrix"><table><thead><tr><th>Pair</th><th>Training-selected pattern</th>'
        "<th>Hits / matches</th><th>Risk after pattern</th><th>Usual risk</th></tr></thead><tbody>"
        + "".join(rows)
        + "</tbody></table></div>"
    )
    st.caption(
        "Hits count occasions when the next hour was volatile. Each coin uses its own training-period threshold."
    )


def show_findings(path, symbol):
    if not path.is_file():
        st.info(
            "Run python run_pipeline.py insights with the same QL_HOME to publish the findings."
        )
        return
    with duckdb.connect(str(path), read_only=True) as db:

        def frame(sql, params=()):
            return db.execute(sql, list(params)).fetchdf()

        split = frame("FROM split_dates").iloc[0]
        st.caption(
            f"Training through {split.validation_start:%d %b %Y} (exclusive) · "
            f"Validation before {split.test_start:%d %b} · Final evaluation from {split.test_start:%d %b %Y}, UTC"
        )
        question = st.selectbox("Research question", QUESTIONS, key="finding_question")
        if question == "Research brief":
            research_brief(db, symbol)
            return
        if question.startswith("When"):
            result = frame(
                "SELECT * FROM busiest_session WHERE symbol=? ORDER BY session_id", [symbol]
            )
            if not result.empty:
                r = result.iloc[0]
                start = 8 * int(r.session_id)
                st.subheader(
                    f"{start:02d}:00–{start + 8:02d}:00 UTC accounted for {r.test_share:.1%} of daily traded value"
                )
                st.write(
                    f"This was the busiest eight-hour window for {symbol} during training. It ranked "
                    f"#{int(r.test_rank)} over {int(r.test_days)} complete evaluation days. "
                    "This can guide when to allocate market-monitoring capacity."
                )
            shares = frame(
                """SELECT session_id,split,avg(share) AS share FROM session_shares
                              WHERE symbol=? GROUP BY ALL ORDER BY 1,2""",
                [symbol],
            )
            shares["UTC window"] = shares.session_id.map({0: "00–08", 1: "08–16", 2: "16–24"})
            fig = px.bar(
                shares,
                x="UTC window",
                y="share",
                color="split",
                barmode="group",
                labels={"share": "Mean daily turnover share", "split": "Period"},
            )
            fig.update_yaxes(tickformat=".0%")
            chart(fig)
            script = "scorecards"
        elif question.startswith("Which"):
            show_rule(db, symbol)
            with st.expander("All rule counts and thresholds"):
                st.dataframe(
                    frame("SELECT * FROM rule_thresholds WHERE symbol=?", [symbol]), hide_index=True
                )
                st.dataframe(
                    frame(
                        """SELECT split,rule,opportunities,matches,hits,support,confidence,base_rate,lift
                    FROM rule_counts WHERE symbol=? ORDER BY rule,split""",
                        [symbol],
                    ),
                    hide_index=True,
                )
            script = "mining"
        elif question.startswith("Does"):
            choices = frame("SELECT * FROM validation_choices WHERE symbol=?", [symbol])
            if choices.empty:
                st.info("This pair has no published validation and test comparison.")
                return
            r = choices.iloc[0]
            st.subheader(f"{r.model} was selected for {symbol}")
            st.write(
                f"The validation period chose this method before the final comparison. Across "
                f"{int(r.forecasts)} later forecasts its risk loss was {r.test_loss:.3f}, compared with "
                f"{r.persistence_loss:.3f} for repeating the last hour. Lower loss is better."
            )
            scores = frame(
                """SELECT model,forecasts,qlike,volatility_mae_bps FROM forecast_scores
                WHERE symbol=? AND split='test' ORDER BY qlike""",
                [symbol],
            )
            chart(
                px.bar(
                    scores,
                    x="qlike",
                    y="model",
                    orientation="h",
                    labels={"qlike": "Variance forecast loss (QLIKE)", "model": "Model"},
                )
            )
            st.dataframe(scores, hide_index=True)
            st.caption(
                "QLIKE penalizes underestimating large variance. MAE measures typical absolute volatility error "
                "in basis points (100 basis points = 1 percentage point). The rankings can differ."
            )
            with st.expander("Actual vs predicted volatility and weekly comparisons"):
                series = frame(
                    """SELECT target_start,10000*sqrt(actual) AS observed,
                    10000*sqrt(prediction) AS forecast FROM fact_hour_forecast WHERE symbol=? AND model=?
                    AND split='test' ORDER BY target_start""",
                    [symbol, r.model],
                )
                chart(
                    px.line(
                        series,
                        x="target_start",
                        y=["observed", "forecast"],
                        labels={
                            "target_start": "Target start (UTC)",
                            "value": "Hourly volatility (basis points)",
                        },
                    )
                )
                st.dataframe(
                    frame(
                        """SELECT * FROM weekly_comparison WHERE symbol=?
                    ORDER BY week_start,comparator""",
                        [symbol],
                    ),
                    hide_index=True,
                )
            with st.expander("Trained neural models for this pair"):
                st.dataframe(
                    frame(
                        """SELECT model,best_epoch,training_hours,parameters,sha256
                    FROM neural_checkpoints WHERE symbol=? ORDER BY model""",
                        [symbol],
                    ),
                    hide_index=True,
                )
            script = "cohort"
        elif question.startswith("Did cleaning"):
            sample = frame("FROM cleaning_hours ORDER BY hr,symbol")
            st.subheader("Risk estimates after restoring price-outlier trades")
            st.caption(
                "All affected pairs. Compare the hourly estimate built from each minute’s high and low. "
                "Both versions apply the other cleaning checks."
            )
            if sample.empty:
                st.info("No accepted candle matched a quarantined price-outlier batch and minute.")
            else:
                st.dataframe(sample, hide_index=True)
                r = (
                    sample.loc[sample.relative_change.idxmax()]
                    if sample.relative_change.notna().any()
                    else None
                )
                if r is not None:
                    st.write(
                        f"The largest relative change was {r.relative_change:+.1%} for {r.symbol} "
                        f"at {r.hr:%Y-%m-%d %H:%M} UTC ({r.minutes} observed minutes)."
                    )
                st.dataframe(
                    frame("""SELECT m.*,b.file_name AS trade_archive,k.file_name AS candle_archive
                    FROM cleaning_minutes m LEFT JOIN batch_manifest b ON b.batch_key=m.batch_key
                    LEFT JOIN batch_manifest k ON k.batch_key=m.ref_batch ORDER BY ts,m.symbol"""),
                    hide_index=True,
                )
                with st.expander("Third policy: relax filtering during recent market stress"):
                    st.write(
                        "This exploratory rule restores price outliers when the last 15 minutes contained a wider "
                        "minute range than the 99th percentile of the preceding seven complete days. Compare "
                        "adaptive_vol_bps with the fixed and fully restored estimates above."
                    )
                    st.dataframe(
                        frame("FROM adaptive_cleaning ORDER BY symbol,ts"), hide_index=True
                    )
            script = "cleaning"
        elif question.startswith("Did diversification"):
            st.subheader("Equal-weight portfolio vs Bitcoin")
            period = st.selectbox("Period", ["test", "validation", "train"])
            days = frame("SELECT * FROM portfolio_days WHERE split=? ORDER BY day_key", [period])
            bad = days[days.btc_stress.fillna(False)]
            if len(bad):
                st.write(
                    f"On {len(bad)} stress days, the portfolio averaged {bad.portfolio_return.mean():+.2%} "
                    f"and Bitcoin averaged {bad.btc_return.mean():+.2%}."
                )
            else:
                st.info(
                    "No qualifying Bitcoin stress days in this period. It cannot answer the stress-day comparison."
                )
            if not days.empty:
                st.caption(
                    f"Stress uses the bottom 10% cutoff from training. Portfolio weights reset daily across "
                    f"{int(days.assets.iloc[0])} pairs. Returns are gross of fees."
                )
                fig = px.line(
                    days,
                    x="day_key",
                    y="drawdown",
                    labels={"day_key": "Date", "drawdown": "Drawdown from period peak"},
                )
                fig.update_yaxes(tickformat=".0%")
                chart(fig)
                st.dataframe(days, hide_index=True)
            script = "portfolio"
        else:
            months = frame(
                "SELECT * FROM activity_rollup WHERE symbol=? AND monthly=1 ORDER BY month",
                [symbol],
            )
            st.subheader(f"Trace {symbol} from a monthly total to its source")
            if months.empty:
                st.info("No published monthly totals for this pair.")
                return
            month = st.selectbox(
                "Month", months.month.tolist(), format_func=lambda d: d.strftime("%B %Y")
            )
            monthly = months[months.month == month].iloc[0]
            days = frame(
                """SELECT * FROM activity_rollup WHERE symbol=? AND month=? AND monthly=0 ORDER BY day""",
                [symbol, month],
            )
            if days.empty:
                st.info("No daily breakdown is available for this month.")
                return
            daily_count = int(days.trades.sum())
            st.write(
                f"The monthly summary reports {int(monthly.trades):,} aggregate-trade records. "
                f"Adding its {len(days)} daily rows gives {daily_count:,}."
            )
            if "base_volume" in days and monthly.base_volume > 0 and days.base_volume.sum() > 0:
                st.write(
                    f"Volume-weighted price is {monthly.quote_turnover / monthly.base_volume:,.6f} in the monthly row "
                    f"and {days.quote_turnover.sum() / days.base_volume.sum():,.6f} from the daily totals. "
                    "Both calculations divide total traded value by total coin quantity."
                )
            versioned = db.execute("""SELECT count(*) FROM information_schema.tables
                WHERE table_name='report_period_versions'""").fetchone()[0]
            if versioned:
                with st.expander("What did an earlier publication report?"):
                    builds = frame("""SELECT run_id,built_at FROM builds WHERE run_id >=
                        (SELECT min(build_id) FROM report_period_versions) ORDER BY run_id DESC""")
                    if not builds.empty:
                        build = st.selectbox("Warehouse build", builds.run_id.astype(int).tolist())
                        past = frame(
                            """SELECT build_id AS last_revision,minutes,trades,base_volume,quote_turnover,vwap
                            FROM report_as_of(?) WHERE symbol=? AND grain='month' AND period_start=?""",
                            [build, symbol, month],
                        )
                        if past.empty:
                            st.info("This month had no published total at that build.")
                        else:
                            st.dataframe(past, hide_index=True)
                        st.caption(
                            "The first versioned build is the baseline. Revisions appear after a changed publication."
                        )
            day = st.selectbox("Day", days.day.tolist(), format_func=lambda d: d.strftime("%d %b"))
            hours = frame(
                """SELECT hr,trades,turnover,minutes FROM fact_market_hour
                WHERE symbol=? AND hr::DATE=? ORDER BY hr""",
                [symbol, day],
            )
            st.dataframe(hours, hide_index=True)
            if hours.empty:
                st.info("No contributing hours are available for this day.")
                return
            hour = st.selectbox(
                "Source hour", hours.hr.tolist(), format_func=lambda h: h.strftime("%H:%M UTC")
            )
            st.dataframe(
                frame("SELECT * FROM hour_lineage WHERE symbol=? AND hr=?", [symbol, hour]),
                hide_index=True,
            )
            with st.expander("Warehouse refresh history"):
                st.dataframe(frame("FROM builds ORDER BY run_id DESC"), hide_index=True)
            script = "hourly"
        with st.expander("SQL used for this finding"):
            st.code(
                db.execute("SELECT sql_text FROM study_sql WHERE name=?", [script]).fetchone()[0],
                language="sql",
            )
