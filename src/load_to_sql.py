"""
Load the generated tables into a SQLite database.

Steps:
1. Create (or re-create) the database from sql/schema.sql, so every table has
   proper data types, primary keys, foreign keys and CHECK rules.
2. Insert each table, parents first (stores, products) then facts.
3. Run quick checks: row counts and foreign-key integrity.

Run on its own (reads the CSV files in data/raw/):
    python -m src.load_to_sql
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pandas as pd

from src import config

# Parents before children, so foreign keys are always satisfied.
LOAD_ORDER = [
    "stores",
    "products",
    "product_profiles",
    "promotions",
    "purchase_orders",
    "stock_receipts",
    "daily_sales",
    "daily_stock",
    "stock_writeoffs",
    "batch_stock_snapshot",
]


def create_schema(conn: sqlite3.Connection, schema_path: Path = config.SCHEMA_PATH) -> None:
    """Drop and re-create all tables from the schema file."""
    conn.executescript(schema_path.read_text())


def load_tables(conn: sqlite3.Connection, tables: dict[str, pd.DataFrame]) -> None:
    """Append each DataFrame into its (already created) table."""
    for name in LOAD_ORDER:
        tables[name].to_sql(name, conn, if_exists="append", index=False, chunksize=10_000)
    conn.commit()


def check_database(conn: sqlite3.Connection) -> dict[str, int]:
    """Return row counts and fail loudly if any foreign key is broken."""
    broken = conn.execute("PRAGMA foreign_key_check").fetchall()
    if broken:
        raise ValueError(f"{len(broken)} rows break foreign key rules, e.g. {broken[:3]}")
    return {name: conn.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0] for name in LOAD_ORDER}


def build_database(tables: dict[str, pd.DataFrame],
                   db_path: Path = config.DATABASE_PATH) -> dict[str, int]:
    """Create a fresh database file, load every table and return row counts."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        create_schema(conn)
        load_tables(conn, tables)
        return check_database(conn)


def read_csvs(folder: Path = config.RAW_DATA_DIR) -> dict[str, pd.DataFrame]:
    """Read data/raw/<table>.csv for every table."""
    return {name: pd.read_csv(folder / f"{name}.csv") for name in LOAD_ORDER}


if __name__ == "__main__":
    counts = build_database(read_csvs())
    for table_name, n in counts.items():
        print(f"{table_name:<22}{n:>9,} rows")
    print(f"\nDatabase written to {config.DATABASE_PATH}")
