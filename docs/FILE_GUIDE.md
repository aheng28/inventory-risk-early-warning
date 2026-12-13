# File guide: what each file does, in plain English

Use this when walking an interviewer through the project. Each section gives a one-line
summary, what the file does, and a talking point that shows your thinking.

---

## `run_pipeline.py`: the "start" button

**In one line:** runs the whole project with one command.

It runs five stages: generate the data, load it into the database, flag at-risk stock,
check how good the flags are, and build the Excel report. It prints a short summary after
each stage.

**Talking point:** "Anyone can clone the repo and rebuild everything, data, database,
risk flags and the Excel report, with one command in under ten seconds. I don't commit generated data, I commit
the code that makes it."

---

## `src/config.py`: the settings

**In one line:** every number that shapes the data lives here, not buried in the code.

Dates, the three stores, the 8 product categories (with price ranges, shelf life, case sizes,
supplier lead times, seasonal peaks), the demand profiles, and the ordering rules.
It also holds `RISK_RULES`: every threshold the early-warning flags use (see below).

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
4. **Output:** turns everything into tables (sales, stock, purchase orders, deliveries,
   write-offs, etc.). Orders still on their way at the end of the year stay "open", like a
   real purchase-order book.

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
- **Fact tables** record *events*: `daily_sales`, `daily_stock`, `purchase_orders`,
  `stock_receipts` (deliveries), `stock_writeoffs` (expired stock), `batch_stock_snapshot`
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

# Step 2: the risk analysis

## The metrics, in plain English

| Metric | What it means | Why a retailer cares |
|---|---|---|
| **Sales rate** | Average units sold per day over the last 4 weeks | The basis for everything else |
| **Days of cover** | Stock on hand ÷ sales rate: how many days the stock will last | Too high = cash tied up; too low = empty shelf |
| **Sell-through (13 weeks)** | Units sold ÷ (stock 13 weeks ago + units delivered since) | Share of the stock we had that actually sold |
| **Trend (26 weeks)** | Sales rate in the last 26 weeks ÷ the 26 weeks before | Below 1 means demand is falling |
| **Stock age** | Average and oldest age of the batches on the shelf | Old stock is a warning sign, and is closest to expiry |
| **Units expiring** | Units projected to pass their expiry date before they sell | Future write-offs, in units and £ |
| **Days to next delivery** | From the open purchase orders, or one lead time if nothing is on order | Tells us if the shelf empties before help arrives |

## The six flags

Each flag is a simple rule with its threshold in `src/config.py` (`RISK_RULES`).

| Flag | Rule | Money at risk | Action |
|---|---|---|---|
| `DEAD_STOCK` | Stock on hand and no sale for 28+ days, **or** more than 180 days of cover | Whole stock value at cost | Stop ordering, mark down, transfer or return |
| `EXPIRY_RISK` | Units projected to expire unsold within 13 weeks, and at least 10% of the stock | Those units at cost | Mark down or move the oldest batch |
| `STOCKOUT_RISK` | Days of cover < days to next delivery + 2-day safety margin | Lost margin while the shelf is empty | Order now or expedite |
| `OVERSTOCK` | More than 56 days (8 weeks) of cover, and not already dead stock | Value of stock beyond 8 weeks | Pause or cut orders |
| `DECLINING` | Last 26 weeks' sales below 60% of the 26 weeks before (needs 13+ weeks of earlier history) | n/a (early warning) | Lower the forecast |
| `SLOW_MOVER` | Fewer than 14 units a week in the store (13-week average), on sale 13+ weeks | n/a (range review) | Smaller case, fewer stores, or delist |

