"""Transaction events. Every money movement goes through post_transaction().

One business event = one DB transaction: txn.transaction + two ledger entries + balance update.
Ledger rule: for every account, balance = sum(CREDIT) - sum(DEBIT) of its ledger entries
(credit card accounts therefore go negative when money is owed).
"""
import calendar
import math
import random
import secrets
from collections import Counter, namedtuple
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from itertools import accumulate

from faker import Faker

from data.seed_data import BRAND_WORDS

rng = random.Random()
fake = Faker("en_CA")

Merchant = namedtuple("Merchant", "id name mcc city_id country")

# gl_code on the bank side of each event
GL_FOR = {
    "DEPOSIT_CASH": "1010", "ATM_DEPOSIT": "1020", "ATM_WITHDRAWAL": "1020", "SALARY_CREDIT": "1300",
    "ETRANSFER_IN": "1310", "ETRANSFER_OUT": "1310", "BILL_PAYMENT": "2200", "POS_PURCHASE": "1330",
    "ONLINE_PURCHASE": "1330", "INTERNAL_OUT": "2200", "INTERNAL_IN": "2200",
    "INTEREST_CREDIT": "5100", "MONTHLY_FEE": "4310", "INTEREST_CHARGE": "4200", "CARD_PAYMENT": "2200",
}
# mcc: (weight, median_amount, online_probability)
MCC_PROFILE = {
    "5411": (22, 62, 0.05), "5812": (12, 38, 0.10), "5814": (14, 12, 0.10), "5541": (9, 55, 0.0),
    "4111": (4, 4, 0.0), "4121": (4, 22, 0.40), "4511": (1, 420, 0.90), "7011": (1, 190, 0.70),
    "5311": (4, 70, 0.30), "5651": (4, 65, 0.40), "5732": (2, 250, 0.50), "5200": (3, 90, 0.10),
    "5999": (5, 30, 0.50), "5912": (6, 28, 0.05), "8011": (1, 90, 0.0), "4814": (2, 70, 0.80),
    "4900": (2, 110, 0.80), "7832": (2, 30, 0.30), "7995": (0.4, 90, 1.0), "6051": (0.3, 400, 1.0),
    "4829": (0.3, 300, 1.0), "5967": (0.4, 45, 1.0),
}
FUNDING_MEDIAN = {"CHQ_BASIC": 1500, "CHQ_PREMIUM": 12000, "SAV_STD": 3000, "SAV_HIGH": 8000, "TFSA_STD": 5000,
                  "RRSP_STD": 6000, "SAV_USD": 2000, "BUS_CHQ": 15000}
INCOME_MID = {"<25K": 18000, "25K-50K": 37000, "50K-100K": 72000, "100K-200K": 140000, "200K+": 260000}
EMPLOYERS = [f"{w} {s}" for w in BRAND_WORDS for s in ("Corp", "Group", "Services")]
CASH_ACCOUNT_TYPES = ("CHEQUING", "SAVINGS", "TFSA", "RRSP", "BUSINESS")


class InsufficientFunds(Exception):
    pass


class AccountNotActive(Exception):
    pass


def money(x) -> Decimal:
    return Decimal(str(round(x, 2)))


def chance(p):
    return rng.random() < p


def lognorm(median, sigma, lo, hi):
    return min(max(rng.lognormvariate(math.log(median), sigma), lo), hi)


def utc_now():
    return datetime.now(timezone.utc)


# ---------- context ----------
@dataclass
class TCtx:
    gl: dict
    txn_types: dict
    channels: dict
    merchants: list
    by_city: dict
    by_mcc: dict
    atms_by_city: dict
    usd_rate: Decimal


def _rows(cur, sql):
    cur.execute(sql)
    return cur.fetchall()


