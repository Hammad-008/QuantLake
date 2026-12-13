-- Fixed five-minute comparison on dates shared by all symbols.
SELECT * FROM primary_result;

-- Size of the scored population and reasons for excluding scheduled entries.
SELECT status, count(*) AS entries FROM study_panel
WHERE horizon_min=5 GROUP BY status ORDER BY entries DESC;

-- Inspect horizons without pooling raw rows across coins or days.
SELECT horizon_min, arm, round(avg(mean_daily_auc), 4) AS equal_symbol_mean_daily_auc
FROM score_summary GROUP BY ALL ORDER BY horizon_min, arm;

-- Audit coverage across the union of both candle sources.
SELECT status, sum(minutes)::BIGINT AS symbol_minutes
FROM quality_daily GROUP BY status ORDER BY symbol_minutes DESC;

-- Trace differences to the raw archives and the effect of the cleaning rule.
SELECT symbol, ts, status, trade_file, candle_file, outlier_trades, round(unexplained_qty, 8) AS residual_qty
FROM quality_examples ORDER BY symbol, ts;
