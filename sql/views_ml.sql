CREATE OR REPLACE VIEW v_anomaly AS
SELECT a.*, d.symbol FROM fact_anomaly_event a JOIN dim_symbol d USING (symbol_key);

CREATE OR REPLACE VIEW v_model_fold AS
SELECT f.*, m.name model, m.algorithm, m.target, m.pipeline, d.symbol
FROM fact_model_fold f JOIN dim_model m USING (model_key) JOIN dim_symbol d USING (symbol_key);

CREATE OR REPLACE VIEW v_ic_by_regime AS      -- Pearson IC of predicted P(up) vs realised label, sliced by regime
SELECT m.algorithm, m.pipeline, r.label regime, d.symbol, corr(p.y_pred, p.y_true) ic, count(*) n
FROM fact_prediction p JOIN dim_model m USING (model_key) JOIN dim_liquidity_regime r USING (regime_key)
JOIN dim_symbol d USING (symbol_key) WHERE m.target = 'direction_ret' GROUP BY ALL;

CREATE OR REPLACE VIEW v_leakage AS           -- same algorithms; both feature availability and label timing differ
SELECT algorithm, pipeline, avg(auc) auc, avg(ic) rank_ic, avg(accuracy) accuracy, count(*) n_folds
FROM v_model_fold WHERE target = 'direction_ret' GROUP BY ALL;

CREATE OR REPLACE VIEW v_feature_audit AS     -- a feature stamped before its bar closed is a point-in-time violation
SELECT fs.name feature_set, count(*) n_rows, count(*) FILTER (WHERE f.available_at < f.event_ts + INTERVAL 1 MINUTE) violations
FROM fact_feature_1m f JOIN dim_feature_set fs USING (feature_set_key) GROUP BY ALL;

CREATE OR REPLACE VIEW v_regime_share AS
SELECT symbol, regime, count(*) n_minutes, count(*) * 1.0 / sum(count(*)) OVER (PARTITION BY symbol) share FROM v_bar GROUP BY symbol, regime;

CREATE OR REPLACE VIEW v_lineage AS
SELECT b.symbol, b.bar_ts, b.volume, b.close, db.batch_key, db.file_name, db.checksum, db.loaded_at
FROM v_bar b JOIN dim_data_batch db USING (batch_key);
