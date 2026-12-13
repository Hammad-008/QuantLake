"""Run the analytical SQL library; optionally export each result to CSV."""

import re

from .config import Cfg


def load(cfg: Cfg):
    txt = (cfg.sql_dir / "analytics.sql").read_text()
    out = {}
    for blk in re.split(r"^-- name: ", txt, flags=re.M)[1:]:
        head, _, sql = blk.partition("\n")
        name, _, question = head.partition(" | ")
        out[name.strip()] = (question.strip(), sql.strip().rstrip(";"))
    return out


def run_all(con, cfg: Cfg, export=True):
    res = {}
    out_dir = cfg.wh / "query_results"
    out_dir.mkdir(exist_ok=True)
    for name, (q, sql) in load(cfg).items():
        df = con.execute(sql).df()
        res[name] = df
        if export:
            df.to_csv(out_dir / f"{name}.csv", index=False)
        print(f"  {name}: {len(df):,} rows")
    return res
