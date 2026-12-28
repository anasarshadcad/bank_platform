"""Fraud and money-laundering scenarios (step 11).

Normal customers sometimes become victims or launder money. Every scenario posts REAL transactions through the same posting
core as normal activity, so the ledger, balances and statements stay correct. Each scenario transaction carries a
source_system_id like  SCN-STRUCT-ab12cd-03  (SCN - scenario code - case id - step). That is the ground truth: the detectors
of step 12 must find these, and you can measure how well (GET /scenarios/truth).

Fraud : CARDTEST, CARDVEL, TRAVEL, TAKEOVER, RISKYMCC
AML   : STRUCT (several cash deposits just under 10,000 over days), LARGECASH, RAPID, HIGHRISK, SANCTION
"""
import secrets
from collections import Counter
from datetime import datetime, time, timedelta, timezone

from engine import logins
from engine import transactions as tx
from engine.live_loop import poisson

rng = tx.rng
UTC = timezone.utc
HIGH_RISK_MCC = ["7995", "6051", "4829", "5967"]
WIRE_OK = ["GB", "AE", "CN", "PH", "IN", "PK", "MX", "FR", "DE", "AU"]
HIGH_RISK, SANCTIONED = ["MM"], ["IR", "KP", "SY", "RU", "BY"]


def _tag(code, case, n):
    return f"SCN-{code}-{case}-{n:02d}"


def _ts(at0, seconds, scale):
    return at0 + timedelta(seconds=seconds * scale)


def _cards(a, at):
    ids = {x["id"] for x in a.accounts if x["opened"] <= at.date()}
    return [k for k in a.cards if k["account_id"] in ids]


def _victim_card(cur, actors, at, need=0):
    for _ in range(60):
        a = actors.pick()
        cards = _cards(a, at)
        if not cards:
            continue
        k = rng.choice(cards)
        bal, _, status, lim = tx.account_state(cur, k["account_id"])
        if status == "ACTIVE" and bal + lim >= need:
            return a, k
    return None, None


def _pick_funded(cur, actors, at, need, business=False):
    for _ in range(80):
        a = actors.pick()
        if business and a.ctype != "BUSINESS":
            continue
        acct = tx._chequing(a, at)
        if acct and tx.account_state(cur, acct["id"])[0] >= need:
            return a, acct
    return None, None


def _purchase(cur, t, a, card, m, amount, at, src, ip, online=True):
    intl = m.country != "CA"
    if intl:
        orig, ocur, amt = tx.money(amount), "USD", tx.money(float(amount) * float(t.usd_rate))
    else:
        orig, ocur, amt = None, None, tx.money(amount)
    mode = "ONLINE" if online else "CHIP"
    city, ipx = (None, ip) if online else (m.city_id, None)
    bal, _, status, lim = tx.account_state(cur, card["account_id"])
    if status != "ACTIVE" or bal + lim < amt:
        tx._card_txn(cur, card["id"], m.id, None, amt, orig, ocur, mode, intl, online, "DECLINED",
                     "LIMIT_EXCEEDED" if card["type"] == "CREDIT" else "INSUFFICIENT_FUNDS", city, ipx, at)
        return False
    txn = tx.post_transaction(cur, t, card["account_id"], "ONLINE_PURCHASE" if online else "POS_PURCHASE", amt,
                              "WEB" if online else "POS", at, description=m.name, source_id=src)
    tx._card_txn(cur, card["id"], m.id, txn, amt, orig, ocur, mode, intl, online, "APPROVED", None, city, ipx, at)
    return True


def _decline(cur, t, card, m, amount, at, ip):
    tx._card_txn(cur, card["id"], m.id, None, tx.money(amount), None, None, "ONLINE", m.country != "CA", True, "DECLINED",
                 "SUSPECTED_FRAUD", None, ip, at)


def _transfer(cur, ttype, acct_id, txn, name, inst, ref, country, amount, at):
    cur.execute("INSERT INTO txn.transfer (transfer_type, from_account_id, debit_transaction_id, debit_transaction_date, external_recipient_name, "
                "external_institution, external_account_ref, destination_country_code, interac_reference, amount, currency_code, transfer_status, "
                "initiated_at, completed_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'CAD','COMPLETED',%s,%s)",
                (ttype, acct_id, txn["id"], txn["date"], name[:150], inst[:100], ref[:40], country,
                 ("C" + "".join(rng.choices("ABCDEFGHJKLMNPQRSTUVWXYZ23456789", k=8))) if ttype == "ETRANSFER" else None,
                 tx.money(amount), at, at))


