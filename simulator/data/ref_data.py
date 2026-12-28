"""Fixed reference data for the ref schema (synthetic / simulation values)."""

# (code, name, symbol)
CURRENCIES = [
    ("CAD", "Canadian Dollar", "$"),
    ("USD", "US Dollar", "$"),
    ("EUR", "Euro", "€"),
    ("GBP", "British Pound", "£"),
    ("INR", "Indian Rupee", "₹"),
    ("PKR", "Pakistani Rupee", "Rs"),
    ("CNY", "Chinese Yuan", "¥"),
    ("MXN", "Mexican Peso", "$"),
    ("AED", "UAE Dirham", None),
    ("AUD", "Australian Dollar", "$"),
]

# CAD per 1 unit of currency (approximate starting point, simulated)
FX_BASE_CAD = {
    "USD": 1.37, "EUR": 1.50, "GBP": 1.75, "INR": 0.0163, "PKR": 0.0049,
    "CNY": 0.19, "MXN": 0.075, "AED": 0.373, "AUD": 0.90,
}

# (code, iso3, name, is_high_risk, is_sanctioned)  -- simulation flags, not an official list
COUNTRIES = [
    ("CA", "CAN", "Canada", False, False),
    ("US", "USA", "United States", False, False),
    ("GB", "GBR", "United Kingdom", False, False),
    ("FR", "FRA", "France", False, False),
    ("DE", "DEU", "Germany", False, False),
    ("IN", "IND", "India", False, False),
    ("PK", "PAK", "Pakistan", False, False),
    ("CN", "CHN", "China", False, False),
    ("MX", "MEX", "Mexico", False, False),
    ("AE", "ARE", "United Arab Emirates", False, False),
    ("AU", "AUS", "Australia", False, False),
    ("PH", "PHL", "Philippines", False, False),
    ("IR", "IRN", "Iran", True, True),
    ("KP", "PRK", "North Korea", True, True),
    ("SY", "SYR", "Syria", True, True),
    ("MM", "MMR", "Myanmar", True, False),
    ("RU", "RUS", "Russia", False, True),
    ("BY", "BLR", "Belarus", False, True),
]

# (country_code, province_code, province_name)
PROVINCES = [
    ("CA", "ON", "Ontario"), ("CA", "QC", "Quebec"), ("CA", "BC", "British Columbia"),
    ("CA", "AB", "Alberta"), ("CA", "MB", "Manitoba"), ("CA", "SK", "Saskatchewan"),
    ("CA", "NS", "Nova Scotia"), ("CA", "NB", "New Brunswick"),
    ("CA", "NL", "Newfoundland and Labrador"), ("CA", "PE", "Prince Edward Island"),
    ("CA", "NT", "Northwest Territories"), ("CA", "YT", "Yukon"), ("CA", "NU", "Nunavut"),
    ("US", "NY", "New York"), ("US", "CA", "California"),
    ("US", "TX", "Texas"), ("US", "FL", "Florida"),
]

