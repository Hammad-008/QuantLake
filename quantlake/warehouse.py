"""Dimensions (incl. SCD2), fact_trade (partitioned Parquet), 1-minute bars, funding fact, views."""

import datetime as dt
import glob
import json
import shutil

from .config import SQL_DIR, Cfg

FAR = dt.date(9999, 12, 31)


# ------------------------------------------------------------------ dimensions
def build_dims(con, cfg: Cfg):
    con.execute("delete from dim_date")
    con.execute("delete from dim_time_of_day")
    con.execute("""insert into dim_date select strftime(d,'%Y%m%d')::int, d::date, year(d), month(d), day(d),
        isodow(d)-1, dayname(d), isodow(d) >= 6 from (select unnest(generate_series(date '2020-01-01', date '2030-12-31', interval 1 day)) d)""")
    con.execute("""insert into dim_time_of_day select m, m//60, m%60,
        case when m < 480 then 'Asia' when m < 960 then 'Europe' else 'US' end from (select unnest(range(0,1440)) m)""")
    con.execute("delete from dim_market")
    con.execute("insert into dim_market values (1,'spot'),(2,'usdm_futures')")
    con.execute("delete from dim_liquidity_regime")
    con.execute("insert into dim_liquidity_regime values (0,'unclassified','{}')")
    con.execute("delete from dim_feature_set")
    L = cfg.feature_lag_s
    con.execute(
        "insert into dim_feature_set values (1,'pit_v1',1,15,?,'ret/vol/ofi/spread/funding features built on CLOSED bars; available_at = bar close + lag'),"
        "(0,'naive_event_time_v0',0,15,0,'same values but stamped with event time (bar open): LEAKY by construction, used only as the control')",
        [L],
    )
    load_symbol_scd2(con, cfg)


def _snap_rows(path):
    out = {}
    for s in json.loads(path.read_text())["symbols"]:
        f = {x["filterType"]: x for x in s.get("filters", [])}
        out[s["symbol"]] = (
            s["baseAsset"],
            s["quoteAsset"],
            float(f.get("PRICE_FILTER", {}).get("tickSize", 0) or 0),
            float(f.get("LOT_SIZE", {}).get("stepSize", 0) or 0),
            s["status"],
        )
    return out


def load_symbol_scd2(con, cfg: Cfg):
    """SCD Type 2 from dated exchange-info snapshots: a new version row whenever a tracked attribute changes."""
    snaps = sorted((cfg.raw / "exchange_info").glob("*.json"))
    if not snaps:
        raise RuntimeError(
            "No dated exchangeInfo snapshots found. Add snapshots under data/raw/exchange_info; "
            "synthetic instrument specifications are not safe for a real-data warehouse."
        )
    snaps_data = [(dt.date.fromisoformat(p.stem), _snap_rows(p)) for p in snaps]
    scope_start = min(dt.date.fromisoformat(f"{m}-01") for m in cfg.months)
    versions = {}  # symbol -> list of [attrs, valid_from]
    for i, (d, rows) in enumerate(snaps_data):
        for sym in cfg.symbols:
            if sym not in rows:
                continue
            v = versions.setdefault(sym, [])
            if not v:
                # A current snapshot cannot prove historical filter values.
                # Carry it back only to the configured data start and flag it.
                inferred = d > scope_start
                v.append([rows[sym], min(d, scope_start), inferred])
            elif v[-1][0] != rows[sym]:
                # A snapshot only proves the attributes from its own date
                # onward; only the initial configured period can be inferred.
                v.append([rows[sym], d, False])
    recs, k = [], 1
    for sym in sorted(versions):
        v = versions[sym]
        for i, (attrs, vf, inferred) in enumerate(v):
            vt = v[i + 1][1] if i + 1 < len(v) else FAR
            recs.append(
                (
                    k,
                    sym,
                    *attrs[:2],
                    attrs[2],
                    attrs[3],
                    attrs[4],
                    vf,
                    vt,
                    i + 1 == len(v),
                    inferred,
                )
            )
            k += 1
    con.execute("delete from dim_symbol")
    con.executemany("insert into dim_symbol values (?,?,?,?,?,?,?,?,?,?,?)", recs)
    inferred_symbols = sorted({r[1] for r in recs if r[-1]})
    if inferred_symbols:
        print(
            "  warning: historical instrument specs inferred from later snapshots for "
            + ", ".join(inferred_symbols)
        )


# ------------------------------------------------------------------ fact_trade
def _preferred_trade_days(con):
    con.execute("""create or replace temp table preferred_trade_batch_day as
        with expanded as (
          select symbol, batch_key, date_diff('day', period_start, period_end) span,
                 unnest(generate_series(period_start, period_end, interval 1 day))::date as trade_day
          from dim_data_batch where source='aggTrades' and status='staged'
        )
        select symbol, trade_day, batch_key from expanded
        qualify row_number() over (partition by symbol, trade_day order by span, batch_key) = 1""")


