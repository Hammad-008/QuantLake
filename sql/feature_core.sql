-- Shared rolling features and the latest funding value known at decision time.
create or replace table feature_core as
with f as (select symbol, symbol_key, date_key, time_key, regime_key, batch_key, bar_ts, available_at, close, ret_1m, ofi, volume,
    buy_volume, sell_volume, trade_count, spread_proxy,
    ln(close / lag(close, 5) over w) ret_5, ln(close / lag(close, 15) over w) ret_15, stddev_samp(ret_1m) over w15 vol_15,
    coalesce(sum(buy_volume - sell_volume) over w5 / nullif(sum(volume) over w5, 0), 0) ofi_5,
    coalesce(sum(buy_volume - sell_volume) over w15 / nullif(sum(volume) over w15, 0), 0) ofi_15,
    ln(1 + volume) log_vol, sum(trade_count) over w5 trades_5, coalesce(avg(spread_proxy) over w15, 0) spread_15
    from v_bar window w as (partition by symbol order by bar_ts),
      w5 as (partition by symbol order by bar_ts rows between 4 preceding and current row),
      w15 as (partition by symbol order by bar_ts rows between 14 preceding and current row))
select f.*, coalesce(fr.funding_rate, 0) funding_rate from f
asof left join v_funding fr on fr.symbol = f.symbol and f.available_at + to_seconds($feature_lag_s) >= fr.available_at
where ret_15 is not null and vol_15 is not null;
