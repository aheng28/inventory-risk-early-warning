"""
How good are the flags? Two independent checks.

1. ANSWER KEY. The simulator gave every SKU a hidden demand "story"
   (product_profiles table). A real business never has this, but here it lets
   us measure the flags like a classifier: how many of the planted problem
   SKUs were caught (recall) and how many flags were false alarms (precision).

2. BACK-TEST. Run the early-warning check as it would have run on an earlier
   date (config.BACKTEST_AS_OF), using only data up to that day, then look at
   what actually happened over the next 13 weeks:
     - EXPIRY_RISK  -> was stock from those batches really written off?
     - STOCKOUT_RISK -> did the shelf really go empty within 2 weeks?
     - DEAD_STOCK    -> did the stock really fail to sell?

Run on its own (after the database is built):
    python -m src.evaluate_flags
"""

from __future__ import annotations

import sqlite3

import pandas as pd

from src import config
from src.analyse_risk import FLAGS, assess_risk

# What each flag is meant to find, in terms of the hidden demand profiles.
#   catch: profiles the flag should find (used for recall)
#   valid: profiles where a flag is a fair call (used for precision); e.g. a
#          declining SKU really is slow-moving by year end, so flagging it
#          SLOW_MOVER is not a false alarm.
PROBLEM_PROFILES = {"slow_mover", "declining", "demand_drop"}
CHECKS = {
    "DEAD_STOCK": {"catch": {"demand_drop"}, "valid": PROBLEM_PROFILES},
    "SLOW_MOVER": {"catch": {"slow_mover"}, "valid": PROBLEM_PROFILES},
    "DECLINING": {"catch": {"declining", "demand_drop"}, "valid": {"declining", "demand_drop"}},
    "ANY_WARNING": {"catch": PROBLEM_PROFILES, "valid": PROBLEM_PROFILES},
}
# Flags that describe a product problem (not a one-off ordering problem).
WARNING_FLAGS = ["DEAD_STOCK", "OVERSTOCK", "DECLINING", "SLOW_MOVER"]
STOCKOUT_LOOKAHEAD_DAYS = 14


# ---------------------------------------------------------------------------
# 1. Answer-key check (SKU level: flagged in at least one store)
# ---------------------------------------------------------------------------
def flags_by_sku(risk: pd.DataFrame, conn: sqlite3.Connection) -> pd.DataFrame:
    profiles = pd.read_sql("SELECT sku_id, demand_profile FROM product_profiles", conn)
    sku = risk.groupby("sku_id")[list(FLAGS)].max().reset_index()
    sku["ANY_WARNING"] = sku[WARNING_FLAGS].any(axis=1)
    return sku.merge(profiles, on="sku_id")


def profile_flag_matrix(sku: pd.DataFrame) -> pd.DataFrame:
    """Share of SKUs in each hidden profile that got each flag (in any store)."""
    cols = [*FLAGS, "ANY_WARNING"]
    matrix = sku.groupby("demand_profile")[cols].mean().mul(100).round(0)
    matrix.insert(0, "skus", sku.groupby("demand_profile").size())
    return matrix


