"""
Tests for the Excel report (step 3).

They build the report from a small simulated dataset and check that:
  * every sheet is there, and each one lists exactly the lines it should
  * the Summary formulas point at the full data range (none cut short)
  * the risk_assessment table read back from SQL gives the same report

Run with:  pytest
"""

import sqlite3

import pandas as pd
import pytest
from openpyxl import load_workbook

from src.analyse_risk import FLAGS, assess_risk, save_results
from src.build_report import DATA_SHEET, FLAG_SHEETS, build_report, load_inputs
from src.generate_data import generate_dataset
from src.load_to_sql import build_database

# Evaluation tables in the shape evaluate_flags.py writes them (contents don't matter here).
EVALUATION = {
    "answer_key_scorecard": pd.DataFrame([{
        "check": "DEAD_STOCK", "should_catch": "demand_drop", "skus_to_find": 2, "caught": 2,
        "recall_pct": 100.0, "skus_flagged": 2, "false_alarms": 0, "precision_pct": 100.0}]),
    "backtest_scorecard": pd.DataFrame([{
        "flag": "EXPIRY_RISK", "what_counts_as_right": "written off", "lines_flagged": 4,
        "flag_came_true": 3, "precision_pct": 75.0, "lines_where_it_happened": 5, "recall_pct": 60.0}]),
    "stockout_buffer_sweep": pd.DataFrame({
        "buffer_days": [0, 2], "lines_flagged": [3, 6], "came_true": [2, 3],
        "precision_pct": [66.7, 50.0], "recall_pct": [20.0, 30.0]}),
}


@pytest.fixture(scope="module")
def risk_and_db(tmp_path_factory):
    tables = generate_dataset(seed=11, start_date="2026-01-01", end_date="2026-06-30", n_products=24)
    folder = tmp_path_factory.mktemp("report")
    db = folder / "small.db"
    build_database(tables, db_path=db)
    with sqlite3.connect(db) as conn:
        risk = assess_risk(conn)
        save_results(risk, conn, csv_folder=folder)
    for name, frame in EVALUATION.items():
        frame.to_csv(folder / f"{name}.csv", index=False)
    return risk, db, folder


@pytest.fixture(scope="module")
def workbook(risk_and_db):
    risk, _, folder = risk_and_db
    path = build_report(risk, EVALUATION, path=folder / "report.xlsx")
    return load_workbook(path), risk


def data_rows(ws, header_row: int) -> int:
    """Count filled rows under a table header (column B is always filled)."""
    n = 0
    while ws.cell(row=header_row + 1 + n, column=2).value is not None:
        n += 1
    return n


def test_all_sheets_present(workbook):
    wb, _ = workbook
    expected = ["Summary", "Action List", *[FLAG_SHEETS[f][0] for f in FLAGS],
                "Flag Accuracy", DATA_SHEET, "How It Works"]
    assert wb.sheetnames == expected


def test_action_list_has_every_flagged_line_worst_first(workbook):
    wb, risk = workbook
    ws = wb["Action List"]
    flagged = risk[risk["risk_level"] != "OK"]
    assert data_rows(ws, 4) == len(flagged)
    levels = [ws.cell(row=5 + i, column=1).value for i in range(len(flagged))]
    order = {"High": 0, "Medium": 1}
    assert levels == sorted(levels, key=order.get)
    assert "OK" not in levels


@pytest.mark.parametrize("flag", list(FLAGS))
def test_each_flag_sheet_lists_exactly_its_lines(workbook, flag):
    wb, risk = workbook
    ws = wb[FLAG_SHEETS[flag][0]]
    expected = int(risk[flag].sum())
    assert f"({expected} lines)" in ws["A1"].value
    assert (data_rows(ws, 6) if expected else 0) == expected


def test_all_lines_sheet_holds_every_row(workbook):
    wb, risk = workbook
    assert wb[DATA_SHEET].max_row == len(risk) + 1


def test_summary_formulas_cover_the_whole_data_range(workbook):
    wb, risk = workbook
    last_row = len(risk) + 1
    formulas = [c.value for row in wb["Summary"].iter_rows() for c in row
                if isinstance(c.value, str) and c.value.startswith("=")]
    assert len(formulas) > 20
    for f in formulas:
        assert f"'{DATA_SHEET}'!" in f
        assert f"${last_row}" in f, f"range cut short in {f}"


def test_report_from_database_matches_report_from_memory(risk_and_db, tmp_path):
    """Reading risk_assessment back from SQL (as `python -m src.build_report` does) gives the same data."""
    risk, db, folder = risk_and_db
    with sqlite3.connect(db) as conn:
        from_db, evaluation = load_inputs(conn, csv_folder=folder)
    wb_mem = load_workbook(build_report(risk, EVALUATION, path=tmp_path / "a.xlsx"))[DATA_SHEET]
    wb_db = load_workbook(build_report(from_db, evaluation, path=tmp_path / "b.xlsx"))[DATA_SHEET]
    assert [[c.value for c in r] for r in wb_mem.iter_rows()] == [[c.value for c in r] for r in wb_db.iter_rows()]