# (country_code, province_code, city_name, postal_prefix, latitude, longitude)
CITIES = [
    ("CA", "ON", "Toronto", "M5V", 43.6532, -79.3832),
    ("CA", "ON", "Mississauga", "L5B", 43.5890, -79.6441),
    ("CA", "ON", "Brampton", "L6Y", 43.7315, -79.7624),
    ("CA", "ON", "Hamilton", "L8P", 43.2557, -79.8711),
    ("CA", "ON", "Ottawa", "K1P", 45.4215, -75.6972),
    ("CA", "ON", "London", "N6A", 42.9849, -81.2453),
    ("CA", "ON", "Windsor", "N9A", 42.3149, -83.0364),
    ("CA", "ON", "Kitchener", "N2G", 43.4516, -80.4925),
    ("CA", "ON", "Markham", "L3R", 43.8561, -79.3370),
    ("CA", "ON", "Vaughan", "L4K", 43.8361, -79.4983),
    ("CA", "QC", "Montreal", "H3B", 45.5019, -73.5674),
    ("CA", "QC", "Quebec City", "G1R", 46.8139, -71.2080),
    ("CA", "QC", "Laval", "H7N", 45.6066, -73.7124),
    ("CA", "QC", "Gatineau", "J8X", 45.4765, -75.7013),
    ("CA", "BC", "Vancouver", "V6B", 49.2827, -123.1207),
    ("CA", "BC", "Surrey", "V3T", 49.1913, -122.8490),
    ("CA", "BC", "Victoria", "V8W", 48.4284, -123.3656),
    ("CA", "BC", "Kelowna", "V1Y", 49.8880, -119.4960),
    ("CA", "AB", "Calgary", "T2P", 51.0447, -114.0719),
    ("CA", "AB", "Edmonton", "T5J", 53.5461, -113.4938),
    ("CA", "AB", "Red Deer", "T4N", 52.2681, -113.8112),
    ("CA", "MB", "Winnipeg", "R3C", 49.8951, -97.1384),
    ("CA", "SK", "Regina", "S4P", 50.4452, -104.6189),
    ("CA", "SK", "Saskatoon", "S7K", 52.1332, -106.6700),
    ("CA", "NS", "Halifax", "B3J", 44.6488, -63.5752),
    ("CA", "NB", "Moncton", "E1C", 46.0878, -64.7782),
    ("CA", "NB", "Fredericton", "E3B", 45.9636, -66.6431),
    ("CA", "NL", "St. John's", "A1C", 47.5615, -52.7126),
    ("CA", "PE", "Charlottetown", "C1A", 46.2382, -63.1311),
    ("CA", "YT", "Whitehorse", "Y1A", 60.7212, -135.0568),
    ("CA", "NT", "Yellowknife", "X1A", 62.4540, -114.3718),
    ("CA", "NU", "Iqaluit", "X0A", 63.7467, -68.5170),
    ("US", "NY", "New York", None, 40.7128, -74.0060),
    ("US", "CA", "Los Angeles", None, 34.0522, -118.2437),
    ("US", "TX", "Houston", None, 29.7604, -95.3698),
    ("US", "FL", "Miami", None, 25.7617, -80.1918),
]

# (code, name, category, type, currency, default_monthly_fee, min_balance_required)
PRODUCTS = [
    ("CHQ_BASIC", "Basic Chequing", "ACCOUNT", "CHEQUING", "CAD", 4.00, 0),
    ("CHQ_PREMIUM", "Premium Chequing", "ACCOUNT", "CHEQUING", "CAD", 16.95, 3000),
    ("SAV_STD", "Standard Savings", "ACCOUNT", "SAVINGS", "CAD", 0, 0),
    ("SAV_HIGH", "High Interest Savings", "ACCOUNT", "SAVINGS", "CAD", 0, 0),
    ("SAV_USD", "US Dollar Savings", "ACCOUNT", "SAVINGS", "USD", 0, 0),
    ("TFSA_STD", "TFSA Savings", "ACCOUNT", "TFSA", "CAD", 0, 0),
    ("RRSP_STD", "RRSP Savings", "ACCOUNT", "RRSP", "CAD", 0, 0),
    ("BUS_CHQ", "Business Chequing", "ACCOUNT", "BUSINESS", "CAD", 19.95, 0),
    ("DC_STD", "Debit Card", "CARD", "DEBIT_CARD", "CAD", 0, 0),
    ("CC_STD", "Standard Credit Card", "CARD", "CREDIT_CARD", "CAD", 0, 0),
    ("CC_REWARDS", "Rewards Credit Card", "CARD", "CREDIT_CARD", "CAD", 10.00, 0),
    ("LN_PERSONAL", "Personal Loan", "LOAN", "PERSONAL_LOAN", "CAD", 0, 0),
    ("LN_AUTO", "Auto Loan", "LOAN", "AUTO_LOAN", "CAD", 0, 0),
    ("MTG_FIXED", "Fixed Rate Mortgage", "MORTGAGE", "MORTGAGE", "CAD", 0, 0),
]