def load_tctx(cur) -> TCtx:
    gl = dict(_rows(cur, "SELECT gl_code, gl_account_id FROM txn.gl_account"))
    types = {c: (i, d) for c, i, d in _rows(cur, "SELECT type_code, transaction_type_id, direction FROM ref.transaction_type")}
    channels = dict(_rows(cur, "SELECT channel_code, channel_id FROM ref.channel"))
    merchants = [Merchant(*r) for r in _rows(
        cur, "SELECT m.merchant_id, m.merchant_name, m.mcc_code, m.city_id, p.country_code FROM txn.merchant m "
             "JOIN ref.city c ON c.city_id = m.city_id JOIN ref.province p ON p.province_id = c.province_id")]
    atms = _rows(cur, "SELECT atm_id, city_id, is_cash_deposit_enabled FROM ops.atm_terminal WHERE atm_status = 'ACTIVE'")
    rate = _rows(cur, "SELECT rate FROM ref.fx_rate WHERE from_currency_code = 'USD' AND to_currency_code = 'CAD' "
                      "ORDER BY rate_date DESC LIMIT 1")
    if not (gl and types and channels and merchants and rate):
        raise RuntimeError("Setup data missing (GL accounts, merchants, FX rates). Run POST /seed/all first.")
    by_city, by_mcc, atms_by_city = {}, {}, {}
    for m in merchants:
        by_city.setdefault(m.city_id, []).append(m)
        by_mcc.setdefault(m.mcc, []).append(m)
    for atm_id, city_id, dep in atms:
        atms_by_city.setdefault(city_id, []).append((atm_id, dep))
    return TCtx(gl, types, channels, merchants, by_city, by_mcc, atms_by_city, rate[0][0])


@dataclass
class Actor:
    customer_id: int
    ctype: str
    city_id: int
    employment: str | None
    income_band: str | None
    weight: float
    accounts: list = field(default_factory=list)
    cards: list = field(default_factory=list)
    payees: list = field(default_factory=list)
    devices: list = field(default_factory=list)


class Actors:
    def __init__(self, items):
        if not items:
            raise RuntimeError("No active customers with accounts. Run POST /cust/onboard first.")
        self.items = items
        self.cum = list(accumulate(a.weight for a in items))

    def pick(self) -> Actor:
        return rng.choices(self.items, cum_weights=self.cum)[0]


def load_actors(cur) -> Actors:
    actors = {}
    for cid, ctype, city_id, emp, band in _rows(cur, """
        SELECT c.customer_id, c.customer_type, COALESCE(ad.city_id, br.city_id), i.employment_status, i.annual_income_band
        FROM cust.customer c
        JOIN ops.branch br ON br.branch_id = c.home_branch_id
        LEFT JOIN cust.customer_address ad ON ad.customer_id = c.customer_id AND ad.is_current AND ad.address_type IN ('HOME','BUSINESS')
        LEFT JOIN cust.customer_individual i ON i.customer_id = c.customer_id
        WHERE c.customer_status = 'ACTIVE'"""):
        w = 1.0 / (0.15 + ((cid * 2654435761) % 1000) / 1000.0)
        actors[cid] = Actor(cid, ctype, city_id, emp, band, w)
    for cid, aid, code, ptype, cur_, branch_id, opened in _rows(cur, """
        SELECT h.customer_id, a.account_id, p.product_code, p.product_type, a.currency_code, a.branch_id, a.opened_date
        FROM acct.account_holder h JOIN acct.account a ON a.account_id = h.account_id
        JOIN ref.product p ON p.product_id = a.product_id
        WHERE a.account_status = 'ACTIVE' AND h.removed_date IS NULL"""):
        if cid in actors:
            actors[cid].accounts.append({"id": aid, "code": code, "type": ptype, "currency": cur_, "branch": branch_id, "opened": opened})
    for card_id, cid, aid, ctype in _rows(cur, "SELECT card_id, customer_id, account_id, card_type FROM card.card WHERE card_status = 'ACTIVE'"):
        if cid in actors:
            actors[cid].cards.append({"id": card_id, "type": ctype, "account_id": aid})
    for pid, cid, ptype, name, ref, inst in _rows(cur, "SELECT payee_id, customer_id, payee_type, payee_name, payee_account_ref, payee_institution FROM txn.payee WHERE is_active"):
        if cid in actors:
            actors[cid].payees.append({"id": pid, "type": ptype, "name": name, "ref": ref, "inst": inst})
    for did, cid, dtype in _rows(cur, "SELECT device_id, customer_id, device_type FROM cust.customer_device"):
        if cid in actors:
            actors[cid].devices.append({"id": did, "type": dtype})
    return Actors([a for a in actors.values() if a.accounts])


