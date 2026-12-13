"""
One command to build everything:

    python run_pipeline.py

Step 1 (built): generate sample data -> save CSVs -> load into SQLite.
Step 2 (next):  analyse the database in Python and flag at-risk SKUs.
Step 3 (next):  export a formatted Excel early-warning report.
"""

import time

from src import config
from src.generate_data import generate_dataset, save_csvs
from src.load_to_sql import build_database


def main() -> None:
    started = time.time()

    print("1/2  Generating sample retail data ...")
    tables = generate_dataset()
    save_csvs(tables)
    print(f"     CSV files saved to {config.RAW_DATA_DIR.relative_to(config.PROJECT_ROOT)}/")

    print("2/2  Loading into SQLite ...")
    counts = build_database(tables)
    print(f"     Database saved to {config.DATABASE_PATH.relative_to(config.PROJECT_ROOT)}\n")

    for table_name, n in counts.items():
        print(f"     {table_name:<22}{n:>9,} rows")
    print(f"\nDone in {time.time() - started:.1f}s")


if __name__ == "__main__":
    main()