def answer_key_scorecard(sku: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for flag, target in CHECKS.items():
        should = sku["demand_profile"].isin(target["catch"])
        flagged = sku[flag].astype(bool)
        fair = sku["demand_profile"].isin(target["valid"])
        caught = int((should & flagged).sum())
        false_alarms = int((flagged & ~fair).sum())
        rows.append({
            "check": flag,
            "should_catch": ", ".join(sorted(target["catch"])),
            "skus_to_find": int(should.sum()),
            "caught": caught,
            "recall_pct": round(100 * caught / max(int(should.sum()), 1), 1),
            "skus_flagged": int(flagged.sum()),
            "false_alarms": false_alarms,
            "precision_pct": round(100 * (1 - false_alarms / max(int(flagged.sum()), 1)), 1),
        })
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# 2. Back-test: flags raised on an earlier date vs what happened next
# ---------------------------------------------------------------------------
def _outcomes(conn: sqlite3.Connection, as_of: str, horizon_days: int) -> pd.DataFrame:
    """What actually happened to each store x SKU after the as-of date."""
    sql = """
    WITH on_hand_batches AS (
        SELECT batch_id FROM stock_receipts
        WHERE receipt_date <= :as_of AND expiry_date >= :as_of
    )
    SELECT st.store_id, st.sku_id,
        COALESCE((SELECT SUM(w.units_written_off) FROM stock_writeoffs w
                  WHERE w.store_id = st.store_id AND w.sku_id = st.sku_id
                    AND w.writeoff_date > :as_of AND w.writeoff_date <= DATE(:as_of, :horizon)
                    AND w.batch_id IN (SELECT batch_id FROM on_hand_batches)), 0) AS actual_units_expired,
        COALESCE((SELECT SUM(s.units_sold) FROM daily_sales s
                  WHERE s.store_id = st.store_id AND s.sku_id = st.sku_id
                    AND s.sale_date > :as_of AND s.sale_date <= DATE(:as_of, :horizon)), 0) AS actual_units_sold,
        (SELECT MIN(d.closing_units) FROM daily_stock d
         WHERE d.store_id = st.store_id AND d.sku_id = st.sku_id
           AND d.stock_date > :as_of AND d.stock_date <= DATE(:as_of, :lookahead)) AS min_stock_next_2w
    FROM daily_stock st
    WHERE st.stock_date = :as_of
    """
    params = {"as_of": as_of, "horizon": f"+{horizon_days} days",
              "lookahead": f"+{STOCKOUT_LOOKAHEAD_DAYS} days"}
    return pd.read_sql(sql, conn, params=params)


def _hit_rate(predicted: pd.Series, actual: pd.Series, name: str, happened: str) -> dict:
    tp = int((predicted & actual).sum())
    return {
        "flag": name,
        "what_counts_as_right": happened,
        "lines_flagged": int(predicted.sum()),
        "flag_came_true": tp,
        "precision_pct": round(100 * tp / max(int(predicted.sum()), 1), 1),
        "lines_where_it_happened": int(actual.sum()),
        "recall_pct": round(100 * tp / max(int(actual.sum()), 1), 1),
    }


def backtest(conn: sqlite3.Connection, as_of: str = config.BACKTEST_AS_OF,
             horizon_days: int = config.BACKTEST_HORIZON_DAYS) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return (scorecard, line-level detail) for flags raised on `as_of`."""
    risk = assess_risk(conn, as_of)
    df = risk.merge(_outcomes(conn, as_of, horizon_days), on=["store_id", "sku_id"])

    expired = df["actual_units_expired"] > 0
    ran_out = df["min_stock_next_2w"] == 0
    # "Didn't sell": less than half of the stock on hand sold over the horizon.
    stuck = (df["units_on_hand"] > 0) & (df["actual_units_sold"] < 0.5 * df["units_on_hand"])

    scorecard = pd.DataFrame([
        _hit_rate(df["EXPIRY_RISK"], expired, "EXPIRY_RISK",
                  f"stock on hand was written off within {horizon_days} days"),
        _hit_rate(df["STOCKOUT_RISK"], ran_out, "STOCKOUT_RISK",
                  f"shelf went empty within {STOCKOUT_LOOKAHEAD_DAYS} days"),
        _hit_rate(df["DEAD_STOCK"], stuck, "DEAD_STOCK",
                  f"less than half the stock sold within {horizon_days} days"),
    ])
    flagged = df[df["EXPIRY_RISK"]]
    scorecard.attrs["predicted_units_expiring"] = int(flagged["units_expiring"].sum())
    scorecard.attrs["actual_units_expired"] = int(flagged["actual_units_expired"].sum())
    scorecard.attrs["all_units_expired"] = int(df["actual_units_expired"].sum())
    return scorecard, df


def stockout_buffer_sweep(conn: sqlite3.Connection, buffers=(0, 1, 2, 3, 5)) -> pd.DataFrame:
    """
    Re-run the STOCKOUT_RISK back-test with different safety margins.

    A bigger margin catches more real stockouts (recall) but raises more
    alarms that don't come true (precision). This table is how the default
    in config.RISK_RULES was chosen.
    """
    original = config.RISK_RULES["stockout_buffer_days"]
    rows = []
    try:
        for buffer in buffers:
            config.RISK_RULES["stockout_buffer_days"] = buffer
            card, _ = backtest(conn)
            row = card.set_index("flag").loc["STOCKOUT_RISK"]
            rows.append({"buffer_days": buffer, "lines_flagged": row["lines_flagged"],
                         "came_true": row["flag_came_true"], "precision_pct": row["precision_pct"],
                         "recall_pct": row["recall_pct"]})
    finally:
        config.RISK_RULES["stockout_buffer_days"] = original
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------
def evaluate(conn: sqlite3.Connection, risk: pd.DataFrame | None = None) -> dict[str, pd.DataFrame]:
    risk = assess_risk(conn) if risk is None else risk
    sku = flags_by_sku(risk, conn)
    backtest_card, _ = backtest(conn)
    results = {
        "answer_key_scorecard": answer_key_scorecard(sku),
        "profile_flag_matrix": profile_flag_matrix(sku).reset_index(),
        "backtest_scorecard": backtest_card,
        "stockout_buffer_sweep": stockout_buffer_sweep(conn),
    }
    config.PROCESSED_DATA_DIR.mkdir(parents=True, exist_ok=True)
    for name, frame in results.items():
        frame.to_csv(config.PROCESSED_DATA_DIR / f"{name}.csv", index=False)
    return results


def print_evaluation(results: dict[str, pd.DataFrame]) -> None:
    card = results["answer_key_scorecard"]
    print("     Answer key (SKU level):")
    for r in card.itertuples():
        print(f"       {r.check:<12} caught {r.caught:>2}/{r.skus_to_find:<3} ({r.recall_pct:>5.1f}% recall)"
              f"   {r.false_alarms:>2} false alarms ({r.precision_pct:>5.1f}% precision)")
    bt = results["backtest_scorecard"]
    print(f"     Back-test (flags raised on {config.BACKTEST_AS_OF}, checked against what happened next):")
    for r in bt.itertuples():
        print(f"       {r.flag:<14} {r.flag_came_true:>3}/{r.lines_flagged:<3} came true "
              f"({r.precision_pct:>5.1f}%), caught {r.recall_pct:>5.1f}% of cases")
    a = bt.attrs
    if a:
        print(f"       Expiry: predicted {a['predicted_units_expiring']:,} units, "
              f"{a['actual_units_expired']:,} actually expired on flagged lines "
              f"({a['all_units_expired']:,} on all lines)")
    print("     Stockout safety margin trade-off (back-test):")
    for r in results["stockout_buffer_sweep"].itertuples():
        print(f"       +{r.buffer_days} days: {r.lines_flagged:>3} flagged, "
              f"{r.precision_pct:>5.1f}% precision, {r.recall_pct:>5.1f}% recall")


if __name__ == "__main__":
    with sqlite3.connect(config.DATABASE_PATH) as connection:
        evaluation = evaluate(connection)
    print_evaluation(evaluation)
    print()
    print(evaluation["profile_flag_matrix"].to_string(index=False))
