"""
Step 3: the Excel early-warning report.

Turns the risk analysis into a workbook a store manager or buyer can act on:

    Summary         headline numbers, breakdowns by flag / category / store, two charts
    Action List     every flagged line, worst first, with the reason and what to do
    6 flag sheets   one per flag, showing only the columns that matter for that problem
    Flag Accuracy   how far the flags can be trusted (answer key + back-test)
    All Lines       every store x SKU line with every metric: the data behind the report
    How It Works    the rules and thresholds, in plain English

The Summary numbers are live Excel formulas (COUNTIFS / SUMIFS) over the
All Lines sheet, not numbers pasted in from Python, so anyone can click a cell
and see how it was worked out.

Run on its own (after run_pipeline.py has built the database):
    python -m src.build_report
"""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
from openpyxl import Workbook
from openpyxl.chart import BarChart, LineChart, Reference
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from src import config
from src.analyse_risk import FLAGS

RULES = config.RISK_RULES

# ---------------------------------------------------------------------------
# Look and feel
# ---------------------------------------------------------------------------
FONT = "Arial"
NAVY = "1F3864"
GREY = "F2F2F2"
LEVEL_FILLS = {"High": "F8CBAD", "Medium": "FFE699", "OK": "C6EFCE"}
MONEY = '£#,##0;-£#,##0;"-"'
MONEY_2DP = "£#,##0.00"
WHOLE = '#,##0;-#,##0;"-"'
ONE_DP = "#,##0.0"
PCT = "0%"

TITLE = Font(name=FONT, size=16, bold=True, color=NAVY)
SUBTITLE = Font(name=FONT, size=10, italic=True, color="595959")
SECTION = Font(name=FONT, size=12, bold=True, color=NAVY)
HEADER = Font(name=FONT, size=10, bold=True, color="FFFFFF")
HEADER_FILL = PatternFill("solid", fgColor=NAVY)
BODY = Font(name=FONT, size=10)
BOLD = Font(name=FONT, size=10, bold=True)
KPI_LABEL = Font(name=FONT, size=9, color="595959")
KPI_VALUE = Font(name=FONT, size=18, bold=True, color=NAVY)
THIN = Side(style="thin", color="BFBFBF")
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
WRAP = Alignment(wrap_text=True, vertical="top")

# Plain-English rule for each flag, built from the thresholds in config.
FLAG_RULES = {
    "DEAD_STOCK": (f"Stock on hand, and no sale for {RULES['dead_no_sale_days']}+ days or more than "
                   f"{RULES['dead_cover_days']} days of cover. Money at risk = the whole stock value at cost."),
    "EXPIRY_RISK": (f"Units projected to pass their expiry date unsold within {RULES['expiry_horizon_days']} days "
                    f"(oldest stock sells first), and at least {RULES['expiry_min_share']:.0%} of the stock. "
                    "Money at risk = those units at cost."),
    "STOCKOUT_RISK": (f"Stock runs out before the next delivery arrives, plus a {RULES['stockout_buffer_days']}-day "
                      "safety margin. Money at risk = margin lost while the shelf is empty."),
    "OVERSTOCK": (f"More than {RULES['overstock_cover_days']} days of cover (and not already dead stock). "
                  "Money at risk = value of the stock beyond that limit."),
    "DECLINING": (f"Sales in the last 26 weeks below {RULES['decline_ratio']:.0%} of the 26 weeks before "
                  "(needs 13+ weeks of earlier history). An early warning: no money value."),
    "SLOW_MOVER": (f"Fewer than {RULES['slow_units_per_week']} units a week in the store (13-week average), "
                   "on sale for 13+ weeks. A range review prompt: no money value."),
}

