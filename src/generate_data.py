"""
Generate realistic sample retail / FMCG data.

The script simulates 12 months of trading for a small chain of stores:

* a product catalogue (SKUs with category, price, cost, case size, shelf life)
* daily customer demand with weekly and yearly seasonality and promotions
* a simple store replenishment policy (reorder point / order-up-to level),
  with every purchase order logged (orders still in transit at the end stay open)
* stock deliveries in batches, each batch with its own expiry date
* first-in-first-out (FIFO) selling, and write-offs when a batch expires

Because sales, stock, deliveries and write-offs all come from one simulation,
the numbers reconcile:  yesterday's stock + received - sold - written off
= today's stock.  That makes the data trustworthy for later analysis.

Some SKUs are deliberately given "problem" demand profiles (slow movers,
declining products, a sudden demand drop, over-ordering, bulk buys) so the
early-warning analysis in the next step has real risks to find.

Run on its own to write CSV files to data/raw/:
    python -m src.generate_data
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import numpy as np
import pandas as pd

from src import config


# ---------------------------------------------------------------------------
# 1. Reference data: stores and products
# ---------------------------------------------------------------------------
def build_stores() -> pd.DataFrame:
    """One row per store."""
    return pd.DataFrame(
        config.STORES,
        columns=["store_id", "store_name", "region", "store_size", "demand_factor"],
    )


def _assign_profiles(rng: np.random.Generator, n: int) -> list[str]:
    """Split n SKUs across the demand profiles using the configured shares."""
    profiles: list[str] = []
    for name, (share, _) in config.DEMAND_PROFILES.items():
        profiles += [name] * int(round(share * n))
    # Fix rounding so we have exactly n labels (top up / trim with "steady").
    profiles = (profiles + ["steady"] * n)[:n]
    rng.shuffle(profiles)
    return profiles


def build_products(rng: np.random.Generator, n_products: int, start: pd.Timestamp) -> pd.DataFrame:
    """Create the product master: one row per SKU."""
    categories = list(config.CATEGORIES)
    # Spread SKUs evenly across categories, then shuffle the order.
    category_for_sku = [categories[i % len(categories)] for i in range(n_products)]
    rng.shuffle(category_for_sku)
    profiles = _assign_profiles(rng, n_products)

    used_names: set[str] = set()
    rows = []
    for i, (category, profile) in enumerate(zip(category_for_sku, profiles), start=1):
        spec = config.CATEGORIES[category]

        # Pick a brand + item combination that is not already in the range.
        while True:
            brand = str(rng.choice(config.BRANDS))
            name = f"{brand} {rng.choice(spec['items'])}"
            if name not in used_names:
                used_names.add(name)
                break

        price = round(rng.uniform(*spec["price"]), 1) - 0.01   # e.g. 2.49
        price = max(price, 0.49)
        cost = round(price * rng.uniform(0.55, 0.75), 2)         # 25-45% gross margin

        if profile == "new_launch":
            launch = start + pd.Timedelta(days=int(rng.integers(60, 240)))
        else:
            launch = start - pd.Timedelta(days=int(rng.integers(90, 1500)))

        rows.append({
            "sku_id": f"SKU{i:04d}",
            "product_name": name,
            "brand": brand,
            "category": category,
            "unit_cost": cost,
            "unit_price": round(price, 2),
            "case_size": int(rng.choice(spec["case_sizes"])),
            "shelf_life_days": int(rng.integers(spec["shelf_life_days"][0], spec["shelf_life_days"][1] + 1)),
            "lead_time_days": int(rng.integers(spec["lead_time_days"][0], spec["lead_time_days"][1] + 1)),
            "launch_date": launch.date().isoformat(),
            "demand_profile": profile,   # the "answer key" - kept in a separate table later
        })
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# 2. Demand: what customers *want* to buy each day (before stock limits)
# ---------------------------------------------------------------------------
def _seasonality(dates: pd.DatetimeIndex, peak_month: int, strength: float) -> np.ndarray:
    """Smooth yearly wave: highest in the peak month, lowest six months later."""
    peak_day = pd.Timestamp(year=2026, month=peak_month, day=15).day_of_year
    angle = 2 * np.pi * (dates.day_of_year.to_numpy() - peak_day) / 365.25
    return 1 + strength * np.cos(angle)


def _profile_trend(rng: np.random.Generator, profile: str, dates: pd.DatetimeIndex,
                   launch: pd.Timestamp) -> np.ndarray:
    """Multiplier that shapes demand over the year according to the SKU's story."""
    n = len(dates)
    t = np.linspace(0, 1, n)
    trend = np.ones(n)

    if profile == "declining":
        trend = 1 - 0.9 * t                                   # fades to 10% by year end
    elif profile == "demand_drop":
        drop_at = int(n * rng.uniform(0.35, 0.65))            # sudden collapse mid-year
        trend[drop_at:] = 0.03
    elif profile == "new_launch":
        days_live = (dates - launch).days.to_numpy()
        trend = np.clip(0.3 + 0.7 * days_live / 30, 0.3, 1.0)  # ramps up over a month
        trend[days_live < 0] = 0.0

    return trend


