"""Fixed setup data for the ops schema (synthetic)."""

# (code, name, parent_code, level)  -- country_code is always CA
REGIONS = [
    ("CAN", "Canada", None, "COUNTRY"),
    ("ONT", "Ontario", "CAN", "REGION"),
    ("QUE", "Quebec", "CAN", "REGION"),
    ("WST", "Western Canada", "CAN", "REGION"),
    ("ATL", "Atlantic Canada", "CAN", "REGION"),
    ("ONT_GTA_W", "GTA West", "ONT", "DISTRICT"),
    ("ONT_GTA_C", "GTA Central and East", "ONT", "DISTRICT"),
    ("ONT_SW", "South-West Ontario", "ONT", "DISTRICT"),
    ("ONT_OTT", "Ottawa", "ONT", "DISTRICT"),
    ("QUE_MTL", "Greater Montreal", "QUE", "DISTRICT"),
    ("QUE_EAST", "Quebec City and Outaouais", "QUE", "DISTRICT"),
    ("WST_BC", "British Columbia", "WST", "DISTRICT"),
    ("WST_PRA", "Prairies", "WST", "DISTRICT"),
    ("ATL_ALL", "Atlantic", "ATL", "DISTRICT"),
]

# city_name -> (district_region_code, number_of_branches)
CITY_BRANCHES = {
    "Toronto": ("ONT_GTA_C", 6), "Mississauga": ("ONT_GTA_W", 4), "Brampton": ("ONT_GTA_W", 3),
    "Hamilton": ("ONT_SW", 2), "Ottawa": ("ONT_OTT", 3), "London": ("ONT_SW", 1),
    "Windsor": ("ONT_SW", 1), "Kitchener": ("ONT_SW", 1), "Markham": ("ONT_GTA_C", 2),
    "Vaughan": ("ONT_GTA_C", 2), "Montreal": ("QUE_MTL", 5), "Laval": ("QUE_MTL", 1),
    "Quebec City": ("QUE_EAST", 2), "Gatineau": ("QUE_EAST", 1), "Vancouver": ("WST_BC", 3),
    "Surrey": ("WST_BC", 2), "Victoria": ("WST_BC", 1), "Kelowna": ("WST_BC", 1),
    "Calgary": ("WST_PRA", 3), "Edmonton": ("WST_PRA", 3), "Red Deer": ("WST_PRA", 1),
    "Winnipeg": ("WST_PRA", 2), "Regina": ("WST_PRA", 1), "Saskatoon": ("WST_PRA", 1),
    "Halifax": ("ATL_ALL", 2), "Moncton": ("ATL_ALL", 1), "Fredericton": ("ATL_ALL", 1),
    "St. John's": ("ATL_ALL", 1), "Charlottetown": ("ATL_ALL", 1),
}

AREA_CODES = {
    "ON": ["416", "647", "905", "613", "519"], "QC": ["514", "418", "819"],
    "BC": ["604", "778", "250"], "AB": ["403", "780"], "MB": ["204"], "SK": ["306"],
    "NS": ["902"], "NB": ["506"], "NL": ["709"], "PE": ["902"],
}

BRANCH_SUFFIXES = ["Main Street", "Downtown", "Centre", "Plaza", "Mall", "North", "South", "East", "West", "Heights"]

OFFSITE_LOCATIONS = [
    "Shopping mall", "Grocery store", "Gas station", "University campus",
    "Transit station", "Airport terminal", "Hospital lobby", "Convenience store",
]

JOB_TITLES = {
    "TELLER": "Teller",
    "RELATIONSHIP_MANAGER": "Relationship Manager",
    "LOAN_OFFICER": "Loan Officer",
    "KYC_OFFICER": "KYC Officer",
    "BRANCH_MANAGER": "Branch Manager",
    "FRAUD_ANALYST": "Fraud Analyst",
    "AML_ANALYST": "AML Analyst",
    "COMPLIANCE_OFFICER": "Compliance Officer",
    "SUPPORT_AGENT": "Support Agent",
}

# Central teams sitting at head office (role -> headcount)
CENTRAL_TEAMS = {"FRAUD_ANALYST": 8, "AML_ANALYST": 8, "COMPLIANCE_OFFICER": 4, "SUPPORT_AGENT": 15}