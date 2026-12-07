"""
Central settings for the project.

Everything that controls the size and shape of the sample data lives here,
so the generator itself contains no "magic numbers".
"""

from pathlib import Path

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
PROJECT_ROOT = Path(__file__).resolve().parent.parent
RAW_DATA_DIR = PROJECT_ROOT / "data" / "raw"
DATABASE_PATH = PROJECT_ROOT / "database" / "inventory.db"
SCHEMA_PATH = PROJECT_ROOT / "sql" / "schema.sql"

# ---------------------------------------------------------------------------
# Simulation scope
# ---------------------------------------------------------------------------
RANDOM_SEED = 42            # same seed -> exactly the same data every run
START_DATE = "2025-12-01"   # first trading day simulated
END_DATE = "2026-11-30"     # last trading day simulated (12 months)
N_PRODUCTS = 120            # number of SKUs in the range

STORES = [
    # store_id, store_name,             region,      size,     demand factor
    ("S01", "Northgate Superstore",    "North",     "Large",  1.40),
    ("S02", "Riverside Market",        "Central",   "Medium", 1.00),
    ("S03", "Harbour Express",         "South",     "Small",  0.60),
]

# ---------------------------------------------------------------------------
# Product catalogue
# Each category has typical prices, shelf life, case sizes, supplier lead
# times and a yearly seasonality pattern (peak month + strength).
# ---------------------------------------------------------------------------
BRANDS = [
    "Nordvale", "Sunpeak", "GreenField", "Brightway",
    "Urban Pantry", "Daily Choice", "Harbour & Co", "Maple Lane",
]

CATEGORIES = {
    "Beverages": {
        "items": ["Cola 1.5L", "Orange Juice 1L", "Sparkling Water 500ml",
                  "Iced Tea 500ml", "Energy Drink 250ml", "Lemonade 1L"],
        "price": (0.80, 3.50), "shelf_life_days": (180, 365),
        "case_sizes": [6, 12, 24], "lead_time_days": (2, 5),
        "peak_month": 7, "seasonality": 0.35,
    },
    "Dairy": {
        "items": ["Whole Milk 1L", "Greek Yogurt 500g", "Cheddar 200g",
                  "Butter 250g", "Fruit Yogurt 4pk", "Single Cream 300ml"],
        "price": (0.90, 4.00), "shelf_life_days": (7, 21),
        "case_sizes": [6, 12], "lead_time_days": (1, 2),
        "peak_month": 12, "seasonality": 0.05,
    },
    "Bakery": {
        "items": ["White Bread 800g", "Croissants 4pk", "Bagels 5pk",
                  "Wholemeal Loaf 800g", "Blueberry Muffins 2pk"],
        "price": (0.90, 2.80), "shelf_life_days": (3, 7),
        "case_sizes": [6, 10], "lead_time_days": (1, 1),
        "peak_month": 12, "seasonality": 0.05,
    },
    "Snacks": {
        "items": ["Salted Crisps 150g", "Tortilla Chips 200g",
                  "Salted Peanuts 200g", "Sweet Popcorn 100g",
                  "Rice Cakes 130g", "Pretzels 175g"],
        "price": (0.90, 3.00), "shelf_life_days": (120, 270),
        "case_sizes": [12, 24], "lead_time_days": (3, 7),
        "peak_month": 6, "seasonality": 0.10,
    },
    "Confectionery": {
        "items": ["Milk Chocolate Bar 100g", "Gummy Bears 200g", "Mint Tin 50g",
                  "Chocolate Selection Box", "Caramel Bars 4pk"],
        "price": (0.60, 6.00), "shelf_life_days": (180, 365),
        "case_sizes": [12, 24, 36], "lead_time_days": (3, 10),
        "peak_month": 12, "seasonality": 0.30,
    },
    "Frozen": {
        "items": ["Vanilla Ice Cream 900ml", "Garden Peas 1kg",
                  "Fish Fingers 10pk", "Margherita Pizza", "Fruit Ice Lollies 6pk"],
        "price": (1.20, 4.50), "shelf_life_days": (180, 540),
        "case_sizes": [6, 12], "lead_time_days": (2, 5),
        "peak_month": 7, "seasonality": 0.20,
    },
    "Personal Care": {
        "items": ["Shampoo 400ml", "Toothpaste 100ml", "Shower Gel 250ml",
                  "Deodorant 150ml", "Hand Soap 300ml", "Sunscreen SPF50 200ml"],
        "price": (1.50, 8.00), "shelf_life_days": (540, 1095),
        "case_sizes": [6, 12], "lead_time_days": (5, 14),
        "peak_month": 7, "seasonality": 0.05,
    },
    "Household": {
        "items": ["Washing Up Liquid 500ml", "Laundry Pods 30pk",
                  "Kitchen Roll 4pk", "Bin Bags 20pk", "Surface Spray 750ml"],
        "price": (1.00, 9.00), "shelf_life_days": (720, 1095),
        "case_sizes": [6, 12], "lead_time_days": (5, 14),
        "peak_month": 1, "seasonality": 0.05,
    },
}