# ---------- the posting core ----------
ACCOUNT_SQL = """
SELECT a.current_balance, a.currency_code, a.account_status,
       COALESCE((SELECT o.limit_amount FROM acct.overdraft_limit o WHERE o.account_id = a.account_id AND o.is_current LIMIT 1), 0)
     + COALESCE((SELECT k.credit_limit FROM card.card k WHERE k.account_id = a.account_id AND k.card_type = 'CREDIT' LIMIT 1), 0)
FROM acct.account a WHERE a.account_id = %s FOR UPDATE OF a"""


def account_state(cur, account_id):
    """(balance, currency, status, limit). Locks the account row for this DB transaction."""
    cur.execute(ACCOUNT_SQL, (account_id,))
    return cur.fetchone()


def post_transaction(cur, t: TCtx, account_id, type_code, amount, channel, at, description=None,
                     atm_id=None, branch_id=None, source_id=None, gl_code=None, gl_splits=None):
    amount = money(amount)
    tt_id, direction = t.txn_types[type_code]
    bal, currency, status, lim = account_state(cur, account_id)
    if status != "ACTIVE":
        raise AccountNotActive(account_id)
    new_bal = bal + (amount if direction == "CREDIT" else -amount)
    if direction == "DEBIT" and new_bal + lim < 0:
        raise InsufficientFunds(account_id)
    at = at.astimezone(timezone.utc)
    d = at.date()
    cur.execute("INSERT INTO txn.transaction (transaction_date, source_system_id, account_id, transaction_type_id, channel_id, amount, "
                "currency_code, direction, transaction_status, initiated_at, posted_at, balance_after, description, atm_id, branch_id) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'POSTED',%s,%s,%s,%s,%s,%s) RETURNING transaction_id",
                (d, source_id or "SIM-" + secrets.token_hex(12), account_id, tt_id, t.channels[channel], amount, currency,
                 direction, at, at, new_bal, (description or "")[:200] or None, atm_id, branch_id))
    txn_id = cur.fetchone()[0]
    mine, bank = ("CREDIT", "DEBIT") if direction == "CREDIT" else ("DEBIT", "CREDIT")
    lines = [(c, money(a)) for c, a in (gl_splits or [(gl_code or GL_FOR[type_code], amount)]) if money(a) > 0]
    if sum(a for _, a in lines) != amount:
        raise ValueError(f"GL lines {lines} do not add up to {amount}")
    cur.executemany("INSERT INTO txn.ledger_entry (transaction_id, transaction_date, entry_seq, account_id, gl_account_id, entry_type, amount, currency_code) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                    [(txn_id, d, 1, account_id, None, mine, amount, currency)]
                    + [(txn_id, d, 2 + i, None, t.gl[c], bank, a, currency) for i, (c, a) in enumerate(lines)])
    cur.execute("UPDATE acct.account SET current_balance = %s, available_balance = %s, last_transaction_date = %s WHERE account_id = %s",
                (new_bal, new_bal + lim, d, account_id))
    cur.execute("UPDATE cust.customer SET last_activity_date = %s WHERE customer_id IN "
                "(SELECT customer_id FROM acct.account_holder WHERE account_id = %s) "
                "AND (last_activity_date IS NULL OR last_activity_date < %s)", (d, account_id, d))
    return {"id": txn_id, "date": d, "balance_after": new_bal, "amount": amount}