# (code, name, category, direction, is_cash)
TRANSACTION_TYPES = [
    ("DEPOSIT_CASH", "Cash Deposit", "CASH", "CREDIT", True),
    ("ATM_DEPOSIT", "ATM Deposit", "CASH", "CREDIT", True),
    ("ATM_WITHDRAWAL", "ATM Withdrawal", "CASH", "DEBIT", True),
    ("SALARY_CREDIT", "Salary Credit", "TRANSFER", "CREDIT", False),
    ("ETRANSFER_OUT", "e-Transfer Sent", "TRANSFER", "DEBIT", False),
    ("ETRANSFER_IN", "e-Transfer Received", "TRANSFER", "CREDIT", False),
    ("WIRE_OUT", "Wire Sent", "TRANSFER", "DEBIT", False),
    ("WIRE_IN", "Wire Received", "TRANSFER", "CREDIT", False),
    ("INTERNAL_OUT", "Internal Transfer Out", "TRANSFER", "DEBIT", False),
    ("INTERNAL_IN", "Internal Transfer In", "TRANSFER", "CREDIT", False),
    ("LOAN_DISBURSEMENT", "Loan Disbursement", "TRANSFER", "CREDIT", False),
    ("BILL_PAYMENT", "Bill Payment", "PAYMENT", "DEBIT", False),
    ("POS_PURCHASE", "In-store Card Purchase", "PAYMENT", "DEBIT", False),
    ("ONLINE_PURCHASE", "Online Card Purchase", "PAYMENT", "DEBIT", False),
    ("CARD_PAYMENT", "Credit Card Payment", "PAYMENT", "DEBIT", False),
    ("LOAN_REPAYMENT", "Loan Repayment", "PAYMENT", "DEBIT", False),
    ("MONTHLY_FEE", "Monthly Account Fee", "FEE", "DEBIT", False),
    ("OVERDRAFT_FEE", "Overdraft Fee", "FEE", "DEBIT", False),
    ("INTEREST_CREDIT", "Interest Earned", "INTEREST", "CREDIT", False),
    ("INTEREST_CHARGE", "Interest Charged", "INTEREST", "DEBIT", False),
    ("FX_DEBIT", "FX Conversion Debit", "FX", "DEBIT", False),
    ("FX_CREDIT", "FX Conversion Credit", "FX", "CREDIT", False),
    ("REVERSAL_CREDIT", "Reversal Credit", "ADJUSTMENT", "CREDIT", False),
    ("REVERSAL_DEBIT", "Reversal Debit", "ADJUSTMENT", "DEBIT", False),
]

# (code, name, is_digital)
CHANNELS = [
    ("MOBILE", "Mobile App", True),
    ("WEB", "Online Banking", True),
    ("ATM", "ATM", False),
    ("BRANCH", "Branch", False),
    ("POS", "Point of Sale", False),
    ("PHONE", "Phone Banking", False),
]

# (mcc, description, group, is_high_risk)
MERCHANT_CATEGORIES = [
    ("5411", "Grocery Stores", "Food", False),
    ("5812", "Restaurants", "Food", False),
    ("5814", "Fast Food", "Food", False),
    ("5541", "Gas Stations", "Transport", False),
    ("4111", "Local Transit", "Transport", False),
    ("4121", "Taxi and Rideshare", "Transport", False),
    ("4511", "Airlines", "Travel", False),
    ("7011", "Hotels", "Travel", False),
    ("5311", "Department Stores", "Retail", False),
    ("5651", "Clothing Stores", "Retail", False),
    ("5732", "Electronics", "Retail", False),
    ("5200", "Home Supply", "Retail", False),
    ("5999", "Miscellaneous Retail", "Retail", False),
    ("5912", "Pharmacies", "Health", False),
    ("8011", "Doctors", "Health", False),
    ("4814", "Telecom Services", "Bills", False),
    ("4900", "Utilities", "Bills", False),
    ("7832", "Movie Theatres", "Entertainment", False),
    ("6011", "Cash Disbursement (ATM)", "Financial", False),
    ("7995", "Gambling", "Entertainment", True),
    ("6051", "Quasi-Cash and Crypto", "Financial", True),
    ("4829", "Money Transfer", "Financial", True),
    ("5967", "Direct Marketing Inbound", "Retail", True),
]

