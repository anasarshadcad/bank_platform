"""Daily jobs. Re-running the same day creates no duplicates and repeats the same random decisions.

start of day : loan instalments due today are paid or missed, arrears are tracked, overdue loans may be cured or default
end of day   : daily balances, overdraft usage and teller drawer reconciliation. Run it for a FINISHED day:
               a day that already has its balance rows is not recalculated.
"""
import random
from collections import Counter
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

from engine import monthly
from engine import transactions as tx

rng = tx.rng
REC_GL = {"LN_PERSONAL": "1110", "LN_AUTO": "1120", "MTG_FIXED": "1130"}
MISS_P = {"A": 0.005, "B": 0.01, "C": 0.04, "D": 0.12, "E": 0.25}  # chance of skipping a payment, by credit grade
LATE_FEE = Decimal("25.00")
DPD = "(%(day)s::date - s.due_date)"
BUCKET = f"CASE WHEN {DPD} < 30 THEN '1-29' WHEN {DPD} < 60 THEN '30-59' WHEN {DPD} < 90 THEN '60-89' ELSE '90+' END"


def _roll(key, day: date, p: float) -> bool:
    """Random decision that is the same every time the same job is re-run for the same day."""
    return random.Random(f"{key}|{day}").random() < p


def _at(day: date, now: datetime) -> datetime:
    return min(datetime.combine(day, time(12, 0), tzinfo=timezone.utc) + timedelta(minutes=rng.randint(0, 300)), now)


def _set_status(cur, loan_id, old, new, reason, at):
    cur.execute("UPDATE loan.loan_account SET loan_status = %s WHERE loan_account_id = %s", (new, loan_id))
    cur.execute("INSERT INTO loan.loan_status_history (loan_account_id, old_status, new_status, change_reason, changed_at) VALUES (%s,%s,%s,%s,%s)",
                (loan_id, old, new, reason, at))


def _has_funds(cur, account_id, amount) -> bool:
    bal, _, status, lim = tx.account_state(cur, account_id)
    return status == "ACTIVE" and bal + lim >= amount


# ---------- loans ----------
DUE_SQL = """
SELECT s.schedule_id, s.loan_account_id, s.installment_number, s.principal_due, s.interest_due, s.total_due, s.due_date,
       l.account_id, l.loan_number, l.loan_status, p.product_code, COALESCE(c.risk_grade, 'C'),
       (SELECT max(x.installment_number) FROM loan.loan_schedule x WHERE x.loan_account_id = l.loan_account_id)
FROM loan.loan_schedule s
JOIN loan.loan_account l ON l.loan_account_id = s.loan_account_id
JOIN ref.product p ON p.product_id = l.product_id
LEFT JOIN loan.credit_check c ON c.application_id = l.application_id
"""


def _pay_installment(cur, t, r, day, at, fee=Decimal("0")):
    sched_id, loan_id, no, princ, intr, total, due, acct_id, loan_no, lstatus, code, grade, last_no = r
    splits = [(REC_GL[code], princ), ("4100", intr), ("4350", fee)]
    txn = tx.post_transaction(cur, t, acct_id, "LOAN_REPAYMENT", total + fee, "WEB", at,
                              description=f"Loan payment {loan_no}", gl_splits=splits)
    cur.execute("INSERT INTO loan.loan_payment (loan_account_id, schedule_id, transaction_id, transaction_date, payment_date, amount_paid, "
                "principal_paid, interest_paid, late_fee_paid, payment_type) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'REGULAR')",
                (loan_id, sched_id, txn["id"], txn["date"], day, total + fee, princ, intr, fee))
    cur.execute("UPDATE loan.loan_schedule SET installment_status = 'PAID' WHERE schedule_id = %s", (sched_id,))
    cur.execute("UPDATE loan.loan_account SET outstanding_principal = outstanding_principal - %s WHERE loan_account_id = %s", (princ, loan_id))


def _after_payment(cur, loan_id, status, day, at, res):
    cur.execute("SELECT count(*) FILTER (WHERE installment_status IN ('SCHEDULED','OVERDUE','PARTIAL')), "
                "count(*) FILTER (WHERE installment_status = 'OVERDUE') FROM loan.loan_schedule WHERE loan_account_id = %s", (loan_id,))
    open_, overdue = cur.fetchone()
    if open_ == 0:
        _set_status(cur, loan_id, status, "PAID_OFF", "Final instalment paid", at)
        res["loans_paid_off"] += 1
    elif overdue == 0 and status == "DELINQUENT":
        _set_status(cur, loan_id, "DELINQUENT", "ACTIVE", "Arrears cleared", at)
        res["arrears_cleared"] += 1