# Friendly column headings: (source column, heading, number format, width)
COLUMNS = {
    "risk_level": ("Risk level", None, 10),
    "store_id": ("Store", None, 7),
    "store_name": ("Store name", None, 22),
    "sku_id": ("SKU", None, 10),
    "product_name": ("Product", None, 34),
    "category": ("Category", None, 14),
    "primary_issue": ("Main issue", None, 15),
    "flags": ("All flags", None, 30),
    "value_at_risk": ("Money at risk (£)", MONEY, 13),
    "units_on_hand": ("Units on hand", WHOLE, 10),
    "stock_value": ("Stock value (£)", MONEY, 12),
    "daily_rate": ("Sales a day (4 wks)", "0.00", 11),
    "units_per_week_13w": ("Sales a week (13 wks)", ONE_DP, 11),
    "days_of_cover": ("Days of cover", "#,##0", 10),
    "sell_through_13w": ("Sell-through (13 wks)", PCT, 11),
    "trend_26w": ("Trend (26 wks vs prior)", PCT, 12),
    "days_since_last_sale": ("Days since last sale", WHOLE, 10),
    "avg_stock_age_days": ("Avg stock age (days)", WHOLE, 10),
    "units_expiring": ("Units expiring unsold", WHOLE, 10),
    "next_expiry_date": ("Next expiry", None, 11),
    "shelf_life_days": ("Shelf life (days)", WHOLE, 9),
    "stockout_days_28d": ("Days out of stock (4 wks)", WHOLE, 11),
    "units_on_order": ("Units on order", WHOLE, 9),
    "days_to_next_delivery": ("Days to next delivery", WHOLE, 10),
    "lead_time_days": ("Lead time (days)", WHOLE, 9),
    "case_size": ("Case size", WHOLE, 7),
    "reason": ("Why it was flagged", None, 60),
    "recommended_action": ("What to do", None, 40),
}

ACTION_LIST_COLUMNS = ["risk_level", "store_id", "sku_id", "product_name", "category", "primary_issue",
                       "flags", "value_at_risk", "units_on_hand", "stock_value", "days_of_cover",
                       "reason", "recommended_action"]

# Per-flag sheets: sheet name, the columns that tell that story, how to sort.
FLAG_SHEETS = {
    "DEAD_STOCK": ("Dead Stock",
                   ["units_on_hand", "stock_value", "days_since_last_sale", "days_of_cover",
                    "avg_stock_age_days", "value_at_risk"],
                   ("value_at_risk", False)),
    "EXPIRY_RISK": ("Expiry Risk",
                    ["units_on_hand", "units_expiring", "next_expiry_date", "shelf_life_days",
                     "daily_rate", "value_at_risk"],
                    ("next_expiry_date", True)),
    "STOCKOUT_RISK": ("Stockout Risk",
                      ["units_on_hand", "daily_rate", "days_of_cover", "days_to_next_delivery",
                       "units_on_order", "lead_time_days", "stockout_days_28d", "value_at_risk"],
                      ("days_of_cover", True)),
    "OVERSTOCK": ("Overstock",
                  ["units_on_hand", "daily_rate", "days_of_cover", "stock_value", "value_at_risk"],
                  ("value_at_risk", False)),
    "DECLINING": ("Declining",
                  ["trend_26w", "units_per_week_13w", "units_on_hand", "units_on_order", "days_of_cover"],
                  ("trend_26w", True)),
    "SLOW_MOVER": ("Slow Movers",
                   ["units_per_week_13w", "case_size", "sell_through_13w", "days_of_cover", "stock_value"],
                   ("units_per_week_13w", True)),
}
ID_COLUMNS = ["store_id", "sku_id", "product_name", "category"]

DATA_SHEET = "All Lines"


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def _cell_value(value):
    """Convert pandas/numpy values to something openpyxl can write."""
    if value is None or (isinstance(value, float) and (np.isnan(value) or np.isinf(value))):
        return None
    if isinstance(value, np.generic):
        return value.item()
    return value


def write_table(ws: Worksheet, df: pd.DataFrame, top: int, left: int = 1,
                formats: dict | None = None, widths: dict | None = None,
                headings: dict | None = None, wrap: tuple = ()) -> tuple[int, int]:
    """Write a header row and data rows with borders. Returns (first data row, last row)."""
    formats, widths, headings = formats or {}, widths or {}, headings or {}
    for j, col in enumerate(df.columns):
        c = ws.cell(row=top, column=left + j, value=headings.get(col, col))
        c.font, c.fill, c.border = HEADER, HEADER_FILL, BOX
        c.alignment = Alignment(wrap_text=True, vertical="center", horizontal="center")
        if col in widths:
            ws.column_dimensions[get_column_letter(left + j)].width = widths[col]
    for i, row in enumerate(df.itertuples(index=False), start=1):
        for j, (col, value) in enumerate(zip(df.columns, row)):
            c = ws.cell(row=top + i, column=left + j, value=_cell_value(value))
            c.font, c.border = BODY, BOX
            if col in formats:
                c.number_format = formats[col]
            if col in wrap:
                c.alignment = WRAP
            else:
                c.alignment = Alignment(vertical="top")
    return top + 1, top + len(df)


