-- One row per coin and observation hour. All predictors come from completed hours.
-- Join the preceding hour by clock time so a gap cannot become a consecutive event.
SELECT c.symbol,c.hr,c.decision_ts,c.target_start,c.target_end,c.actual,
       c.rv,c.rv4,c.rv24,c.turnover,c.trades,c.hour_return,
       h.minute_returns,h.minute_activity,h.minute_pressure,
       p.rv AS previous_rv,p.turnover AS previous_turnover,
       list_avg(p.minute_pressure) AS previous_pressure,ln(p.close/p.open) AS previous_return
FROM forecast_cohort c
JOIN fact_market_hour h USING(symbol,hr)
JOIN fact_market_hour p ON p.symbol=c.symbol AND p.hr=c.hr-INTERVAL '1 hour'
WHERE c.symbol IN (SELECT unnest($symbols))
  AND h.minutes=60 AND h.returns_seen=60 AND h.empty_minutes=0
  AND p.minutes=60 AND p.returns_seen=60 AND p.empty_minutes=0
  AND p.decision_ts <= c.decision_ts AND h.decision_ts <= c.decision_ts
  AND c.decision_ts <= c.target_start AND c.target_start < c.target_end
ORDER BY c.hr,c.symbol