def build_fact_trade(con, cfg: Cfg):
    files = glob.glob(str(cfg.staging / "trades" / "*" / "*.parquet"))
    if not files:
        raise SystemExit("no staged trades - run the staging step first")
    con.execute(f"""create or replace temp view stg_trade as
        select * from read_parquet('{cfg.staging}/trades/*/*.parquet', hive_partitioning=true)""")
    uncovered = con.execute("""select t.symbol, min(t.ts) first_trade, max(t.ts) last_trade
        from stg_trade t left join dim_symbol s
          on s.symbol=t.symbol and t.ts::date >= s.valid_from and t.ts::date < s.valid_to
        where s.symbol_key is null group by t.symbol order by t.symbol""").fetchall()
    if uncovered:
        details = "; ".join(f"{sym} ({first} to {last})" for sym, first, last in uncovered)
        raise RuntimeError(
            "Instrument history does not cover all staged trades: "
            + details
            + ". Supply dated exchangeInfo snapshots covering the data period."
        )
    # Prefer the most specific archive for each symbol/day (daily over monthly).
    # This removes monthly/daily overlap before scanning the trade rows and
    # avoids a global window sort over hundreds of millions of trades.
    _preferred_trade_days(con)
    # Validate coverage before replacing the existing fact files.
    if cfg.fact_trade_dir.exists():
        shutil.rmtree(cfg.fact_trade_dir)
    con.execute(f"""copy (
        select s.symbol_key, strftime(t.ts,'%Y%m%d')::int date_key, hour(t.ts)*60+minute(t.ts) time_key, 1 market_key,
               t.batch_key, t.trade_id, t.ts event_ts, t.price, t.qty, t.price*t.qty quote_qty,
               case when t.is_buyer_maker then -t.qty else t.qty end signed_qty
        from (select t.* from stg_trade t join preferred_trade_batch_day p
              on p.symbol=t.symbol and p.trade_day=t.ts::date and p.batch_key=t.batch_key) t
        join dim_symbol s on s.symbol = t.symbol and t.ts::date >= s.valid_from and t.ts::date < s.valid_to
    ) to '{cfg.fact_trade_dir}' (format parquet, partition_by (symbol_key), overwrite_or_ignore true)""")
    con.execute(f"""create or replace view fact_trade as
        select * from read_parquet('{cfg.fact_trade_dir}/*/*.parquet', hive_partitioning=true)""")
    # The per-file profile already counts missing IDs from min/max versus the
    # distinct-ID count. Keep one summary row per affected source batch instead
    # of sorting every warehouse trade solely to rediscover those gaps.
    con.execute("""create or replace table dq_trade_gap as
        select min(s.symbol_key) symbol_key, p.min_id prev_id, p.max_id trade_id,
               p.internal_id_gaps as missing
        from dq_profile p join dim_data_batch b using (batch_key)
        join dim_symbol s on s.symbol=b.symbol
          and b.period_start < s.valid_to and b.period_end >= s.valid_from
        where b.source='aggTrades' and p.internal_id_gaps > 0
        group by p.batch_key, p.min_id, p.max_id, p.internal_id_gaps""")


# ------------------------------------------------------------------ bars
def build_bar_core(con, src="v_trade_for_bars"):
    """src must expose: symbol, trade_id, event_ts, price, qty, quote_qty, signed_qty.
    Output table bar_core: complete 1-minute grid per symbol (empty minutes forward-filled, volume 0)."""
    sql = (SQL_DIR / "minute_bars.sql").read_text(encoding="utf-8")
    con.execute(sql, {"trade_source": src})


def build_bars_and_funding(con, cfg: Cfg):
    con.execute("""create or replace view v_trade_for_bars as
        select d.symbol, f.trade_id, f.event_ts, f.price, f.qty, f.quote_qty, f.signed_qty
        from fact_trade f join dim_symbol d using (symbol_key)""")
    build_bar_core(con)
    # Trade lineage follows the exact daily/monthly selection used to load fact_trade.
    _preferred_trade_days(con)
    con.execute("""create or replace table fact_bar_1m as
        select s.symbol_key, strftime(b.bar_ts,'%Y%m%d')::int date_key, hour(b.bar_ts)*60+minute(b.bar_ts) time_key,
               1 market_key, 0 regime_key, bd.batch_key, b.bar_ts event_ts, b.available_at,
               b.open, b.high, b.low, b.close, b.volume, b.quote_volume, b.trade_count, b.buy_volume, b.sell_volume,
               b.vwap, b.ofi, b.realized_var, b.ret_1m, b.spread_proxy, b.is_empty
        from bar_core b
        join dim_symbol s on s.symbol = b.symbol and b.bar_ts::date >= s.valid_from and b.bar_ts::date < s.valid_to
        left join preferred_trade_batch_day bd on bd.symbol = b.symbol and bd.trade_day = b.bar_ts::date""")
    con.execute("""create or replace table fact_funding_rate as
        select s.symbol_key, strftime(f.funding_ts,'%Y%m%d')::int date_key, hour(f.funding_ts)*60+minute(f.funding_ts) time_key,
               2 market_key, f.batch_key, f.funding_ts event_ts, f.funding_ts available_at, f.rate funding_rate, f.interval_h
        from (select * from stg_funding qualify row_number() over (partition by symbol, funding_ts order by batch_key)=1) f
        join dim_symbol s on s.symbol = f.symbol and f.funding_ts::date >= s.valid_from and f.funding_ts::date < s.valid_to""")


def create_views(con, cfg: Cfg):
    con.execute((cfg.sql_dir / "views.sql").read_text())


def run(con, cfg: Cfg):
    build_dims(con, cfg)
    build_fact_trade(con, cfg)
    build_bars_and_funding(con, cfg)
    create_views(con, cfg)