def friendly_table(ws: Worksheet, df: pd.DataFrame, columns: list[str], top: int,
                   wrap: tuple = ("reason", "recommended_action", "flags", "product_name")) -> tuple[int, int]:
    """Write a slice of the risk table using the friendly headings in COLUMNS."""
    sub = df[columns]
    return write_table(ws, sub, top,
                       formats={c: COLUMNS[c][1] for c in columns if COLUMNS[c][1]},
                       widths={c: COLUMNS[c][2] for c in columns},
                       headings={c: COLUMNS[c][0] for c in columns},
                       wrap=wrap)


def colour_risk_levels(ws: Worksheet, cell_range: str) -> None:
    """Red / amber / green fill on a column of risk levels (updates if the text changes)."""
    for level, colour in LEVEL_FILLS.items():
        ws.conditional_formatting.add(cell_range, CellIsRule(
            operator="equal", formula=[f'"{level}"'], fill=PatternFill("solid", fgColor=colour)))


def sheet_title(ws: Worksheet, title: str, subtitle: str) -> None:
    ws["A1"], ws["A2"] = title, subtitle
    ws["A1"].font, ws["A2"].font = TITLE, SUBTITLE
    ws.sheet_view.showGridLines = False


def tidy_chart(chart) -> None:
    """Settings that stop Excel drawing titles over the plot or hiding the axes."""
    chart.roundedCorners = False
    if chart.legend is not None:
        chart.legend.overlay = False
    if hasattr(chart, "x_axis"):
        chart.x_axis.delete = False
        chart.y_axis.delete = False


# ---------------------------------------------------------------------------
# Sheets
# ---------------------------------------------------------------------------
def add_data_sheet(wb: Workbook, risk: pd.DataFrame) -> dict[str, str]:
    """All Lines: the full risk table. Returns column name -> absolute range for formulas."""
    ws = wb.create_sheet(DATA_SHEET)
    formats = {c: f for c, (_, f, _) in COLUMNS.items() if f}
    formats.update(unit_cost=MONEY_2DP, unit_price=MONEY_2DP)
    first, last = write_table(ws, risk, top=1, formats=formats,
                              widths={c: max(10, min(len(c) + 2, 28)) for c in risk.columns})
    ws.freeze_panes = "F2"
    ws.auto_filter.ref = f"A1:{get_column_letter(risk.shape[1])}{last}"
    level_col = get_column_letter(risk.columns.get_loc("risk_level") + 1)
    colour_risk_levels(ws, f"{level_col}{first}:{level_col}{last}")
    return {col: f"'{DATA_SHEET}'!${get_column_letter(j + 1)}${first}:${get_column_letter(j + 1)}${last}"
            for j, col in enumerate(risk.columns)}


