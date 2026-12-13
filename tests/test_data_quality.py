"""
Data quality tests: prove the generated data is internally consistent.

Run with:  pytest
"""

import sqlite3

import pandas as pd
import pytest

from src.generate_data import generate_dataset
from src.load_to_sql import build_database


@pytest.fixture(scope="module")
def tables():
    # A small dataset keeps the tests fast (a few seconds).
    return generate_dataset(seed=7, start_date="2026-01-01", end_date="2026-04-30", n_products=24)


def test_same_seed_gives_same_data():
    a = generate_dataset(seed=1, start_date="2026-01-01", end_date="2026-01-31", n_products=8)
    b = generate_dataset(seed=1, start_date="2026-01-01", end_date="2026-01-31", n_products=8)
    for name in a:
        pd.testing.assert_frame_equal(a[name], b[name])


def test_stock_never_negative(tables):
    assert (tables["daily_stock"]["closing_units"] >= 0).all()


def test_stock_reconciles(tables):
    """Yesterday's stock + received - sold - written off = today's stock."""
    keys = ["store_id", "sku_id", "date"]
    stock = tables["daily_stock"].rename(columns={"stock_date": "date"})
    received = (tables["stock_receipts"].rename(columns={"receipt_date": "date"})
                .groupby(keys)["units_received"].sum())
    sold = tables["daily_sales"].rename(columns={"sale_date": "date"}).groupby(keys)["units_sold"].sum()
    wasted = (tables["stock_writeoffs"].rename(columns={"writeoff_date": "date"})
              .groupby(keys)["units_written_off"].sum())

    df = stock.set_index(keys).join([received, sold, wasted]).fillna(0).sort_index()
    df["previous"] = df.groupby(level=["store_id", "sku_id"])["closing_units"].shift()
    df = df.dropna(subset=["previous"])  # first day has no "yesterday"
    expected = df["previous"] + df["units_received"] - df["units_sold"] - df["units_written_off"]
    assert (expected == df["closing_units"]).all()


def test_snapshot_matches_final_stock(tables):
    """Batches on hand at the end add up to the last day's stock count."""
    last_day = tables["daily_stock"]["stock_date"].max()
    final = tables["daily_stock"].query("stock_date == @last_day")["closing_units"].sum()
    assert tables["batch_stock_snapshot"]["units_on_hand"].sum() == final


def test_nothing_sold_after_expiry(tables):
    """Expired batches are written off, so none are left on the shelf."""
    snap = tables["batch_stock_snapshot"]
    assert (snap["expiry_date"] >= snap["snapshot_date"]).all()


def test_database_loads_with_valid_keys(tables, tmp_path):
    counts = build_database(tables, db_path=tmp_path / "test.db")
    for name, df in tables.items():
        assert counts[name] == len(df)
    with sqlite3.connect(tmp_path / "test.db") as conn:
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
