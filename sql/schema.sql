-- =====================================================================
-- Inventory Risk Early Warning System - database schema (SQLite)
--
-- Star-schema style:
--   * dimension tables  : stores, products  (who / what)
--   * fact tables       : daily_sales, daily_stock, purchase_orders, stock_receipts,
--                         stock_writeoffs, batch_stock_snapshot (what happened)
--   * supporting tables : promotions, product_profiles
-- Dates are stored as ISO text (YYYY-MM-DD), which SQLite sorts and
-- compares correctly.
-- =====================================================================

PRAGMA foreign_keys = ON;

DROP TABLE IF EXISTS batch_stock_snapshot;
DROP TABLE IF EXISTS stock_writeoffs;
DROP TABLE IF EXISTS daily_stock;
DROP TABLE IF EXISTS daily_sales;
DROP TABLE IF EXISTS stock_receipts;
DROP TABLE IF EXISTS purchase_orders;
DROP TABLE IF EXISTS promotions;
DROP TABLE IF EXISTS product_profiles;
DROP TABLE IF EXISTS products;
DROP TABLE IF EXISTS stores;

-- ---------------------------------------------------------------------
-- Dimensions
-- ---------------------------------------------------------------------
CREATE TABLE stores (
    store_id        TEXT PRIMARY KEY,
    store_name      TEXT NOT NULL,
    region          TEXT NOT NULL,
    store_size      TEXT NOT NULL CHECK (store_size IN ('Small', 'Medium', 'Large')),
    demand_factor   REAL NOT NULL CHECK (demand_factor > 0)
);

CREATE TABLE products (
    sku_id           TEXT PRIMARY KEY,
    product_name     TEXT NOT NULL UNIQUE,
    brand            TEXT NOT NULL,
    category         TEXT NOT NULL,
    unit_cost        REAL NOT NULL CHECK (unit_cost > 0),
    unit_price       REAL NOT NULL CHECK (unit_price > unit_cost),
    case_size        INTEGER NOT NULL CHECK (case_size > 0),
    shelf_life_days  INTEGER NOT NULL CHECK (shelf_life_days > 0),
    lead_time_days   INTEGER NOT NULL CHECK (lead_time_days > 0),
    launch_date      TEXT NOT NULL
);

-- The demand "story" each SKU was simulated with. This is an answer key
-- used only to check that the analysis flags the right items; a real
-- business would not have this table.
CREATE TABLE product_profiles (
    sku_id          TEXT PRIMARY KEY REFERENCES products(sku_id),
    demand_profile  TEXT NOT NULL
);

CREATE TABLE promotions (
    promo_id      TEXT PRIMARY KEY,
    sku_id        TEXT NOT NULL REFERENCES products(sku_id),
    start_date    TEXT NOT NULL,
    end_date      TEXT NOT NULL,
    discount_pct  REAL NOT NULL CHECK (discount_pct > 0 AND discount_pct < 1),
    CHECK (end_date >= start_date)
);

-- ---------------------------------------------------------------------
-- Facts
-- ---------------------------------------------------------------------
-- Every order the buyer placed. Orders due after the last day of data are
-- still "open" (in transit): the stockout check needs to know about them.
CREATE TABLE purchase_orders (
    order_id       TEXT PRIMARY KEY,
    order_date     TEXT NOT NULL,
    store_id       TEXT NOT NULL REFERENCES stores(store_id),
    sku_id         TEXT NOT NULL REFERENCES products(sku_id),
    units_ordered  INTEGER NOT NULL CHECK (units_ordered > 0),
    due_date       TEXT NOT NULL,
    order_type     TEXT NOT NULL CHECK (order_type IN ('replenishment', 'bulk_buy')),
    CHECK (due_date >= order_date)
);

-- Every delivery is a batch with its own expiry date.
CREATE TABLE stock_receipts (
    batch_id        TEXT PRIMARY KEY,
    receipt_date    TEXT NOT NULL,
    store_id        TEXT NOT NULL REFERENCES stores(store_id),
    sku_id          TEXT NOT NULL REFERENCES products(sku_id),
    units_received  INTEGER NOT NULL CHECK (units_received > 0),
    unit_cost       REAL NOT NULL,
    expiry_date     TEXT NOT NULL,
    receipt_type    TEXT NOT NULL CHECK (receipt_type IN ('opening_stock', 'replenishment', 'bulk_buy')),
    CHECK (expiry_date > receipt_date)
);

-- Units sold per store, SKU and day (days with zero sales are not stored).
CREATE TABLE daily_sales (
    sale_date     TEXT NOT NULL,
    store_id      TEXT NOT NULL REFERENCES stores(store_id),
    sku_id        TEXT NOT NULL REFERENCES products(sku_id),
    units_sold    INTEGER NOT NULL CHECK (units_sold > 0),
    unit_price    REAL NOT NULL,
    revenue       REAL NOT NULL,
    on_promotion  INTEGER NOT NULL CHECK (on_promotion IN (0, 1)),
    PRIMARY KEY (sale_date, store_id, sku_id)
);

-- End-of-day stock count for every store, SKU and day.
CREATE TABLE daily_stock (
    stock_date     TEXT NOT NULL,
    store_id       TEXT NOT NULL REFERENCES stores(store_id),
    sku_id         TEXT NOT NULL REFERENCES products(sku_id),
    closing_units  INTEGER NOT NULL CHECK (closing_units >= 0),
    PRIMARY KEY (stock_date, store_id, sku_id)
);

-- Stock thrown away because it passed its expiry date.
CREATE TABLE stock_writeoffs (
    writeoff_date      TEXT NOT NULL,
    store_id           TEXT NOT NULL REFERENCES stores(store_id),
    sku_id             TEXT NOT NULL REFERENCES products(sku_id),
    batch_id           TEXT NOT NULL REFERENCES stock_receipts(batch_id),
    units_written_off  INTEGER NOT NULL CHECK (units_written_off > 0),
    reason             TEXT NOT NULL
);

-- Which batches are still on the shelf at the end of the period, and
-- when they expire. Feeds the "expiring soon" risk check.
CREATE TABLE batch_stock_snapshot (
    snapshot_date  TEXT NOT NULL,
    store_id       TEXT NOT NULL REFERENCES stores(store_id),
    sku_id         TEXT NOT NULL REFERENCES products(sku_id),
    batch_id       TEXT NOT NULL REFERENCES stock_receipts(batch_id),
    receipt_date   TEXT NOT NULL,
    expiry_date    TEXT NOT NULL,
    units_on_hand  INTEGER NOT NULL CHECK (units_on_hand > 0),
    PRIMARY KEY (snapshot_date, batch_id)
);

-- ---------------------------------------------------------------------
-- Indexes for the queries the analysis step will run most often
-- ---------------------------------------------------------------------
CREATE INDEX idx_sales_sku_date     ON daily_sales (sku_id, sale_date);
CREATE INDEX idx_stock_sku_date     ON daily_stock (sku_id, stock_date);
CREATE INDEX idx_receipts_sku_date  ON stock_receipts (sku_id, receipt_date);
CREATE INDEX idx_orders_sku_date    ON purchase_orders (sku_id, order_date);
CREATE INDEX idx_writeoffs_sku_date ON stock_writeoffs (sku_id, writeoff_date);
CREATE INDEX idx_products_category  ON products (category);
