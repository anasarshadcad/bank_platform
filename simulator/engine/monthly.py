"""Monthly jobs, run on the 1st for the month that just ended (the "period").

 1. deposit interest is credited to accounts        (INTEREST_CREDIT, posted on the 1st)
 2. monthly account fees are charged or waived      (acct.account_fee)
 3. account statements are produced                 (acct.account_statement)
 4. credit card statements are produced             (card.card_statement + card.card_charge)
 5. card interest, late fees and card fees are posted on the card accounts (they show up on the NEXT statement)

Card payments happen daily (run_card_payments), on a payment day chosen per statement.
Every step skips what already exists, so re-running a month is safe.
"""
import calendar
import random
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

from engine import transactions as tx
from engine.partitions import add_months

rng = tx.rng
CENT = Decimal("0.01")
INTEREST_SQL = """
SELECT b.account_id, round(sum(b.closing_balance * r.annual_rate / 100 / 365), 2)
FROM acct.account_balance_daily b
JOIN acct.account a ON a.account_id = b.account_id
JOIN acct.interest_rate_history r ON r.product_id = a.product_id AND r.rate_type = 'DEPOSIT'
     AND b.balance_date >= r.valid_from AND (r.valid_to IS NULL OR b.balance_date <= r.valid_to)
     AND b.closing_balance >= r.tier_min_balance AND (r.tier_max_balance IS NULL OR b.closing_balance <= r.tier_max_balance)
WHERE b.balance_date BETWEEN %(s)s AND %(e)s AND b.closing_balance > 0 AND a.account_status = 'ACTIVE'
GROUP BY 1 HAVING round(sum(b.closing_balance * r.annual_rate / 100 / 365), 2) >= 0.01
ORDER BY 1"""


def month_end(period_start: date) -> date:
    return period_start.replace(day=calendar.monthrange(period_start.year, period_start.month)[1])


def _post_at(post_date: date, now: datetime) -> datetime:
    return min(datetime.combine(post_date, time(6, 0), tzinfo=timezone.utc) + timedelta(minutes=rng.randint(0, 120)), now)


def _exists(cur, d: date, src: str) -> bool:
    cur.execute("SELECT 1 FROM txn.transaction WHERE transaction_date = %s AND source_system_id = %s", (d, src))
    return cur.fetchone() is not None


