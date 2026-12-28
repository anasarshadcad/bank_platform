"""One-time setup data for txn, acct, risk and aml schemas (synthetic)."""
from datetime import date

# ---------- txn.gl_account: (code, name, type, parent_code) ----------
GL_ACCOUNTS = [
    ("1000", "Assets", "ASSET", None),
    ("1010", "Cash and Cash Equivalents", "ASSET", "1000"),
    ("1020", "ATM Cash", "ASSET", "1000"),
    ("1100", "Loans Receivable", "ASSET", "1000"),
    ("1110", "Personal Loans", "ASSET", "1100"),
    ("1120", "Auto Loans", "ASSET", "1100"),
    ("1130", "Mortgages", "ASSET", "1100"),
    ("1200", "Credit Card Receivables", "ASSET", "1000"),
    ("1300", "Settlement Accounts", "ASSET", "1000"),
    ("1310", "Interac Settlement", "ASSET", "1300"),
    ("1320", "Wire Settlement", "ASSET", "1300"),
    ("1330", "Card Network Settlement", "ASSET", "1300"),
    ("2000", "Liabilities", "LIABILITY", None),
    ("2100", "Customer Deposits", "LIABILITY", "2000"),
    ("2110", "Chequing Deposits", "LIABILITY", "2100"),
    ("2120", "Savings Deposits", "LIABILITY", "2100"),
    ("2130", "Registered Deposits (TFSA/RRSP)", "LIABILITY", "2100"),
    ("2200", "Suspense and Items in Transit", "LIABILITY", "2000"),
    ("2300", "Accrued Interest Payable", "LIABILITY", "2000"),
    ("3000", "Equity", "EQUITY", None),
    ("3100", "Retained Earnings", "EQUITY", "3000"),
    ("4000", "Income", "INCOME", None),
    ("4100", "Interest Income - Loans", "INCOME", "4000"),
    ("4200", "Interest Income - Cards", "INCOME", "4000"),
    ("4300", "Fee Income", "INCOME", "4000"),
    ("4310", "Account Fees", "INCOME", "4300"),
    ("4320", "Card Fees", "INCOME", "4300"),
    ("4330", "FX Income", "INCOME", "4300"),
    ("4340", "Interchange Income", "INCOME", "4300"),
    ("4350", "Late Fees and Penalties", "INCOME", "4300"),
    ("5000", "Expenses", "EXPENSE", None),
    ("5100", "Interest Expense - Deposits", "EXPENSE", "5000"),
    ("5200", "Fraud Losses", "EXPENSE", "5000"),
    ("5300", "Loan Losses and Write-offs", "EXPENSE", "5000"),
]

# ---------- txn.merchant ----------
MERCHANTS_PER_MCC = {
    "5411": 60, "5812": 80, "5814": 60, "5541": 40, "4111": 8, "4121": 15, "4511": 8,
    "7011": 15, "5311": 15, "5651": 30, "5732": 20, "5200": 15, "5999": 25, "5912": 25,
    "8011": 10, "4814": 6, "4900": 8, "7832": 8, "7995": 12, "6051": 10, "4829": 8, "5967": 12,
}  # 6011 (ATM cash) has no merchants: ATM transactions use atm_id

MERCHANT_TEMPLATES = {
    "5411": ["{w} Fresh Market", "{w} Grocers", "{w} Foods"],
    "5812": ["{w} Kitchen", "{w} Bistro", "The {w} Grill"],
    "5814": ["{w} Burger House", "{w} Coffee", "{w} Pizza"],
    "5541": ["{w} Fuel", "{w} Gas and Go"],
    "4111": ["{w} Transit"],
    "4121": ["{w} Rides", "{w} Taxi"],
    "4511": ["{w} Airlines"],
    "7011": ["{w} Hotel", "{w} Inn"],
    "5311": ["{w} Department Store"],
    "5651": ["{w} Apparel", "{w} Fashion"],
    "5732": ["{w} Electronics", "{w} Tech"],
    "5200": ["{w} Home Supply", "{w} Hardware"],
    "5999": ["{w} Goods", "{w} Trading Post"],
    "5912": ["{w} Pharmacy", "{w} Rx"],
    "8011": ["{w} Medical Clinic", "{w} Family Health"],
    "4814": ["{w} Mobile", "{w} Telecom"],
    "4900": ["{w} Hydro", "{w} Energy"],
    "7832": ["{w} Cinemas"],
    "7995": ["{w} Casino Online", "{w} Bets", "{w} Sportsbook"],
    "6051": ["{w} Crypto Exchange", "{w} Digital Assets"],
    "4829": ["{w} Money Transfer", "{w} Remit"],
    "5967": ["{w} Direct Offers", "{w} Marketing Services"],
}

