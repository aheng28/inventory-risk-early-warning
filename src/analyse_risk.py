"""
Step 2: the early-warning analysis.

For every store x SKU it answers five questions a stock controller asks:

    1. How fast is it selling?           sales rate, slow movers
    2. How long will today's stock last? days of cover, overstock, stockout risk
    3. Is demand changing?               26-week trend, declining demand
    4. How old is the stock?             stock ageing, expiry risk (FIFO projection)
    5. Is anything simply not selling?   dead stock

How it works:
    SQL  (sql/risk_metrics.sql, sql/stock_batches_as_of.sql) pulls raw counts
         for a chosen "as of" date.
    Python turns them into metrics, applies the rules in config.RISK_RULES,
    and gives every flagged item a plain-English reason, a money value at risk
    and a recommended action.

Run on its own (after run_pipeline.py has built the database):
    python -m src.analyse_risk
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd

from src import config

RULES = config.RISK_RULES

# Flag name -> what a buyer should do about it. Order = how serious it is.
FLAGS = {
    "DEAD_STOCK":    "Stop ordering. Clear with a markdown, a store transfer or a supplier return.",
    "EXPIRY_RISK":   "Mark down or move the oldest batch to a busier store before it expires.",
    "STOCKOUT_RISK": "Order now or expedite: the shelf will empty before the next delivery.",
    "OVERSTOCK":     "Pause or cut orders until cover is back under 8 weeks.",
    "DECLINING":     "Lower the forecast and order quantities before overstock builds up.",
    "SLOW_MOVER":    "Review the range: smaller case size, fewer stores, or delist.",
}


# ---------------------------------------------------------------------------
# 1. Pull raw data with SQL
# ---------------------------------------------------------------------------
def latest_date(conn: sqlite3.Connection) -> str:
    """The most recent stock count in the database: the default 'as of' date."""
    return conn.execute("SELECT MAX(stock_date) FROM daily_stock").fetchone()[0]


def load_metrics(conn: sqlite3.Connection, as_of: str) -> pd.DataFrame:
    sql = config.RISK_METRICS_SQL.read_text()
    return pd.read_sql(sql, conn, params={"as_of": as_of})


def load_batches(conn: sqlite3.Connection, as_of: str) -> pd.DataFrame:
    sql = config.BATCHES_AS_OF_SQL.read_text()
    return pd.read_sql(sql, conn, params={"as_of": as_of})


# ---------------------------------------------------------------------------
# 2. Turn raw counts into metrics
# ---------------------------------------------------------------------------
def _per_day(units: pd.Series, window: int, days_on_sale: pd.Series) -> pd.Series:
    """Average units per day over a window, counting only days the item was on sale."""
    days = days_on_sale.clip(upper=window)
    return units / days.where(days > 0)


def add_sales_metrics(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    on_sale = df["days_on_sale"]
    window = RULES["rate_window_days"]

    df["daily_rate"] = _per_day(df["units_sold_28d"], window, on_sale).fillna(0)
    df["units_per_week_13w"] = _per_day(df["units_sold_91d"], 91, on_sale).fillna(0) * 7

    # Days of cover: how many days today's stock lasts at the current sales rate.
    df["days_of_cover"] = np.where(df["daily_rate"] > 0,
                                   df["units_on_hand"] / df["daily_rate"].where(df["daily_rate"] > 0),
                                   np.where(df["units_on_hand"] > 0, np.inf, 0.0))

    # Sell-through (13 weeks): share of available stock that actually sold.
    available = df["units_on_hand_91d_ago"] + df["units_received_91d"]
    df["sell_through_13w"] = (df["units_sold_91d"] / available.where(available > 0)).fillna(0)

    # Trend: average daily sales in the last 26 weeks vs the 26 weeks before.
    prev_days = (on_sale - 182).clip(lower=0, upper=182)
    recent_rate = _per_day(df["units_sold_182d"], 182, on_sale)
    prev_rate = df["units_sold_prev_182d"] / prev_days.where(prev_days >= RULES["decline_min_history_days"])
    df["trend_26w"] = recent_rate / prev_rate.where(prev_rate > 0)   # NaN = not enough history

    last_sale = pd.to_datetime(df["last_sale_date"])
    as_of = pd.to_datetime(df["as_of_date"])
    df["days_since_last_sale"] = (as_of - last_sale).dt.days.fillna(df["days_on_sale"]).astype(int)

    df["stock_value"] = df["units_on_hand"] * df["unit_cost"]
    return df


def project_expiry(batches: pd.DataFrame, rates: pd.DataFrame,
                   horizon_days: int = RULES["expiry_horizon_days"]) -> pd.DataFrame:
    """
    For each batch on hand, how many units will still be on the shelf when it expires?

    Stock sells oldest first. A batch can only start selling once the older
    batches ahead of it have sold. So by its expiry date it can sell at most
        daily_rate x days_to_expiry  -  units in older batches
    Anything left over will have to be written off. Only batches expiring
    within `horizon_days` count: that is stock someone can still act on now.
    """
    if batches.empty:
        cols = ["store_id", "sku_id", "units_expiring", "oldest_batch_age_days",
                "avg_stock_age_days", "next_expiry_date"]
        return pd.DataFrame(columns=cols)

    b = batches.merge(rates, on=["store_id", "sku_id"], how="left")
    b = b.sort_values(["store_id", "sku_id", "receipt_date", "batch_id"])
    b["units_in_older_batches"] = (b.groupby(["store_id", "sku_id"])["units_on_hand"].cumsum()
                                   - b["units_on_hand"])
    can_sell = (b["daily_rate"].fillna(0) * b["days_to_expiry"] - b["units_in_older_batches"]).clip(lower=0)
    b["units_expiring"] = (b["units_on_hand"] - can_sell).clip(lower=0).round().astype(int)
    b.loc[b["days_to_expiry"] > horizon_days, "units_expiring"] = 0
    b["unit_days"] = b["units_on_hand"] * b["age_days"]

    out = b.groupby(["store_id", "sku_id"]).agg(
        units_expiring=("units_expiring", "sum"),
        oldest_batch_age_days=("age_days", "max"),
        unit_days=("unit_days", "sum"),
        units=("units_on_hand", "sum"),
        next_expiry_date=("expiry_date", "min"),
    ).reset_index()
    out["avg_stock_age_days"] = (out["unit_days"] / out["units"]).round(1)
    return out.drop(columns=["unit_days", "units"])


def add_stock_age(df: pd.DataFrame, batches: pd.DataFrame) -> pd.DataFrame:
    ageing = project_expiry(batches, df[["store_id", "sku_id", "daily_rate"]])
    df = df.merge(ageing, on=["store_id", "sku_id"], how="left")
    df["units_expiring"] = df["units_expiring"].fillna(0).astype(int)
    df["oldest_batch_age_days"] = df["oldest_batch_age_days"].fillna(0).astype(int)
    df["avg_stock_age_days"] = df["avg_stock_age_days"].fillna(0)
    return df


# ---------------------------------------------------------------------------
# 3. Apply the rules
# ---------------------------------------------------------------------------
def apply_flags(df: pd.DataFrame, rules: dict = RULES) -> pd.DataFrame:
    """Add one True/False column per flag, plus the money at risk for each."""
    df = df.copy()
    has_stock = df["units_on_hand"] > 0
    cover = df["days_of_cover"]

    df["DEAD_STOCK"] = has_stock & ((df["days_since_last_sale"] >= rules["dead_no_sale_days"])
                                    | (cover > rules["dead_cover_days"]))
    df["OVERSTOCK"] = ~df["DEAD_STOCK"] & (cover > rules["overstock_cover_days"])
    df["SLOW_MOVER"] = (df["units_per_week_13w"] < rules["slow_units_per_week"]) & (df["days_on_sale"] >= 91)
    df["DECLINING"] = df["trend_26w"] < rules["decline_ratio"]
    df["EXPIRY_RISK"] = ((df["units_expiring"] >= rules["expiry_min_units"])
                         & (df["units_expiring"] >= rules["expiry_min_share"] * df["units_on_hand"]))
    next_delivery = df["days_to_next_delivery"] + rules["stockout_buffer_days"]
    df["STOCKOUT_RISK"] = (df["daily_rate"] > 0) & (cover < next_delivery)

    # Money at risk, at cost price (what the business could lose).
    excess_units = (df["units_on_hand"] - df["daily_rate"] * rules["overstock_cover_days"]).clip(lower=0)
    short_days = (next_delivery - cover).clip(lower=0)
    value = pd.DataFrame({
        "DEAD_STOCK": df["stock_value"],
        "OVERSTOCK": excess_units * df["unit_cost"],
        "EXPIRY_RISK": df["units_expiring"] * df["unit_cost"],
        # Lost gross margin on the sales we can't make while the shelf is empty.
        "STOCKOUT_RISK": df["daily_rate"] * short_days * (df["unit_price"] - df["unit_cost"]),
    }).fillna(0)
    flagged_value = value.where(df[list(value.columns)], 0)
    df["value_at_risk"] = flagged_value.max(axis=1).round(2)
    return df


def _reasons(row) -> str:
    """One readable sentence per flag, quoting the numbers behind it."""
    r = RULES
    if np.isinf(row.days_of_cover):
        cover = "no recent sales"
    elif row.days_of_cover > 365:
        cover = "over a year of cover"
    else:
        cover = f"{row.days_of_cover:.0f} days of cover"
    days_ago = f"{row.days_since_last_sale} day{'' if row.days_since_last_sale == 1 else 's'} ago"
    text = {
        "DEAD_STOCK": (f"{row.units_on_hand} units on hand, last sale {days_ago}, "
                       f"{cover} (limit {r['dead_no_sale_days']} days without a sale "
                       f"or {r['dead_cover_days']} days of cover)"),
        "OVERSTOCK": f"{cover}, above the {r['overstock_cover_days']}-day limit",
        "SLOW_MOVER": f"sells {row.units_per_week_13w:.1f} units a week (limit {r['slow_units_per_week']})",
        "DECLINING": (f"last 26 weeks' sales are {row.trend_26w:.0%} of the 26 weeks before "
                      f"(limit {r['decline_ratio']:.0%})"),
        "EXPIRY_RISK": (f"{row.units_expiring} of {row.units_on_hand} units projected to expire unsold "
                        f"(next expiry {row.next_expiry_date})"),
        "STOCKOUT_RISK": (f"{cover}, next delivery in {row.days_to_next_delivery} days"
                          + ("" if row.units_on_order else " (nothing on order)")
                          + f" plus a {r['stockout_buffer_days']}-day safety margin"),
    }
    return "; ".join(f"{flag}: {text[flag]}" for flag in FLAGS if row[flag])


def summarise(df: pd.DataFrame) -> pd.DataFrame:
    """Add flag list, main issue, risk level, reasons and recommended action."""
    df = df.copy()
    flag_cols = list(FLAGS)
    df["flag_count"] = df[flag_cols].sum(axis=1)
    df["flags"] = df[flag_cols].apply(lambda r: ", ".join(f for f in flag_cols if r[f]), axis=1)
    df["primary_issue"] = df["flags"].str.split(", ").str[0].replace("", "OK")
    df["risk_level"] = np.select(
        [df["flag_count"] == 0,
         df["DEAD_STOCK"] | (df["value_at_risk"] >= RULES["high_value_at_risk"])],
        ["OK", "High"], default="Medium")
    df["reason"] = df.apply(_reasons, axis=1)
    df["recommended_action"] = df["primary_issue"].map(FLAGS).fillna("No action needed.")

    level_order = pd.Categorical(df["risk_level"], ["High", "Medium", "OK"], ordered=True)
    df = df.assign(_level=level_order).sort_values(["_level", "value_at_risk"], ascending=[True, False])
    return df.drop(columns="_level").reset_index(drop=True)


# ---------------------------------------------------------------------------
# 4. Put it together
# ---------------------------------------------------------------------------
OUTPUT_COLUMNS = [
    "as_of_date", "store_id", "store_name", "sku_id", "product_name", "category", "brand",
    "risk_level", "primary_issue", "flags", "value_at_risk", "reason", "recommended_action",
    "units_on_hand", "stock_value", "daily_rate", "units_per_week_13w", "days_of_cover",
    "sell_through_13w", "trend_26w", "days_since_last_sale", "avg_stock_age_days",
    "oldest_batch_age_days", "units_expiring", "next_expiry_date", "stockout_days_28d",
    "units_written_off_91d", "units_on_order", "days_to_next_delivery", "lead_time_days", "shelf_life_days", "case_size",
    "unit_cost", "unit_price", *FLAGS,
]


def assess_risk(conn: sqlite3.Connection, as_of: str | None = None) -> pd.DataFrame:
    """Run the full early-warning check and return one row per store x SKU."""
    as_of = as_of or latest_date(conn)
    df = load_metrics(conn, as_of)
    df = add_sales_metrics(df)
    df = add_stock_age(df, load_batches(conn, as_of))
    df = apply_flags(df)
    df = summarise(df)
    rounding = {"daily_rate": 2, "units_per_week_13w": 1, "days_of_cover": 1,
                "sell_through_13w": 3, "trend_26w": 2, "stock_value": 2}
    return df[OUTPUT_COLUMNS].round(rounding)


def save_results(df: pd.DataFrame, conn: sqlite3.Connection,
                 csv_folder: Path = config.PROCESSED_DATA_DIR) -> None:
    """Store results in the database (for the Excel step) and as a CSV."""
    out = df.copy()
    out["days_of_cover"] = out["days_of_cover"].replace(np.inf, np.nan)   # SQL has no infinity
    out.to_sql("risk_assessment", conn, if_exists="replace", index=False)
    csv_folder.mkdir(parents=True, exist_ok=True)
    out.to_csv(csv_folder / "risk_assessment.csv", index=False)


def print_summary(df: pd.DataFrame) -> None:
    print(f"     As of {df['as_of_date'].iloc[0]}: {len(df)} store x SKU lines checked")
    levels = df["risk_level"].value_counts()
    for level in ["High", "Medium", "OK"]:
        print(f"     {level:<7}{levels.get(level, 0):>5}")
    print("     Lines per flag (an item can have several):")
    for flag in FLAGS:
        print(f"       {flag:<14}{int(df[flag].sum()):>5}")
    print(f"     Money at risk on flagged lines: £{df['value_at_risk'].sum():,.0f}")


if __name__ == "__main__":
    with sqlite3.connect(config.DATABASE_PATH) as connection:
        result = assess_risk(connection)
        save_results(result, connection)
    print_summary(result)
    print(result.loc[result["risk_level"] == "High",
                     ["store_id", "product_name", "flags", "value_at_risk"]].head(15).to_string())
