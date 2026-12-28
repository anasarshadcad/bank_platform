"""Create one complete customer: profile, contacts, KYC, risk rating, sanctions screening,
accounts, cards, beneficiaries and payees.

Balances start at 0. Money only enters accounts through transactions (Step 7), so the ledger
always reconciles with account balances.
"""
import random
import re
import secrets
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from faker import Faker

from data import ops_data as o

rng = random.Random()
fake = Faker("en_CA")

LETTERS = "ABCEGHJKLMNPRSTVWXYZ"
CITIZENSHIP = (["CA", "IN", "PK", "CN", "PH", "GB", "US", "MX"], [82, 5, 3, 3, 2, 2, 2, 1])
INCOME_BANDS = ["<25K", "25K-50K", "50K-100K", "100K-200K", "200K+"]
REVENUE_BANDS = ["<100K", "100K-500K", "500K-2M", "2M-10M", "10M+"]
NAICS = ["236", "238", "311", "445", "454", "484", "541", "621", "722", "811"]
CASH_INTENSIVE_NAICS = {"445", "722", "811"}
BIZ_WORDS = ["Consulting", "Logistics", "Foods", "Construction", "Design", "Trading", "Tech", "Dental"]
BILLERS = ["Maple Hydro", "Northern Mobile", "Crown Insurance", "City Water and Tax", "Lakeview Internet",
           "Summit Gas", "Evergreen Property Mgmt", "Harbour Cable"]
OTHER_BANKS = ["Maple Trust", "Northern Credit Union", "Lakeshore Bank", "Crown Bank of Canada"]
PEP_POSITIONS = ["Member of Parliament", "Provincial Minister", "Mayor", "Judge",
                 "Senior Executive, Crown Corporation", "Ambassador"]
CREDIT_LIMITS = {"STUDENT": [500, 1000, 1500], "RETAIL": [2000, 3000, 5000, 7500],
                 "SENIOR": [3000, 5000, 7500], "PREMIUM": [10000, 15000, 20000, 25000],
                 "SMALL_BUSINESS": [5000, 10000, 25000], "COMMERCIAL": [10000, 25000, 50000]}


# ---------- small helpers ----------
def pick(options, weights):
    return rng.choices(options, weights=weights)[0]


def chance(p):
    return rng.random() < p


def years_ago(d: date, years: int) -> date:
    try:
        return d.replace(year=d.year - years)
    except ValueError:
        return d.replace(year=d.year - years, day=28)


def postal(prefix: str) -> str:
    return f"{prefix} {rng.randint(0, 9)}{rng.choice(LETTERS)}{rng.randint(0, 9)}"


def phone(prov: str) -> str:
    area = rng.choice(o.AREA_CODES.get(prov, ["416"]))
    return f"+1 {area} {rng.randint(200, 999)}-{rng.randint(0, 9999):04d}"


def clean(s: str) -> str:
    return re.sub(r"[^a-z0-9.]", "", s.lower())


# ---------- context (lookups loaded once per run) ----------
@dataclass
class Context:
    segments: dict
    channels: dict
    cities: list
    city_by_id: dict
    branches: list
    staff: dict
    by_role: dict
    products: dict
    kyc_types: dict
    od_rate: dict
    watch_persons: list
    customer_seq: int
    account_seq: int
    individuals: list


def _rows(cur, sql):
    cur.execute(sql)
    return cur.fetchall()


