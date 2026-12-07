# File guide: what each file does, in plain English

Use this when walking an interviewer through the project. Each section gives a one-line
summary, what the file does, and a talking point that shows your thinking.

---

## `run_pipeline.py`: the "start" button

**In one line:** runs the whole project with one command.

It calls the data generator, saves the CSV files, then builds the database and prints
how many rows went into each table. Later steps (analysis, Excel report) will be added here.

**Talking point:** "Anyone can clone the repo and rebuild everything with one command in
about five seconds. I don't commit generated data, I commit the code that makes it."

---

## `src/config.py`: the settings

**In one line:** every number that shapes the data lives here, not buried in the code.

Dates, the three stores, the 8 product categories (with price ranges, shelf life, case sizes,
supplier lead times, seasonal peaks), the demand profiles, and the ordering rules.

**Talking point:** "If I want two years of data, or 500 SKUs, or a fourth store, I change
one line here. The random seed makes the data reproducible, so my results are repeatable."

---

## `src/generate_data.py`: the simulator (the heart of step one)

**In one line:** simulates a year of trading in three stores, day by day.

It works in four parts:

1. **Reference data:** builds the stores and 120 products (brand, category, cost, price,
   case size, shelf life, lead time, launch date).
2. **Demand:** works out how much customers *want* each day. Busier at weekends, seasonal
   (ice cream peaks in July, selection boxes in December), boosted by promotions, plus
   random day-to-day noise.
3. **Store simulation:** for every store and SKU, every day:
   deliveries arrive → expired stock is thrown away → customers buy from the oldest stock
   first (FIFO) → stock is counted → the buyer reorders in full cases if stock is low.
4. **Output:** turns everything into tables (sales, stock, deliveries, write-offs, etc.).

Each SKU gets a hidden "story" (fast mover, slow mover, declining, sudden demand drop,
new launch). Some buyers over-order, and some SKUs get a big one-off "supplier deal".

**Talking point:** "I didn't fill columns with random numbers. I simulated how a store
actually works, so the data behaves like real data: you lose sales when the shelf is empty,
bread goes out of date, and a product whose demand collapses right after a bulk buy becomes
dead stock. That gives the analysis real problems to find."

---

## `src/load_to_sql.py`: the database loader

**In one line:** creates the SQLite database and loads every table into it.

It runs `schema.sql` to build the tables, loads parent tables first (stores, products) and
then the transaction tables, and finally checks that no row points to a store, product or
batch that doesn't exist.

**Talking point:** "I define the schema explicitly instead of letting pandas guess types,
so the database enforces the rules: keys, no negative stock, price above cost."

---

## `sql/schema.sql`: the database design

**In one line:** defines the tables, how they link, and the rules the data must follow.

- **Dimension tables** describe *things*: `stores`, `products`.
- **Fact tables** record *events*: `daily_sales`, `daily_stock`, `stock_receipts`
  (deliveries), `stock_writeoffs` (expired stock), `batch_stock_snapshot`
  (what's left on the shelf at the end, by batch and expiry date).
- **Supporting tables:** `promotions`, and `product_profiles` (the answer key).
- **Indexes** on SKU and date to speed up the analysis queries.

**Talking point:** "It's a simple star schema, the same pattern used in data warehouses.
Batch-level expiry dates mean I can flag stock that will expire before it sells, not just
stock that is slow."

---

## `sql/sample_queries.sql`: example SQL

**In one line:** four ready-to-run queries to explore the data.

Monthly revenue by category (shows seasonality), stock value on hand, waste % by category,
and batches expiring within 30 days.

**Talking point:** "Bakery waste comes out around 11% and dairy around 3%, while
long-life categories are near zero. That matches what you'd expect in real grocery retail,
which is how I sanity-checked the simulation."

---

## `tests/test_data_quality.py`: proof the data is right

**In one line:** automated checks that the data is consistent.

It tests that: the same seed gives identical data; stock is never negative; stock reconciles
every day (yesterday + received − sold − written off = today); the end-of-year batch list
adds up to the final stock count; nothing expired is left on the shelf; and the database
loads with valid keys. Run with `pytest`.

**Talking point:** "Before I analyse anything I want to trust the data. The stock
reconciliation test is the same check a stock controller does."

---

## Folders and other files

| Path | What it is |
|---|---|
| `data/raw/` | CSV copies of every table, handy for opening in Excel. Generated, not committed. |
| `database/` | The SQLite database `inventory.db`. Generated, not committed. |
| `reports/` | Where the Excel early-warning report will be saved (step 4). |
| `requirements.txt` | The only two libraries needed: numpy and pandas. |
| `requirements-dev.txt` | Adds pytest for running the tests. |
| `pytest.ini` | Tells pytest where the tests and code live. |
| `.gitignore` | Keeps generated files and Python clutter out of Git. |

---

## The 30-second pitch

"I built an early-warning system for retail inventory risk. Step one was the data: I wrote a
Python simulation of three stores selling 120 FMCG products for a year, with seasonality,
promotions, supplier lead times, case sizes and batch expiry dates, and loaded it into a SQL
database with a proper schema and data quality tests. I built in known problems, like
products whose demand collapses after a bulk buy, so I can prove my analysis catches them.
Next I'll analyse it in Python to flag slow-moving, overstocked and expiring items, and
export the results to an Excel report a store manager could act on."
