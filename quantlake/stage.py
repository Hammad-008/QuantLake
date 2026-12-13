"""Register raw files in dim_data_batch, then profile -> clean -> quarantine -> typed Parquet staging."""

import calendar
import datetime as dt
import re
import tempfile
import zipfile
from pathlib import Path

import duckdb

from .config import Cfg
from .download import sha256

PAT = re.compile(
    r"^(?P<sym>[A-Z0-9]+)-(?P<kind>aggTrades|1m|fundingRate)-(?P<y>\d{4})-(?P<m>\d{2})(?:-(?P<d>\d{2}))?\.zip$"
)
SOURCE = {"aggTrades": "aggTrades", "1m": "klines", "fundingRate": "fundingRate"}
TS = "make_timestamp(CASE WHEN t >= 100000000000000 THEN t ELSE t*1000 END)"  # ms or us -> UTC timestamp


def connect(cfg: Cfg, read_only=False):
    con = duckdb.connect(str(cfg.db), read_only=read_only)
    if not read_only:
        con.execute((cfg.sql_dir / "schema.sql").read_text())
        con.execute(f"PRAGMA temp_directory='{cfg.wh / 'tmp'}'")
    return con


def register(con, cfg: Cfg):
    """Idempotent: a file is registered once (matched by file name + checksum)."""
    known = {
        (r[0], r[1]): (r[2], r[3])
        for r in con.execute(
            "select file_name, checksum, batch_key, checksum_verified from dim_data_batch"
        ).fetchall()
    }
    nxt = con.execute("select coalesce(max(batch_key),0)+1 from dim_data_batch").fetchone()[0]
    new = []
    for kind_dir in ("aggTrades", "klines", "fundingRate"):
        for z in sorted((cfg.raw / kind_dir).glob("*.zip")):
            m = PAT.match(z.name)
            if not m or m["sym"] not in cfg.symbols:
                continue
            ck = sha256(z)
            sidecars = (z.with_suffix(".zip.sha256"), z.with_suffix(".zip.CHECKSUM"))
            side = next((p for p in sidecars if p.exists()), None)
            tokens = side.read_text().strip().split() if side else []
            ok = bool(tokens) and tokens[0].lower() == ck
            if (z.name, ck) in known:
                # Recheck existing registrations so a corrected sidecar can
                # repair a previously registered but not-yet-staged batch.
                batch_key, was_verified = known[(z.name, ck)]
                if ok and not was_verified:
                    con.execute(
                        "update dim_data_batch set checksum_verified=true, status='registered' where batch_key=?",
                        [batch_key],
                    )
                continue
            y, mo = int(m["y"]), int(m["m"])
            if m["d"]:
                ps = pe = dt.date(y, mo, int(m["d"]))
            else:
                ps, pe = dt.date(y, mo, 1), dt.date(y, mo, calendar.monthrange(y, mo)[1])
            con.execute(
                "insert into dim_data_batch values (?,?,?,?,?,?,?,?,NULL,NULL,NULL,NULL,'registered')",
                [nxt, SOURCE[m["kind"]], m["sym"], ps, pe, z.name, ck, ok],
            )
            new.append(nxt)
            known[(z.name, ck)] = (nxt, ok)
            nxt += 1
    return new


def _unzip(z: Path, tmp):
    with zipfile.ZipFile(z) as zf:
        name = zf.namelist()[0]
        zf.extract(name, tmp)
    return str(Path(tmp) / name)


def stage_trades(con, cfg, bk, sym, z):
    with tempfile.TemporaryDirectory() as tmp:
        csv = _unzip(z, tmp)
        con.execute(f"""create or replace temp table s0 as select try_cast(column0 as bigint) id,
            try_cast(column1 as double) price, try_cast(column2 as double) qty, try_cast(column5 as bigint) t,
            lower(column6)='true' ibm from read_csv('{csv}', header=false, all_varchar=true)""")
    con.execute(f"""create or replace temp table s1 as select *, {TS} ts, row_number() over (partition by id order by t) rn
                    from s0""")
    con.execute("""create or replace temp table med as select date_trunc('minute', ts) mn, median(price) mp
                   from s1 where price > 0 group by 1""")
    con.execute(f"""create or replace temp table s2 as select s1.*, case
        when id is null or price is null or qty is null or t is null then 'null_field'
        when rn > 1 then 'duplicate_trade_id'
        when price <= 0 or qty <= 0 then 'nonpositive_price_or_qty'
        when abs(price / mp - 1) > {cfg.outlier_pct} then 'price_outlier' end reason
        from s1 left join med on med.mn = date_trunc('minute', s1.ts)""")
    n_raw = con.execute("select count(*) from s2").fetchone()[0]
    # profile (raw)
    con.execute("delete from dq_profile where batch_key=?", [bk])
    con.execute(
        """insert into dq_profile select ?, count(*), count(*) filter (where price is null or qty is null),
        min(price), max(price), min(qty), max(qty), min(id), max(id),
        (max(id)-min(id)+1) - count(distinct id), case when max(t) >= 100000000000000 then 'us' else 'ms' end from s2""",
        [bk],
    )
    con.execute("delete from quarantine_trade where batch_key=?", [bk])
    con.execute(
        "insert into quarantine_trade select ?, ?, id, ts, price, qty, ibm, reason from s2 where reason is not null",
        [bk, sym],
    )
    d = cfg.staging / "trades" / f"symbol={sym}"
    d.mkdir(parents=True, exist_ok=True)
    con.execute(
        f"""copy (select ? as batch_key, id as trade_id, ts, price, qty, ibm as is_buyer_maker from s2
                     where reason is null order by id) to '{d / f"batch={bk}.parquet"}' (format parquet)""",
        [bk],
    )
    n_clean = con.execute("select count(*) from s2 where reason is null").fetchone()[0]
    return n_raw, n_clean