def run_monthly(cur, t, period_start: date, now=None) -> Counter:
    now = now or tx.utc_now()
    end = month_end(period_start)
    post_date = end + timedelta(days=1)
    if post_date > now.date():
        raise ValueError(f"{period_start:%B %Y} is not finished yet (run this on or after {post_date}).")
    res, p = Counter(), {"s": period_start, "e": end}
    ym = f"{period_start:%Y%m}"

    # 1. interest on deposits
    cur.execute(INTEREST_SQL, p)
    for acct_id, interest in cur.fetchall():
        src = f"INT-{acct_id}-{ym}"
        if _exists(cur, post_date, src):
            continue
        try:
            tx.post_transaction(cur, t, acct_id, "INTEREST_CREDIT", interest, "WEB", _post_at(post_date, now),
                                description=f"Interest {period_start:%b %Y}", source_id=src)
            res["interest_credits"] += 1
        except tx.AccountNotActive:
            pass

    # 2. monthly account fees (chequing and business accounts)
    cur.execute("SELECT fee_type_id FROM ref.fee_type WHERE fee_code = 'MONTHLY_FEE'")
    fee_type_id = cur.fetchone()[0]
    cur.execute("""SELECT a.account_id, p.default_monthly_fee, p.min_balance_required, a.currency_code, s.segment_code,
                          (SELECT min(b.closing_balance) FROM acct.account_balance_daily b
                           WHERE b.account_id = a.account_id AND b.balance_date BETWEEN %(s)s AND %(e)s)
                   FROM acct.account a JOIN ref.product p ON p.product_id = a.product_id
                   JOIN acct.account_holder h ON h.account_id = a.account_id AND h.holder_role = 'PRIMARY'
                   JOIN cust.customer c ON c.customer_id = h.customer_id JOIN ref.customer_segment s ON s.segment_id = c.segment_id
                   WHERE a.account_status = 'ACTIVE' AND a.opened_date <= %(e)s AND p.default_monthly_fee > 0
                     AND p.product_type IN ('CHEQUING','BUSINESS') ORDER BY a.account_id""", p)
    for acct_id, fee, min_bal, currency, segment, min_close in cur.fetchall():
        cur.execute("SELECT 1 FROM acct.account_fee WHERE account_id = %s AND fee_type_id = %s AND fee_date = %s", (acct_id, fee_type_id, post_date))
        if cur.fetchone():
            continue
        reason = None
        if segment == "STUDENT":
            reason = "Student plan"
        elif min_bal > 0 and min_close is not None and min_close >= min_bal:
            reason = "Minimum balance maintained"
        elif not _funds(cur, acct_id, fee):
            reason = "Insufficient funds"
        txn = None
        if not reason:
            txn = tx.post_transaction(cur, t, acct_id, "MONTHLY_FEE", fee, "WEB", _post_at(post_date, now),
                                      description=f"Monthly account fee {period_start:%b %Y}", source_id=f"FEE-{acct_id}-{ym}")
        cur.execute("INSERT INTO acct.account_fee (account_id, fee_type_id, fee_date, amount, currency_code, fee_status, waiver_reason, transaction_id, transaction_date) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (acct_id, fee_type_id, post_date, fee, currency, "WAIVED" if reason else "CHARGED", reason,
                     txn["id"] if txn else None, txn["date"] if txn else None))
        res["fees_waived" if reason else "fees_charged"] += 1

    # 3. account statements
    cur.execute("""
        INSERT INTO acct.account_statement (account_id, period_start, period_end, opening_balance, closing_balance, total_credits, total_debits,
                                            total_fees, interest_earned, generated_at, delivery_method)
        SELECT a.account_id, %(s)s, %(e)s, f.opening_balance, l.closing_balance, g.cr, g.dr, COALESCE(x.fees, 0), COALESCE(x.interest, 0), %(gen)s,
               (ARRAY['ONLINE','ONLINE','ONLINE','EMAIL','PAPER'])[1 + floor(random() * 5)::int]
        FROM acct.account a JOIN ref.product p ON p.product_id = a.product_id
        JOIN LATERAL (SELECT opening_balance FROM acct.account_balance_daily b WHERE b.account_id = a.account_id
                      AND b.balance_date BETWEEN %(s)s AND %(e)s ORDER BY b.balance_date LIMIT 1) f ON true
        JOIN LATERAL (SELECT closing_balance FROM acct.account_balance_daily b WHERE b.account_id = a.account_id
                      AND b.balance_date BETWEEN %(s)s AND %(e)s ORDER BY b.balance_date DESC LIMIT 1) l ON true
        JOIN (SELECT account_id, sum(total_credits) cr, sum(total_debits) dr FROM acct.account_balance_daily
              WHERE balance_date BETWEEN %(s)s AND %(e)s GROUP BY 1) g ON g.account_id = a.account_id
        LEFT JOIN (SELECT t.account_id, sum(t.amount) FILTER (WHERE tt.type_code IN ('MONTHLY_FEE','OVERDRAFT_FEE')) fees,
                          sum(t.amount) FILTER (WHERE tt.type_code = 'INTEREST_CREDIT') interest
                   FROM txn.transaction t JOIN ref.transaction_type tt ON tt.transaction_type_id = t.transaction_type_id
                   WHERE t.transaction_date BETWEEN %(s)s AND %(e)s AND t.transaction_status = 'POSTED' GROUP BY 1) x ON x.account_id = a.account_id
        WHERE p.product_type <> 'CREDIT_CARD'
          AND NOT EXISTS (SELECT 1 FROM acct.account_statement st WHERE st.account_id = a.account_id AND st.period_start = %(s)s)""",
                {**p, "gen": _post_at(post_date, now)})
    res["account_statements"] = cur.rowcount

    # 4. credit card statements
    _card_statements(cur, p, post_date, now, res)
    # 5. interest, late fees and card fees for the new period
    _card_charges(cur, t, period_start, post_date, now, res)
    return res


def _funds(cur, account_id, amount) -> bool:
    bal, _, status, lim = tx.account_state(cur, account_id)
    return status == "ACTIVE" and bal + lim >= amount