def record_failed(cur, t: TCtx, account_id, type_code, amount, channel, at, reason):
    """A transaction that did not go through: no ledger entries, no balance change."""
    tt_id, direction = t.txn_types[type_code]
    cur.execute("SELECT currency_code FROM acct.account WHERE account_id = %s", (account_id,))
    currency = cur.fetchone()[0]
    at = at.astimezone(timezone.utc)
    cur.execute("INSERT INTO txn.transaction (transaction_date, source_system_id, account_id, transaction_type_id, channel_id, amount, "
                "currency_code, direction, transaction_status, initiated_at, description) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'FAILED',%s,%s) RETURNING transaction_id",
                (at.date(), "SIM-" + secrets.token_hex(12), account_id, tt_id, t.channels[channel], money(amount), currency,
                 direction, at, reason))
    return {"id": cur.fetchone()[0], "date": at.date()}


def _card_txn(cur, card_id, merchant_id, txn, amount, orig_amount, orig_cur, mode, intl, online, status, reason, city_id, ip, at):
    at = at.astimezone(timezone.utc)
    cur.execute("INSERT INTO card.card_transaction (authorization_date, card_id, merchant_id, transaction_id, transaction_date, amount, currency_code, "
                "original_amount, original_currency_code, entry_mode, is_international, is_online, auth_status, decline_reason, auth_code, "
                "terminal_city_id, ip_address, authorized_at, settled_at) "
                "VALUES (%s,%s,%s,%s,%s,%s,'CAD',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::inet,%s,%s)",
                (at.date(), card_id, merchant_id, txn["id"] if txn else None, txn["date"] if txn else None, money(amount),
                 orig_amount, orig_cur, mode, intl, online, status, reason, f"{rng.randint(0, 999999):06d}",
                 city_id, ip, at, at if status == "APPROVED" else None))


def _ip():
    return f"{rng.choice([24, 50, 64, 72, 99, 142, 174, 198, 205])}.{rng.randint(0, 255)}.{rng.randint(0, 255)}.{rng.randint(1, 254)}"


# ---------- helpers for events ----------
def _cash_accounts(a, at, currency="CAD"):
    return [x for x in a.accounts if x["type"] in CASH_ACCOUNT_TYPES and x["currency"] == currency and x["opened"] <= at.date()]


def _chequing(a, at):
    c = [x for x in _cash_accounts(a, at) if x["type"] in ("CHEQUING", "BUSINESS")]
    return c[0] if c else None


def _debit_card(a, account_id):
    c = [k for k in a.cards if k["type"] == "DEBIT" and k["account_id"] == account_id]
    return c[0] if c else None


def pick_merchant(t: TCtx, a: Actor, online: bool):
    mccs = list(MCC_PROFILE)
    if online:
        mcc = rng.choices(mccs, [MCC_PROFILE[m][0] * MCC_PROFILE[m][2] for m in mccs])[0]
        return rng.choice(t.by_mcc[mcc])
    pool = t.merchants if chance(0.05) else t.by_city.get(a.city_id, [])  # 5% of in-person spend happens while travelling
    pool = [m for m in pool if MCC_PROFILE[m.mcc][2] < 1]
    if not pool:
        return None
    return rng.choices(pool, [MCC_PROFILE[m.mcc][0] * (1 - MCC_PROFILE[m.mcc][2]) for m in pool])[0]


