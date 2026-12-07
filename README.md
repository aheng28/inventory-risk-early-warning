# Inventory Risk Early Warning System

A portfolio project for retail / FMCG inventory analytics, built with **Python, SQL and Excel**.

The goal: spot **slow-moving, overstocked and soon-to-expire stock early**, before it turns into
dead stock and write-offs. The finished project will:

1. **Generate** a realistic year of retail sales and stock data *(done)*
2. **Store** it in a SQL database with a clean schema *(done)*
3. **Analyse** it in Python to flag at-risk SKUs *(next)*
4. **Report** the results in a formatted Excel workbook *(next)*

## Quick start

```bash
pip install -r requirements.txt
python run_pipeline.py          # builds data/raw/*.csv and database/inventory.db in ~5 seconds
```

Optional checks:

```bash
pip install -r requirements-dev.txt
pytest                          # data quality tests
```

The data is created from a fixed random seed, so everyone who runs this gets the same numbers.
Generated files are not committed to Git; one command re-creates them.

## The sample business

Three stores (large, medium, small) selling **120 SKUs across 8 FMCG categories**
(Beverages, Dairy, Bakery, Snacks, Confectionery, Frozen, Personal Care, Household)
from **1 Dec 2025 to 30 Nov 2026**.

The data is *simulated*, not random numbers in columns. Each day, for each store and SKU:

1. **Deliveries arrive** as batches, each with its own expiry date.
2. **Expired stock is written off.**
3. **Customers buy**, from the oldest batch first (FIFO), limited by what is on the shelf.
   Demand follows weekday patterns (busier weekends), yearly seasonality (ice cream in July,
   selection boxes in December) and price promotions.
4. **Stock is counted** at close.
5. **The buyer reorders** when stock falls below a reorder point, in whole cases, with a
   supplier lead time.

Because everything comes from one simulation, the numbers reconcile: yesterday's stock +
received − sold − written off = today's stock (checked by the tests).

Some SKUs are given a built-in "story" so the analysis has real problems to find:

| Demand profile | What happens | Risk it creates |
|---|---|---|
| Fast mover / steady | Normal healthy demand | Baseline for comparison |
| Slow mover | Sells a few units a week but arrives in full cases | Excess stock, long cover |
| Declining | Demand fades steadily through the year | Overstock as orders lag behind |
| Demand drop | Demand suddenly collapses (often just after a bulk buy) | Dead stock |
| New launch | Launched part-way through the year | Uncertain early demand |

Plus planner over-ordering on some SKUs, one-off bulk "supplier deal" deliveries, and short
shelf-life products (bread, dairy) that cause expiry waste.
The `product_profiles` table holds the true profile of each SKU as an **answer key**, so the
analysis step can be tested on whether it flags the right items.

## Database schema

`database/inventory.db` (SQLite), defined in [`sql/schema.sql`](sql/schema.sql):

| Table | One row per | Rows |
|---|---|---|
| `stores` | store | 3 |
| `products` | SKU: category, brand, cost, price, case size, shelf life, lead time | 120 |
| `promotions` | price promotion on a SKU | ~180 |
| `stock_receipts` | delivery batch, with expiry date | ~15,500 |
| `daily_sales` | store × SKU × day with sales | ~107,000 |
| `daily_stock` | store × SKU × day closing stock | ~128,000 |
| `stock_writeoffs` | batch thrown away after expiry | ~2,400 |
| `batch_stock_snapshot` | batch still on hand at the end of the period | ~520 |
| `product_profiles` | SKU's simulated demand profile (answer key) | 120 |

Primary keys, foreign keys and `CHECK` rules (e.g. stock can't be negative, price must be
above cost) protect data quality. [`sql/sample_queries.sql`](sql/sample_queries.sql) has
ready-made queries to explore it.

## Project structure

```
inventory-risk-early-warning/
├── run_pipeline.py          # one command: generate data -> load database
├── src/
│   ├── config.py            # all settings: dates, stores, categories, demand profiles
│   ├── generate_data.py     # simulates sales, stock, deliveries, expiry
│   └── load_to_sql.py       # creates the SQLite schema and loads the tables
├── sql/
│   ├── schema.sql           # table definitions, keys, rules, indexes
│   └── sample_queries.sql   # example SQL for exploring the data
├── tests/
│   └── test_data_quality.py # proves the data reconciles and loads cleanly
├── data/raw/                # generated CSV files (not committed)
├── database/                # generated SQLite database (not committed)
├── reports/                 # Excel report will go here (step 4)
├── docs/FILE_GUIDE.md       # plain-English guide to every file, for presenting
├── requirements.txt         # numpy, pandas
└── requirements-dev.txt     # + pytest
```

See [`docs/FILE_GUIDE.md`](docs/FILE_GUIDE.md) for a simple explanation of each file.
