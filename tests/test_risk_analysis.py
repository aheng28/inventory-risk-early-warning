"""
Tests for the risk analysis (step 2).

Three kinds of test:
  * rule tests     - tiny hand-made examples where the right answer is obvious
  * SQL tests      - the queries agree with independent facts in the database
  * quality guards - on the full sample data, the flags keep catching the
                     planted problems (so a future change can't quietly break them)

Run with:  pytest
"""

import sqlite3

import numpy as np
import pandas as pd
import pytest

from src import config
from src.analyse_risk import FLAGS, apply_flags, assess_risk, project_expiry, summarise
from src.evaluate_flags import answer_key_scorecard, backtest, flags_by_sku
from src.generate_data import generate_dataset
from src.load_to_sql import build_database


# ---------------------------------------------------------------------------
# Rule tests
# ---------------------------------------------------------------------------
def make_line(**overrides) -> dict:
    """A healthy store x SKU line: 10 a day, 10 days of cover, steady trend."""
    line = {
        "units_on_hand": 100, "daily_rate": 10.0, "days_of_cover": 10.0,
        "units_per_week_13w": 70.0, "days_on_sale": 365, "trend_26w": 1.0,
        "days_since_last_sale": 0, "units_expiring": 0, "next_expiry_date": "2027-06-01",
        "lead_time_days": 3, "days_to_next_delivery": 3, "units_on_order": 0,
        "unit_cost": 1.0, "unit_price": 2.0, "stock_value": 100.0,
    }
    line.update(overrides)
    return line


def flag(**overrides) -> pd.Series:
    df = summarise(apply_flags(pd.DataFrame([make_line(**overrides)])))
    return df.iloc[0]


def test_healthy_line_has_no_flags():
    row = flag()
    assert row["flags"] == "" and row["risk_level"] == "OK" and row["value_at_risk"] == 0


def test_dead_stock_when_nothing_sold_for_four_weeks():
    row = flag(daily_rate=0.0, days_of_cover=np.inf, days_since_last_sale=40)
    assert row["DEAD_STOCK"] and row["risk_level"] == "High"
    assert row["value_at_risk"] == 100.0           # the whole stock value
    assert "last sale 40 days ago" in row["reason"]


def test_dead_stock_when_cover_is_over_six_months():
    row = flag(daily_rate=0.5, days_of_cover=200.0)
    assert row["DEAD_STOCK"] and not row["OVERSTOCK"]  # dead stock replaces overstock


def test_overstock_values_only_the_excess():
    row = flag(units_on_hand=700, daily_rate=10.0, days_of_cover=70.0, stock_value=700.0)
    assert row["OVERSTOCK"] and not row["DEAD_STOCK"]
    assert row["value_at_risk"] == pytest.approx(700 - 10 * 56)


def test_stockout_when_stock_runs_out_before_next_delivery():
    row = flag(units_on_hand=10, days_of_cover=1.0, days_to_next_delivery=4)
    assert row["STOCKOUT_RISK"]
    assert row["primary_issue"] == "STOCKOUT_RISK"


def test_no_stockout_when_delivery_comes_in_time():
    assert not flag(days_of_cover=10.0, days_to_next_delivery=3)["STOCKOUT_RISK"]


def test_declining_needs_enough_history():
    assert flag(trend_26w=0.4)["DECLINING"]
    assert not flag(trend_26w=np.nan)["DECLINING"]   # new product: no trend yet


def test_slow_mover_ignores_brand_new_products():
    assert flag(units_per_week_13w=5.0)["SLOW_MOVER"]
    assert not flag(units_per_week_13w=5.0, days_on_sale=30)["SLOW_MOVER"]


def test_every_flagged_line_has_a_reason_and_action():
    row = flag(daily_rate=0.0, days_of_cover=np.inf, days_since_last_sale=40, trend_26w=0.3)
    for name in ["DEAD_STOCK", "DECLINING"]:
        assert name in row["reason"]
    assert row["recommended_action"] == FLAGS["DEAD_STOCK"]


def test_expiry_projection_follows_fifo():
    """2 units/day. Old batch (10 units) expires in 3 days, new batch (10) in 20 days.
    The old batch can only sell 6 before it expires -> 4 wasted.
    The new batch starts selling after the old one: 2 x 20 - 10 = 30 >= 10 -> none wasted."""
    batches = pd.DataFrame({
        "store_id": ["S1", "S1"], "sku_id": ["A", "A"], "batch_id": ["b1", "b2"],
        "receipt_date": ["2026-01-01", "2026-01-10"], "expiry_date": ["2026-01-23", "2026-02-09"],
        "age_days": [19, 10], "days_to_expiry": [3, 20], "units_on_hand": [10, 10],
    })
    rates = pd.DataFrame({"store_id": ["S1"], "sku_id": ["A"], "daily_rate": [2.0]})
    out = project_expiry(batches, rates).iloc[0]
    assert out["units_expiring"] == 4
    assert out["oldest_batch_age_days"] == 19
    assert out["avg_stock_age_days"] == pytest.approx(14.5)