# ---------- events (each returns a label, or None when skipped) ----------
def ev_card_purchase(cur, t, a, at):
    cards = [k for k in a.cards if next((x for x in a.accounts if x["id"] == k["account_id"]), {"opened": date.max})["opened"] <= at.date()]
    if not cards:
        return None
    credit = [k for k in cards if k["type"] == "CREDIT"]
    debit = [k for k in cards if k["type"] == "DEBIT"]
    card = rng.choice(credit) if credit and (not debit or chance(0.55)) else (rng.choice(debit) if debit else rng.choice(credit))
    online = chance(0.15)
    m = pick_merchant(t, a, online)
    if not m:
        return None
    intl = m.country != "CA"
    base = lognorm(MCC_PROFILE[m.mcc][1], 0.7, 1.0, 4000.0)
    if intl:
        orig_amount, orig_cur, amount = money(base), "USD", money(base * float(t.usd_rate))
    else:
        orig_amount, orig_cur, amount = None, None, money(base)
    mode = "ONLINE" if online else rng.choices(["TAP", "CHIP", "SWIPE"], [55, 40, 5])[0]
    city, ip = (None, _ip()) if online else (m.city_id, None)
    bal, _, _, lim = account_state(cur, card["account_id"])
    reason = None
    if bal + lim < amount:
        reason = "LIMIT_EXCEEDED" if card["type"] == "CREDIT" else "INSUFFICIENT_FUNDS"
    elif chance(0.01):
        reason = "DO_NOT_HONOR"
    if reason:
        _card_txn(cur, card["id"], m.id, None, amount, orig_amount, orig_cur, mode, intl, online, "DECLINED", reason, city, ip, at)
        return "card_declined"
    txn = post_transaction(cur, t, card["account_id"], "ONLINE_PURCHASE" if online else "POS_PURCHASE", amount,
                           "WEB" if online else "POS", at, description=m.name)
    _card_txn(cur, card["id"], m.id, txn, amount, orig_amount, orig_cur, mode, intl, online, "APPROVED", None, city, ip, at)
    return "card_purchase"


def ev_atm_withdrawal(cur, t, a, at):
    acct = _chequing(a, at)
    card = _debit_card(a, acct["id"]) if acct else None
    atms = t.atms_by_city.get(a.city_id)
    if not card or not atms:
        return None
    atm_id = rng.choice(atms)[0]
    amount = rng.choices([20, 40, 60, 80, 100, 200, 300, 500], [10, 12, 12, 8, 25, 18, 8, 7])[0]
    bal, _, _, lim = account_state(cur, acct["id"])
    if bal + lim < amount:
        _card_txn(cur, card["id"], None, None, amount, None, None, "ATM", False, False, "DECLINED", "INSUFFICIENT_FUNDS", a.city_id, None, at)
        return "card_declined"
    txn = post_transaction(cur, t, acct["id"], "ATM_WITHDRAWAL", amount, "ATM", at, description="ATM withdrawal", atm_id=atm_id)
    _card_txn(cur, card["id"], None, txn, amount, None, None, "ATM", False, False, "APPROVED", None, a.city_id, None, at)
    return "atm_withdrawal"


def ev_cash_deposit(cur, t, a, at):
    accts = _cash_accounts(a, at)
    if not accts:
        return None
    acct = rng.choice(accts)
    business = a.ctype == "BUSINESS"
    amount = lognorm(2000, 1.0, 20, 80000) if business else lognorm(300, 0.9, 20, 9500)
    amount = round(amount / 5) * 5 or 20
    atms = [x for x in t.atms_by_city.get(a.city_id, []) if x[1]]
    card = _debit_card(a, acct["id"])
    if atms and card and chance(0.3):
        atm_id = rng.choice(atms)[0]
        txn = post_transaction(cur, t, acct["id"], "ATM_DEPOSIT", amount, "ATM", at, description="ATM cash deposit", atm_id=atm_id)
        _card_txn(cur, card["id"], None, txn, amount, None, None, "ATM", False, False, "APPROVED", None, a.city_id, None, at)
        return "atm_deposit"
    post_transaction(cur, t, acct["id"], "DEPOSIT_CASH", amount, "BRANCH", at, description="Cash deposit", branch_id=acct["branch"])
    return "cash_deposit"


def ev_internal_transfer(cur, t, a, at):
    if a.ctype != "INDIVIDUAL":
        return None
    accts = _cash_accounts(a, at)
    if len(accts) < 2:
        return None
    src, dst = rng.sample(accts, 2)
    amount = money(lognorm(400, 0.8, 10, 5000))
    bal, _, _, lim = account_state(cur, src["id"])
    if bal + lim < amount:
        return None
    out = post_transaction(cur, t, src["id"], "INTERNAL_OUT", amount, rng.choice(["MOBILE", "WEB"]), at, description="Transfer to own account")
    inn = post_transaction(cur, t, dst["id"], "INTERNAL_IN", amount, "WEB", at, description="Transfer from own account")
    cur.execute("INSERT INTO txn.transfer (transfer_type, from_account_id, to_account_id, debit_transaction_id, debit_transaction_date, "
                "credit_transaction_id, credit_transaction_date, amount, currency_code, transfer_status, initiated_at, completed_at) "
                "VALUES ('INTERNAL',%s,%s,%s,%s,%s,%s,%s,'CAD','COMPLETED',%s,%s)",
                (src["id"], dst["id"], out["id"], out["date"], inn["id"], inn["date"], amount, at, at))
    return "internal_transfer"