def _card_statements(cur, p, post_date, now, res):
    cur.execute("SELECT fee_code, fee_type_id FROM ref.fee_type WHERE fee_code IN ('CARD_ANNUAL_FEE','CARD_LATE_FEE')")
    fee_ids = dict(cur.fetchall())
    cur.execute("""SELECT t.account_id, tt.type_code, sum(t.amount) FROM txn.transaction t
                   JOIN ref.transaction_type tt ON tt.transaction_type_id = t.transaction_type_id
                   JOIN card.card k ON k.account_id = t.account_id AND k.card_type = 'CREDIT'
                   WHERE t.transaction_date BETWEEN %(s)s AND %(e)s AND t.transaction_status = 'POSTED' GROUP BY 1, 2""", p)
    sums = defaultdict(dict)
    for acct_id, code, amount in cur.fetchall():
        sums[acct_id][code] = amount
    cur.execute("""SELECT k.card_id, k.account_id, k.credit_limit FROM card.card k JOIN acct.account a ON a.account_id = k.account_id
                   WHERE k.card_type = 'CREDIT' AND a.opened_date <= %(e)s
                     AND NOT EXISTS (SELECT 1 FROM card.card_statement s WHERE s.card_id = k.card_id AND s.period_start = %(s)s)
                   ORDER BY k.card_id""", p)
    for card_id, acct_id, limit in cur.fetchall():
        cur.execute("""SELECT (SELECT opening_balance FROM acct.account_balance_daily WHERE account_id = %(a)s AND balance_date BETWEEN %(s)s AND %(e)s ORDER BY balance_date LIMIT 1),
                              (SELECT closing_balance FROM acct.account_balance_daily WHERE account_id = %(a)s AND balance_date BETWEEN %(s)s AND %(e)s ORDER BY balance_date DESC LIMIT 1)""",
                    {**p, "a": acct_id})
        opening, closing_bal = cur.fetchone()
        if opening is None:
            continue
        s = sums.get(acct_id, {})
        prev, closing = -opening, -closing_bal  # amounts owed
        purchases = s.get("POS_PURCHASE", Decimal(0)) + s.get("ONLINE_PURCHASE", Decimal(0))
        payments, fees, interest = s.get("INTERNAL_IN", Decimal(0)), s.get("MONTHLY_FEE", Decimal(0)), s.get("INTEREST_CHARGE", Decimal(0))
        if prev == 0 and closing == 0 and not (purchases or payments or fees or interest):
            continue
        if prev + purchases + fees + interest - payments != closing:
            res["card_statement_mismatch"] += 1
        minimum = Decimal(0) if closing <= 0 else min(closing, max(Decimal("10"), (closing * Decimal("0.03")).quantize(CENT)))
        cur.execute("INSERT INTO card.card_statement (card_id, period_start, period_end, statement_date, due_date, previous_balance, purchases_total, payments_total, "
                    "fees_total, interest_total, closing_balance, minimum_due, credit_limit, payment_status) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING statement_id",
                    (card_id, p["s"], p["e"], post_date, post_date + timedelta(days=21), prev, purchases, payments, fees, interest,
                     closing, minimum, limit, "PAID" if closing <= 0 else "UNPAID"))
        stmt_id = cur.fetchone()[0]
        cur.execute("""SELECT t.transaction_date, tt.type_code, t.amount, t.description FROM txn.transaction t
                       JOIN ref.transaction_type tt ON tt.transaction_type_id = t.transaction_type_id
                       WHERE t.account_id = %(a)s AND t.transaction_date BETWEEN %(s)s AND %(e)s AND t.transaction_status = 'POSTED'
                         AND tt.type_code IN ('MONTHLY_FEE','INTEREST_CHARGE') ORDER BY t.transaction_date, t.transaction_id""", {**p, "a": acct_id})
        for d, code, amount, desc in cur.fetchall():
            is_fee = code == "MONTHLY_FEE"
            late = is_fee and (desc or "").startswith("Late")
            cur.execute("INSERT INTO card.card_charge (card_statement_id, fee_type_id, charge_type, amount, charge_date, description) VALUES (%s,%s,%s,%s,%s,%s)",
                        (stmt_id, fee_ids.get("CARD_LATE_FEE" if late else "CARD_ANNUAL_FEE") if is_fee else None,
                         "FEE" if is_fee else "INTEREST", amount, d, desc))
        res["card_statements"] += 1


def _card_charges(cur, t, period_start, post_date, now, res):
    ym = f"{period_start:%Y%m}"
    cur.execute("SELECT p.product_code, r.annual_rate FROM acct.interest_rate_history r JOIN ref.product p ON p.product_id = r.product_id "
                "WHERE r.rate_type = 'CARD_PURCHASE' AND r.is_current")
    rates = dict(cur.fetchall())
    # interest and late fees on the previous statement if it was not paid in full
    cur.execute("""SELECT s.statement_id, k.account_id, p.product_code, s.closing_balance, s.payment_status,
                          s.closing_balance - COALESCE((SELECT sum(cp.amount) FROM card.card_payment cp WHERE cp.card_statement_id = s.statement_id), 0)
                   FROM card.card_statement s JOIN card.card k ON k.card_id = s.card_id
                   JOIN acct.account a ON a.account_id = k.account_id JOIN ref.product p ON p.product_id = a.product_id
                   WHERE s.period_start = %s AND s.payment_status <> 'PAID' AND s.closing_balance > 0 ORDER BY s.statement_id""",
                (add_months(period_start, -1),))
    for _, acct_id, code, closing, status, remaining in cur.fetchall():
        if remaining <= 0:
            continue
        interest = tx.money(float(remaining) * float(rates.get(code, 20.99)) / 100 / 12)
        for kind, amount, gl, desc in (("CINT", interest, "4200", f"Interest {period_start:%b %Y}"),
                                       ("CLATE", Decimal("40.00") if status == "OVERDUE" else Decimal(0), "4350", "Late payment fee")):
            src = f"{kind}-{acct_id}-{ym}"
            if amount <= 0 or _exists(cur, post_date, src):
                continue
            try:
                tx.post_transaction(cur, t, acct_id, "INTEREST_CHARGE" if kind == "CINT" else "MONTHLY_FEE", amount, "WEB",
                                    _post_at(post_date, now), description=desc, source_id=src, gl_code=gl)
                res["card_interest" if kind == "CINT" else "card_late_fees"] += 1
            except tx.InsufficientFunds:
                res["card_charges_skipped_no_room"] += 1
    # monthly card fee (rewards cards)
    cur.execute("SELECT a.account_id, p.default_monthly_fee FROM acct.account a JOIN ref.product p ON p.product_id = a.product_id "
                "WHERE p.product_type = 'CREDIT_CARD' AND p.default_monthly_fee > 0 AND a.account_status = 'ACTIVE' AND a.opened_date <= %s ORDER BY 1",
                (post_date - timedelta(days=1),))
    for acct_id, fee in cur.fetchall():
        src = f"CFEE-{acct_id}-{ym}"
        if _exists(cur, post_date, src):
            continue
        try:
            tx.post_transaction(cur, t, acct_id, "MONTHLY_FEE", fee, "WEB", _post_at(post_date, now),
                                description="Rewards card monthly fee", source_id=src, gl_code="4320")
            res["card_fees"] += 1
        except tx.InsufficientFunds:
            res["card_charges_skipped_no_room"] += 1


