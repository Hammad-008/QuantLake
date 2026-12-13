# Academic project cross-reference

[QuantLake](../README.md) / [Warehouse design](warehouse.md) / [Research methods](sql-study.md)

This appendix preserves the original course proposal mapping. The dashboard has grown to 12 pages. The current [dashboard guide](gallery.md) describes the navigation.

| Proposal | Where |
|---|---|
| G schema, bus matrix | `sql/schema.sql`, `warehouse.py`, `ml.py` (fact tables are created where they are populated) |
| H ETL | `download.py`, `stage.py`, `warehouse.py` |
| I analytical SQL (15+), OLAP | `sql/analytics.sql` contains 20 queries including ROLLUP q02, CUBE q03, GROUPING SETS q04, windows q05-q09 and ASOF joins q10-q11 |
| I data science | `ml.py` includes K-means regimes, HAR-RV vs LightGBM, direction models, purged walk-forward, Isolation Forest + robust z |
| J business questions Q1-Q8 | original dashboard questions, now accompanied by the additional research pages |
| L testing | `tests/test_quantlake.py` (record counts, integrity, reconciliation to klines, OHLC sanity, referential integrity, SCD2, point-in-time, idempotency, hand-calculated bar, dashboard vs SQL, purge, reproducibility) |

The [technical handbook](documentation/QuantLake_Technical_Handbook.docx) maps the course requirements to evidence in the project. See [project credits](../README.md#project-and-acknowledgements) for the maintainer and use of AI in this learning project.
