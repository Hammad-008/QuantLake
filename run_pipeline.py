#!/usr/bin/env python
"""QuantLake CLI.  python run_pipeline.py all --synth      (offline demo on synthetic data)
                   python run_pipeline.py all              (real Binance data; needs internet)
Steps: download | synth | stage | warehouse | ml | queries | research | research-report | benchmark | test | all"""

import argparse
import subprocess
import sys
from datetime import datetime

from quantlake.config import Cfg


def main():
    if sys.argv[1:2] == ["early-warning"]:
        from quantlake.early_warning.__main__ import main as early_warning

        return early_warning(sys.argv[2:])
    ap = argparse.ArgumentParser()
    reporting = ("warehouse-query", "warehouse-proof", "warehouse-history")
    ap.add_argument(
        "step",
        choices=[
            "download",
            "synth",
            "stage",
            "warehouse",
            "ml",
            "queries",
            "research",
            "research-report",
            "insights",
            "insights-report",
            *reporting,
            "early-warning",
            "benchmark",
            "test",
            "all",
        ],
    )
    ap.add_argument(
        "--synth", action="store_true", help="use synthetic files instead of downloading"
    )
    ap.add_argument("--days", type=int, default=10, help="days per month for synthetic data")
    ap.add_argument(
        "--html", metavar="FILE", help="also export the insights-report as printable HTML"
    )
    ap.add_argument("--symbol", default="BTCUSDT", help="market pair for a warehouse report")
    ap.add_argument("--month", help="UTC calendar month, YYYY-MM, for a warehouse report")
    ap.add_argument(
        "--start", type=datetime.fromisoformat, help="inclusive start for warehouse-query, in UTC"
    )
    ap.add_argument(
        "--end", type=datetime.fromisoformat, help="exclusive end for warehouse-query, in UTC"
    )
    ap.add_argument("--as-of", type=int, help="published build number for warehouse-history")
    a = ap.parse_args()
    if a.html and a.step != "insights-report":
        ap.error("--html is available with insights-report")
    cfg = Cfg()
    s = a.step
    if s in reporting:
        from quantlake import reporting as reports

        symbol = a.symbol.upper()
        if a.as_of is not None and s != "warehouse-history":
            ap.error("--as-of applies to warehouse-history")
        if (a.start or a.end) and (s != "warehouse-query" or a.month or not (a.start and a.end)):
            ap.error("Use --start and --end together with warehouse-query, or use --month")
        try:
            if s == "warehouse-query":
                start, end = (a.start, a.end) if a.start else reports.month_bounds(a.month)
                reports.warehouse_query(cfg, symbol, start, end)
            elif s == "warehouse-proof":
                reports.verify_month(cfg, symbol, a.month)
            else:
                reports.show_history(cfg, symbol, a.month, a.as_of)
        except ValueError as exc:
            ap.error(str(exc))
        return
    if s in ("insights", "insights-report"):
        from quantlake import insights

        (insights.build if s == "insights" else insights.report)(cfg)
        if a.html:
            from quantlake.insight_brief import write_brief

            print(write_brief(cfg, a.html))
        return
    if s == "research-report":
        from quantlake import research

        research.report(cfg)
        return
    if s == "research":
        from quantlake import research

        research.build(cfg)
        return
    if s == "test":
        sys.exit(subprocess.call([sys.executable, "-m", "pytest", "-q", "tests"]))
    if s == "download":
        from quantlake import download

        download.run(cfg)
        return
    if s == "synth":
        from quantlake import synth

        synth.generate(cfg, days=a.days)
        return

    # These steps need the DuckDB and analytics dependencies. Import them only
    # after download-only and synthetic-generation commands have returned.
    from quantlake import benchmark, download, ml, queries, stage, synth, warehouse

    if s == "all" and not a.synth:
        download.run(cfg)
    if s == "all" and a.synth:
        synth.generate(cfg, days=a.days)
    con = stage.connect(cfg)
    if s in ("stage", "all"):
        print("== stage")
        stage.run(con, cfg)
    if s in ("warehouse", "all"):
        print("== warehouse")
        warehouse.run(con, cfg)
    if s in ("ml", "all"):
        print("== ml")
        ml.run(con, cfg)
    if s in ("queries", "all"):
        print("== queries")
        queries.run_all(con, cfg)
    if s in ("benchmark", "all"):
        print("== benchmark")
        benchmark.run(con, cfg)
    con.close()
    if s == "all":
        from quantlake import research

        research.build(cfg)


if __name__ == "__main__":
    main()