def load_context(cur) -> Context:
    segments = {c: (i, a) for c, i, a in _rows(cur, "SELECT segment_code, segment_id, applies_to FROM ref.customer_segment")}
    channels = dict(_rows(cur, "SELECT channel_code, channel_id FROM ref.channel"))
    cities = _rows(cur, "SELECT c.city_id, c.city_name, p.province_code, c.postal_prefix FROM ref.city c "
                        "JOIN ref.province p ON p.province_id = c.province_id WHERE p.country_code = 'CA'")
    branches = _rows(cur, "SELECT branch_id, branch_code, city_id FROM ops.branch WHERE branch_status = 'OPEN'")
    staff, by_role = {}, {}
    for emp_id, branch_id, role in _rows(cur, "SELECT employee_id, branch_id, role_type FROM ops.employee WHERE is_active"):
        staff.setdefault(branch_id, {}).setdefault(role, []).append(emp_id)
        by_role.setdefault(role, []).append(emp_id)
    products = {c: (i, cur_) for c, i, cur_ in _rows(cur, "SELECT product_code, product_id, currency_code FROM ref.product")}
    kyc_types = {c: (i, p, a, e) for c, i, p, a, e in _rows(
        cur, "SELECT type_code, kyc_document_type_id, document_purpose, applies_to, has_expiry FROM ref.kyc_document_type")}
    od_rate = dict(_rows(cur, "SELECT p.product_code, r.annual_rate FROM acct.interest_rate_history r "
                              "JOIN ref.product p ON p.product_id = r.product_id "
                              "WHERE r.rate_type = 'OVERDRAFT' AND r.is_current"))
    watch = []
    for wid, name in _rows(cur, "SELECT watchlist_id, entity_name FROM aml.watchlist WHERE is_active AND entity_type = 'PERSON'"):
        first, _, last = name.partition(" ")
        if first and last:
            watch.append((wid, first, last))
    customer_seq = _rows(cur, "SELECT COALESCE(MAX(substr(customer_number, 2)::bigint), 0) FROM cust.customer "
                              "WHERE customer_number ~ '^C[0-9]+$'")[0][0]
    account_seq = _rows(cur, "SELECT COALESCE(MAX(split_part(account_number, '-', 2)::bigint), 0) FROM acct.account "
                             "WHERE account_number ~ '^[0-9]{5}-[0-9]+$'")[0][0]
    individuals = [r[0] for r in _rows(cur, "SELECT customer_id FROM cust.customer WHERE customer_type = 'INDIVIDUAL' "
                                            "AND customer_status = 'ACTIVE' ORDER BY customer_id DESC LIMIT 2000")]
    missing = [n for n, v in [("segments", segments), ("channels", channels), ("branches", branches),
                              ("products", products), ("kyc types", kyc_types), ("cities", cities)] if not v]
    if missing:
        raise RuntimeError(f"Setup data missing ({', '.join(missing)}). Run POST /seed/all first.")
    return Context(segments, channels, cities, {c[0]: c for c in cities}, branches, staff, by_role, products,
                   kyc_types, od_rate, watch, customer_seq, account_seq, individuals)


# ---------- building blocks ----------
def _one(cur, sql, params):
    cur.execute(sql, params)
    return cur.fetchone()[0]


def _open_account(cur, ctx, cust_id, product_code, branch, d0, ts, holder_role="PRIMARY", ownership=100, joint_id=None):
    pid, currency = ctx.products[product_code]
    ctx.account_seq += 1
    acct_id = _one(cur, "INSERT INTO acct.account (account_number, product_id, branch_id, currency_code, account_status, opened_date) "
                        "VALUES (%s,%s,%s,%s,'ACTIVE',%s) RETURNING account_id",
                   (f"{branch[1]}-{ctx.account_seq:07d}", pid, branch[0], currency, d0))
    cur.execute("INSERT INTO acct.account_holder (account_id, customer_id, holder_role, ownership_percent, added_date) "
                "VALUES (%s,%s,%s,%s,%s)", (acct_id, cust_id, holder_role, ownership, d0))
    if joint_id:
        cur.execute("INSERT INTO acct.account_holder (account_id, customer_id, holder_role, ownership_percent, added_date) "
                    "VALUES (%s,%s,'JOINT',%s,%s)", (acct_id, joint_id, ownership, d0))
    cur.execute("INSERT INTO acct.account_status_history (account_id, old_status, new_status, change_reason, changed_at) "
                "VALUES (%s,NULL,'ACTIVE','Account opened',%s)", (acct_id, ts))
    return acct_id