def add_summary(ws: Worksheet, risk: pd.DataFrame, rng: dict[str, str]) -> None:
    as_of = pd.to_datetime(risk["as_of_date"].iloc[0])
    sheet_title(ws, "Inventory Risk Early Warning Report",
                f"Stock position as of {as_of:%d %b %Y}  ·  {risk['store_id'].nunique()} stores  ·  "
                f"{risk['sku_id'].nunique()} SKUs  ·  generated {date.today():%d %b %Y}  ·  "
                "all figures in £ at cost price")

    # --- KPI tiles: live formulas over the All Lines sheet -----------------
    flagged = f'"<>OK"'
    kpis = [
        ("Lines checked\n(store × SKU)", f"=ROWS({rng['sku_id']})", WHOLE),
        ("High risk lines", f'=COUNTIF({rng["risk_level"]},"High")', WHOLE),
        ("Medium risk lines", f'=COUNTIF({rng["risk_level"]},"Medium")', WHOLE),
        ("Money at risk", f"=SUM({rng['value_at_risk']})", MONEY),
        ("Dead stock value", f"=SUMIFS({rng['stock_value']},{rng['DEAD_STOCK']},TRUE)", MONEY),
        ("Stock value on\nflagged lines", f"=SUMIFS({rng['stock_value']},{rng['risk_level']},{flagged})", MONEY),
    ]
    for j, (label, formula, fmt) in enumerate(kpis):
        col = 1 + 2 * j
        ws.merge_cells(start_row=4, start_column=col, end_row=4, end_column=col + 1)
        ws.merge_cells(start_row=5, start_column=col, end_row=5, end_column=col + 1)
        lab, val = ws.cell(row=4, column=col, value=label), ws.cell(row=5, column=col, value=formula)
        lab.font, val.font, val.number_format = KPI_LABEL, KPI_VALUE, fmt
        lab.alignment = Alignment(horizontal="center", vertical="bottom", wrap_text=True)
        val.alignment = Alignment(horizontal="center", vertical="center")
        for r in (4, 5):
            for c in (col, col + 1):
                ws.cell(row=r, column=c).fill = PatternFill("solid", fgColor=GREY)
    ws.row_dimensions[4].height, ws.row_dimensions[5].height = 28, 30
    for j in range(1, 13):
        ws.column_dimensions[get_column_letter(j)].width = 12
    ws.column_dimensions["A"].width = 16
    ws.column_dimensions["G"].width = 22

    # --- By flag ------------------------------------------------------------
    row = 7
    ws.cell(row=row, column=1, value="By flag").font = SECTION
    ws.cell(row=row + 1, column=1,
            value="A line can carry several flags. Money is counted once, under its main issue "
                  "(the most serious flag), so the column adds up to the total above.").font = SUBTITLE
    top = row + 2
    by_flag = pd.DataFrame({"Flag": list(FLAGS), "Lines flagged": "", "Main issue on": "",
                            "Money at risk (£)": "", "What to do": list(FLAGS.values())})
    first, last = write_table(ws, by_flag, top, formats={"Lines flagged": WHOLE, "Main issue on": WHOLE,
                                                         "Money at risk (£)": MONEY},
                              wrap=("What to do",))
    for i, flag in enumerate(FLAGS):
        r = first + i
        ws.cell(row=r, column=2, value=f"=COUNTIF({rng[flag]},TRUE)")
        ws.cell(row=r, column=3, value=f'=COUNTIF({rng["primary_issue"]},A{r})')
        ws.cell(row=r, column=4, value=f'=SUMIFS({rng["value_at_risk"]},{rng["primary_issue"]},A{r})')
        ws.merge_cells(start_row=r, start_column=5, end_row=r, end_column=12)
    ws.merge_cells(start_row=top, start_column=5, end_row=top, end_column=12)
    ws.row_dimensions[top].height = 30
    flag_rows = (first, last)

    # --- By category and by store -------------------------------------------
    def breakdown(title: str, key: str, values: list, top_row: int, left: int) -> tuple[int, int]:
        ws.cell(row=top_row, column=left, value=title).font = SECTION
        table = pd.DataFrame({title.removeprefix("By ").title(): values, "Lines": "", "High": "",
                              "Medium": "", "Money at risk (£)": ""})
        f, l = write_table(ws, table, top_row + 1, left=left,
                           formats={c: WHOLE for c in ["Lines", "High", "Medium"]} | {"Money at risk (£)": MONEY})
        ws.row_dimensions[top_row + 1].height = 30
        k = get_column_letter(left)
        for r in range(f, l + 1):
            ws.cell(row=r, column=left + 1, value=f"=COUNTIF({rng[key]},{k}{r})")
            ws.cell(row=r, column=left + 2, value=f'=COUNTIFS({rng[key]},{k}{r},{rng["risk_level"]},"High")')
            ws.cell(row=r, column=left + 3, value=f'=COUNTIFS({rng[key]},{k}{r},{rng["risk_level"]},"Medium")')
            ws.cell(row=r, column=left + 4, value=f"=SUMIFS({rng['value_at_risk']},{rng[key]},{k}{r})")
        return f, l

    row = last + 2
    categories = (risk.groupby("category")["value_at_risk"].sum().sort_values(ascending=False).index.tolist())
    cat_rows = breakdown("By category", "category", categories, row, 1)
    stores = risk[["store_id", "store_name"]].drop_duplicates().sort_values("store_id")
    store_labels = stores["store_name"].tolist()
    breakdown("By store", "store_name", store_labels, row, 7)

    # --- Top 10 lines -------------------------------------------------------
    row = cat_rows[1] + 2
    ws.cell(row=row, column=1, value="Top 10 lines by money at risk").font = SECTION
    ws.cell(row=row + 1, column=1, value="Full list with reasons on the Action List sheet.").font = SUBTITLE
    top10 = risk.nlargest(10, "value_at_risk")
    # (first column, last column) for each field: the product name gets four columns.
    layout = {"risk_level": (1, 1), "store_id": (2, 2), "product_name": (3, 6),
              "primary_issue": (7, 8), "value_at_risk": (9, 10)}
    t_first = row + 3
    t_last = t_first + len(top10) - 1
    for r, values in enumerate([None, *top10.itertuples(index=False)], start=row + 2):
        for col, (c1, c2) in layout.items():
            if c2 > c1:
                ws.merge_cells(start_row=r, start_column=c1, end_row=r, end_column=c2)
            for c in range(c1, c2 + 1):
                ws.cell(row=r, column=c).border = BOX
            cell = ws.cell(row=r, column=c1)
            if values is None:
                cell.value, cell.font, cell.fill = COLUMNS[col][0], HEADER, HEADER_FILL
                cell.alignment = Alignment(horizontal="center")
            else:
                cell.value, cell.font = _cell_value(getattr(values, col)), BODY
                if col == "value_at_risk":
                    cell.number_format = MONEY
    colour_risk_levels(ws, f"A{t_first}:A{t_last}")

    # --- Charts -------------------------------------------------------------
    cat_chart = BarChart()
    cat_chart.type = "bar"
    cat_chart.title = "Money at risk by category (£)"
    cat_chart.add_data(Reference(ws, min_col=5, min_row=cat_rows[0] - 1, max_row=cat_rows[1]), titles_from_data=True)
    cat_chart.set_categories(Reference(ws, min_col=1, min_row=cat_rows[0], max_row=cat_rows[1]))
    cat_chart.x_axis.scaling.orientation = "maxMin"     # biggest at the top
    cat_chart.y_axis.numFmt = "£#,##0"
    cat_chart.y_axis.majorGridlines = None
    cat_chart.legend = None
    cat_chart.height, cat_chart.width = 8, 14
    tidy_chart(cat_chart)
    ws.add_chart(cat_chart, "M3")

    flag_chart = BarChart()
    flag_chart.type = "bar"
    flag_chart.title = "Lines per flag"
    flag_chart.add_data(Reference(ws, min_col=2, min_row=flag_rows[0] - 1, max_row=flag_rows[1]), titles_from_data=True)
    flag_chart.set_categories(Reference(ws, min_col=1, min_row=flag_rows[0], max_row=flag_rows[1]))
    flag_chart.x_axis.scaling.orientation = "maxMin"
    flag_chart.y_axis.majorGridlines = None
    flag_chart.y_axis.numFmt = "0"
    flag_chart.legend = None
    flag_chart.height, flag_chart.width = 8, 14
    tidy_chart(flag_chart)
    ws.add_chart(flag_chart, "M20")
    for chart in (cat_chart, flag_chart):
        chart.series[0].graphicalProperties.solidFill = NAVY
        chart.series[0].graphicalProperties.line.solidFill = NAVY