def test_expiry_beyond_horizon_is_ignored():
    batches = pd.DataFrame({
        "store_id": ["S1"], "sku_id": ["A"], "batch_id": ["b1"], "receipt_date": ["2026-01-01"],
        "expiry_date": ["2026-12-01"], "age_days": [5], "days_to_expiry": [300], "units_on_hand": [50],
    })
    rates = pd.DataFrame({"store_id": ["S1"], "sku_id": ["A"], "daily_rate": [0.0]})
    assert project_expiry(batches, rates, horizon_days=91).iloc[0]["units_expiring"] == 0


# ---------------------------------------------------------------------------
# SQL tests on a small generated database
# ---------------------------------------------------------------------------
@pytest.fixture(scope="module")
def small_db(tmp_path_factory):
    tables = generate_dataset(seed=11, start_date="2026-01-01", end_date="2026-06-30", n_products=24)
    path = tmp_path_factory.mktemp("db") / "small.db"
    build_database(tables, db_path=path)
    return path


def test_fifo_batch_query_matches_snapshot(small_db):
    """Rebuilding the batches on hand with SQL gives exactly the simulator's own snapshot."""
    with sqlite3.connect(small_db) as conn:
        rebuilt = pd.read_sql(config.BATCHES_AS_OF_SQL.read_text(), conn, params={"as_of": "2026-06-30"})
        snapshot = pd.read_sql("SELECT batch_id, units_on_hand FROM batch_stock_snapshot", conn)
    merged = rebuilt.merge(snapshot, on="batch_id", how="outer", suffixes=("_sql", "_sim"))
    assert len(merged) == len(snapshot) == len(rebuilt)
    assert (merged["units_on_hand_sql"] == merged["units_on_hand_sim"]).all()


def test_one_row_per_store_and_sku(small_db):
    with sqlite3.connect(small_db) as conn:
        risk = assess_risk(conn)
    assert not risk.duplicated(["store_id", "sku_id"]).any()
    assert len(risk) == 3 * 24
    flagged = risk[risk["flags"] != ""]
    assert (flagged["reason"] != "").all()


def test_no_look_ahead(small_db, tmp_path):
    """An as-of check must give the same answer if the future is deleted from the database."""
    as_of = "2026-04-30"
    with sqlite3.connect(small_db) as conn:
        before = assess_risk(conn, as_of)
        trimmed = tmp_path / "trimmed.db"
        conn.backup(sqlite3.connect(trimmed))
    with sqlite3.connect(trimmed) as conn:
        conn.execute("PRAGMA foreign_keys = OFF")
        for table, column in [("daily_sales", "sale_date"), ("daily_stock", "stock_date"),
                              ("stock_receipts", "receipt_date"), ("stock_writeoffs", "writeoff_date"),
                              ("purchase_orders", "order_date")]:
            conn.execute(f"DELETE FROM {table} WHERE {column} > ?", (as_of,))
        after = assess_risk(conn, as_of)
    pd.testing.assert_frame_equal(before, after)


# ---------------------------------------------------------------------------
# Quality guards on the full sample data (the same data as run_pipeline.py)
# ---------------------------------------------------------------------------
@pytest.fixture(scope="module")
def full_db(tmp_path_factory):
    path = tmp_path_factory.mktemp("db") / "full.db"
    build_database(generate_dataset(), db_path=path)
    return path


def test_flags_catch_the_planted_problems(full_db):
    with sqlite3.connect(full_db) as conn:
        card = answer_key_scorecard(flags_by_sku(assess_risk(conn), conn)).set_index("check")
    assert (card["recall_pct"] >= 80).all()
    assert (card["precision_pct"] >= 80).all()
    assert card.loc["ANY_WARNING", "false_alarms"] == 0   # no healthy SKU flagged as a product problem


def test_backtest_flags_mostly_come_true(full_db):
    with sqlite3.connect(full_db) as conn:
        card, _ = backtest(conn)
    card = card.set_index("flag")
    assert card.loc["EXPIRY_RISK", "precision_pct"] >= 70
    assert card.loc["DEAD_STOCK", "precision_pct"] >= 90
