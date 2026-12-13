-- Materialize the two timestamp conventions over the same feature values.
create or replace table fact_feature_1m as
select symbol_key, date_key, time_key, 1 market_key, regime_key, fs.feature_set_key, batch_key, bar_ts event_ts,
       case when fs.feature_set_key = 1 then available_at + to_seconds(fs.availability_lag_s) else bar_ts end available_at,
       ret_1m ret_1, ret_5, ret_15, vol_15, ofi ofi_1, ofi_5, ofi_15, log_vol, trades_5, spread_15, funding_rate
from feature_core cross join dim_feature_set fs;