def build_promotions(rng: np.random.Generator, products: pd.DataFrame,
                     dates: pd.DatetimeIndex) -> pd.DataFrame:
    """A few short price promotions per SKU (applied in every store)."""
    rows = []
    for p in products.itertuples():
        first_day = max(dates[0], pd.Timestamp(p.launch_date))
        for _ in range(int(rng.integers(config.PROMOS_PER_PRODUCT[0], config.PROMOS_PER_PRODUCT[1] + 1))):
            length = int(rng.integers(*config.PROMO_LENGTH_DAYS))
            latest_start = (dates[-1] - pd.Timedelta(days=length) - first_day).days
            if latest_start <= 0:
                continue
            start = first_day + pd.Timedelta(days=int(rng.integers(0, latest_start)))
            rows.append({
                "sku_id": p.sku_id,
                "start_date": start.date().isoformat(),
                "end_date": (start + pd.Timedelta(days=length - 1)).date().isoformat(),
                "discount_pct": round(float(rng.uniform(*config.PROMO_DISCOUNT)), 2),
            })
    promos = pd.DataFrame(rows, columns=["sku_id", "start_date", "end_date", "discount_pct"])
    promos = promos.sort_values(["start_date", "sku_id"]).reset_index(drop=True)
    promos.insert(0, "promo_id", [f"PR{i:04d}" for i in range(1, len(promos) + 1)])
    return promos


def _discount_by_day(promos: pd.DataFrame, sku_id: str, dates: pd.DatetimeIndex) -> np.ndarray:
    """Discount (0-1) active on each day for one SKU. Overlapping promos: biggest wins."""
    discount = np.zeros(len(dates))
    for pr in promos[promos["sku_id"] == sku_id].itertuples():
        mask = (dates >= pr.start_date) & (dates <= pr.end_date)
        discount[mask] = np.maximum(discount[mask], pr.discount_pct)
    return discount


def expected_demand(rng: np.random.Generator, product, dates: pd.DatetimeIndex,
                    discount: np.ndarray) -> np.ndarray:
    """Average units per day for a 'standard' store (before store size and randomness)."""
    spec = config.CATEGORIES[product.category]
    peak, strength = spec["peak_month"], spec["seasonality"]
    for keyword, (item_peak, item_strength) in config.ITEM_SEASONALITY.items():
        if keyword in product.product_name:
            peak, strength = item_peak, item_strength

    low, high = config.DEMAND_PROFILES[product.demand_profile][1]
    base = rng.uniform(low, high)

    weekday = np.array(config.WEEKDAY_FACTORS)[dates.day_of_week.to_numpy()]
    promo_uplift = 1 + config.PROMO_ELASTICITY * discount

    return (base
            * _seasonality(dates, peak, strength)
            * weekday
            * _profile_trend(rng, product.demand_profile, dates, pd.Timestamp(product.launch_date))
            * promo_uplift)


# ---------------------------------------------------------------------------
# 3. Store simulation: replenishment, deliveries, FIFO sales, expiry
# ---------------------------------------------------------------------------
@dataclass
class Batch:
    batch_id: str
    received: pd.Timestamp
    expiry: pd.Timestamp
    units: int


def _round_up_to_case(units: float, case_size: int) -> int:
    """Suppliers ship whole cases only."""
    return int(max(1, np.ceil(units / case_size)) * case_size)