def ev_etransfer_out(cur, t, a, at):
    acct = _chequing(a, at)
    people = [p for p in a.payees if p["type"] == "PERSON"]
    if not acct or not people:
        return None
    p = rng.choice(people)
    amount = money(lognorm(120, 0.9, 5, 3000))
    channel = rng.choice(["MOBILE", "MOBILE", "WEB"])
    bal, _, _, lim = account_state(cur, acct["id"])
    if bal + lim < amount:
        record_failed(cur, t, acct["id"], "ETRANSFER_OUT", amount, channel, at, "Insufficient funds")
        return "etransfer_failed"
    txn = post_transaction(cur, t, acct["id"], "ETRANSFER_OUT", amount, channel, at, description=f"e-Transfer to {p['name']}")
    ref = "C" + "".join(rng.choices("ABCDEFGHJKLMNPQRSTUVWXYZ23456789", k=8))
    cur.execute("INSERT INTO txn.transfer (transfer_type, from_account_id, debit_transaction_id, debit_transaction_date, external_recipient_name, "
                "external_institution, external_account_ref, interac_reference, amount, currency_code, transfer_status, initiated_at, completed_at) "
                "VALUES ('ETRANSFER',%s,%s,%s,%s,%s,%s,%s,%s,'CAD','COMPLETED',%s,%s)",
                (acct["id"], txn["id"], txn["date"], p["name"][:150], (p["inst"] or "")[:100] or None, p["ref"][:40], ref, amount, at, at))
    return "etransfer_out"


def ev_etransfer_in(cur, t, a, at):
    acct = _chequing(a, at)
    if not acct:
        return None
    post_transaction(cur, t, acct["id"], "ETRANSFER_IN", lognorm(150, 0.9, 5, 5000), "WEB", at, description=f"e-Transfer from {fake.name()}")
    return "etransfer_in"


def ev_bill_payment(cur, t, a, at):
    acct = _chequing(a, at)
    billers = [p for p in a.payees if p["type"] == "BILLER"]
    if not acct or not billers:
        return None
    p = rng.choice(billers)
    amount = money(lognorm(90, 0.5, 10, 1500))
    channel = rng.choice(["MOBILE", "WEB"])
    bal, _, _, lim = account_state(cur, acct["id"])
    ok = bal + lim >= amount
    txn = (post_transaction(cur, t, acct["id"], "BILL_PAYMENT", amount, channel, at, description=f"Bill payment {p['name']}") if ok
           else record_failed(cur, t, acct["id"], "BILL_PAYMENT", amount, channel, at, "Insufficient funds"))
    cur.execute("INSERT INTO txn.bill_payment (transaction_id, transaction_date, payee_id, bill_reference, scheduled_date, confirmation_number, payment_status) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s)",
                (txn["id"], txn["date"], p["id"], str(rng.randint(10 ** 8, 10 ** 11)), at.date(),
                 "CN" + str(rng.randint(10 ** 9, 10 ** 10 - 1)), "PAID" if ok else "FAILED"))
    return "bill_paid" if ok else "bill_failed"


EVENTS = [("card_purchase", 62, ev_card_purchase), ("atm_withdrawal", 8, ev_atm_withdrawal),
          ("etransfer_out", 7, ev_etransfer_out), ("etransfer_in", 5, ev_etransfer_in),
          ("bill_payment", 8, ev_bill_payment), ("internal_transfer", 4, ev_internal_transfer),
          ("cash_deposit", 6, ev_cash_deposit)]


