"""Loan flow: application -> credit check -> decision -> loan account -> repayment schedule -> disbursement.

Repayments, prepayments and delinquency are handled by the daily jobs (Step 10).
"""
import math
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal

from engine import transactions as tx
from engine.partitions import add_months

rng = tx.rng
CENT = Decimal("0.01")

RULES = {
    "LN_PERSONAL": {"gl": "1110", "terms": [12, 24, 36, 48, 60], "median": 8000, "sigma": 0.7, "lo": 1000, "hi": 50000,
                    "round": 100, "dti_max": 44, "purposes": ["Debt consolidation", "Home renovation", "Medical expense", "Wedding", "Travel", "Education", "Other"]},
    "LN_AUTO": {"gl": "1120", "terms": [36, 48, 60, 72, 84], "median": 28000, "sigma": 0.4, "lo": 8000, "hi": 80000,
                "round": 500, "dti_max": 44, "purposes": ["Vehicle purchase"]},
    "MTG_FIXED": {"gl": "1130", "terms": [240, 300], "median": 300000, "sigma": 0.4, "lo": 100000, "hi": 1200000,
                  "round": 1000, "dti_max": 40, "purposes": ["Home purchase", "Refinance"]},
}
GRADE_ADJ = {"A": -0.5, "B": 0.0, "C": 1.5, "D": 3.5, "E": 6.0}
VIN_CHARS = "ABCDEFGHJKLMNPRSTUVWXYZ0123456789"


class LoanCtx:
    def __init__(self, products, rates, officers, app_seq, loan_seq, individuals):
        self.products, self.rates, self.officers = products, rates, officers
        self.app_seq, self.loan_seq, self.individuals = app_seq, loan_seq, individuals


def _rows(cur, sql, params=None):
    cur.execute(sql, params)
    return cur.fetchall()


def load_loan_ctx(cur) -> LoanCtx:
    products = {c: (i, cur_) for c, i, cur_ in _rows(cur, "SELECT product_code, product_id, currency_code FROM ref.product WHERE product_category IN ('LOAN','MORTGAGE')")}
    rates = dict(_rows(cur, "SELECT p.product_code, r.annual_rate FROM acct.interest_rate_history r JOIN ref.product p ON p.product_id = r.product_id "
                            "WHERE r.rate_type = 'LOAN' AND r.is_current"))
    officers = {}
    for b, e in _rows(cur, "SELECT branch_id, employee_id FROM ops.employee WHERE role_type = 'LOAN_OFFICER' AND is_active"):
        officers.setdefault(b, []).append(e)
    app_seq = _rows(cur, "SELECT COALESCE(MAX(substr(application_number, 4)::bigint), 0) FROM loan.loan_application WHERE application_number ~ '^APP[0-9]+$'")[0][0]
    loan_seq = _rows(cur, "SELECT COALESCE(MAX(substr(loan_number, 3)::bigint), 0) FROM loan.loan_account WHERE loan_number ~ '^LN[0-9]+$'")[0][0]
    individuals = [r[0] for r in _rows(cur, "SELECT customer_id FROM cust.customer WHERE customer_type = 'INDIVIDUAL' AND customer_status = 'ACTIVE' ORDER BY customer_id DESC LIMIT 2000")]
    if not (products and rates):
        raise RuntimeError("Loan products or rates missing. Run POST /seed/all first.")
    return LoanCtx(products, rates, officers, app_seq, loan_seq, individuals)


def _payment(principal: float, annual_rate: float, n: int, per_year: int) -> float:
    r = annual_rate / 100 / per_year
    return principal / n if r == 0 else principal * r / (1 - (1 + r) ** -n)


def build_schedule(principal: Decimal, annual_rate: float, n: int, freq: str, first_due: date):
    per_year = 12 if freq == "MONTHLY" else 26
    r = Decimal(str(annual_rate / 100 / per_year))
    pay = Decimal(str(round(_payment(float(principal), annual_rate, n, per_year), 2)))
    bal, rows = principal, []
    for i in range(1, n + 1):
        interest = (bal * r).quantize(CENT)
        princ = bal if i == n else min(pay - interest, bal)
        bal -= princ
        due = (add_months(first_due, i - 1).replace(day=min(first_due.day, 28)) if freq == "MONTHLY"
               else first_due + timedelta(days=14 * (i - 1)))
        rows.append((i, due, princ, interest, princ + interest, bal))
    return rows


def _round_to(x, step):
    return max(step, round(x / step) * step)


