"""Render an offline, printable brief from one published warehouse snapshot."""

from html import escape
from pathlib import Path

import duckdb


def write_brief(cfg, destination):
    source = cfg.wh / "insights.duckdb"
    if not source.is_file():
        raise SystemExit("Run the insights step first.")
    with duckdb.connect(str(source), read_only=True) as db:

        def read(sql):
            return db.execute(sql).fetchdf()

        bounds = read("FROM split_dates").iloc[0]
        sizes = read("""SELECT count(*) AS hours_seen,sum(minutes) AS minute_rows,
            count(DISTINCT symbol) AS pairs FROM fact_market_hour""").iloc[0]
        sessions = read("FROM busiest_session ORDER BY symbol,session_id")
        rules = read("FROM validated_rules ORDER BY symbol")
        scores = read("""SELECT model,sum(forecasts) AS examples,avg(qlike) AS risk_loss,
            avg(volatility_mae_bps) AS absolute_error FROM forecast_scores WHERE split='test'
            GROUP BY model ORDER BY risk_loss""")
        clean = read("FROM cleaning_hours ORDER BY symbol,hr")
        reconciliation = read("""SELECT count(*) AS affected,count_if(restored_matches) AS matched
            FROM cleaning_minutes""").iloc[0]
        portfolio = read("""SELECT split,btc_stress,count(*) AS days_seen,avg(btc_return) AS btc,
            avg(portfolio_return) AS basket FROM portfolio_days GROUP BY ALL ORDER BY split,btc_stress""")
        build = read("FROM builds ORDER BY run_id DESC LIMIT 1").iloc[0]
    parts = []

    def add(title, body, table=None):
        parts.append(f"<section><h2>{escape(title)}</h2><p>{escape(body)}</p>")
        if table is not None:
            parts.append(table.to_html(index=False, border=0, escape=True, na_rep="—"))
        parts.append("</section>")

    if not sessions.empty:
        top = sessions.iloc[0]
        start = int(top.session_id) * 8
        same = sessions[
            (sessions.session_id == top.session_id) & (sessions.test_rank == 1)
        ].symbol.nunique()
        add(
            "When should analysts watch trading activity?",
            f"The {start:02d}:00–{start + 8:02d}:00 UTC window selected on early history ranked first on the final "
            f"period for {same} of {int(sizes.pairs)} pairs. Shares compare traded value across three equal windows "
            "within each complete day. This is a market-monitoring finding.",
            sessions.assign(
                Window=sessions.session_id.map(lambda i: f"{8 * i:02d}–{8 * i + 8:02d} UTC"),
                Share=sessions.test_share.map(lambda x: f"{x:.1%}"),
            )[["symbol", "Window", "Share", "test_rank", "test_days"]],
        )
    if not rules.empty:
        pick = rules.loc[rules.matches.idxmax()]
        add(
            "Can trading patterns flag a higher-risk hour?",
            f"For {pick.symbol}, the rule ‘{pick.rule}’ occurred {int(pick.matches)} times in the test period. "
            f"The next hour exceeded the training risk threshold {int(pick.hits)} times, versus {int(pick.events)} "
            f"out of {int(pick.opportunities)} hours overall. This is a candidate for historical risk review. "
            "The rule was chosen on training data. Small counts limit how confidently it can be reused.",
            rules.assign(
                Risk=rules.confidence.map(lambda x: f"{x:.1%}"),
                Usual=rules.base_rate.map(lambda x: f"{x:.1%}"),
                Lift=rules.lift.round(2),
            )[["symbol", "rule", "matches", "hits", "Risk", "Usual", "Lift"]],
        )
    best = scores.iloc[0]
    best_mae = scores.loc[scores.absolute_error.idxmin()]
    add(
        "Does the deep model improve volatility forecasts?",
        f"{best.model} had the lowest average variance loss on {int(best.examples):,} later coin-hour forecasts. "
        f"{best_mae.model} had the lowest average absolute error in volatility. Smaller scores are better in both "
        "columns. Risk loss (QLIKE) gives a larger penalty to underestimating a large variance. "
        "Each model uses the same target hours. These are measured differences on one period.",
        scores.rename(
            columns={
                "examples": "test forecasts",
                "risk_loss": "mean QLIKE",
                "absolute_error": "MAE (basis points)",
            }
        ).round(4),
    )
    if not clean.empty:
        add(
            "Did cleaning change the measured risk?",
            f"Restoring positive trades flagged only by the price-outlier rule reproduced the exchange high, low "
            f"and volume within tolerance in {int(reconciliation.matched)} of {int(reconciliation.affected)} "
            "affected minutes. The hourly estimate below uses the high–low price range in each minute. "
            "The adaptive policy relaxes the filter following unusually wide recent prices. It was designed "
            "after inspecting the discrepancies and needs testing on new events.",
            clean.assign(Change=clean.relative_change.map(lambda v: f"{v:+.1%}"))[
                [
                    "symbol",
                    "hr",
                    "restored_rows",
                    "clean_vol_bps",
                    "restored_vol_bps",
                    "adaptive_vol_bps",
                    "Change",
                ]
            ].round({"clean_vol_bps": 2, "restored_vol_bps": 2, "adaptive_vol_bps": 2}),
        )
    stress_test = portfolio[(portfolio.split == "test") & portfolio.btc_stress.eq(True)]
    add(
        "What happened to a basket on bad Bitcoin days?",
        f"The evaluation period had {int(stress_test.days_seen.sum())} days below the Bitcoin stress cutoff "
        "learned on training data. Interpret the stress comparison only for periods that contain such days. "
        "The basket weights each observed pair equally at the start of each complete day and omits fees.",
        portfolio.assign(
            BTC=portfolio.btc.map(lambda x: f"{x:+.2%}"),
            Basket=portfolio.basket.map(lambda x: f"{x:+.2%}"),
        )[["split", "btc_stress", "days_seen", "BTC", "Basket"]],
    )
    add(
        "How to reproduce and challenge these findings",
        f"Training ends before {bounds.validation_start:%d %b %Y}. Final evaluation begins {bounds.test_start:%d %b %Y}. "
        "The dates are retrospective and earlier work used the same six months. An independent confirmation needs "
        "a new period or venue. In Warehouse Findings, open the monthly total, choose a day and hour, then inspect "
        "the raw archive name and checksum. Run run_pipeline.py insights-report to read the figures directly from DuckDB.",
    )
    output = Path(destination)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        """<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>QuantLake | Warehouse findings</title><style>
body{margin:0;background:#f3f6f3;color:#17382e;font:16px/1.55 system-ui,sans-serif}main{margin:auto;max-width:64rem;padding:2rem}
h1{font-size:2.5rem;line-height:1.1;margin:.4em 0}section{padding:1.3rem 0;border-top:1px solid #a6c1b6;overflow-x:auto}
h2{font-size:1.28rem;margin:0}table{border-collapse:collapse;font-size:.88rem;width:100%;background:white}
td,th{padding:.45rem;text-align:left;border-bottom:1px solid #dce5df}th{background:#deeee5}
footer{font-size:.8rem;overflow-wrap:anywhere}@media print{main{padding:0}section{break-inside:avoid}body{background:white}}</style><main>
<h1>QuantLake warehouse findings</h1>"""
        + f"<p>{int(sizes.pairs)} trading pairs · {int(sizes.minute_rows):,} source minutes · {int(sizes.hours_seen):,} hourly facts</p>"
        + "".join(parts)
        + f"<footer>Build {int(build.run_id)} · {escape(build.dependencies)} · "
        f"Study code SHA-256 {escape(build.code_sha256)}</footer></main></html>",
        encoding="utf-8",
    )
    return output