def run_random_events(cur, t, actors: Actors, n, at_fn=utc_now) -> Counter:
    out = Counter()
    weights = [e[1] for e in EVENTS]
    for _ in range(n):
        name, _, fn = rng.choices(EVENTS, weights)[0]
        label = fn(cur, t, actors.pick(), at_fn())
        out[label or f"skipped_{name}"] += 1
    return out


# ---------- batch jobs ----------
def fund_new_accounts(cur, t: TCtx, now=None, until: date | None = None) -> int:
    """First deposit for every cash-type account that never had a transaction (balances start at 0)."""
    now = now or utc_now()
    cur.execute("""SELECT a.account_id, p.product_code, a.currency_code, a.branch_id, a.opened_date
                   FROM acct.account a JOIN ref.product p ON p.product_id = a.product_id
                   WHERE a.last_transaction_date IS NULL AND a.account_status = 'ACTIVE'
                     AND p.product_type IN ('CHEQUING','SAVINGS','TFSA','RRSP','BUSINESS')
                     AND (%s::date IS NULL OR a.opened_date <= %s::date)
                   ORDER BY a.opened_date, a.account_id""", (until, until))
    n = 0
    for aid, code, _, branch_id, opened in cur.fetchall():
        amount = round(lognorm(FUNDING_MEDIAN.get(code, 1000), 0.8, 50, 250000), 2)
        at = now if opened >= now.date() else datetime.combine(opened, time(rng.randint(10, 16), rng.randint(0, 59)), tzinfo=timezone.utc)
        if chance(0.35):
            post_transaction(cur, t, aid, "DEPOSIT_CASH", amount, "BRANCH", at, description="Opening deposit", branch_id=branch_id)
        else:
            post_transaction(cur, t, aid, "ETRANSFER_IN", amount, "WEB", at, description="Opening deposit")
        n += 1
    # credit card accounts are never funded: their available balance is just the limit
    cur.execute("UPDATE acct.account a SET available_balance = a.current_balance + k.credit_limit FROM card.card k "
                "WHERE k.account_id = a.account_id AND k.card_type = 'CREDIT' AND a.last_transaction_date IS NULL")
    return n


def run_payroll(cur, t: TCtx, actors: Actors, day: date, now=None) -> int:
    """Pay salaries and pensions due on `day`. Safe to re-run (deterministic source ids)."""
    now = now or utc_now()
    last = calendar.monthrange(day.year, day.month)[1]
    n = 0
    for a in actors.items:
        if a.ctype != "INDIVIDUAL" or a.employment not in ("EMPLOYED", "RETIRED") or a.income_band not in INCOME_MID:
            continue
        at0 = datetime.combine(day, time(5, 30), tzinfo=timezone.utc)
        acct = _chequing(a, at0)
        if not acct:
            continue
        mode = 0 if a.employment == "RETIRED" else a.customer_id % 3
        if mode == 0:
            due, periods = day.day == last, 12
        elif mode == 1:
            due, periods = day.weekday() == 4 and ((day - date(2026, 1, 2)).days // 7) % 2 == a.customer_id % 2, 26
        else:
            due, periods = day.day in (15, last), 24
        if not due:
            continue
        src = f"PAY-{acct['id']}-{day:%Y%m%d}"
        cur.execute("SELECT 1 FROM txn.transaction WHERE transaction_date = %s AND source_system_id = %s", (day, src))
        if cur.fetchone():
            continue
        annual = INCOME_MID[a.income_band] * (0.5 if a.employment == "RETIRED" else 0.76)
        amount = annual / periods * rng.uniform(0.97, 1.03)
        at = min(at0 + timedelta(minutes=rng.randint(0, 90)), now)
        post_transaction(cur, t, acct["id"], "SALARY_CREDIT", amount, "WEB", at,
                         description=("PENSION " if a.employment == "RETIRED" else "PAYROLL ") + EMPLOYERS[a.customer_id % len(EMPLOYERS)],
                         source_id=src)
        n += 1
    return n