def apply_for_loan(cur, t, lctx: LoanCtx, actors, at):
    """One loan application from a random eligible customer. Returns an outcome label or None."""
    actor = acct = None
    for _ in range(30):
        a = actors.pick()
        if a.ctype == "INDIVIDUAL":
            acct = tx._chequing(a, at)
            if acct:
                actor = a
                break
    if not actor:
        return None
    cur.execute("SELECT s.segment_code, c.home_branch_id, i.employment_status, i.annual_income_band, i.date_of_birth FROM cust.customer c "
                "JOIN ref.customer_segment s ON s.segment_id = c.segment_id JOIN cust.customer_individual i ON i.customer_id = c.customer_id "
                "WHERE c.customer_id = %s", (actor.customer_id,))
    seg, branch_id, emp, band, dob = cur.fetchone()
    cur.execute("SELECT count(*) FROM loan.loan_account WHERE customer_id = %s AND loan_status IN ('ACTIVE','DELINQUENT')", (actor.customer_id,))
    if cur.fetchone()[0] >= 2:
        return None

    today = at.date()
    age = (today - dob).days // 365
    income = tx.INCOME_MID.get(band, 20000) * rng.uniform(0.9, 1.1) * (0.3 if emp == "UNEMPLOYED" else 1.0)
    code = rng.choices(list(RULES), [55, 30, 15])[0]
    if code == "MTG_FIXED" and (age < 25 or income * 3.5 < RULES[code]["lo"]):
        code = "LN_PERSONAL"
    rule = RULES[code]
    amount = tx.lognorm(rule["median"], rule["sigma"], rule["lo"], rule["hi"])
    if code == "MTG_FIXED":
        amount = min(amount, income * rng.uniform(3.5, 5.5))
    amount = _round_to(amount, rule["round"])
    term = rng.choice(rule["terms"])
    freq = "BIWEEKLY" if chance(0.35 if code == "MTG_FIXED" else 0.15) else "MONTHLY"
    channel = rng.choices(["BRANCH", "WEB", "MOBILE"], [75, 15, 10] if code != "LN_PERSONAL" else [40, 35, 25])[0]
    officers = lctx.officers.get(branch_id) or [None]

    # credit check
    base_rate = float(lctx.rates[code])
    score = int(min(900, max(300, rng.gauss(690, 85) + {"PREMIUM": 30, "STUDENT": -30, "SENIOR": 10}.get(seg, 0) + (-40 if emp == "UNEMPLOYED" else 0))))
    grade = "A" if score >= 760 else "B" if score >= 700 else "C" if score >= 640 else "D" if score >= 580 else "E"
    existing = tx.lognorm(max(income * 0.25, 500), 0.9, 0, income * 3)
    monthly_pay = _payment(amount, base_rate, term, 12)
    dti = round((existing * 0.03 + monthly_pay) / max(income / 12, 1) * 100, 2)

    # decision
    if chance(0.04):
        status, reason = "WITHDRAWN", "Withdrawn by customer"
    elif score < 560:
        status, reason = "REJECTED", "Credit score below minimum"
    elif income < (12000 if code == "LN_PERSONAL" else 30000):
        status, reason = "REJECTED", "Insufficient verified income"
    elif dti > rule["dti_max"]:
        status, reason = "REJECTED", "Debt-to-income ratio too high"
    else:
        status, reason = "APPROVED", None
    approved_amount = approved_rate = None
    if status == "APPROVED":
        approved_amount = amount if dti <= 36 else _round_to(amount * rng.uniform(0.7, 0.9), rule["round"])
        approved_rate = round(max(base_rate + GRADE_ADJ[grade], 0.5), 4)
        reason = "Approved" if approved_amount == amount else "Approved for a lower amount (high debt-to-income)"
    submitted = at - timedelta(minutes=rng.randint(10, 300))
    decided = status != "WITHDRAWN"

    lctx.app_seq += 1
    cur.execute("INSERT INTO loan.loan_application (application_number, customer_id, product_id, branch_id, channel_id, requested_amount, requested_term_months, "
                "purpose, application_status, submitted_at, decision_at, decided_by_employee_id, decision_reason, approved_amount, approved_rate) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING application_id",
                (f"APP{lctx.app_seq:09d}", actor.customer_id, lctx.products[code][0], branch_id, t.channels[channel], amount, term,
                 rng.choice(rule["purposes"]), status, submitted, at if decided else None,
                 (rng.choice(officers) if channel == "BRANCH" and decided else None), reason, approved_amount, approved_rate))
    app_id = cur.fetchone()[0]
    cur.execute("INSERT INTO loan.credit_check (application_id, bureau_name, credit_score, debt_to_income_ratio, total_existing_debt, verified_annual_income, risk_grade, checked_at) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                (app_id, rng.choice(["EQUIFAX", "TRANSUNION"]), score, dti, tx.money(existing), tx.money(income), grade,
                 submitted + timedelta(minutes=rng.randint(2, 8))))
    if status != "APPROVED":
        return f"loan_{status.lower()}"
    if not chance(0.97):
        return "loan_approved_not_taken"

    # loan account, schedule, disbursement
    principal = tx.money(approved_amount)
    disb = today
    first_due = add_months(disb, 1).replace(day=min(disb.day, 28)) if freq == "MONTHLY" else disb + timedelta(days=14)
    n = term if freq == "MONTHLY" else round(term * 26 / 12)
    schedule = build_schedule(principal, approved_rate, n, freq, first_due)
    lctx.loan_seq += 1
    loan_number = f"LN{lctx.loan_seq:09d}"
    cur.execute("INSERT INTO loan.loan_account (loan_number, application_id, customer_id, product_id, account_id, currency_code, principal_amount, interest_rate, rate_type, "
                "term_months, payment_frequency, disbursement_date, first_payment_date, maturity_date, outstanding_principal, loan_status) "
                "VALUES (%s,%s,%s,%s,%s,'CAD',%s,%s,%s,%s,%s,%s,%s,%s,%s,'ACTIVE') RETURNING loan_account_id",
                (loan_number, app_id, actor.customer_id, lctx.products[code][0], acct["id"], principal, approved_rate,
                 "VARIABLE" if chance(0.15) else "FIXED", term, freq, disb, first_due, schedule[-1][1], principal))
    loan_id = cur.fetchone()[0]
    cur.executemany("INSERT INTO loan.loan_schedule (loan_account_id, installment_number, due_date, principal_due, interest_due, total_due, "
                    "principal_balance_after, installment_status) VALUES (%s,%s,%s,%s,%s,%s,%s,'SCHEDULED')",
                    [(loan_id,) + row for row in schedule])
    cur.execute("INSERT INTO loan.loan_status_history (loan_account_id, old_status, new_status, change_reason, changed_at) VALUES (%s,NULL,'ACTIVE','Loan disbursed',%s)",
                (loan_id, at))
    if code == "LN_AUTO":
        cur.execute("INSERT INTO loan.collateral (loan_account_id, collateral_type, description, appraised_value, appraisal_date, lien_registered, city_id, registration_number) "
                    "VALUES (%s,'VEHICLE','Financed vehicle',%s,%s,true,%s,%s)",
                    (loan_id, tx.money(float(principal) * rng.uniform(1.05, 1.3)), today, actor.city_id, "".join(rng.choices(VIN_CHARS, k=17))))
    elif code == "MTG_FIXED":
        cur.execute("INSERT INTO loan.collateral (loan_account_id, collateral_type, description, appraised_value, appraisal_date, lien_registered, city_id, registration_number) "
                    "VALUES (%s,'PROPERTY','Residential property',%s,%s,true,%s,%s)",
                    (loan_id, tx.money(float(principal) * rng.uniform(1.15, 1.5)), today, actor.city_id, f"TITLE-{rng.randint(10 ** 7, 10 ** 8 - 1)}"))
    elif chance(0.05):
        cur.execute("INSERT INTO loan.collateral (loan_account_id, collateral_type, description, appraised_value, appraisal_date, lien_registered) "
                    "VALUES (%s,'DEPOSIT','Pledged savings',%s,%s,false)", (loan_id, tx.money(float(principal) * 1.1), today))
    if code == "LN_PERSONAL" and lctx.individuals and chance(0.35 if (seg == "STUDENT" or score < 640) else 0.04):
        g = rng.choice(lctx.individuals)
        if g != actor.customer_id:
            full = chance(0.6)
            cur.execute("INSERT INTO loan.guarantor (loan_account_id, customer_id, guarantee_type, guarantee_amount, start_date) VALUES (%s,%s,%s,%s,%s)",
                        (loan_id, g, "FULL" if full else "LIMITED", None if full else tx.money(float(principal) * 0.5), today))
    tx.post_transaction(cur, t, acct["id"], "LOAN_DISBURSEMENT", principal, "BRANCH" if channel == "BRANCH" else "WEB", at,
                        description=f"Loan disbursement {loan_number}", gl_code=rule["gl"],
                        branch_id=branch_id if channel == "BRANCH" else None)
    return "loan_disbursed"


def chance(p):
    return rng.random() < p


def run_applications(cur, t, lctx, actors, n, at_fn=tx.utc_now) -> Counter:
    out = Counter()
    for _ in range(n):
        out[apply_for_loan(cur, t, lctx, actors, at_fn()) or "skipped"] += 1
    return out