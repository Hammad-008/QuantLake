CREATE TEMP TABLE inventory AS SELECT * FROM source_day_inventory;
CREATE TABLE IF NOT EXISTS load_days AS SELECT * FROM inventory WHERE false;
CREATE TEMP TABLE changed AS
SELECT coalesce(i.symbol,p.symbol) symbol, coalesce(i.day,p.day) AS day
FROM inventory i FULL JOIN load_days p USING(symbol,day)
WHERE i.minutes IS DISTINCT FROM p.minutes OR i.fingerprint IS DISTINCT FROM p.fingerprint;