BRAND_WORDS = [
    "Maple", "Northern", "Lakeview", "Pinecrest", "Harbour", "Summit", "Cedar", "Prairie",
    "Bluewater", "Granite", "Riverbend", "Timber", "Aurora", "Beacon", "Crown", "Evergreen",
    "Falcon", "Glacier", "Highland", "Ironwood", "Juniper", "Kestrel", "Lumen", "Meridian",
    "Nova", "Orchard", "Polar", "Quartz", "Ridge", "Sterling", "Tundra", "Union", "Vista",
    "Willow", "Zenith", "Birch", "Coastal", "Dominion", "Eastgate", "Frontier",
]

# ---------- acct.interest_rate_history ----------
# annual rates are stored as percent (21.0000 = 21%)
# product_code -> list of (rate_type, [(tier_min, tier_max, current_rate), ...])
RATE_PLAN = {
    "CHQ_BASIC": [("DEPOSIT", [(0, None, 0.01)]), ("OVERDRAFT", [(0, None, 21.00)])],
    "CHQ_PREMIUM": [("DEPOSIT", [(0, None, 0.25)]), ("OVERDRAFT", [(0, None, 19.00)])],
    "BUS_CHQ": [("DEPOSIT", [(0, None, 0.10)]), ("OVERDRAFT", [(0, None, 22.00)])],
    "SAV_STD": [("DEPOSIT", [(0, 4999.99, 0.50), (5000, 24999.99, 0.75), (25000, None, 1.00)])],
    "SAV_HIGH": [("DEPOSIT", [(0, 9999.99, 2.50), (10000, 49999.99, 3.00), (50000, None, 3.50)])],
    "SAV_USD": [("DEPOSIT", [(0, 9999.99, 1.00), (10000, None, 1.50)])],
    "TFSA_STD": [("DEPOSIT", [(0, 24999.99, 2.75), (25000, None, 3.25)])],
    "RRSP_STD": [("DEPOSIT", [(0, None, 2.75)])],
    "CC_STD": [("CARD_PURCHASE", [(0, None, 20.99)]), ("CARD_CASH", [(0, None, 22.99)])],
    "CC_REWARDS": [("CARD_PURCHASE", [(0, None, 20.99)]), ("CARD_CASH", [(0, None, 22.99)])],
    "LN_PERSONAL": [("LOAN", [(0, None, 9.49)])],
    "LN_AUTO": [("LOAN", [(0, None, 7.49)])],
    "MTG_FIXED": [("LOAN", [(0, None, 5.19)])],
}
# earlier period = current + delta (rates fell over time)
OLD_RATE_DELTA = {"DEPOSIT": 0.25, "LOAN": 0.50, "CARD_PURCHASE": 0, "CARD_CASH": 0, "OVERDRAFT": 0}
OLD_PERIOD = (date(2024, 1, 1), date(2025, 6, 30))
CURRENT_FROM = date(2025, 7, 1)

