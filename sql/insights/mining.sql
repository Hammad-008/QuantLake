-- Fixed candidate vocabulary. Thresholds and the winning antecedent per coin come from training only.
CREATE OR REPLACE TABLE rule_thresholds AS
SELECT symbol, quantile_cont(rv,.8) AS volatile, quantile_cont(turnover,.8) AS busy,
       quantile_cont(abs_pressure,.8) AS pressure, quantile_cont(hour_return,.2) AS falling,
       quantile_cont(actual,.8) AS future_volatile
FROM forecast_cohort WHERE split='train' GROUP BY symbol;
CREATE TEMP TABLE baskets AS
SELECT c.symbol,c.hr,c.split,c.actual>=t.future_volatile AS outcome,
       list_filter([CASE WHEN rv>=volatile THEN 'High volatility' END,
                    CASE WHEN turnover>=busy THEN 'High turnover' END,
                    CASE WHEN abs_pressure>=pressure THEN 'Strong trade imbalance' END,
                    CASE WHEN hour_return<=falling THEN 'Low hourly return' END], lambda x: x IS NOT NULL) items
FROM forecast_cohort c JOIN rule_thresholds t USING(symbol) WHERE split IN ('train','test');
CREATE OR REPLACE TABLE rule_counts AS
WITH vocabulary(item) AS (VALUES ('High volatility'),('High turnover'),('Strong trade imbalance'),('Low hourly return')),
rules AS (SELECT item AS a, NULL::VARCHAR AS b FROM vocabulary UNION ALL
          SELECT x.item,y.item FROM vocabulary x JOIN vocabulary y ON x.item<y.item),
tallies AS (
    SELECT symbol,split,a,b,count(*) AS opportunities,count_if(outcome) AS events,
           count_if(hit) AS matches,count_if(hit AND outcome) AS hits
    FROM (SELECT baskets.*,a,b,list_contains(items,a) AND (b IS NULL OR list_contains(items,b)) hit
          FROM baskets CROSS JOIN rules) GROUP BY ALL
)
SELECT *,concat_ws(' + ',a,b) AS rule, hits/opportunities AS support, hits/nullif(matches,0) AS confidence,
       events/opportunities AS base_rate, confidence/nullif(base_rate,0) AS lift
FROM tallies;
CREATE OR REPLACE VIEW validated_rules AS
WITH chosen AS (SELECT * FROM rule_counts WHERE split='train' AND matches>=greatest(10,ceil(.03*opportunities))
    QUALIFY row_number() OVER(PARTITION BY symbol ORDER BY lift DESC,matches DESC,rule)=1)
SELECT t.symbol,t.rule,t.lift AS training_lift,h.matches,h.hits,h.opportunities,h.events,
       h.confidence,h.base_rate,h.lift,h.support FROM chosen t JOIN rule_counts h USING(symbol,rule) WHERE h.split='test';