def run_start_of_day(cur, t, day: date, now=None) -> Counter:
    now = now or tx.utc_now()
    res = Counter()
    # 1. instalments due today
    cur.execute(DUE_SQL + "WHERE s.due_date = %s AND s.installment_status = 'SCHEDULED' AND l.loan_status IN ('ACTIVE','DELINQUENT') "
                          "ORDER BY s.schedule_id", (day,))
    for r in cur.fetchall():
        at = _at(day, now)
        if not tx.chance(MISS_P.get(r[11], 0.04)) and _has_funds(cur, r[7], r[5]):
            _pay_installment(cur, t, r, day, at)
            _after_payment(cur, r[1], r[9], day, at, res)
            res["payments"] += 1
        else:
            cur.execute("UPDATE loan.loan_schedule SET installment_status = 'OVERDUE' WHERE schedule_id = %s", (r[0],))
            if r[9] == "ACTIVE":
                _set_status(cur, r[1], "ACTIVE", "DELINQUENT", "Missed payment", at)
            res["missed_payments"] += 1
    # 2. arrears records for everything overdue before today
    params = {"day": day, "fee": LATE_FEE}
    cur.execute(f"""UPDATE loan.loan_delinquency d SET days_past_due = {DPD}, delinquency_bucket = {BUCKET}, overdue_amount = s.total_due,
                    is_npa = {DPD} >= 90, npa_date = CASE WHEN {DPD} >= 90 THEN COALESCE(d.npa_date, %(day)s::date) END
                    FROM loan.loan_schedule s WHERE s.schedule_id = d.schedule_id AND s.installment_status = 'OVERDUE'
                    AND s.due_date < %(day)s::date AND d.resolved_date IS NULL""", params)
    cur.execute(f"""INSERT INTO loan.loan_delinquency (loan_account_id, schedule_id, days_past_due, overdue_amount, delinquency_bucket,
                    is_npa, npa_date, late_fee_charged, detected_date)
                    SELECT s.loan_account_id, s.schedule_id, {DPD}, s.total_due, {BUCKET}, {DPD} >= 90,
                           CASE WHEN {DPD} >= 90 THEN %(day)s::date END, %(fee)s, %(day)s::date
                    FROM loan.loan_schedule s WHERE s.installment_status = 'OVERDUE' AND s.due_date < %(day)s::date
                    AND NOT EXISTS (SELECT 1 FROM loan.loan_delinquency d WHERE d.schedule_id = s.schedule_id)""", params)
    # 3. some customers catch up (instalment plus late fee)
    cur.execute(DUE_SQL + "WHERE s.installment_status = 'OVERDUE' AND s.due_date < %s AND l.loan_status = 'DELINQUENT' ORDER BY s.schedule_id", (day,))
    for r in cur.fetchall():
        if _roll(f"cure{r[0]}", day, 0.12) and _has_funds(cur, r[7], r[5] + LATE_FEE):
            at = _at(day, now)
            _pay_installment(cur, t, r, day, at, LATE_FEE)
            cur.execute("UPDATE loan.loan_delinquency SET resolved_date = %s WHERE schedule_id = %s AND resolved_date IS NULL", (day, r[0]))
            _after_payment(cur, r[1], "DELINQUENT", day, at, res)
            res["late_payments_cured"] += 1
    # 4. 120+ days past due means default
    cur.execute("SELECT DISTINCT l.loan_account_id FROM loan.loan_delinquency d JOIN loan.loan_account l ON l.loan_account_id = d.loan_account_id "
                "WHERE d.resolved_date IS NULL AND d.days_past_due >= 120 AND l.loan_status = 'DELINQUENT'")
    for (loan_id,) in cur.fetchall():
        _set_status(cur, loan_id, "DELINQUENT", "DEFAULTED", "Defaulted: 120+ days past due", _at(day, now))
        res["defaults"] += 1
    # 5. rare early payoffs (only if the account can cover it)
    cur.execute("SELECT l.loan_account_id, l.account_id, l.outstanding_principal, l.loan_number, p.product_code FROM loan.loan_account l "
                "JOIN ref.product p ON p.product_id = l.product_id WHERE l.loan_status = 'ACTIVE' AND l.outstanding_principal > 0 ORDER BY 1")
    for loan_id, acct_id, outstanding, loan_no, code in cur.fetchall():
        if not _roll(f"payoff{loan_id}", day, 0.0004):
            continue
        penalty = tx.money(float(outstanding) * 0.01) if code == "MTG_FIXED" else Decimal("0")
        if not _has_funds(cur, acct_id, outstanding + penalty):
            continue
        at = _at(day, now)
        txn = tx.post_transaction(cur, t, acct_id, "LOAN_REPAYMENT", outstanding + penalty, "WEB", at, description=f"Loan payoff {loan_no}",
                                  gl_splits=[(REC_GL[code], outstanding), ("4350", penalty)])
        cur.execute("INSERT INTO loan.loan_payment (loan_account_id, transaction_id, transaction_date, payment_date, amount_paid, principal_paid, "
                    "interest_paid, late_fee_paid, payment_type) VALUES (%s,%s,%s,%s,%s,%s,0,%s,'PAYOFF') RETURNING loan_payment_id",
                    (loan_id, txn["id"], txn["date"], day, outstanding + penalty, outstanding, penalty))
        pay_id = cur.fetchone()[0]
        cur.execute("INSERT INTO loan.loan_prepayment (loan_account_id, loan_payment_id, prepayment_type, prepayment_date, amount, penalty_amount, "
                    "new_maturity_date, is_foreclosure) VALUES (%s,%s,'FULL_PAYOFF',%s,%s,%s,%s,false)", (loan_id, pay_id, day, outstanding, penalty, day))
        cur.execute("UPDATE loan.loan_schedule SET installment_status = 'WAIVED' WHERE loan_account_id = %s AND installment_status = 'SCHEDULED'", (loan_id,))
        cur.execute("UPDATE loan.loan_account SET outstanding_principal = 0 WHERE loan_account_id = %s", (loan_id,))
        _set_status(cur, loan_id, "ACTIVE", "PAID_OFF", "Paid off early", at)
        res["payoffs"] += 1
    # 6. credit card payments that fall due today
    res.update(monthly.run_card_payments(cur, t, day, now))
    return res