# ---------- daily: credit card payments ----------
def run_card_payments(cur, t, day: date, now=None) -> Counter:
    now = now or tx.utc_now()
    res = Counter()
    cur.execute("UPDATE card.card_statement SET payment_status = 'OVERDUE' WHERE due_date < %s AND payment_status = 'UNPAID'", (day,))
    res["statements_overdue"] = cur.rowcount
    cur.execute("""SELECT s.statement_id, k.card_id, k.account_id, k.customer_id, s.statement_date, s.closing_balance, s.minimum_due
                   FROM card.card_statement s JOIN card.card k ON k.card_id = s.card_id
                   WHERE s.payment_status IN ('UNPAID','PARTIAL','OVERDUE') AND s.closing_balance > 0 AND s.statement_date <= %s
                     AND NOT EXISTS (SELECT 1 FROM card.card_payment cp WHERE cp.card_statement_id = s.statement_id)
                   ORDER BY s.statement_id""", (day,))
    for sid, card_id, card_acct, cust_id, stmt_date, closing, minimum in cur.fetchall():
        r = random.Random(f"cardpay{sid}")
        behaviour = r.choices(["FULL", "MINIMUM", "PARTIAL", "AUTO_PAY", "NONE"], [48, 17, 20, 12, 3])[0]
        pay_day = stmt_date + timedelta(days=21 if behaviour == "AUTO_PAY" else r.randint(2, 20))
        if behaviour == "NONE" or pay_day > day:
            continue
        amount = (closing if behaviour in ("FULL", "AUTO_PAY") else minimum if behaviour == "MINIMUM"
                  else min(closing, max(minimum, (closing * Decimal(str(round(r.uniform(0.2, 0.8), 2)))).quantize(CENT))))
        cur.execute("""SELECT a.account_id FROM acct.account_holder h JOIN acct.account a ON a.account_id = h.account_id
                       JOIN ref.product p ON p.product_id = a.product_id
                       WHERE h.customer_id = %s AND p.product_type IN ('CHEQUING','BUSINESS') AND a.account_status = 'ACTIVE'
                         AND a.currency_code = 'CAD' ORDER BY a.account_id LIMIT 1""", (cust_id,))
        payer = cur.fetchone()
        if not payer or not _funds(cur, payer[0], amount):
            continue  # try again tomorrow
        at = min(datetime.combine(day, time(14, 0), tzinfo=timezone.utc) + timedelta(minutes=rng.randint(0, 240)), now)
        tx.post_transaction(cur, t, payer[0], "CARD_PAYMENT", amount, "WEB", at, description="Credit card payment", source_id=f"CP-{sid}-D")
        credit = tx.post_transaction(cur, t, card_acct, "INTERNAL_IN", amount, "WEB", at, description="Payment received - thank you", source_id=f"CP-{sid}-C")
        cur.execute("INSERT INTO card.card_payment (card_statement_id, transaction_id, transaction_date, amount, payment_date, payment_type) VALUES (%s,%s,%s,%s,%s,%s)",
                    (sid, credit["id"], credit["date"], amount, day, behaviour))
        cur.execute("UPDATE card.card_statement SET payment_status = %s WHERE statement_id = %s", ("PAID" if amount >= closing else "PARTIAL", sid))
        res["card_payments"] += 1
    return res