def add_action_list(ws: Worksheet, risk: pd.DataFrame) -> None:
    flagged = risk[risk["risk_level"] != "OK"].copy()
    flagged["reason"] = flagged["reason"].str.replace("; ", "\n")   # one flag per line
    sheet_title(ws, "Action List",
                f"{len(flagged)} flagged lines, High risk first, then by money at risk. "
                "Use the filter arrows to pick a store, category or flag.")
    first, last = friendly_table(ws, flagged, ACTION_LIST_COLUMNS, top=4)
    ws.freeze_panes = "E5"
    ws.auto_filter.ref = f"A4:{get_column_letter(len(ACTION_LIST_COLUMNS))}{last}"
    colour_risk_levels(ws, f"A{first}:A{last}")
    ws.row_dimensions[4].height = 30


def add_flag_sheet(ws: Worksheet, risk: pd.DataFrame, flag: str) -> None:
    title, metrics, (sort_col, ascending) = FLAG_SHEETS[flag]
    lines = risk[risk[flag].astype(bool)].sort_values(sort_col, ascending=ascending, na_position="first")
    sheet_title(ws, f"{title}  ({len(lines)} lines)", FLAG_RULES[flag])
    ws["A3"] = f"What to do: {FLAGS[flag]}"
    ws["A3"].font = BOLD
    if lines.empty:
        ws["A5"] = "Nothing flagged today."
        ws["A5"].font = BODY
        return
    columns = ["risk_level", *ID_COLUMNS, *metrics]
    if "days_of_cover" in metrics:
        ws["A4"] = "A blank days of cover means no sales in the last 4 weeks."
        ws["A4"].font = SUBTITLE
    first, last = friendly_table(ws, lines, columns, top=6)
    ws.freeze_panes = "F7"
    ws.auto_filter.ref = f"A6:{get_column_letter(len(columns))}{last}"
    colour_risk_levels(ws, f"A{first}:A{last}")
    ws.row_dimensions[6].height = 30