# ---------- risk.fraud_rule: (code, name, type, description, severity, params) ----------
FRAUD_RULES = [
    ("FR_UNUSUAL_AMOUNT", "Unusually large amount", "UNUSUAL_AMOUNT",
     "Amount far above the customer's recent average", "HIGH",
     {"multiplier_vs_avg": 5, "min_amount": 1000, "lookback_days": 90}),
    ("FR_CARD_VELOCITY", "Too many card transactions", "VELOCITY",
     "Many card transactions in a short window", "MEDIUM",
     {"max_txn": 8, "window_minutes": 10}),
    ("FR_IMPOSSIBLE_TRAVEL", "Impossible travel", "IMPOSSIBLE_TRAVEL",
     "Two card uses in distant cities faster than possible", "CRITICAL",
     {"max_speed_kmh": 900, "min_distance_km": 300}),
    ("FR_NEW_DEVICE_TRANSFER", "New device then large transfer", "NEW_DEVICE",
     "Login from a new device followed by a large transfer or wire", "HIGH",
     {"window_hours": 24, "min_amount": 2000}),
    ("FR_CARD_TESTING", "Card testing", "CARD_TESTING",
     "Several tiny purchases in a short time", "HIGH",
     {"max_amount": 5, "min_txn": 5, "window_minutes": 10}),
    ("FR_HIGH_RISK_MCC", "High-risk merchant category", "OTHER",
     "Large spend at gambling, crypto, money transfer or direct marketing merchants", "MEDIUM",
     {"mcc_codes": ["7995", "6051", "4829", "5967"], "min_amount": 500}),
    ("FR_FAILED_LOGINS", "Repeated failed logins", "VELOCITY",
     "Several failed logins in a short time", "LOW",
     {"max_failed": 5, "window_minutes": 15}),
]
FRAUD_RULES_FROM = date(2024, 1, 1)

# ---------- aml.aml_rule: (code, name, type, description, severity, threshold, lookback_days, params) ----------
AML_RULES = [
    ("AML_LARGE_CASH_24H", "Large cash in 24 hours", "LARGE_CASH",
     "Cash deposits or withdrawals of 10,000 or more within 24 hours", "HIGH",
     10000, 1, {"aggregate": True}),
    ("AML_STRUCTURING", "Structuring", "STRUCTURING",
     "Several cash deposits just under 10,000 over a few days", "HIGH",
     10000, 7, {"band_low": 8000, "band_high": 9999.99, "min_txn": 3}),
    ("AML_RAPID_MOVEMENT", "Rapid movement of funds", "RAPID_MOVEMENT",
     "Money received and sent out again almost immediately", "HIGH",
     5000, 2, {"min_out_ratio": 0.9, "window_hours": 24}),
    ("AML_HIGH_RISK_COUNTRY", "Transfer to high-risk country", "HIGH_RISK_COUNTRY",
     "Wire or transfer to a country flagged high risk", "HIGH",
     1000, 30, {"flag": "is_high_risk"}),
    ("AML_SANCTIONED_COUNTRY", "Transfer to sanctioned country", "HIGH_RISK_COUNTRY",
     "Any transfer to a sanctioned country", "CRITICAL",
     0, 30, {"flag": "is_sanctioned"}),
    ("AML_UNUSUAL_VOLUME", "Unusual activity volume", "UNUSUAL_ACTIVITY",
     "Monthly volume far above the customer's normal", "MEDIUM",
     25000, 30, {"multiplier_vs_avg": 4}),
    ("AML_DORMANT_ACTIVATION", "Dormant account suddenly active", "UNUSUAL_ACTIVITY",
     "Large activity on an account that was dormant for months", "MEDIUM",
     5000, 180, {"dormant_days": 180}),
]
AML_RULES_FROM = date(2024, 1, 1)

# ---------- aml.watchlist ----------
WATCHLIST_SIZE = 200
WATCHLIST_NAMES = ["SIM_SANCTIONS", "SIM_TERRORIST_FINANCING", "SIM_FINANCIAL_CRIME"]
WATCHLIST_RISKY_COUNTRIES = ["IR", "KP", "SY", "MM", "RU", "BY"]
WATCHLIST_OTHER_COUNTRIES = ["CN", "AE", "PK", "MX", "PH", "IN"]
ORG_WORDS = ["Trading", "Holdings", "Logistics", "Exports", "Capital"]
ORG_SUFFIX = ["LLC", "Ltd", "Co", "JSC"]