def _send(cur, t, acct_id, amount, at, src, kind, country="CA"):
    """Money leaves the bank by wire or e-transfer to a stranger."""
    name = tx.fake.name()
    if kind == "WIRE":
        txn = tx.post_transaction(cur, t, acct_id, "WIRE_OUT", amount, "WEB", at, description=f"Wire to {name}", gl_code="1320", source_id=src)
        _transfer(cur, "WIRE", acct_id, txn, name, tx.fake.company()[:60] + " Bank", secrets.token_hex(8).upper(), country, amount, at)
    else:
        txn = tx.post_transaction(cur, t, acct_id, "ETRANSFER_OUT", amount, "MOBILE", at, description=f"e-Transfer to {name}", source_id=src)
        _transfer(cur, "ETRANSFER", acct_id, txn, name, "External bank", secrets.token_hex(6), "CA", amount, at)
    return txn


# ----------------------------------------------------------------- fraud
def card_testing(sch, cur, t, actors, at0, scale):
    a, card = _victim_card(cur, actors, at0)
    if not card:
        return None
    case, ip = secrets.token_hex(3), tx._ip()
    for i in range(rng.randint(6, 10)):
        at, m, amt = _ts(at0, i * rng.randint(20, 50), scale), tx.pick_merchant(t, a, True), round(rng.uniform(0.5, 4.99), 2)
        if tx.chance(0.35):
            _decline(cur, t, card, m, amt, at, ip)
        else:
            _purchase(cur, t, a, card, m, amt, at, _tag("CARDTEST", case, i), ip)
    if tx.chance(0.7):  # the thief cashes out once the card is confirmed to work
        _purchase(cur, t, a, card, tx.pick_merchant(t, a, True), round(rng.uniform(250, 1800), 2), _ts(at0, rng.randint(900, 2400), scale),
                  _tag("CARDTEST", case, 90), ip)
    return "fraud_card_testing"


def card_velocity(sch, cur, t, actors, at0, scale):
    a, card = _victim_card(cur, actors, at0, need=800)
    if not card:
        return None
    case, ip = secrets.token_hex(3), tx._ip()
    for i in range(rng.randint(10, 13)):
        _purchase(cur, t, a, card, tx.pick_merchant(t, a, True), round(rng.uniform(30, 250), 2),
                  _ts(at0, i * rng.randint(20, 40), scale), _tag("CARDVEL", case, i), ip)
    return "fraud_card_velocity"


def impossible_travel(sch, cur, t, actors, at0, scale):
    a, card = _victim_card(cur, actors, at0, need=1000)
    if not card:
        return None
    home = [m for m in t.by_city.get(a.city_id, []) if m.country == "CA" and tx.MCC_PROFILE[m.mcc][2] < 1]
    far = [m for m in t.merchants if m.country != "CA" and tx.MCC_PROFILE[m.mcc][2] < 1]  # foreign merchants are US cities (NY, Houston, Miami...)
    if not home or not far:
        return None
    case, far_m = secrets.token_hex(3), rng.choice(far)
    _purchase(cur, t, a, card, rng.choice(home), round(rng.uniform(20, 120), 2), at0, _tag("TRAVEL", case, 0), None, online=False)
    for i in range(1, rng.randint(3, 4)):
        _purchase(cur, t, a, card, far_m, round(rng.uniform(80, 600), 2), _ts(at0, 5400 + i * rng.randint(600, 1500), scale),
                  _tag("TRAVEL", case, i), None, online=False)
    return "fraud_impossible_travel"


