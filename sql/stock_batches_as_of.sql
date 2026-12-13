-- =====================================================================
-- Which delivery batches make up the stock on hand "as of" a date.
--
-- Stores sell oldest stock first (FIFO), so whatever is left on the shelf
-- is the most recent deliveries. Walking back from the newest delivery and
-- adding up units until we reach today's stock count tells us which batches
-- are still there, how old they are and when they expire.
--
-- This uses a window function (running total) and works for any date,
-- which is what lets the expiry-risk check be back-tested.
--
-- Parameter  :as_of  (YYYY-MM-DD)
-- =====================================================================
WITH

on_hand AS (
    SELECT store_id, sku_id, closing_units
    FROM daily_stock
    WHERE stock_date = :as_of AND closing_units > 0
),

-- Deliveries newest first, with a running total of units.
newest_first AS (
    SELECT
        r.store_id,
        r.sku_id,
        r.batch_id,
        r.receipt_date,
        r.expiry_date,
        r.units_received,
        SUM(r.units_received) OVER (
            PARTITION BY r.store_id, r.sku_id
            ORDER BY r.receipt_date DESC, r.batch_id DESC
            ROWS UNBOUNDED PRECEDING
        ) - r.units_received AS units_in_newer_batches
    FROM stock_receipts r
    WHERE r.receipt_date <= :as_of
      AND r.expiry_date  >= :as_of          -- expired batches were already thrown away
)

SELECT
    n.store_id,
    n.sku_id,
    n.batch_id,
    n.receipt_date,
    n.expiry_date,
    CAST(julianday(:as_of) - julianday(n.receipt_date) AS INTEGER) AS age_days,
    CAST(julianday(n.expiry_date) - julianday(:as_of) AS INTEGER)  AS days_to_expiry,
    n.units_in_newer_batches,
    -- Only the part of this batch that is still needed to make up today's count.
    MIN(n.units_received, o.closing_units - n.units_in_newer_batches) AS units_on_hand
FROM newest_first n
JOIN on_hand o USING (store_id, sku_id)
WHERE n.units_in_newer_batches < o.closing_units
ORDER BY n.store_id, n.sku_id, n.receipt_date;
