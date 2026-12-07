-- Quick sanity-check queries for the generated database.
-- Open database/inventory.db in any SQLite tool (e.g. DB Browser for SQLite)
-- or run:  python -c "import sqlite3,pandas as pd; print(pd.read_sql(open('sql/sample_queries.sql').read().split(';')[0], sqlite3.connect('database/inventory.db')))"

-- 1. Monthly revenue by category (shows the seasonality)
SELECT substr(s.sale_date, 1, 7) AS month,
       p.category,
       ROUND(SUM(s.revenue), 2)  AS revenue
FROM daily_sales s
JOIN products p USING (sku_id)
GROUP BY month, p.category
ORDER BY month, p.category;

-- 2. Stock on hand at the end of the period, valued at cost
SELECT p.category,
       SUM(d.closing_units)                        AS units_on_hand,
       ROUND(SUM(d.closing_units * p.unit_cost), 2) AS stock_value
FROM daily_stock d
JOIN products p USING (sku_id)
WHERE d.stock_date = (SELECT MAX(stock_date) FROM daily_stock)
GROUP BY p.category
ORDER BY stock_value DESC;

-- 3. Waste: units written off as a share of units received, by category
SELECT p.category,
       SUM(r.units_received) AS units_received,
       COALESCE(w.units_written_off, 0) AS units_written_off,
       ROUND(100.0 * COALESCE(w.units_written_off, 0) / SUM(r.units_received), 1) AS waste_pct
FROM stock_receipts r
JOIN products p USING (sku_id)
LEFT JOIN (SELECT p2.category, SUM(units_written_off) AS units_written_off
           FROM stock_writeoffs JOIN products p2 USING (sku_id)
           GROUP BY p2.category) w ON w.category = p.category
GROUP BY p.category
ORDER BY waste_pct DESC;

-- 4. Batches expiring within 30 days of the snapshot date
SELECT b.store_id, b.sku_id, p.product_name, b.batch_id, b.expiry_date, b.units_on_hand
FROM batch_stock_snapshot b
JOIN products p USING (sku_id)
WHERE julianday(b.expiry_date) - julianday(b.snapshot_date) <= 30
ORDER BY b.expiry_date;
