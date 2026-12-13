"""
One command to build everything:

    python run_pipeline.py

Step 1 (built): generate sample data -> save CSVs -> load into SQLite.
Step 2 (built): analyse the database and flag at-risk store x SKU lines,
                then measure how good the flags are.
Step 3 (built): export a formatted Excel early-warning report.
"""

import sqlite3
import time

from src import config
from src.analyse_risk import assess_risk, print_summary, save_results
from src.build_report import build_report
from src.evaluate_flags import evaluate, print_evaluation
from src.generate_data import generate_dataset, save_csvs
from src.load_to_sql import build_database


def main() -> None:
    started = time.time()

    print("1/5  Generating sample retail data ...")
    tables = generate_dataset()
    save_csvs(tables)
    print(f"     CSV files saved to {config.RAW_DATA_DIR.relative_to(config.PROJECT_ROOT)}/")

    print("2/5  Loading into SQLite ...")
    counts = build_database(tables)
    print(f"     Database saved to {config.DATABASE_PATH.relative_to(config.PROJECT_ROOT)}")
    for table_name, n in counts.items():
        print(f"     {table_name:<22}{n:>9,} rows")

    with sqlite3.connect(config.DATABASE_PATH) as conn:
        print("3/5  Flagging at-risk stock ...")
        risk = assess_risk(conn)
        save_results(risk, conn)
        print_summary(risk)

        print("4/5  Checking the flags against the answer key and a back-test ...")
        evaluation = evaluate(conn, risk)
        print_evaluation(evaluation)
        print(f"     Results saved to {config.PROCESSED_DATA_DIR.relative_to(config.PROJECT_ROOT)}/ "
              f"and the risk_assessment table")

    print("5/5  Building the Excel report ...")
    report = build_report(risk, evaluation)
    print(f"     Report saved to {report.relative_to(config.PROJECT_ROOT)}")

    print(f"Done in {time.time() - started:.1f}s")


if __name__ == "__main__":
    main()
