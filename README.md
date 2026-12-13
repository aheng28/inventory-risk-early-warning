# Inventory Risk Early Warning System

[![tests](https://github.com/aheng28/inventory-risk-early-warning/actions/workflows/tests.yml/badge.svg)](https://github.com/aheng28/inventory-risk-early-warning/actions/workflows/tests.yml)

An early-warning system for retail / FMCG inventory, built with **Python, SQL and Excel**.
It spots **dead stock, stock about to expire, overstock, falling demand and likely stockouts**
early, while there is still time to act, and turns them into an Excel action list a store
manager can use.

![Summary sheet of the Excel report](docs/images/report_summary.png)

## At a glance

- **Data:** a simulated year of trading for 3 stores and 120 FMCG products (sales, deliveries,
  batch expiry dates, write-offs, promotions), about 270,000 rows in a SQLite database.
- **Analysis:** SQL (CTEs, window functions) and pandas compute days of cover, sell-through,
  26-week trend, stock age and a FIFO expiry projection for each of the 360 store x SKU lines,
  then six explainable rules raise flags with a reason and a recommended action.
- **Proof it works:** checked against a hidden answer key and a back-test from three months
  earlier (see below).
- **Output:** a formatted Excel workbook with live formulas, charts, a prioritised action list
  and a sheet per problem type.
- **One command** rebuilds everything in about 10 seconds, and 33 automated tests check it.

## Key findings

As of 30 Nov 2026, out of 360 store x SKU lines:

- **23 High-risk and 139 Medium-risk lines**, with **£15,555** of stock at risk on flagged lines.
- 23 dead-stock lines, 37 with expiry risk, 42 at risk of running out, 64 with declining
  demand and 126 slow movers.
- The flags caught **all 46 planted problem products with no false alarms** on the 74 healthy ones.
- In the back-test, **26 of 30 expiry warnings and all 23 dead-stock warnings came true** in the
  following 13 weeks; predicted expiry (302 units) closely matched what actually expired (311).

## Tech stack

| Tool | Used for |
|---|---|
| Python (numpy, pandas) | Data simulation, metrics and risk rules |
| SQLite + SQL | Schema with keys and `CHECK` rules; metric queries with CTEs and window functions |
| openpyxl | Formatted Excel report with live `COUNTIFS` / `SUMIFS` formulas and charts |
| pytest + GitHub Actions | 33 tests for data quality, analysis, no look-ahead and the report, run on every push |

## How to run

```bash
git clone https://github.com/aheng28/inventory-risk-early-warning.git
cd inventory-risk-early-warning
pip install -r requirements.txt
python run_pipeline.py          # data, database, risk flags, evaluation and Excel report in about 10 seconds
```

The report is saved to `reports/inventory_risk_report.xlsx`. To look at it without running
anything, open the [sample copy](docs/sample_inventory_risk_report.xlsx).

Optional checks:

```bash
pip install -r requirements-dev.txt
pytest                          # data quality and risk analysis tests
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
| `purchase_orders` | order placed by the buyer (136 still open at the end) | ~15,300 |
| `stock_receipts` | delivery batch, with expiry date | ~15,500 |
| `daily_sales` | store × SKU × day with sales | ~107,000 |
| `daily_stock` | store × SKU × day closing stock | ~128,000 |
| `stock_writeoffs` | batch thrown away after expiry | ~2,400 |
| `batch_stock_snapshot` | batch still on hand at the end of the period | ~520 |
| `product_profiles` | SKU's simulated demand profile (answer key) | 120 |
| `risk_assessment` | store × SKU risk flags and metrics (written by the analysis) | 360 |

Primary keys, foreign keys and `CHECK` rules (e.g. stock can't be negative, price must be
above cost) protect data quality. [`sql/sample_queries.sql`](sql/sample_queries.sql) has
ready-made queries to explore it.

## The early-warning analysis

For every store × SKU, [`sql/risk_metrics.sql`](sql/risk_metrics.sql) pulls the raw numbers
and [`src/analyse_risk.py`](src/analyse_risk.py) turns them into **days of cover,
sell-through, 26-week trend, stock age** and a **FIFO expiry projection** (which batches
will pass their expiry date before they sell). Six simple, explainable rules, all set in
`RISK_RULES` in [`src/config.py`](src/config.py), raise the flags:

| Flag | Rule |
|---|---|
| Dead stock | No sale for 28+ days, or more than 180 days of cover |
| Expiry risk | Units projected to expire unsold within 13 weeks (10%+ of stock) |
| Stockout risk | Stock runs out before the next delivery (+2-day safety margin) |
| Overstock | More than 8 weeks of cover |
| Declining | Last 26 weeks' sales below 60% of the 26 weeks before |
| Slow mover | Fewer than 14 units a week in the store |

Each line gets a risk level (High / Medium / OK), the money at risk, a reason that quotes
the numbers, and a recommended action. Results go to the `risk_assessment` table and
`data/processed/risk_assessment.csv`.

### Do the flags work?

[`src/evaluate_flags.py`](src/evaluate_flags.py) checks them two ways:

- **Against the answer key** (the hidden demand profile of each SKU): all 46 planted
  problem SKUs got a warning, with no product warnings on the 74 healthy ones. Dead stock
  caught 9 of 10 "demand drop" SKUs (the miss is a bakery item that expires before it can
  sit unsold).
- **Back-test:** the check is re-run as of 31 Aug 2026, using only data up to that day,
  and compared with the next 13 weeks. 26 of 30 expiry warnings came true (predicted 302
  units, 311 actually expired), all 23 dead-stock warnings came true, and stockout
  warnings had 41% precision and 43% recall. A threshold sweep shows the precision/recall
  trade-off behind the 2-day stockout safety margin.

A test deletes all data after the back-test date and checks the results don't change,
so there is no look-ahead.

## The Excel report

`python run_pipeline.py` writes `reports/inventory_risk_report.xlsx`
([sample copy](docs/sample_inventory_risk_report.xlsx)); the Summary sheet is pictured at the top of this page.

| Sheet | What's on it |
|---|---|
| Summary | Headline numbers, breakdowns by flag, category and store, top 10 lines, charts. All numbers are live `COUNTIFS` / `SUMIFS` formulas over the All Lines sheet |
| Action List | Every flagged line, High risk first, with the reason and the action |
| Dead Stock … Slow Movers | One sheet per flag, with the columns that matter for that problem |
| Flag Accuracy | Answer-key scorecard, back-test and the stockout margin trade-off |
| All Lines | Every store × SKU line with every metric |
| How It Works | The rules and thresholds in plain English |

Built by [`src/build_report.py`](src/build_report.py) with openpyxl.

## Project structure

```
inventory-risk-early-warning/
├── run_pipeline.py          # one command: data -> database -> risk flags -> evaluation -> Excel
├── src/
│   ├── config.py            # all settings: dates, stores, categories, risk thresholds
│   ├── generate_data.py     # simulates sales, stock, deliveries, expiry
│   ├── load_to_sql.py       # creates the SQLite schema and loads the tables
│   ├── analyse_risk.py      # metrics, flags, reasons and actions per store x SKU
│   ├── evaluate_flags.py    # answer-key scorecard and back-test
│   └── build_report.py      # formatted Excel early-warning report
├── sql/
│   ├── schema.sql           # table definitions, keys, rules, indexes
│   ├── risk_metrics.sql     # store x SKU metrics as of any date (CTEs)
│   ├── stock_batches_as_of.sql # which batches are on the shelf (window function, FIFO)
│   └── sample_queries.sql   # example SQL for exploring the data
├── tests/
│   ├── test_data_quality.py # proves the data reconciles and loads cleanly
│   ├── test_risk_analysis.py # rule, SQL, no-look-ahead and quality tests
│   └── test_report.py       # every sheet lists the right lines; formulas cover all rows
├── data/raw/                # generated CSV files (not committed)
├── data/processed/          # risk results and scorecards (not committed)
├── database/                # generated SQLite database (not committed)
├── reports/                 # generated Excel report (not committed)
├── .github/workflows/tests.yml  # runs the pipeline and tests on GitHub for every push
├── docs/
│   ├── FILE_GUIDE.md        # plain-English guide to every file, for presenting
│   ├── sample_inventory_risk_report.xlsx  # the report from the sample data
│   └── images/report_summary.png          # screenshot used in this README
├── requirements.txt         # numpy, pandas, openpyxl
└── requirements-dev.txt     # + pytest
```

See [`docs/FILE_GUIDE.md`](docs/FILE_GUIDE.md) for a simple explanation of each file.
