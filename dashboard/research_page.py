"""Read the published SQL study snapshot. Each page visit uses one consistent snapshot."""

import duckdb
import plotly.express as px
import streamlit as st

from dashboard.presentation import chart, facts, finding
from dashboard.presentation import section as section_heading

ARM_LABELS = {
    "available_score": "Available before decision",
    "early_score": "Previous candle used too soon",
    "overlap_score": "First candle inside target",
}


def show_research(path, symbol):
    if not path.is_file():
        st.info("There is no published SQL study in the selected warehouse folder yet.")
        return
    with duckdb.connect(str(path), read_only=True) as db:
        info = db.execute("SELECT * FROM run_info").fetchdf().iloc[0]
        section = st.segmented_control(
            "Study",
            ["Signal timing", "Candle reconciliation"],
            default="Signal timing",
            label_visibility="collapsed",
        )
        if section is None:
            st.info("Choose a study to inspect.")
            return
        if section == "Signal timing":
            result = db.execute("SELECT * FROM primary_result").fetchdf().iloc[0]
            if result.paired_days:
                effect = (
                    "raised"
                    if result.auc_difference > 0
                    else "lowered"
                    if result.auc_difference < 0
                    else "did not change"
                )
                finding(
                    "What happens if the signal sees a minute of the answer?",
                    f"Including a future candle {effect} the ranking score.",
                    f"Across {int(info.symbols)} pairs and {int(result.paired_days)} dates, buying pressure ranked an up move above a down move about {result.available_auc * 100:.0f} times in 100 using data available in time. That became {result.overlap_auc * 100:.0f} in 100 when the signal used part of the future move. Chance is 50 in 100.",
                    f"{result.auc_difference:+.3f}",
                    "Paired difference in AUC · all pairs",
                )
                facts(
                    [
                        (
                            "Available AUC",
                            f"{result.available_auc:.3f}",
                            "Uses the last reading actually available when the decision was made.",
                        ),
                        (
                            "Overlapping AUC",
                            f"{result.overlap_auc:.3f}",
                            "Uses the first candle inside the five minutes being predicted.",
                        ),
                        (
                            "Paired difference",
                            f"{result.auc_difference:+.3f}",
                            "Overlapping minus available, comparing the same dates and coins.",
                        ),
                    ]
                )
                if result.bootstrap_replicates:
                    st.caption(
                        f"95% week bootstrap interval for the difference [{result.lower_95:.3f}, "
                        f"{result.upper_95:.3f}]. Resampling the {int(result.weeks)} weeks gives a range for how much the timing difference could vary."
                    )
                else:
                    st.caption("Fewer than eight represented weeks. Interval unavailable.")
            else:
                st.info("No dates had both up and down outcomes for every pair.")
            scores = db.execute(
                "SELECT * FROM score_summary WHERE symbol=? ORDER BY horizon_min, arm", [symbol]
            ).fetchdf()
            scores["Signal timing"] = scores.arm.map(ARM_LABELS)
            fig = px.line(
                scores,
                x="horizon_min",
                y="mean_daily_auc",
                color="Signal timing",
                markers=True,
                color_discrete_map={
                    ARM_LABELS["available_score"]: "#08785F",
                    ARM_LABELS["early_score"]: "#CE7938",
                    ARM_LABELS["overlap_score"]: "#566BA3",
                },
                line_dash="Signal timing",
                symbol="Signal timing",
                labels={
                    "horizon_min": "Future period (minutes)",
                    "mean_daily_auc": "Mean daily AUC",
                },
            )
            fig.update_xaxes(tickvals=[1, 5, 15])
            fig.add_hline(
                y=0.5, line_dash="dot", annotation_text="Chance", annotation_position="top right"
            )
            with st.container(border=True):
                section_heading("Signal strength by forecast horizon", symbol)
                st.caption(
                    "This chart follows the selected coin. At each quarter hour, the green reading uses information already available. The other two readings use information that arrived too late for that decision."
                )
                chart(fig, height=360)
            horizon = st.selectbox("Inspect a horizon (minutes)", [5, 1, 15])
            pair_scores = scores[scores.horizon_min == horizon].set_index("arm")
            if {"available_score", "overlap_score"}.issubset(pair_scores.index):
                available, overlap = (
                    pair_scores.loc["available_score"],
                    pair_scores.loc["overlap_score"],
                )
                if available.two_class_days and overlap.two_class_days:
                    st.write(
                        f"For {symbol} over {horizon} minutes, available buying pressure scored {available.mean_daily_auc:.3f}. Using a candle inside the outcome window scored {overlap.mean_daily_auc:.3f}. Only the available reading could have been used in real time."
                    )
            st.caption(
                "The counts below show which decisions qualified for scoring at the selected horizon."
            )
            st.dataframe(
                db.execute(
                    """SELECT status, count(*) AS entries FROM study_panel
                WHERE symbol=? AND horizon_min=? GROUP BY status ORDER BY entries DESC""",
                    [symbol, horizon],
                ).fetchdf(),
                hide_index=True,
            )
            with st.expander("Trace five decisions in UTC"):
                st.dataframe(
                    db.execute(
                        """SELECT decision_ts, available_ts, early_ts, overlap_ts,
                    entry_ts, exit_ts, entry_price, exit_price, available_score, early_score, overlap_score
                    FROM study_panel WHERE symbol=? AND horizon_min=? AND status='scored'
                    ORDER BY entry_ts LIMIT 5""",
                        [symbol, horizon],
                    ).fetchdf()
                )
            choices = ["panel", "evaluation"]
        else:
            summary = db.execute(
                """SELECT status, sum(minutes)::BIGINT AS minutes FROM quality_daily
                WHERE symbol=? GROUP BY status ORDER BY minutes DESC""",
                [symbol],
            ).fetchdf()
            total = int(summary.minutes.sum())
            matches = int(summary.loc[summary.status == "match", "minutes"].sum())
            differences = total - matches
            if total:
                title = (
                    f"All {matches:,} checked minutes matched Binance."
                    if not differences
                    else f"{differences:,} of {total:,} minutes differed from Binance."
                )
                finding(
                    "Did the rebuilt candles agree with the exchange?",
                    title,
                    f"For {symbol}, SQL compared each rebuilt minute’s opening, highest, lowest and closing price plus its traded quantity, allowing for rounding. A missing or duplicate reference also counts as a discrepancy.",
                    f"{differences:,}",
                    "Discrepancies for this trading pair",
                )
                facts(
                    [
                        (
                            "Minutes checked",
                            f"{total:,}",
                            "Minute keys present on either side of the comparison.",
                        ),
                        (
                            "Matching candles",
                            f"{matches:,}",
                            "All five values agreed within tolerance.",
                        ),
                        (
                            "Minutes to investigate",
                            f"{differences:,}",
                            "Inspect the recorded reasons and source files below.",
                        ),
                    ]
                )
            else:
                st.info(f"The saved study has no candle checks for {symbol}.")
            with st.expander("Counts by check result"):
                st.dataframe(summary, hide_index=True)
            examples = db.execute(
                """SELECT ts, status, max_price_error, built_volume, exchange_volume,
                outlier_trades, outlier_qty, unexplained_qty, trade_file, candle_file FROM quality_examples
                WHERE symbol=? ORDER BY ts, status""",
                [symbol],
            ).fetchdf()
            if examples.empty:
                st.caption("No discrepancies recorded for this pair.")
            else:
                first = examples.iloc[0]
                st.write(
                    f"The first saved example is {first.ts:%d %b %Y at %H:%M} UTC. SQL recorded a {first.status}. "
                    f"The price-outlier check set aside {int(first.outlier_trades):,} trade records in that minute. "
                    "Unexplained quantity is what remains after subtracting both the rebuilt and excluded volume from the exchange total."
                )
                st.dataframe(examples, hide_index=True)
            choices = ["quality"]
        with st.expander("Inspect the SQL used in this run"):
            script = st.selectbox("SQL file", choices)
            (sql,) = db.execute(
                "SELECT sql_text FROM study_sql WHERE script=?", [script]
            ).fetchone()
            st.code(sql, language="sql")
        st.caption(
            f"Study snapshot · {info.first_entry:%d %b %Y} to {info.last_entry:%d %b %Y} · "
            f"{info.symbols} pairs · built {info.built_at:%d %b %Y %H:%M %Z}"
        )