# A few items are much more seasonal than the rest of their category.
# item keyword -> (peak month, seasonality strength)
ITEM_SEASONALITY = {
    "Sunscreen": (7, 0.90),
    "Ice Cream": (7, 0.60),
    "Ice Lollies": (7, 0.80),
    "Selection Box": (12, 0.95),
    "Lemonade": (7, 0.50),
}

# Day-of-week demand pattern (Monday ... Sunday): busier at the weekend.
WEEKDAY_FACTORS = [0.90, 0.90, 0.95, 1.00, 1.15, 1.25, 0.95]

# ---------------------------------------------------------------------------
# Demand profiles: the "story" behind each SKU.
# These create the patterns the analysis step will later need to detect.
# profile -> (share of SKUs, (min, max) base daily units per store)
# ---------------------------------------------------------------------------
DEMAND_PROFILES = {
    "fast_mover":   (0.15, (15.0, 35.0)),
    "steady":       (0.40, (4.0, 12.0)),
    "slow_mover":   (0.20, (0.2, 1.5)),
    "declining":    (0.10, (4.0, 10.0)),   # demand fades over the year
    "demand_drop":  (0.08, (3.0, 8.0)),    # demand suddenly collapses (delisted / lost to competitor)
    "new_launch":   (0.07, (3.0, 10.0)),   # launched part-way through the year
}

# ---------------------------------------------------------------------------
# Replenishment (how the simulated store orders stock)
# ---------------------------------------------------------------------------
FORECAST_WINDOW_DAYS = 28        # planner forecasts from the last 4 weeks of sales
SAFETY_STOCK_DAYS = 4            # extra days of cover kept as a buffer
REVIEW_PERIOD_DAYS = 7           # order-up-to level covers about a week beyond lead time
PLANNER_BIAS_RANGE = (0.90, 1.50)  # >1 means the buyer tends to over-order this SKU
BULK_BUY_SHARE = 0.12            # share of SKUs that get one large "supplier deal" delivery
BULK_BUY_DAYS_OF_COVER = (60, 120)

# Promotions: short price cuts that lift demand
PROMOS_PER_PRODUCT = (0, 3)
PROMO_LENGTH_DAYS = (7, 14)
PROMO_DISCOUNT = (0.10, 0.30)
PROMO_ELASTICITY = 3.0           # 20% off -> +60% demand

# ---------------------------------------------------------------------------
# Step 2: risk analysis thresholds
# Every rule the early-warning system uses is a plain number here, so a
# buyer or manager can read, question and change it without touching code.
# ---------------------------------------------------------------------------
PROCESSED_DATA_DIR = PROJECT_ROOT / "data" / "processed"
RISK_METRICS_SQL = PROJECT_ROOT / "sql" / "risk_metrics.sql"
BATCHES_AS_OF_SQL = PROJECT_ROOT / "sql" / "stock_batches_as_of.sql"

RISK_RULES = {
    # Sales rate used for cover and expiry projections: the last 4 weeks.
    "rate_window_days": 28,
    # DEAD STOCK: stock on the shelf that is effectively not selling.
    "dead_no_sale_days": 28,          # no sale for 4+ weeks, or ...
    "dead_cover_days": 180,           # ... more than 6 months of stock at today's rate
    # OVERSTOCK: more stock than the business needs right now.
    "overstock_cover_days": 56,       # more than 8 weeks of cover
    # SLOW MOVER: sells too slowly to justify its shelf space and full-case orders.
    "slow_units_per_week": 14,        # fewer than 14 units a week in the store (13-week average)
    # DECLINING DEMAND: sales trending down.
    "decline_ratio": 0.60,            # last 26 weeks < 60% of the 26 weeks before
    "decline_min_history_days": 91,   # need 13+ weeks of earlier history to judge a trend
    # EXPIRY RISK: stock that will pass its expiry date before it sells (FIFO projection).
    "expiry_horizon_days": 91,        # only batches expiring in the next 13 weeks (actionable now)
    "expiry_min_units": 1,
    "expiry_min_share": 0.10,         # ... and at least 10% of the stock on hand
    # STOCKOUT RISK: the shelf empties before the next delivery arrives
    # (the open order if there is one, otherwise one supplier lead time away).
    "stockout_buffer_days": 2,        # cover < days to next delivery + a 2-day safety margin
    # Risk level: a flagged item with at least this much money at risk is "High".
    "high_value_at_risk": 100.0,
}

# The early-warning check runs "as of" a date. By default: the last day of data.
BACKTEST_AS_OF = "2026-08-31"       # an earlier date used to test flags against what happened next
BACKTEST_HORIZON_DAYS = 91