def _issue_card(cur, ctx, cust_id, acct_id, product_code, card_type, network, holder_name, d0, ts, credit_limit=None):
    pid, _ = ctx.products[product_code]
    activated = chance(0.92)
    card_id = _one(cur, "INSERT INTO card.card (card_token, card_last4, account_id, customer_id, product_id, card_type, card_network, "
                        "cardholder_name, card_status, issued_date, activated_date, expiry_date, credit_limit) "
                        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING card_id",
                   ("tok_" + secrets.token_hex(16), f"{rng.randint(0, 9999):04d}", acct_id, cust_id, pid, card_type, network,
                    holder_name[:100], "ACTIVE" if activated else "ISSUED", d0, d0 if activated else None,
                    date(d0.year + 4, d0.month, 1), credit_limit))
    cur.execute("INSERT INTO card.card_status_history (card_id, old_status, new_status, change_reason, changed_at) "
                "VALUES (%s,NULL,'ISSUED','Card issued',%s)", (card_id, ts - timedelta(minutes=2)))
    if activated:
        cur.execute("INSERT INTO card.card_status_history (card_id, old_status, new_status, change_reason, changed_at) "
                    "VALUES (%s,'ISSUED','ACTIVE','Card activated',%s)", (card_id, ts))
    if credit_limit:
        cur.execute("INSERT INTO card.card_limit_history (card_id, credit_limit, valid_from, change_reason) "
                    "VALUES (%s,%s,%s,'Initial limit')", (card_id, credit_limit, d0))
    return card_id