def stage_klines(con, cfg, bk, sym, z):
    with tempfile.TemporaryDirectory() as tmp:
        csv = _unzip(z, tmp)
        con.execute("delete from ref_kline_1m where batch_key=?", [bk])
        con.execute(
            f"""insert into ref_kline_1m select ?, ?, make_timestamp(CASE WHEN t >= 100000000000000 THEN t ELSE t*1000 END),
            o,h,l,c,v,n,tb from (select try_cast(column00 as bigint) t, try_cast(column01 as double) o, try_cast(column02 as double) h,
            try_cast(column03 as double) l, try_cast(column04 as double) c, try_cast(column05 as double) v,
            try_cast(column08 as bigint) n, try_cast(column09 as double) tb
            from read_csv('{csv}', header=false, all_varchar=true)) where t is not null""",
            [bk, sym],
        )
    n = con.execute("select count(*) from ref_kline_1m where batch_key=?", [bk]).fetchone()[0]
    return n, n


def stage_funding(con, cfg, bk, sym, z):
    with tempfile.TemporaryDirectory() as tmp:
        csv = _unzip(z, tmp)
        ncol = len(
            con.execute(
                f"describe select * from read_csv('{csv}', header=false, all_varchar=true)"
            ).fetchall()
        )
        rate, intr = (
            ("column2", "try_cast(column1 as double)") if ncol >= 3 else ("column1", "NULL")
        )
        con.execute("delete from stg_funding where batch_key=?", [bk])
        con.execute(
            f"""insert into stg_funding select ?, ?, make_timestamp(CASE WHEN t >= 100000000000000 THEN t ELSE t*1000 END),
            iv, r from (select try_cast(column0 as bigint) t, {intr} iv, try_cast({rate} as double) r
            from read_csv('{csv}', header=false, all_varchar=true)) where t is not null and r is not null""",
            [bk, sym],
        )
    n = con.execute("select count(*) from stg_funding where batch_key=?", [bk]).fetchone()[0]
    return n, n


def run(con, cfg: Cfg):
    register(con, cfg)
    unverified = con.execute(
        "select file_name from dim_data_batch where not checksum_verified order by file_name"
    ).fetchall()
    if unverified:
        names = ", ".join(r[0] for r in unverified[:5])
        suffix = "..." if len(unverified) > 5 else ""
        raise RuntimeError(
            f"Refusing to stage files without a matching published checksum: {names}{suffix}. "
            "Place the matching .zip.sha256 or .zip.CHECKSUM sidecar beside each archive."
        )
    todo = con.execute(
        "select batch_key, source, symbol, file_name from dim_data_batch where status <> 'staged' order by batch_key"
    ).fetchall()
    fn = {"aggTrades": stage_trades, "klines": stage_klines, "fundingRate": stage_funding}
    for bk, source, sym, name in todo:
        z = cfg.raw / source / name
        if source == "aggTrades":
            staged_file = cfg.staging / "trades" / f"symbol={sym}" / f"batch={bk}.parquet"
            if staged_file.exists():
                staged_file.unlink()
        n_raw, n_clean = fn[source](con, cfg, bk, sym, z)
        con.execute(
            "update dim_data_batch set rows_raw=?, rows_clean=?, rows_rejected=?, loaded_at=now(), status='staged' where batch_key=?",
            [n_raw, n_clean, n_raw - n_clean, bk],
        )
        print(f"  staged {name}: raw={n_raw:,} clean={n_clean:,}")
    return len(todo)