def account_takeover(sch, cur, t, actors, at0, scale):
    a, acct = _pick_funded(cur, actors, at0, 2500)
    if not acct:
        return None
    case, ip = secrets.token_hex(3), tx._ip()
    _, abroad = logins._city_pools(t)
    city, country = rng.choice(abroad)
    cur.execute("INSERT INTO cust.customer_device (customer_id, device_fingerprint, device_type, os_name, first_seen_at, last_seen_at, is_trusted) "
                "VALUES (%s,%s,'DESKTOP',%s,%s,%s,false) RETURNING device_id",
                (a.customer_id, secrets.token_hex(16), rng.choice(["Windows", "macOS"]), at0, at0))
    dev = cur.fetchone()[0]
    n = rng.randint(5, 9)
    for i in range(n):
        logins._insert(cur, t, _ts(at0, i * rng.randint(20, 80), scale), a.customer_id, dev, "WEB", ip, city, country, "FAILED",
                       rng.choice(logins.FAIL_REASONS), True, True)
    t_in = _ts(at0, n * 80 + 30, scale)
    logins._insert(cur, t, t_in, a.customer_id, dev, "WEB", ip, city, country, "SUCCESS", None, True, True)
    bal = float(tx.account_state(cur, acct["id"])[0])
    at = t_in + timedelta(seconds=rng.randint(600, 3600) * scale)
    if tx.chance(0.5):
        amount = max(2000, round(bal * rng.uniform(0.55, 0.9) / 50) * 50)
        _send(cur, t, acct["id"], amount, at, _tag("TAKEOVER", case, 0), "WIRE", rng.choice(WIRE_OK))
    else:
        left = bal * 0.95
        for i in range(rng.randint(1, 3)):
            amount = rng.randint(2000, 3000)
            if amount > left:
                break
            _send(cur, t, acct["id"], amount, at + timedelta(seconds=i * rng.randint(120, 900) * scale), _tag("TAKEOVER", case, i), "ETRANSFER")
            left -= amount
    return "fraud_account_takeover"


def risky_merchants(sch, cur, t, actors, at0, scale):
    pool = [m for mcc in HIGH_RISK_MCC for m in t.by_mcc.get(mcc, [])]
    a, card = _victim_card(cur, actors, at0, need=1500)
    if not pool or not card:
        return None
    case, ip = secrets.token_hex(3), tx._ip()
    for i in range(rng.randint(2, 4)):
        _purchase(cur, t, a, card, rng.choice(pool), round(rng.uniform(600, 3500), 2), _ts(at0, i * rng.randint(300, 3600), scale),
                  _tag("RISKYMCC", case, i), ip)
    return "fraud_risky_merchant"


# ------------------------------------------------------------------- AML
def _struct_deposit(cur, t, acct, amount, at, src):
    tx.post_transaction(cur, t, acct["id"], "DEPOSIT_CASH", amount, "BRANCH", at, description="Cash deposit", branch_id=acct["branch"], source_id=src)


def structuring(sch, cur, t, actors, at0, scale):
    a = actors.pick()
    accts = tx._cash_accounts(a, at0)
    if not accts:
        return None
    acct, case = rng.choice(accts), secrets.token_hex(3)
    n = rng.randint(3, 6)
    span = rng.randint(max(4, n), 8)
    amounts = [round(rng.uniform(8000, 9950) / 50) * 50 for _ in range(n)]
    d0 = at0.date()
    if scale < 1:  # "just now" mode: everything within a couple of hours
        for i, amt in enumerate(amounts):
            _struct_deposit(cur, t, acct, amt, _ts(at0, i * 1800, 1.0), _tag("STRUCT", case, i))
        return "aml_structuring"
    offsets = sorted(rng.sample(range(span), n))
    if sch.last_day and d0 + timedelta(days=offsets[-1]) > sch.last_day:
        return None
    for i, (off, amt) in enumerate(zip(offsets, amounts)):
        task = ("struct", acct, amt, _tag("STRUCT", case, i))
        if off == 0:
            _struct_deposit(cur, t, acct, amt, at0, task[3])
        else:
            sch.pending.setdefault(d0 + timedelta(days=off), []).append(task)
    return "aml_structuring"


def large_cash(sch, cur, t, actors, at0, scale):
    for _ in range(40):
        a = actors.pick()
        if tx.chance(0.6) and a.ctype != "BUSINESS":
            continue
        accts = tx._cash_accounts(a, at0)
        if accts:
            acct = rng.choice(accts)
            amount = round(rng.uniform(10000, 60000) / 100) * 100
            tx.post_transaction(cur, t, acct["id"], "DEPOSIT_CASH", amount, "BRANCH", at0, description="Cash deposit",
                                branch_id=acct["branch"], source_id=_tag("LARGECASH", secrets.token_hex(3), 0))
            return "aml_large_cash"
    return None