def add_accuracy_sheet(ws: Worksheet, evaluation: dict[str, pd.DataFrame]) -> None:
    sheet_title(ws, "Can the flags be trusted?",
                "Two independent checks, run by src/evaluate_flags.py every time the pipeline runs.")
    row = 4

    def section(title: str, note: str, df: pd.DataFrame, headings: dict, formats: dict) -> tuple[int, int]:
        nonlocal row
        ws.cell(row=row, column=1, value=title).font = SECTION
        ws.cell(row=row + 1, column=1, value=note).font = SUBTITLE
        f, l = write_table(ws, df, row + 2, headings=headings, formats=formats, wrap=tuple(df.columns))
        ws.row_dimensions[row + 2].height = 30
        row = l + 3
        return f, l

    pct = lambda cols: {c: '0.0"%"' for c in cols}   # values are already percentages (e.g. 87.5)
    section("1. Answer key (SKU level)",
            "The simulator gave each SKU a hidden demand story. Recall = planted problems caught; "
            "precision = flags that were fair calls.",
            evaluation["answer_key_scorecard"],
            {"check": "Flag", "should_catch": "Should catch", "skus_to_find": "SKUs to find",
             "caught": "Caught", "recall_pct": "Recall", "skus_flagged": "SKUs flagged",
             "false_alarms": "False alarms", "precision_pct": "Precision"},
            pct(["recall_pct", "precision_pct"]))
    section(f"2. Back-test (flags raised on {pd.to_datetime(config.BACKTEST_AS_OF):%d %b %Y})",
            f"The check re-run using only data up to that day, then compared with the next "
            f"{config.BACKTEST_HORIZON_DAYS} days of what really happened.",
            evaluation["backtest_scorecard"],
            {"flag": "Flag", "what_counts_as_right": "Counts as right if ...", "lines_flagged": "Lines flagged",
             "flag_came_true": "Came true", "precision_pct": "Precision",
             "lines_where_it_happened": "Lines where it happened", "recall_pct": "Recall"},
            pct(["recall_pct", "precision_pct"]))
    sweep_first, sweep_last = section(
        "3. Choosing the stockout safety margin",
        "A bigger margin catches more real stockouts (recall) but raises more false alarms (precision lower). "
        f"The report uses +{RULES['stockout_buffer_days']} days.",
        evaluation["stockout_buffer_sweep"],
        {"buffer_days": "Safety margin (days)", "lines_flagged": "Lines flagged", "came_true": "Came true",
         "precision_pct": "Precision", "recall_pct": "Recall"},
        pct(["recall_pct", "precision_pct"]))
    for col, width in zip("ABCDEFGH", (16, 30, 12, 10, 10, 12, 12, 11)):
        ws.column_dimensions[col].width = width

    chart = LineChart()
    chart.title = "Stockout margin: precision vs recall"
    chart.add_data(Reference(ws, min_col=4, max_col=5, min_row=sweep_first - 1, max_row=sweep_last),
                   titles_from_data=True)
    chart.set_categories(Reference(ws, min_col=1, min_row=sweep_first, max_row=sweep_last))
    for series in chart.series:
        series.smooth = False
    chart.y_axis.numFmt = '0"%"'
    chart.x_axis.title = "Safety margin (days)"
    chart.y_axis.title = "%"
    chart.x_axis.title.overlay = False
    chart.y_axis.title.overlay = False
    chart.height, chart.width = 7.5, 14
    tidy_chart(chart)
    ws.add_chart(chart, "J4")


