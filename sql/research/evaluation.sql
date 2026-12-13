-- Exact daily AUC by the Mann-Whitney identity. Average ranks give tied scores half credit.
CREATE TABLE daily_auc AS
WITH signals AS (
    SELECT symbol, entry_ts::DATE AS day, horizon_min, exit_price > entry_price AS went_up,
           arm, score
    FROM (SELECT * FROM study_panel WHERE status = 'scored')
    UNPIVOT (score FOR arm IN (available_score, early_score, overlap_score))
), ranks AS (
    SELECT *, rank() OVER (PARTITION BY symbol, day, horizon_min, arm ORDER BY score)
              + (count(*) OVER (PARTITION BY symbol, day, horizon_min, arm, score) - 1) / 2.0 AS midrank
    FROM signals
), counts AS (
    SELECT symbol, day, horizon_min, arm, count(*) AS n,
           count(*) FILTER (WHERE went_up) AS ups, sum(midrank) FILTER (WHERE went_up) AS up_rank_sum
    FROM ranks GROUP BY ALL
)
SELECT symbol, day, horizon_min, arm, n, ups,
       (up_rank_sum - ups * (ups + 1) / 2.0) / nullif(ups * (n-ups), 0) AS auc
FROM counts;

CREATE VIEW score_summary AS
SELECT symbol, horizon_min, arm, sum(n) AS scored, count(auc) AS two_class_days, avg(auc) AS mean_daily_auc
FROM daily_auc GROUP BY ALL;

-- Primary contrast: five minutes, all study symbols present, equal weights within each day.
CREATE TABLE primary_days AS
WITH paired AS (
    SELECT symbol, day, max(auc) FILTER (WHERE arm='available_score') AS usable,
           max(auc) FILTER (WHERE arm='overlap_score') AS overlapping
    FROM daily_auc WHERE horizon_min=5 GROUP BY symbol, day
)
SELECT day, avg(usable) AS usable_auc, avg(overlapping) AS overlap_auc,
       avg(overlapping-usable) AS paired_delta
FROM paired WHERE usable IS NOT NULL AND overlapping IS NOT NULL GROUP BY day
HAVING count(*) = (SELECT count(*) FROM study_symbols);

-- Resample ISO calendar weeks together for all symbols; preserve the days within each week.
-- Draw one week per observed week with replacement. Fix the draw sequence for reproducibility.
CREATE TABLE primary_result AS
WITH weeks AS (
    SELECT date_trunc('week', day) AS monday, sum(paired_delta) AS total, count(*) AS days,
           row_number() OVER (ORDER BY monday) - 1 AS idx FROM primary_days GROUP BY monday
), sizes AS (SELECT count(*) AS k FROM weeks),
draws AS (
    SELECT rep, md5_number_lower('quantlake-v1/' || rep || '/' || draw) % k AS idx
    FROM sizes, range(2000) r(rep), range(k) d(draw) WHERE k >= 8
), estimates AS (
    SELECT rep, sum(total) / sum(days) AS delta FROM draws JOIN weeks USING (idx) GROUP BY rep
)
SELECT (SELECT count(*) FROM primary_days) AS paired_days, (SELECT k FROM sizes) AS weeks,
       (SELECT avg(usable_auc) FROM primary_days) AS available_auc,
       (SELECT avg(overlap_auc) FROM primary_days) AS overlap_auc,
       (SELECT avg(paired_delta) FROM primary_days) AS auc_difference,
       quantile_cont(delta, 0.025) AS lower_95, quantile_cont(delta, 0.975) AS upper_95,
       count(*) AS bootstrap_replicates FROM estimates;