def simulate_store_product(rng: np.random.Generator, product, store, dates: pd.DatetimeIndex,
                           demand_mean: np.ndarray, discount: np.ndarray, out: dict) -> None:
    """Simulate one SKU in one store, day by day, appending rows to `out`."""
    lead = product.lead_time_days
    case = product.case_size
    shelf = product.shelf_life_days
    launch = pd.Timestamp(product.launch_date)
    launch_idx = max(0, int((launch - dates[0]).days))
    bias = rng.uniform(*config.PLANNER_BIAS_RANGE)   # some buyers over-order
    # Short-life products (bread, milk) are ordered little and often: the
    # buffer and order cycle are capped so stock does not outlive its shelf life.
    safety_days = min(config.SAFETY_STOCK_DAYS, max(1, shelf // 4))
    review_days = min(config.REVIEW_PERIOD_DAYS, max(1, shelf // 3))

    # Actual customer demand: Poisson noise around the mean, with extra
    # day-to-day variation (gamma-Poisson) so it looks like real sales.
    lam = demand_mean * store.demand_factor * rng.gamma(4.0, 0.25, len(dates))
    demand = rng.poisson(lam)

    # What the buyer *expects* to sell per day before there is any history.
    first_month = demand_mean[launch_idx:launch_idx + 28]
    planned_rate = max(float(first_month.mean()) if first_month.size else 0.0, 0.1) * store.demand_factor

    batches: deque[Batch] = deque()
    pipeline: list[tuple[int, int, str]] = []   # (arrival day index, units, receipt type)
    sales_history: list[int] = []
    batch_no = 0
    order_no = 0

    def new_batch(received: pd.Timestamp, units: int, receipt_type: str) -> None:
        nonlocal batch_no
        batch_no += 1
        # Stock arrives with some shelf life already used up in the supply chain.
        used = int(rng.integers(0, max(1, int(shelf * 0.15)) + 1))
        expiry = received + pd.Timedelta(days=max(1, shelf - used))
        batch = Batch(f"{store.store_id}-{product.sku_id}-{batch_no:03d}", received, expiry, units)
        batches.append(batch)
        out["receipts"].append((batch.batch_id, received.date().isoformat(), store.store_id,
                                product.sku_id, units, round(product.unit_cost, 2),
                                expiry.date().isoformat(), receipt_type))

    def place_order(day_idx: int, units: int, order_type: str) -> None:
        # Every order is logged. Orders still in transit at the end of the
        # period stay "open", just like a real purchase-order book.
        nonlocal order_no
        order_no += 1
        due = dates[0] + pd.Timedelta(days=day_idx + lead)
        out["orders"].append((f"PO-{store.store_id}-{product.sku_id}-{order_no:03d}",
                              dates[day_idx].date().isoformat(), store.store_id, product.sku_id,
                              units, due.date().isoformat(), order_type))
        pipeline.append((day_idx + lead, units, order_type))

    # Opening stock for products already on sale when the simulation starts.
    if launch_idx == 0:
        cover = lead + safety_days + review_days
        age = int(rng.integers(0, max(1, min(20, shelf // 2)) + 1))
        new_batch(dates[0] - pd.Timedelta(days=age),
                  _round_up_to_case(planned_rate * bias * cover, case), "opening_stock")

    # Some SKUs get one big "supplier deal" delivery. SKUs whose demand later
    # collapses are more likely to have had one - a classic dead-stock story.
    bulk_day = None
    bulk_chance = config.BULK_BUY_SHARE * (4 if product.demand_profile == "demand_drop" else 1)
    if shelf > 90 and rng.random() < bulk_chance:
        bulk_day = int(rng.integers(launch_idx, launch_idx + int((len(dates) - launch_idx) * 0.5)))

    for i, day in enumerate(dates):
        received_today = 0

        # (a) Deliveries arrive in the morning.
        for arrival, units, rtype in [p for p in pipeline if p[0] == i]:
            new_batch(day, units, rtype)
            received_today += units
        pipeline = [p for p in pipeline if p[0] != i]

        # (b) Anything past its expiry date is written off.
        for batch in [b for b in batches if b.expiry < day]:
            out["writeoffs"].append((day.date().isoformat(), store.store_id, product.sku_id,
                                     batch.batch_id, batch.units, "expired"))
            batches.remove(batch)

        # (c) Customers buy - from the oldest batch first (FIFO).
        on_hand = sum(b.units for b in batches)
        sold = int(min(demand[i], on_hand))
        remaining = sold
        while remaining > 0:
            take = min(remaining, batches[0].units)
            batches[0].units -= take
            remaining -= take
            if batches[0].units == 0:
                batches.popleft()
        sales_history.append(sold)
        if sold > 0:
            price = round(product.unit_price * (1 - discount[i]), 2)
            out["sales"].append((day.date().isoformat(), store.store_id, product.sku_id, sold,
                                 price, round(sold * price, 2), int(discount[i] > 0)))

        # (d) End-of-day stock count (only once the product is on sale).
        closing = on_hand - sold
        if i >= launch_idx:
            out["stock"].append((day.date().isoformat(), store.store_id, product.sku_id, closing))

        # (e) Buyer reviews stock and places an order if needed.
        if i < launch_idx - lead:
            continue   # nothing to order before a new product is close to launch
        days_live = i - launch_idx
        if days_live < 14:
            forecast = planned_rate
        else:
            forecast = float(np.mean(sales_history[-config.FORECAST_WINDOW_DAYS:]))
        forecast *= bias

        on_order = sum(p[1] for p in pipeline)
        position = closing + on_order
        reorder_point = forecast * (lead + safety_days)
        order_up_to = forecast * (lead + safety_days + review_days)
        if position <= reorder_point:
            place_order(i, _round_up_to_case(order_up_to - position, case), "replenishment")

        if bulk_day == i and i + lead < len(dates):
            cover = rng.integers(*config.BULK_BUY_DAYS_OF_COVER)
            place_order(i, _round_up_to_case(forecast * cover, case), "bulk_buy")

    # Batch-level stock still on hand at the end: needed for expiry-risk analysis.
    for b in batches:
        out["batches"].append((dates[-1].date().isoformat(), store.store_id, product.sku_id,
                               b.batch_id, b.received.date().isoformat(),
                               b.expiry.date().isoformat(), b.units))


# ---------------------------------------------------------------------------
# 4. Put it all together
# ---------------------------------------------------------------------------
def generate_dataset(seed: int = config.RANDOM_SEED,
                     start_date: str = config.START_DATE,
                     end_date: str = config.END_DATE,
                     n_products: int = config.N_PRODUCTS) -> dict[str, pd.DataFrame]:
    """Run the whole simulation and return one DataFrame per output table."""
    rng = np.random.default_rng(seed)
    dates = pd.date_range(start_date, end_date, freq="D")

    stores = build_stores()
    products = build_products(rng, n_products, dates[0])
    promotions = build_promotions(rng, products, dates)

    out: dict[str, list] = {"sales": [], "stock": [], "receipts": [], "writeoffs": [],
                            "batches": [], "orders": []}
    for product in products.itertuples():
        discount = _discount_by_day(promotions, product.sku_id, dates)
        demand_mean = expected_demand(rng, product, dates, discount)
        for store in stores.itertuples():
            simulate_store_product(rng, product, store, dates, demand_mean, discount, out)

    tables = {
        "stores": stores,
        "products": products.drop(columns="demand_profile"),
        "product_profiles": products[["sku_id", "demand_profile"]],
        "promotions": promotions,
        "purchase_orders": pd.DataFrame(out["orders"], columns=[
            "order_id", "order_date", "store_id", "sku_id", "units_ordered", "due_date", "order_type"]),
        "stock_receipts": pd.DataFrame(out["receipts"], columns=[
            "batch_id", "receipt_date", "store_id", "sku_id", "units_received",
            "unit_cost", "expiry_date", "receipt_type"]),
        "daily_sales": pd.DataFrame(out["sales"], columns=[
            "sale_date", "store_id", "sku_id", "units_sold", "unit_price", "revenue", "on_promotion"]),
        "daily_stock": pd.DataFrame(out["stock"], columns=[
            "stock_date", "store_id", "sku_id", "closing_units"]),
        "stock_writeoffs": pd.DataFrame(out["writeoffs"], columns=[
            "writeoff_date", "store_id", "sku_id", "batch_id", "units_written_off", "reason"]),
        "batch_stock_snapshot": pd.DataFrame(out["batches"], columns=[
            "snapshot_date", "store_id", "sku_id", "batch_id", "receipt_date",
            "expiry_date", "units_on_hand"]),
    }
    return tables


def save_csvs(tables: dict[str, pd.DataFrame], folder=config.RAW_DATA_DIR) -> None:
    """Write each table to data/raw/<table>.csv."""
    folder.mkdir(parents=True, exist_ok=True)
    for name, df in tables.items():
        df.to_csv(folder / f"{name}.csv", index=False)


if __name__ == "__main__":
    data = generate_dataset()
    save_csvs(data)
    for table_name, frame in data.items():
        print(f"{table_name:<22}{len(frame):>9,} rows")