def rapid_movement(sch, cur, t, actors, at0, scale):
    for _ in range(40):
        a = actors.pick()
        acct = tx._chequing(a, at0)
        if acct:
            break
    else:
        return None
    case = secrets.token_hex(3)
    amt_in = round(rng.uniform(6000, 30000) / 50) * 50
    if tx.chance(0.6):
        tx.post_transaction(cur, t, acct["id"], "WIRE_IN", amt_in, "WEB", at0, description="Incoming wire", gl_code="1320", source_id=_tag("RAPID", case, 0))
    else:
        tx.post_transaction(cur, t, acct["id"], "ETRANSFER_IN", amt_in, "WEB", at0, description="e-Transfer received", source_id=_tag("RAPID", case, 0))
    out_total, k = round(amt_in * rng.uniform(0.92, 0.98), 2), rng.randint(2, 3)
    w = [rng.uniform(0.5, 1.5) for _ in range(k)]
    pieces = [round(out_total * x / sum(w), 2) for x in w]
    pieces[-1] = round(out_total - sum(pieces[:-1]), 2)
    hours = sorted(rng.uniform(1, 9) for _ in range(k))
    for i, (amt, h) in enumerate(zip(pieces, hours), 1):
        _send(cur, t, acct["id"], amt, _ts(at0, h * 3600, scale), _tag("RAPID", case, i), "WIRE", rng.choice(WIRE_OK))
    return "aml_rapid_movement"


def risky_country(sch, cur, t, actors, at0, scale):
    a, acct = _pick_funded(cur, actors, at0, 1500)
    if not acct:
        return None
    bal = float(tx.account_state(cur, acct["id"])[0])
    sanctioned = tx.chance(0.4)
    amount = round(rng.uniform(1000, min(20000, bal * 0.7)) / 10) * 10
    country = rng.choice(SANCTIONED if sanctioned else HIGH_RISK)
    _send(cur, t, acct["id"], amount, at0, _tag("SANCTION" if sanctioned else "HIGHRISK", secrets.token_hex(3), 0), "WIRE", country)
    return "aml_sanctioned_country" if sanctioned else "aml_high_risk_country"


# code: (weight, function, earliest UTC hour, latest UTC hour). Branch work happens in Toronto business hours (14-21 UTC).
SCENARIOS = {
    "CARDTEST": (18, card_testing, 0, 10), "CARDVEL": (14, card_velocity, 0, 10), "TRAVEL": (12, impossible_travel, 0, 8),
    "TAKEOVER": (14, account_takeover, 0, 10), "RISKYMCC": (12, risky_merchants, 0, 10),
    "STRUCT": (10, structuring, 14, 20), "LARGECASH": (8, large_cash, 14, 20), "RAPID": (10, rapid_movement, 0, 6),
    "RISK": (8, risky_country, 0, 10),
}


class Scheduler:
    """Starts scenarios during a simulated day and carries multi-day ones (structuring) to the days they continue."""

    def __init__(self, per_day=0.8, last_day=None):
        self.per_day, self.last_day, self.pending, self.last_error = per_day, last_day, {}, None

    def _start(self, conn, cur, t, actors, kind, at0, scale, res):
        try:
            with conn.transaction():
                label = SCENARIOS[kind][1](self, cur, t, actors, at0, scale)
            res[label or f"scn_skipped_{kind.lower()}"] += 1
        except Exception as e:
            if type(e).__name__ == "OperationalError":
                raise
            self.last_error = f"{kind}: {type(e).__name__}: {e}"[:300]
            res[f"scn_error_{kind.lower()}"] += 1

    def run_day(self, cur, conn, t, actors, d, eod) -> Counter:
        res = Counter()
        for _, acct, amt, src in self.pending.pop(d, []):
            try:
                with conn.transaction():
                    _struct_deposit(cur, t, acct, amt, datetime.combine(d, time(rng.randint(14, 20), rng.randint(0, 59)), tzinfo=UTC), src)
                res["aml_structuring_deposit"] += 1
            except Exception as e:
                if type(e).__name__ == "OperationalError":
                    raise
                self.last_error = f"struct task: {type(e).__name__}: {e}"[:300]
                res["scn_error_struct"] += 1
        kinds = list(SCENARIOS)
        for _ in range(poisson(self.per_day)):
            kind = rng.choices(kinds, [SCENARIOS[k][0] for k in kinds])[0]
            lo, hi = SCENARIOS[kind][2:]
            at0 = datetime.combine(d, time(rng.randint(lo, hi), rng.randint(0, 59), rng.randint(0, 59)), tzinfo=UTC)
            self._start(conn, cur, t, actors, kind, at0, 1.0, res)
        return res

    def run_now(self, cur, conn, t, actors, kind=None, scale=0.03) -> Counter:
        """Inject one scenario that just happened (all steps squeezed into the last hour or so)."""
        res = Counter()
        kinds = list(SCENARIOS)
        kind = kind or rng.choices(kinds, [SCENARIOS[k][0] for k in kinds])[0]
        self._start(conn, cur, t, actors, kind, tx.utc_now() - timedelta(minutes=50), scale, res)
        return res