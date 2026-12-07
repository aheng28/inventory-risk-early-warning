-- =====================================================================
-- Risk metrics: one row per store x SKU, "as of" a chosen date.
--
-- The heavy lifting (filtering by date windows, summing, counting) is done
-- in SQL, close to the data. Python then turns these raw counts into rates,
-- cover, trends and flags.
--
-- Parameter  :as_of  the date the early-warning check is run for (YYYY-MM-DD).
-- Only data on or before :as_of is used, so the query can be "replayed" at
-- any earlier date for back-testing.
-- =====================================================================
WITH

-- Sales split into the time windows the rules look at.
sales AS (
    SELECT
        store_id,
        sku_id,
        SUM(CASE WHEN sale_date > DATE(:as_of, '-28 days')  THEN units_sold ELSE 0 END) AS units_sold_28d,
        SUM(CASE WHEN sale_date > DATE(:as_of, '-91 days')  THEN units_sold ELSE 0 END) AS units_sold_91d,
        SUM(CASE WHEN sale_date > DATE(:as_of, '-182 days') THEN units_sold ELSE 0 END) AS units_sold_182d,
        SUM(CASE WHEN sale_date <= DATE(:as_of, '-182 days')
                  AND sale_date > DATE(:as_of, '-364 days') THEN units_sold ELSE 0 END) AS units_sold_prev_182d,
        SUM(CASE WHEN sale_date > DATE(:as_of, '-91 days')  THEN revenue    ELSE 0 END) AS revenue_91d,
        MAX(sale_date) AS last_sale_date
    FROM daily_sales
    WHERE sale_date <= :as_of
    GROUP BY store_id, sku_id
),

-- Stock position: today, 91 days ago, how long the item has been on sale,
-- and how many days it was out of stock in the last 4 weeks.
stock AS (
    SELECT
        store_id,
        sku_id,
        SUM(CASE WHEN stock_date = :as_of                   THEN closing_units ELSE 0 END) AS units_on_hand,
        SUM(CASE WHEN stock_date = DATE(:as_of, '-91 days') THEN closing_units ELSE 0 END) AS units_on_hand_91d_ago,
        COUNT(*)                                                                       AS days_on_sale,
        SUM(CASE WHEN stock_date > DATE(:as_of, '-28 days') AND closing_units = 0 THEN 1 ELSE 0 END) AS stockout_days_28d
    FROM daily_stock
    WHERE stock_date <= :as_of
    GROUP BY store_id, sku_id
),

-- Deliveries received in the last 13 weeks (needed for sell-through).
received AS (
    SELECT store_id, sku_id, SUM(units_received) AS units_received_91d
    FROM stock_receipts
    WHERE receipt_date <= :as_of AND receipt_date > DATE(:as_of, '-91 days')
    GROUP BY store_id, sku_id
),

-- Open purchase orders: placed on or before :as_of, not yet delivered.
on_order AS (
    SELECT store_id, sku_id,
           SUM(units_ordered) AS units_on_order,
           CAST(MIN(julianday(due_date) - julianday(:as_of)) AS INTEGER) AS days_to_next_delivery
    FROM purchase_orders
    WHERE order_date <= :as_of AND due_date > :as_of
    GROUP BY store_id, sku_id
),

-- Stock thrown away after expiry in the last 13 weeks.
waste AS (
    SELECT store_id, sku_id, SUM(units_written_off) AS units_written_off_91d
    FROM stock_writeoffs
    WHERE writeoff_date <= :as_of AND writeoff_date > DATE(:as_of, '-91 days')
    GROUP BY store_id, sku_id
)

SELECT
    :as_of                                     AS as_of_date,
    st.store_id,
    s.store_name,
    st.sku_id,
    p.product_name,
    p.category,
    p.brand,
    p.unit_cost,
    p.unit_price,
    p.case_size,
    p.shelf_life_days,
    p.lead_time_days,
    st.days_on_sale,
    st.units_on_hand,
    st.units_on_hand_91d_ago,
    st.stockout_days_28d,
    COALESCE(sa.units_sold_28d, 0)            AS units_sold_28d,
    COALESCE(sa.units_sold_91d, 0)            AS units_sold_91d,
    COALESCE(sa.units_sold_182d, 0)           AS units_sold_182d,
    COALESCE(sa.units_sold_prev_182d, 0)      AS units_sold_prev_182d,
    COALESCE(sa.revenue_91d, 0)               AS revenue_91d,
    sa.last_sale_date,
    COALESCE(r.units_received_91d, 0)         AS units_received_91d,
    COALESCE(w.units_written_off_91d, 0)      AS units_written_off_91d,
    COALESCE(o.units_on_order, 0)             AS units_on_order,
    -- No open order: the earliest a new delivery could arrive is one lead time away.
    COALESCE(o.days_to_next_delivery, p.lead_time_days) AS days_to_next_delivery
FROM stock st
JOIN stores   s USING (store_id)
JOIN products p USING (sku_id)
LEFT JOIN sales    sa ON sa.store_id = st.store_id AND sa.sku_id = st.sku_id
LEFT JOIN received r  ON r.store_id  = st.store_id AND r.sku_id  = st.sku_id
LEFT JOIN waste    w  ON w.store_id  = st.store_id AND w.sku_id  = st.sku_id
LEFT JOIN on_order o  ON o.store_id  = st.store_id AND o.sku_id  = st.sku_id
ORDER BY st.store_id, st.sku_id;
