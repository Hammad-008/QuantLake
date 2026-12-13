"""Central configuration. Override with env vars QL_HOME, QL_SYMBOLS, QL_MONTHS."""

import os
from pathlib import Path

SQL_DIR = Path(__file__).resolve().parents[1] / "sql"


class Cfg:
    def __init__(self, root=None, symbols=None, months=None):
        self.root = Path(root or os.environ.get("QL_HOME", Path.cwd() / "data"))
        self.symbols = symbols or os.environ.get(
            "QL_SYMBOLS", "BTCUSDT,ETHUSDT,SOLUSDT,BNBUSDT,XRPUSDT"
        ).split(",")
        self.months = months or os.environ.get(
            "QL_MONTHS", "2025-01,2025-02,2025-03,2025-04,2025-05,2025-06"
        ).split(",")
        self.raw = self.root / "raw"
        self.staging = self.root / "staging"
        self.wh = self.root / "warehouse"
        self.db = self.wh / "quantlake.duckdb"
        self.fact_trade_dir = self.wh / "fact_trade"
        for p in (self.raw, self.staging, self.wh):
            p.mkdir(parents=True, exist_ok=True)
        self.horizon = 5  # label horizon in minutes
        self.exec_delay = 1  # bars between decision and label start (execution delay)
        self.embargo = 5  # extra minutes between train end and validation start
        self.feature_lag_s = 1  # computation lag added to bar close -> availability time
        self.outlier_pct = 0.05  # bad-tick threshold vs per-minute median price
        self.seed = 42
        self.n_splits = 5

    @property
    def sql_dir(self):
        return SQL_DIR