# ---------- main entry ----------
def onboard_customer(cur, ctx: Context, onboarding_date: date | None = None) -> dict:
    today = date.today()
    d0 = onboarding_date or today
    if d0 == today:
        ts = datetime.now(timezone.utc)
    else:
        ts = datetime.combine(d0, time(rng.randint(9, 17), rng.randint(0, 59)), tzinfo=timezone.utc)

    # ----- decide everything up front -----
    ctype = pick(["INDIVIDUAL", "BUSINESS"], [90, 10])
    seg_code = (pick(["RETAIL", "PREMIUM", "STUDENT", "SENIOR"], [70, 8, 12, 10]) if ctype == "INDIVIDUAL"
                else pick(["SMALL_BUSINESS", "COMMERCIAL"], [85, 15]))
    channel = pick(["BRANCH", "MOBILE", "WEB", "PHONE"], [40, 30, 25, 5])
    digital = channel in ("MOBILE", "WEB")
    branch = rng.choice(ctx.branches)
    home_city = ctx.city_by_id.get(branch[2]) or rng.choice(ctx.cities)
    addr_city = home_city if chance(0.9) else rng.choice(ctx.cities)
    prov = addr_city[2]
    ctx.customer_seq += 1
    cust_number = f"C{ctx.customer_seq:09d}"

    first = last = None
    hit, exact, wid = False, False, None
    if ctype == "INDIVIDUAL":
        age = {"STUDENT": (18, 25), "SENIOR": (60, 85), "PREMIUM": (30, 70), "RETAIL": (22, 75)}[seg_code]
        dob = years_ago(d0, rng.randint(*age)) - timedelta(days=rng.randint(0, 364))
        first, last = fake.first_name(), fake.last_name()
        if ctx.watch_persons and chance(0.006):
            hit, exact = True, chance(0.7)
            wid, first, last = rng.choice(ctx.watch_persons)
            if not exact and len(first) > 1:
                first = first[:-1] + rng.choice("aeiouy")
    pep = ctype == "INDIVIDUAL" and not hit and chance(0.005)

    screen = {"watchlist_id": None, "score": round(rng.uniform(0, 35), 2), "result": "NO_MATCH"}
    if hit:
        screen = {"watchlist_id": wid, "score": 100.0 if exact else round(rng.uniform(82, 97), 2),
                  "result": "CONFIRMED" if chance(0.15) else "FALSE_POSITIVE"}
    kyc_ok = not chance(0.03)
    status = "ACTIVE" if (kyc_ok and screen["result"] != "CONFIRMED") else "BLOCKED"

    # ----- customer -----
    seg_id = ctx.segments[seg_code][0]
    cust_id = _one(cur, "INSERT INTO cust.customer (customer_number, customer_type, segment_id, home_branch_id, "
                        "onboarding_channel_id, customer_status, onboarding_date) VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING customer_id",
                   (cust_number, ctype, seg_id, branch[0], ctx.channels[channel], status, d0))
    cur.execute("INSERT INTO cust.customer_segment_history (customer_id, segment_id, valid_from) VALUES (%s,%s,%s)",
                (cust_id, seg_id, d0))

    industry = None
    if ctype == "INDIVIDUAL":
        employment = {"STUDENT": "STUDENT", "SENIOR": pick(["RETIRED", "EMPLOYED"], [80, 20])}.get(seg_code) or \
            pick(["EMPLOYED", "SELF_EMPLOYED", "UNEMPLOYED", "RETIRED"], [78, 14, 5, 3])
        income_w = {"STUDENT": [60, 30, 8, 2, 0], "RETAIL": [10, 30, 40, 15, 5], "SENIOR": [20, 40, 30, 8, 2],
                    "PREMIUM": [0, 5, 25, 40, 30]}[seg_code]
        citizenship = pick(*CITIZENSHIP)
        middle = fake.first_name() if chance(0.4) else None
        cur.execute("INSERT INTO cust.customer_individual (customer_id, first_name, middle_name, last_name, date_of_birth, "
                    "citizenship_country_code, sin_encrypted, occupation, employment_status, annual_income_band, is_student) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (cust_id, first, middle, last, dob, citizenship, secrets.token_bytes(32), fake.job()[:80],
                     employment, pick(INCOME_BANDS, income_w), seg_code == "STUDENT"))
        display = f"{first} {last}"
    else:
        base = fake.last_name()
        legal = f"{base} {rng.choice(BIZ_WORDS)} Inc."
        industry = rng.choice(NAICS)
        contact_name = fake.name()[:120]
        cur.execute("INSERT INTO cust.customer_business (customer_id, legal_name, operating_name, business_number, incorporation_date, "
                    "incorporation_country_code, business_type, industry_code, annual_revenue_band, primary_contact_name) "
                    "VALUES (%s,%s,%s,%s,%s,'CA',%s,%s,%s,%s)",
                    (cust_id, legal, legal.replace(" Inc.", "") if chance(0.4) else None,
                     f"{800000000 + ctx.customer_seq:09d}RT0001", d0 - timedelta(days=rng.randint(200, 9000)),
                     pick(["CORPORATION", "SOLE_PROPRIETOR", "PARTNERSHIP", "NON_PROFIT"], [60, 25, 10, 5]),
                     industry, pick(REVENUE_BANDS, [30, 35, 20, 10, 5]), contact_name))
        display = legal
        first, last = contact_name.split(" ")[0], contact_name.split(" ")[-1]

    # ----- address, contacts, devices -----
    addr_type = "HOME" if ctype == "INDIVIDUAL" else "BUSINESS"
    cur.execute("INSERT INTO cust.customer_address (customer_id, address_type, address_line1, address_line2, city_id, postal_code, valid_from) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s)",
                (cust_id, addr_type, fake.street_address()[:150], f"Unit {rng.randint(1, 900)}" if chance(0.15) else None,
                 addr_city[0], postal(addr_city[3]), d0))
    if chance(0.1):
        cur.execute("INSERT INTO cust.customer_address (customer_id, address_type, address_line1, city_id, postal_code, valid_from) "
                    "VALUES (%s,'MAILING',%s,%s,%s,%s)", (cust_id, fake.street_address()[:150], addr_city[0], postal(addr_city[3]), d0))
    email = f"{clean(first)}.{clean(last)}{ctx.customer_seq}@example.com"[:150]
    contacts = [("MOBILE", phone(prov), True, chance(0.9)), ("EMAIL", email, True, chance(0.8))]
    if chance(0.25):
        contacts.append(("PHONE", phone(prov), False, chance(0.7)))
    for ctype_, value, primary, verified in contacts:
        cur.execute("INSERT INTO cust.customer_contact (customer_id, contact_type, contact_value, is_primary, is_verified, valid_from) "
                    "VALUES (%s,%s,%s,%s,%s,%s)", (cust_id, ctype_, value, primary, verified, d0))
    if digital or chance(0.55):
        for _ in range(1 if chance(0.85) else 2):
            dtype = pick(["MOBILE", "DESKTOP", "TABLET"], [70, 25, 5])
            os_name = {"MOBILE": rng.choice(["iOS", "Android"]), "DESKTOP": rng.choice(["Windows", "macOS"]),
                       "TABLET": rng.choice(["iPadOS", "Android"])}[dtype]
            cur.execute("INSERT INTO cust.customer_device (customer_id, device_fingerprint, device_type, os_name, first_seen_at, last_seen_at, is_trusted) "
                        "VALUES (%s,%s,%s,%s,%s,%s,%s)", (cust_id, secrets.token_hex(16), dtype, os_name, ts, ts, chance(0.6)))

    # ----- KYC documents and verification -----
    id_codes = [c for c, (_, p, a, _) in ctx.kyc_types.items() if p == "ID" and a in ("INDIVIDUAL", "BOTH")]
    addr_codes = [c for c, (_, p, a, _) in ctx.kyc_types.items() if p == "ADDRESS_PROOF"]
    biz_codes = [c for c, (_, p, a, _) in ctx.kyc_types.items() if p == "BUSINESS_PROOF"]
    docs = ([("id", rng.choice(id_codes)), ("addr", rng.choice(addr_codes))] if ctype == "INDIVIDUAL"
            else [("id", rng.choice(biz_codes)), ("addr", rng.choice(addr_codes))])
    officers = ctx.staff.get(branch[0], {}).get("KYC_OFFICER") or ctx.staff.get(branch[0], {}).get("RELATIONSHIP_MANAGER") or [None]
    for kind, code in docs:
        type_id, _, _, has_expiry = ctx.kyc_types[code]
        issue = d0 - timedelta(days=rng.randint(30, 2500))
        expiry = None
        if has_expiry:
            expiry = issue + timedelta(days=365 * rng.choice([5, 10]))
            if kind == "id" and not kyc_ok:
                expiry = d0 - timedelta(days=rng.randint(1, min(200, (d0 - issue).days - 1)))  # always after the issue date
            elif expiry <= d0 + timedelta(days=60):
                expiry = d0 + timedelta(days=rng.randint(300, 1500))
        doc_id = _one(cur, "INSERT INTO cust.kyc_document (customer_id, kyc_document_type_id, document_number_encrypted, issuing_country_code, "
                           "issue_date, expiry_date, file_reference, submitted_at) VALUES (%s,%s,%s,'CA',%s,%s,%s,%s) RETURNING kyc_document_id",
                      (cust_id, type_id, secrets.token_bytes(24), issue, expiry, f"kyc/{cust_number}/{code.lower()}.pdf",
                       ts - timedelta(minutes=rng.randint(5, 120))))
        rejected = kind == "id" and not kyc_ok
        cur.execute("INSERT INTO cust.kyc_verification (kyc_document_id, verified_by_employee_id, verification_status, verification_method, "
                    "rejection_reason, verified_at) VALUES (%s,%s,%s,%s,%s,%s)",
                    (doc_id, None if digital else rng.choice(officers), "REJECTED" if rejected else "APPROVED",
                     "AUTOMATED" if digital else "MANUAL", "Document expired" if rejected else None, ts))

    # ----- PEP, screening, risk -----
    compliance = ctx.by_role.get("COMPLIANCE_OFFICER") or [None]
    pep_type = None
    if pep:
        pep_type = pick(["PEP", "HIO", "FAMILY_MEMBER", "CLOSE_ASSOCIATE"], [40, 15, 30, 15])
        pos = rng.choice(PEP_POSITIONS)
        cur.execute("INSERT INTO aml.pep_flag (customer_id, pep_type, position_held, country_code, flagged_date, verified_by_employee_id) "
                    "VALUES (%s,%s,%s,%s,%s,%s)",
                    (cust_id, pep_type, pos if pep_type in ("PEP", "HIO") else f"Related to: {pos}",
                     "CA" if chance(0.7) else rng.choice(["US", "GB", "IN", "PK"]), d0, rng.choice(compliance)))
    cur.execute("INSERT INTO aml.sanctions_screening (customer_id, watchlist_id, screening_date, screening_type, match_score, "
                "screening_result, reviewed_by_employee_id, reviewed_at) VALUES (%s,%s,%s,'ONBOARDING',%s,%s,%s,%s)",
                (cust_id, screen["watchlist_id"], d0, screen["score"], screen["result"],
                 rng.choice(compliance) if hit else None, ts if hit else None))
    score, reasons = rng.uniform(8, 30), []
    if ctype == "BUSINESS":
        score += 10
        reasons.append("business customer")
        if industry in CASH_INTENSIVE_NAICS:
            score += 15
            reasons.append("cash-intensive industry")
    if pep:
        score += 35
        reasons.append(f"politically exposed ({pep_type})")
    if hit:
        score += 40 if screen["result"] == "CONFIRMED" else 15
        reasons.append("sanctions watchlist " + ("match confirmed" if screen["result"] == "CONFIRMED" else "false positive"))
    if not kyc_ok:
        score += 20
        reasons.append("KYC document rejected")
    score = min(score, 99.0)
    rating = "LOW" if score < 35 else ("MEDIUM" if score < 60 else "HIGH")
    cur.execute("INSERT INTO cust.customer_risk_rating (customer_id, risk_rating, risk_score, rating_reason, valid_from) VALUES (%s,%s,%s,%s,%s)",
                (cust_id, rating, round(score, 2), ("; ".join(reasons) or "Standard profile")[:200], d0))

    out = {"customer_id": cust_id, "customer_number": cust_number, "type": ctype, "segment": seg_code,
           "status": status, "accounts": 0, "cards": 0}
    if status != "ACTIVE":
        return out  # blocked customers get no accounts, cards or payees

    # ----- relationship manager -----
    if seg_code in ("PREMIUM", "COMMERCIAL", "SMALL_BUSINESS") or chance(0.08):
        rms = ctx.staff.get(branch[0], {}).get("RELATIONSHIP_MANAGER")
        if rms:
            cur.execute("INSERT INTO ops.rm_assignment (customer_id, employee_id, assigned_from, assignment_reason) VALUES (%s,%s,%s,'Initial assignment')",
                        (cust_id, rng.choice(rms), d0))

    # ----- accounts and cards -----
    plan = []
    if ctype == "INDIVIDUAL":
        plan.append("CHQ_PREMIUM" if seg_code == "PREMIUM" else "CHQ_BASIC")
        sav = pick([None, "SAV_STD", "SAV_HIGH"], [30, 40, 30])
        if sav:
            plan.append(sav)
        if chance(0.22):
            plan.append("TFSA_STD")
        if chance(0.10) and seg_code not in ("STUDENT",):
            plan.append("RRSP_STD")
        if chance(0.07):
            plan.append("SAV_USD")
        cc_p = {"PREMIUM": 0.8, "STUDENT": 0.25}.get(seg_code, 0.45)
    else:
        plan.append("BUS_CHQ")
        if chance(0.3):
            plan.append("SAV_HIGH")
        cc_p = 0.3
    can_joint = ctype == "INDIVIDUAL" and ctx.individuals
    for code in plan:
        joint = rng.choice(ctx.individuals) if (can_joint and code in ("CHQ_BASIC", "CHQ_PREMIUM", "SAV_STD", "SAV_HIGH") and chance(0.10)) else None
        acct_id = _open_account(cur, ctx, cust_id, code, branch, d0, ts, ownership=50 if joint else 100, joint_id=joint)
        out["accounts"] += 1
        if code in ("CHQ_BASIC", "CHQ_PREMIUM", "BUS_CHQ"):
            if chance(0.7 if code == "CHQ_PREMIUM" else 0.5):
                limit = rng.choice([1000, 2000, 5000] if code != "CHQ_BASIC" else [500, 1000])
                cur.execute("INSERT INTO acct.overdraft_limit (account_id, limit_amount, interest_rate, approved_by_employee_id, valid_from) "
                            "VALUES (%s,%s,%s,%s,%s)",
                            (acct_id, limit, ctx.od_rate.get(code, 21), (ctx.staff.get(branch[0], {}).get("BRANCH_MANAGER") or [None])[0], d0))
            if chance(0.95):
                _issue_card(cur, ctx, cust_id, acct_id, "DC_STD", "DEBIT", pick(["INTERAC", "VISA", "MASTERCARD"], [55, 35, 10]),
                            display.upper(), d0, ts)
                out["cards"] += 1
        if code in ("TFSA_STD", "RRSP_STD") and chance(0.4):
            rel = rng.choice(["Spouse", "Child", "Parent", "Sibling"])
            cur.execute("INSERT INTO cust.beneficiary (customer_id, account_id, full_name, relationship, date_of_birth, share_percent, contact_phone) "
                        "VALUES (%s,%s,%s,%s,%s,100,%s)",
                        (cust_id, acct_id, f"{fake.first_name()} {last}", rel,
                         years_ago(d0, rng.randint(18, 80)), phone(prov)))
    if chance(cc_p):
        cc_code = "CC_REWARDS" if chance(0.7 if seg_code == "PREMIUM" else 0.3) else "CC_STD"
        cc_acct = _open_account(cur, ctx, cust_id, cc_code, branch, d0, ts)
        _issue_card(cur, ctx, cust_id, cc_acct, cc_code, "CREDIT", pick(["VISA", "MASTERCARD"], [55, 45]), display.upper(),
                    d0, ts, credit_limit=rng.choice(CREDIT_LIMITS[seg_code]))
        out["accounts"] += 1
        out["cards"] += 1
    if ctype == "INDIVIDUAL" and chance(0.08):
        cur.execute("INSERT INTO cust.beneficiary (customer_id, full_name, relationship, share_percent) VALUES (%s,%s,%s,100)",
                    (cust_id, f"{fake.first_name()} {last}", rng.choice(["Spouse", "Child", "Parent"])))

    # ----- payees -----
    for _ in range(pick([0, 1, 2, 3, 4], [10, 25, 30, 25, 10]) if ctype == "INDIVIDUAL" else rng.randint(2, 5)):
        kind = pick(["BILLER", "PERSON", "BUSINESS"], [60, 30, 10])
        if kind == "BILLER":
            name, ref, inst = rng.choice(BILLERS), str(rng.randint(10 ** 9, 10 ** 12)), None
        elif kind == "PERSON":
            name, ref, inst = fake.name()[:150], f"{clean(fake.first_name())}{rng.randint(1, 999)}@example.com", None
        else:
            name, ref, inst = f"{fake.last_name()} {rng.choice(BIZ_WORDS)} Inc."[:150], str(rng.randint(10 ** 8, 10 ** 11)), rng.choice(OTHER_BANKS)
        if kind == "PERSON":
            inst = rng.choice(OTHER_BANKS)
        cur.execute("INSERT INTO txn.payee (customer_id, payee_name, payee_type, payee_account_ref, payee_institution) VALUES (%s,%s,%s,%s,%s)",
                    (cust_id, name, kind, ref[:40], inst))

    if ctype == "INDIVIDUAL":
        ctx.individuals.append(cust_id)
    return out