# ---------- end of day ----------
def run_end_of_day(cur, day: date) -> Counter:
    res = Counter()
    p = {"day": day}
    cur.execute("""
        INSERT INTO acct.account_balance_daily (account_id, balance_date, opening_balance, closing_balance, total_credits, total_debits, txn_count)
        SELECT a.account_id, %(day)s::date,
               COALESCE(prev.closing_balance, (SELECT COALESCE(sum(CASE l.entry_type WHEN 'CREDIT' THEN l.amount ELSE -l.amount END), 0)
                                               FROM txn.ledger_entry l WHERE l.account_id = a.account_id AND l.transaction_date < %(day)s::date)),
               COALESCE(prev.closing_balance, (SELECT COALESCE(sum(CASE l.entry_type WHEN 'CREDIT' THEN l.amount ELSE -l.amount END), 0)
                                               FROM txn.ledger_entry l WHERE l.account_id = a.account_id AND l.transaction_date < %(day)s::date))
                 + COALESCE(m.cr, 0) - COALESCE(m.dr, 0),
               COALESCE(m.cr, 0), COALESCE(m.dr, 0), COALESCE(m.n, 0)
        FROM acct.account a
        LEFT JOIN acct.account_balance_daily prev ON prev.account_id = a.account_id AND prev.balance_date = %(day)s::date - 1
        LEFT JOIN (SELECT account_id, sum(amount) FILTER (WHERE entry_type = 'CREDIT') cr, sum(amount) FILTER (WHERE entry_type = 'DEBIT') dr, count(*) n
                   FROM txn.ledger_entry WHERE transaction_date = %(day)s::date AND account_id IS NOT NULL GROUP BY 1) m ON m.account_id = a.account_id
        WHERE a.opened_date <= %(day)s::date
          AND NOT EXISTS (SELECT 1 FROM acct.account_balance_daily x WHERE x.account_id = a.account_id AND x.balance_date = %(day)s::date)""", p)
    res["balance_rows"] = cur.rowcount
    cur.execute("""
        INSERT INTO acct.overdraft_usage (account_id, usage_date, overdrawn_amount, days_overdrawn, interest_charged)
        SELECT b.account_id, b.balance_date, -b.closing_balance, COALESCE(prev.days_overdrawn, 0) + 1,
               round(-b.closing_balance * COALESCE(o.interest_rate, 21) / 100 / 365, 2)
        FROM acct.account_balance_daily b
        JOIN acct.account a ON a.account_id = b.account_id JOIN ref.product pr ON pr.product_id = a.product_id
        LEFT JOIN acct.overdraft_usage prev ON prev.account_id = b.account_id AND prev.usage_date = b.balance_date - 1
        LEFT JOIN acct.overdraft_limit o ON o.account_id = b.account_id AND o.is_current
        WHERE b.balance_date = %(day)s::date AND b.closing_balance < 0 AND pr.product_type <> 'CREDIT_CARD'
          AND NOT EXISTS (SELECT 1 FROM acct.overdraft_usage u WHERE u.account_id = b.account_id AND u.usage_date = b.balance_date)""", p)
    res["overdraft_days"] = cur.rowcount
    cur.execute("UPDATE acct.overdraft_usage u SET resolved_date = %(day)s::date FROM acct.account_balance_daily b "
                "WHERE b.account_id = u.account_id AND b.balance_date = %(day)s::date AND b.closing_balance >= 0 AND u.resolved_date IS NULL", p)
    res["teller_recons"] = _teller_recon(cur, day)
    return res