Each store × SKU line gets a **risk level**: High (dead stock, or £100+ at risk), Medium
(any other flag) or OK, a **reason** that quotes the numbers (for example *"2016 units on
hand, last sale 10 days ago, over a year of cover"*) and a **recommended action**.

**Talking point:** "I kept the rules deliberately simple, the kind a buyer can check on a
calculator. A black-box score is hard to act on; a sentence that says *why* gets used."

---

## `sql/risk_metrics.sql`: the metrics query

**In one line:** one SQL query that pulls every raw number the rules need, for each store × SKU.

It uses CTEs (`WITH` blocks) to build the pieces separately: sales split into 4, 13 and
26-week windows, today's stock and stock 13 weeks ago, days out of stock, deliveries,
write-offs and open purchase orders. Then it joins them into one row per store × SKU.
Everything is filtered by a parameter `:as_of`, so the query can be run "as if it were"
any earlier date.

**Talking point:** "I push the aggregation into SQL, close to the data, and keep Python for
the logic. And because every date filter uses `:as_of`, I can replay the check on a past
date, which is how I back-test it."

---

## `sql/stock_batches_as_of.sql`: which batches are on the shelf

**In one line:** works out which deliveries make up today's stock, so we know its age and expiry.

Stores sell the oldest stock first (FIFO), so what's left on the shelf must be the newest
deliveries. The query walks back from the newest delivery, keeping a **running total with
a window function** (`SUM(...) OVER (PARTITION BY ... ORDER BY ...)`), until it reaches
today's stock count.

**Talking point:** "Most systems only store a stock total, not which batches it's made of.
I rebuilt the batch picture from deliveries and the FIFO rule, and a test proves it matches
the simulator's own batch list exactly."

---

## `src/analyse_risk.py`: the early-warning engine (the heart of step two)

**In one line:** turns the SQL numbers into metrics, applies the six rules, and explains each flag.

It works in four parts:

1. **Load:** runs the two SQL files for the chosen date (default: the last day of data).
2. **Metrics:** sales rate, days of cover, sell-through, 26-week trend, days since last sale,
   stock value, and the **FIFO expiry projection**: a batch can only start selling once the
   older batches ahead of it have gone, so by its expiry date it can sell at most
   *rate × days left − units ahead of it*. Anything left over will be written off.
3. **Flags:** one True/False column per rule, plus the money at risk for each.
4. **Summary:** risk level, main issue, a reason sentence and a recommended action. Results
   are sorted by risk and value, and saved to the `risk_assessment` table and
   `data/processed/risk_assessment.csv` for the Excel report.

**Talking point:** "New products are handled carefully: rates only count days the product
was actually on sale, and a product needs 13 weeks of history before I judge its trend or
call it slow. Otherwise every new launch would look like a problem."

---

## `src/evaluate_flags.py`: how good are the flags?

**In one line:** measures the flags two ways: against the hidden answer key, and with a back-test.

1. **Answer key:** compares flags with each SKU's hidden demand profile and reports
   **recall** (share of planted problems caught) and **precision** (share of flags that
   were fair calls). A real business has no answer key; simulated data lets me have one.
2. **Back-test:** runs the whole check as it would have run on **31 Aug 2026**, using only
   data up to that day, then looks at the next 13 weeks: did flagged stock really expire,
   did flagged shelves really go empty, did dead stock really not sell?
3. **Threshold trade-off:** re-runs the stockout back-test with different safety margins
   (0 to 5 days) to show the precision vs recall trade-off.

Results print at the end of `run_pipeline.py` and are saved as CSVs in `data/processed/`.

**Results (seed 42):**

| Check | Result |
|---|---|
| Dead stock vs "demand drop" SKUs | caught 9 of 10, 0 false alarms |
| Slow mover vs "slow mover" SKUs | caught 24 of 24, 0 false alarms |
| Declining vs "declining" and "demand drop" SKUs | caught 22 of 22, 0 false alarms |
| Any product warning on healthy SKUs (fast, steady, new) | 0 of 74 |
| Back-test: expiry risk | 26 of 30 flags came true (87%); predicted 302 units, 311 actually expired |
| Back-test: dead stock | 23 of 23 came true |
| Back-test: stockout risk | 17 of 41 came true (41%), caught 43% of stockouts |

**Talking points:**

- *The one dead-stock miss is a bakery item*: its stock goes out of date in days, so it
  never sits long enough to become dead stock. It is flagged declining and slow instead,
  which is the right call.
- *The answer-key scores are high because simulated profiles are cleaner than real life.*
  That's why I added the back-test: it checks predictions against what happened next,
  which is the honest test of an early-warning system.
- *Stockouts are the hardest to predict* because many come from random demand spikes. The
  first version ignored stock already on order and raised many false alarms; adding a
  purchase-orders table fixed that. Then I chose a 2-day safety margin from the trade-off
  table: going from 0 to 2 days lifts recall from 15% to 43% for a small drop in
  precision, and a false alarm costs a buyer a minute, while a real stockout loses sales.
- *Where expiry flags miss:* 17 of the 18 missed lines are bread and dairy with only days
  of shelf life. On average sales they would sell through, but a couple of quiet days leave
  a few loaves to throw away. The projection uses the *average* sales rate; allowing for
  day-to-day variation would catch more of these, at the cost of more alarms.

---

## `tests/test_risk_analysis.py`: proof the analysis is right

**In one line:** tests each rule on tiny examples, the SQL on real data, and the overall quality.

- **Rule tests:** hand-made lines where the right answer is obvious (no sale for 40 days
  → dead stock; 70 days of cover → overstock valued on the excess only; a new product is
  never called slow or declining; the FIFO expiry maths on a two-batch example).
- **SQL tests:** the FIFO batch query matches the simulator's batch list exactly; one row
  per store × SKU.
- **No look-ahead test:** runs the check for a past date, deletes every row after that
  date from a copy of the database, runs it again and proves the answer is identical.
- **Quality guards:** on the full sample data, recall and precision stay above 80% and
  back-tested expiry flags stay above 70% precision, so a future change can't quietly
  break the flags.

**Talking point:** "The look-ahead test is the one I'd point to. In back-testing it's easy
to leak future data by accident, which makes results look better than they are. This test
makes that impossible to miss."

---

# Step 3: the Excel report

## `src/build_report.py`: the Excel early-warning report

**In one line:** turns the risk results into a formatted workbook a store manager or buyer can act on.

It reads the `risk_assessment` table (and the accuracy scorecards from step 2) and writes
`reports/inventory_risk_report.xlsx` with 11 sheets:

| Sheet | Who it's for | What's on it |
|---|---|---|
| **Summary** | Manager, 30-second read | Six headline numbers (lines checked, High / Medium lines, money at risk, dead stock value, stock value on flagged lines), tables by flag, category and store, the top 10 lines, and two charts |
| **Action List** | Buyer, working through the problems | Every flagged line, High first then by money at risk, with the reason (one flag per line) and what to do. Filter arrows and frozen headers |
| **Dead Stock, Expiry Risk, Stockout Risk, Overstock, Declining, Slow Movers** | Whoever owns that problem | Only the lines with that flag, and only the columns that matter for it (e.g. expiry date and units expiring for Expiry Risk; days to next delivery and units on order for Stockout Risk), sorted by what's most urgent |
| **Flag Accuracy** | Anyone asking "can I trust this?" | The answer-key scorecard, the back-test, and the stockout safety-margin trade-off with a chart |
| **All Lines** | Analyst | Every store × SKU line with every metric: the data the Summary is calculated from |
| **How It Works** | New reader | The six rules, risk levels, measures and current thresholds in plain English |

Design choices:

- **The Summary uses live Excel formulas** (`COUNTIF`, `COUNTIFS`, `SUMIFS`) over the All
  Lines sheet, not numbers pasted in from Python. Click any headline number and you can see
  how it was worked out, and it would update if the data changed.
- **Money is counted once per line**, under its most serious flag, so the "by flag"
  column adds up to the headline total instead of double counting a line with three flags.
- **Colour means one thing:** red / amber / green fill on the risk level column only, so
  the eye goes straight to what matters.
- **Built with openpyxl**, which gives full control over formatting, conditional colours,
  native Excel charts and print settings (every sheet prints landscape, one page wide).
- **One sheet per flag** because a buyer fixing stockouts needs different columns from
  someone clearing dead stock.

The report itself is generated, not committed. A copy from the sample data is in
[`docs/sample_inventory_risk_report.xlsx`](sample_inventory_risk_report.xlsx) so it can be
opened straight from GitHub.

**Talking point:** "I designed it for the person who has to act on it. The Summary answers
'how bad is it and where', the Action List answers 'what do I do first and why', and every
number on the Summary is a formula you can click on, so nobody has to take my Python on trust."

---

## `tests/test_report.py`: proof the report is right

**In one line:** builds the report from a small dataset and checks it lists exactly the right lines.

It checks that every sheet is there; the Action List has every flagged line, worst first,
and no healthy ones; each flag sheet lists exactly the lines with that flag; the All Lines
sheet has every row; every Summary formula covers the full data range (a range cut one row
short is a classic spreadsheet bug); and the report built from the database matches the
one built straight from the analysis.

**Talking point:** "A report is code too. The range test catches the error that's easy
to make in a spreadsheet and hard to spot by eye: a total that silently leaves out the
last row."

---

## Folders and other files

| Path | What it is |
|---|---|
| `data/raw/` | CSV copies of every table, handy for opening in Excel. Generated, not committed. |
| `data/processed/` | Analysis outputs: `risk_assessment.csv` and the evaluation scorecards. Generated, not committed. |
| `database/` | The SQLite database `inventory.db`. Generated, not committed. |
| `reports/` | Where `python run_pipeline.py` saves `inventory_risk_report.xlsx`. Generated, not committed. |
| `docs/sample_inventory_risk_report.xlsx` | A copy of the report from the sample data, so it can be opened without running anything. |
| `docs/images/report_summary.png` | Picture of the report's Summary sheet, shown in the README. |
| `requirements.txt` | The only three libraries needed: numpy, pandas and openpyxl (for the Excel report). |
| `requirements-dev.txt` | Adds pytest for running the tests. |
| `pytest.ini` | Tells pytest where the tests and code live. |
| `.gitignore` | Keeps generated files and Python clutter out of Git. |
| `.github/workflows/tests.yml` | Tells GitHub to run the whole pipeline and all the tests every time code is pushed. The green "tests" badge at the top of the README shows the result. |

---

## The 30-second pitch

"I built an early-warning system for retail inventory risk. Step one was the data: I wrote a
Python simulation of three stores selling 120 FMCG products for a year, with seasonality,
promotions, supplier lead times, case sizes and batch expiry dates, and loaded it into a SQL
database with a proper schema and data quality tests. I built in known problems, like
products whose demand collapses after a bulk buy, so I can prove my analysis catches them.
Then I wrote SQL and Python that compute days of cover, sell-through, stock age and a FIFO
expiry projection for every product in every store, and flag dead stock, expiry risk,
stockout risk, overstock, declining demand and slow movers, each with a plain-English
reason and an action. It caught all 46 planted problem products with no false alarms on
healthy ones, and in a back-test from three months earlier, 87% of its expiry warnings came
true. Finally it writes an Excel report a store manager can act on: a one-page summary with
live formulas and charts, a prioritised action list with the reason for every flag, a sheet
per problem type, and a page showing how far the flags can be trusted. One command rebuilds
the whole thing."