def add_how_it_works(ws: Worksheet) -> None:
    sheet_title(ws, "How it works",
                "Every threshold lives in RISK_RULES in src/config.py: change a number there and re-run "
                "python run_pipeline.py.")
    row = 4
    ws.cell(row=row, column=1, value="The six flags (most serious first)").font = SECTION
    flags = pd.DataFrame({"Flag": list(FLAGS), "Rule": [FLAG_RULES[f] for f in FLAGS],
                          "What to do": list(FLAGS.values())})
    _, last = write_table(ws, flags, row + 1, wrap=("Rule", "What to do"))
    row = last + 2
    ws.cell(row=row, column=1, value="Risk level").font = SECTION
    levels = pd.DataFrame({"Level": ["High", "Medium", "OK"], "Meaning": [
        f"Dead stock, or any flag with £{RULES['high_value_at_risk']:,.0f}+ at risk.",
        "Any other flag.", "No flags."]})
    f, l = write_table(ws, levels, row + 1, wrap=("Meaning",))
    colour_risk_levels(ws, f"A{f}:A{l}")
    row = l + 2
    ws.cell(row=row, column=1, value="Key measures").font = SECTION
    measures = pd.DataFrame([
        ("Sales a day (4 wks)", "Units sold per day over the last 4 weeks, counting only days the product was on sale."),
        ("Days of cover", "Units on hand ÷ sales a day: how many days today's stock will last."),
        ("Sell-through (13 wks)", "Units sold ÷ (stock 13 weeks ago + units delivered since)."),
        ("Trend (26 wks vs prior)", "Sales rate in the last 26 weeks ÷ the 26 weeks before. Below 100% = falling."),
        ("Units expiring unsold", "FIFO projection: a batch sells only after older batches have gone, so by its "
                                  "expiry it can sell at most sales a day × days left − units ahead of it."),
        ("Money at risk", "At cost price. Counted once per line, for its most serious flag."),
    ], columns=["Measure", "Meaning"])
    _, last = write_table(ws, measures, row + 1, wrap=("Meaning",))
    row = last + 2
    ws.cell(row=row, column=1, value="Thresholds in use").font = SECTION
    rules = pd.DataFrame({"Setting": list(RULES), "Value": [str(v) for v in RULES.values()]})
    write_table(ws, rules, row + 1)
    ws.column_dimensions["A"].width = 26
    ws.column_dimensions["B"].width = 80
    ws.column_dimensions["C"].width = 55


# ---------------------------------------------------------------------------
# Put it together
# ---------------------------------------------------------------------------
REPORT_PATH = config.PROJECT_ROOT / "reports" / "inventory_risk_report.xlsx"
EVALUATION_TABLES = ["answer_key_scorecard", "backtest_scorecard", "stockout_buffer_sweep"]


def load_inputs(conn: sqlite3.Connection,
                csv_folder: Path = config.PROCESSED_DATA_DIR) -> tuple[pd.DataFrame, dict[str, pd.DataFrame]]:
    """Read the risk_assessment table and the evaluation CSVs written in step 2."""
    risk = pd.read_sql("SELECT * FROM risk_assessment", conn)
    for flag in FLAGS:
        risk[flag] = risk[flag].astype(bool)
    evaluation = {name: pd.read_csv(csv_folder / f"{name}.csv") for name in EVALUATION_TABLES}
    return risk, evaluation


def build_report(risk: pd.DataFrame, evaluation: dict[str, pd.DataFrame],
                 path: Path = REPORT_PATH) -> Path:
    """Write the Excel early-warning report and return its path."""
    risk = risk.copy()
    risk["days_of_cover"] = risk["days_of_cover"].replace(np.inf, np.nan)

    wb = Workbook()
    summary = wb.active
    summary.title = "Summary"
    add_action_list(wb.create_sheet("Action List"), risk)
    for flag in FLAGS:
        add_flag_sheet(wb.create_sheet(FLAG_SHEETS[flag][0]), risk, flag)
    add_accuracy_sheet(wb.create_sheet("Flag Accuracy"), evaluation)
    ranges = add_data_sheet(wb, risk)
    add_how_it_works(wb.create_sheet("How It Works"))
    add_summary(summary, risk, ranges)

    for ws in wb.worksheets:
        ws.sheet_properties.tabColor = NAVY if ws.title in ("Summary", "Action List") else None
        ws.page_setup.orientation = "landscape"
        ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
        ws.sheet_properties.pageSetUpPr.fitToPage = True
    wb.calculation.fullCalcOnLoad = True   # Excel works out the Summary formulas on opening
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path


if __name__ == "__main__":
    with sqlite3.connect(config.DATABASE_PATH) as connection:
        report = build_report(*load_inputs(connection))
    print(f"Report saved to {report.relative_to(config.PROJECT_ROOT)}")