# (code, name, purpose, applies_to, has_expiry)
KYC_DOCUMENT_TYPES = [
    ("PASSPORT", "Passport", "ID", "INDIVIDUAL", True),
    ("DRIVERS_LICENCE", "Driver's Licence", "ID", "INDIVIDUAL", True),
    ("PR_CARD", "Permanent Resident Card", "ID", "INDIVIDUAL", True),
    ("PROVINCIAL_ID", "Provincial Photo ID", "ID", "INDIVIDUAL", True),
    ("UTILITY_BILL", "Utility Bill", "ADDRESS_PROOF", "BOTH", False),
    ("BANK_STATEMENT", "Bank Statement", "ADDRESS_PROOF", "BOTH", False),
    ("PAY_STUB", "Pay Stub", "INCOME_PROOF", "INDIVIDUAL", False),
    ("NOTICE_OF_ASSESSMENT", "CRA Notice of Assessment", "INCOME_PROOF", "INDIVIDUAL", False),
    ("ARTICLES_OF_INCORP", "Articles of Incorporation", "BUSINESS_PROOF", "BUSINESS", False),
    ("BUSINESS_LICENCE", "Business Licence", "BUSINESS_PROOF", "BUSINESS", True),
]

# (code, name, applies_to, description)
CUSTOMER_SEGMENTS = [
    ("RETAIL", "Retail", "INDIVIDUAL", "Everyday personal banking customers"),
    ("PREMIUM", "Premium", "INDIVIDUAL", "High balance or high income customers"),
    ("STUDENT", "Student", "INDIVIDUAL", "Students with reduced fees"),
    ("SENIOR", "Senior", "INDIVIDUAL", "Customers aged 60 and over"),
    ("SMALL_BUSINESS", "Small Business", "BUSINESS", "Small and medium businesses"),
    ("COMMERCIAL", "Commercial", "BUSINESS", "Larger commercial clients"),
]

# (code, name, category, calculation_method, default_amount, currency or None for percent)
FEE_TYPES = [
    ("MONTHLY_FEE", "Monthly Account Fee", "ACCOUNT", "FLAT", 0, "CAD"),
    ("OVERDRAFT_FEE", "Overdraft Fee", "ACCOUNT", "FLAT", 5.00, "CAD"),
    ("NSF_FEE", "Insufficient Funds Fee", "TRANSACTION", "FLAT", 45.00, "CAD"),
    ("ATM_OTHER_FEE", "Other Bank ATM Fee", "TRANSACTION", "FLAT", 3.50, "CAD"),
    ("WIRE_FEE", "Wire Transfer Fee", "TRANSACTION", "FLAT", 30.00, "CAD"),
    ("STOP_PAYMENT_FEE", "Stop Payment Fee", "TRANSACTION", "FLAT", 15.00, "CAD"),
    ("FX_SPREAD", "Foreign Exchange Spread", "TRANSACTION", "PERCENT", 2.5, None),
    ("CARD_ANNUAL_FEE", "Card Annual Fee", "CARD", "FLAT", 120.00, "CAD"),
    ("CARD_LATE_FEE", "Card Late Payment Fee", "CARD", "FLAT", 40.00, "CAD"),
    ("LATE_FEE", "Loan Late Fee", "LOAN", "FLAT", 25.00, "CAD"),
    ("PREPAYMENT_PENALTY", "Loan Prepayment Penalty", "PENALTY", "PERCENT", 1.0, None),
]
