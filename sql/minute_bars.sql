-- Build the warehouse candle table from accepted aggregate trades.
create or replace table bar_core as
with t as (
  select symbol, trade_id, price, qty, quote_qty, signed_qty, date_trunc('minute', event_ts) bar_ts,
         ln(price / lag(price) over (partition by symbol, date_trunc('minute', event_ts) order by trade_id)) lr
  from query_table($trade_source)),
a as (
  -- Parallel scans can feed floating-point sums in different orders. Use the
  -- same unique trade order as OHLC so a rebuild preserves day fingerprints.
  select symbol, bar_ts, arg_min(price, trade_id) o, max(price) h, min(price) l, arg_max(price, trade_id) c,
         sum(qty order by trade_id) volume, sum(quote_qty order by trade_id) quote_volume, count(*) trade_count,
         coalesce(sum(qty order by trade_id) filter (where signed_qty > 0), 0) buy_volume,
         coalesce(sum(qty order by trade_id) filter (where signed_qty < 0), 0) sell_volume,
         coalesce(sum(lr*lr order by trade_id), 0) rv
  from t group by 1, 2),
grid as (
  select symbol, unnest(generate_series(lo, hi, interval 1 minute)) bar_ts
  from (select symbol, min(bar_ts) lo, max(bar_ts) hi from a group by 1)),
j as (
  select g.symbol, g.bar_ts, a.o, a.h, a.l, a.c, coalesce(a.volume,0) volume, coalesce(a.quote_volume,0) quote_volume,
         coalesce(a.trade_count,0) trade_count, coalesce(a.buy_volume,0) buy_volume, coalesce(a.sell_volume,0) sell_volume,
         coalesce(a.rv,0) rv, a.trade_count is null is_empty,
         last_value(a.c ignore nulls) over (partition by g.symbol order by g.bar_ts) fc
  from grid g left join a using (symbol, bar_ts)),
f as (
  select symbol, bar_ts, coalesce(o, fc) open, coalesce(h, fc) high, coalesce(l, fc) low, coalesce(c, fc) close,
         volume, quote_volume, trade_count, buy_volume, sell_volume, rv, is_empty,
         lag(coalesce(h, fc)) over w ph, lag(coalesce(l, fc)) over w pl,
         lag(coalesce(c, fc)) over w pc
  from j where fc is not null window w as (partition by symbol order by bar_ts)),
s as (
  select *, power(ln(high/low),2) + power(ln(ph/pl),2) beta,
         power(ln(greatest(high,ph)/least(low,pl)),2) gamma from f)
select symbol, bar_ts, bar_ts + interval 1 minute as available_at, open, high, low, close, volume, quote_volume,
       trade_count, buy_volume, sell_volume,
       case when volume > 0 then quote_volume / volume else close end vwap,
       case when volume > 0 then (buy_volume - sell_volume) / volume else 0 end ofi,
       rv realized_var, ln(close / pc) ret_1m, is_empty,
       case when beta is null then null else greatest(0, 2*(exp(a) - 1)/(1 + exp(a))) end spread_proxy
from (select *, (sqrt(2*beta) - sqrt(beta))/(3 - 2*sqrt(2)) - sqrt(gamma/(3 - 2*sqrt(2))) a from s);