def _teller_recon(cur, day: date) -> int:
    cur.execute("SELECT t.branch_id, sum(t.amount) FROM txn.transaction t JOIN ref.transaction_type tt ON tt.transaction_type_id = t.transaction_type_id "
                "WHERE t.transaction_date = %s AND tt.type_code = 'DEPOSIT_CASH' AND t.transaction_status = 'POSTED' AND t.branch_id IS NOT NULL GROUP BY 1", (day,))
    n = 0
    for branch_id, total in cur.fetchall():
        cur.execute("SELECT employee_id FROM ops.employee WHERE branch_id = %s AND role_type = 'TELLER' AND hire_date <= %s "
                    "AND (termination_date IS NULL OR termination_date > %s) ORDER BY employee_id", (branch_id, day, day))
        tellers = [r[0] for r in cur.fetchall()]
        cur.execute("SELECT 1 FROM ops.teller_drawer_recon WHERE branch_id = %s AND recon_date = %s LIMIT 1", (branch_id, day))
        if not tellers or cur.fetchone():
            continue  # no tellers, or this branch is already reconciled for the day
        staff = rng.sample(tellers, min(3, len(tellers)))
        weights = [rng.uniform(0.5, 1.5) for _ in staff]
        for emp, w in zip(staff, weights):
            cur.execute("SELECT actual_closing_cash FROM ops.teller_drawer_recon WHERE branch_id = %s AND employee_id = %s AND recon_date < %s "
                        "ORDER BY recon_date DESC LIMIT 1", (branch_id, emp, day))
            prev = cur.fetchone()
            opening = prev[0] if prev else Decimal("10000.00")
            cash_in = tx.money(float(total) * w / sum(weights))
            cash_out = tx.money(float(cash_in) * rng.uniform(0.5, 0.9))  # over-the-counter payouts are not modelled one by one
            expected = opening + cash_in - cash_out
            r = rng.random()
            var = Decimal("0") if r < 0.92 else tx.money(rng.choice([-1, 1]) * (rng.uniform(0.01, 20) if r < 0.98 else rng.uniform(20, 200)))
            status = "BALANCED" if var == 0 else ("RESOLVED" if day < tx.utc_now().date() - timedelta(days=3) and tx.chance(0.5) else "VARIANCE")
            cur.execute("INSERT INTO ops.teller_drawer_recon (branch_id, employee_id, recon_date, opening_cash, cash_in, cash_out, expected_closing_cash, "
                        "actual_closing_cash, recon_status) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                        (branch_id, emp, day, opening, cash_in, cash_out, expected, expected + var, status))
            n += 1
    return n