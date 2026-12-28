"""Step 12: fraud and AML detectors, case management and regulatory reports.

Detectors are set-based SQL over a date range. They are idempotent: running the same range twice creates nothing new.
Rule thresholds are read from risk.fraud_rule / aml.aml_rule, so changing a threshold in those tables changes the detector.

After detection:
  * fraud alerts are grouped into cases (same customer, alerts less than 3 days apart)
  * LCTR (large cash transaction reports) are created for every cash transaction of 10,000 or more
  * analysts "work" old alerts: cases are confirmed or dismissed, AML alerts are dismissed, escalated or reported with an STR
    (the analyst decisions use the scenario ground truth, so confirmed cases are mostly the real injected ones)
"""
import json
import random
import secrets
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone

from engine import transactions as tx

UTC = timezone.utc
CASH_TYPES = ("DEPOSIT_CASH", "ATM_DEPOSIT")
SEV_PRIORITY = {"LOW": "LOW", "MEDIUM": "MEDIUM", "HIGH": "HIGH", "CRITICAL": "URGENT"}
PRIO_ORDER = ["LOW", "MEDIUM", "HIGH", "URGENT"]

# transaction -> primary account holder, used by most AML rules
HOLDER = "JOIN acct.account_holder h ON h.account_id = t.account_id AND h.holder_role = 'PRIMARY' AND h.removed_date IS NULL"
TYPE_JOIN = "JOIN ref.transaction_type tt ON tt.transaction_type_id = t.transaction_type_id"


def _rules(cur, table, id_col):
    cur.execute(f"SELECT rule_code, {id_col}, severity, COALESCE(threshold_params, '{{}}'::jsonb) FROM {table} WHERE is_active")
    return {c: (i, s, p if isinstance(p, dict) else json.loads(p)) for c, i, s, p in cur.fetchall()}


def _window(d_from: date, d_to: date):
    a = datetime.combine(d_from, time(0), tzinfo=UTC)
    b = datetime.combine(d_to + timedelta(days=1), time(0), tzinfo=UTC)
    return {"a": a, "b": b, "ad": a.date(), "bd": b.date()}


# ============================================================ FRAUD
def _burst_sql(rid, minutes, cond, reason, score, filt):
    """Alert on the first card transaction of the day that completes a burst (n events within `minutes`)."""
    return f"""
WITH base AS (
  SELECT ct.card_transaction_id, ct.authorization_date, ct.card_id, k.customer_id, ct.authorized_at, ct.amount,
         count(*) FILTER (WHERE {filt}) OVER w AS n
  FROM card.card_transaction ct JOIN card.card k ON k.card_id = ct.card_id
  WHERE ct.authorization_date >= %(ad)s - 1 AND ct.authorization_date < %(bd)s
  WINDOW w AS (PARTITION BY ct.card_id ORDER BY ct.authorized_at RANGE BETWEEN INTERVAL '{int(minutes)} minutes' PRECEDING AND CURRENT ROW)
), hit AS (
  SELECT *, row_number() OVER (PARTITION BY card_id, authorization_date ORDER BY authorized_at) rn
  FROM base WHERE ({cond}) AND {filt.replace('ct.', '')} AND authorized_at >= %(a)s AND authorized_at < %(b)s
)
INSERT INTO risk.fraud_alert (fraud_rule_id, customer_id, card_transaction_id, authorization_date, alert_score, alert_status, alert_reason, triggered_at)
SELECT {rid}, customer_id, card_transaction_id, authorization_date, {score}, 'NEW', {reason}, authorized_at + INTERVAL '30 seconds'
FROM hit h WHERE rn = 1 AND NOT EXISTS (SELECT 1 FROM risk.fraud_alert x WHERE x.fraud_rule_id = {rid}
      AND x.card_transaction_id = h.card_transaction_id AND x.authorization_date = h.authorization_date)"""


def detect_fraud(cur, w) -> Counter:
    R, out = _rules(cur, "risk.fraud_rule", "fraud_rule_id"), Counter()

    def run(code, sql, extra=None):
        if code in R:
            cur.execute(sql, {**w, **(extra or {})})
            out[code] = cur.rowcount

    if "FR_CARD_TESTING" in R:
        rid, _, p = R["FR_CARD_TESTING"]
        mx, mn = float(p.get("max_amount", 5)), int(p.get("min_txn", 5))
        run("FR_CARD_TESTING", _burst_sql(rid, p.get("window_minutes", 10), f"n >= {mn}",
            "n::text || ' tiny purchases within ' || " + str(int(p.get("window_minutes", 10))) + " || ' minutes'", 90, f"ct.amount <= {mx}"))
    if "FR_CARD_VELOCITY" in R:
        rid, _, p = R["FR_CARD_VELOCITY"]
        mx = int(p.get("max_txn", 8))
        run("FR_CARD_VELOCITY", _burst_sql(rid, p.get("window_minutes", 10), f"n > {mx}",
            "n::text || ' card transactions within ' || " + str(int(p.get("window_minutes", 10))) + " || ' minutes'", 70, "true"))
    if "FR_IMPOSSIBLE_TRAVEL" in R:
        rid, _, p = R["FR_IMPOSSIBLE_TRAVEL"]
        run("FR_IMPOSSIBLE_TRAVEL", f"""
WITH s AS (
  SELECT ct.card_transaction_id, ct.authorization_date, k.customer_id, ct.authorized_at, c.latitude::float8 lat, c.longitude::float8 lon,
         lag(ct.authorized_at) OVER w pt, lag(c.latitude::float8) OVER w plat, lag(c.longitude::float8) OVER w plon
  FROM card.card_transaction ct JOIN card.card k ON k.card_id = ct.card_id JOIN ref.city c ON c.city_id = ct.terminal_city_id
  WHERE ct.auth_status = 'APPROVED' AND ct.authorization_date >= %(ad)s - 2 AND ct.authorization_date < %(bd)s
  WINDOW w AS (PARTITION BY ct.card_id ORDER BY ct.authorized_at)
), d AS (
  SELECT *, 6371 * 2 * asin(sqrt(least(1, power(sin(radians(lat - plat) / 2), 2)
            + cos(radians(plat)) * cos(radians(lat)) * power(sin(radians(lon - plon) / 2), 2)))) AS km,
         extract(epoch FROM authorized_at - pt) / 3600.0 AS hrs
  FROM s WHERE pt IS NOT NULL
)
INSERT INTO risk.fraud_alert (fraud_rule_id, customer_id, card_transaction_id, authorization_date, alert_score, alert_status, alert_reason, triggered_at)
SELECT {rid}, customer_id, card_transaction_id, authorization_date, 95, 'NEW',
       round(km::numeric) || ' km in ' || round((hrs * 60)::numeric) || ' minutes', authorized_at + INTERVAL '30 seconds'
FROM d WHERE km >= {float(p.get('min_distance_km', 300))} AND hrs > 0 AND hrs < 24 AND km / NULLIF(hrs, 0) > {float(p.get('max_speed_kmh', 900))}
  AND authorized_at >= %(a)s AND authorized_at < %(b)s
  AND NOT EXISTS (SELECT 1 FROM risk.fraud_alert x WHERE x.fraud_rule_id = {rid} AND x.card_transaction_id = d.card_transaction_id
                  AND x.authorization_date = d.authorization_date)""")
    if "FR_NEW_DEVICE_TRANSFER" in R:
        rid, _, p = R["FR_NEW_DEVICE_TRANSFER"]
        run("FR_NEW_DEVICE_TRANSFER", f"""
INSERT INTO risk.fraud_alert (fraud_rule_id, customer_id, transaction_id, transaction_date, login_event_id, login_event_at,
                              alert_score, alert_status, alert_reason, triggered_at)
SELECT DISTINCT ON (t.transaction_id, t.transaction_date) {rid}, h.customer_id, t.transaction_id, t.transaction_date, l.login_event_id, l.login_at,
       85, 'NEW', 'Transfer of ' || t.amount || ' after login from a new device', t.initiated_at + INTERVAL '1 minute'
FROM txn.transaction t {TYPE_JOIN} AND tt.type_code IN ('ETRANSFER_OUT', 'WIRE_OUT') {HOLDER}
JOIN risk.login_event l ON l.customer_id = h.customer_id AND l.login_status = 'SUCCESS' AND l.is_new_device
     AND l.login_at <= t.initiated_at AND l.login_at >= t.initiated_at - INTERVAL '{int(p.get('window_hours', 24))} hours'
     AND l.login_at >= %(a)s - INTERVAL '2 days'
WHERE t.transaction_status = 'POSTED' AND t.amount >= {float(p.get('min_amount', 2000))}
  AND t.transaction_date >= %(ad)s AND t.transaction_date < %(bd)s
  AND NOT EXISTS (SELECT 1 FROM risk.fraud_alert x WHERE x.fraud_rule_id = {rid} AND x.transaction_id = t.transaction_id AND x.transaction_date = t.transaction_date)
ORDER BY t.transaction_id, t.transaction_date, l.login_at DESC""")
    if "FR_FAILED_LOGINS" in R:
        rid, _, p = R["FR_FAILED_LOGINS"]
        mx = int(p.get("max_failed", 5))
        run("FR_FAILED_LOGINS", f"""
WITH base AS (
  SELECT login_event_id, login_at, customer_id, login_status,
         count(*) FILTER (WHERE login_status = 'FAILED') OVER w AS n
  FROM risk.login_event WHERE login_at >= %(a)s - INTERVAL '1 day' AND login_at < %(b)s
  WINDOW w AS (PARTITION BY customer_id ORDER BY login_at RANGE BETWEEN INTERVAL '{int(p.get('window_minutes', 15))} minutes' PRECEDING AND CURRENT ROW)
), hit AS (
  SELECT *, row_number() OVER (PARTITION BY customer_id, (login_at AT TIME ZONE 'UTC')::date ORDER BY login_at) rn
  FROM base WHERE login_status = 'FAILED' AND n >= {mx} AND login_at >= %(a)s AND login_at < %(b)s
)
INSERT INTO risk.fraud_alert (fraud_rule_id, customer_id, login_event_id, login_event_at, alert_score, alert_status, alert_reason, triggered_at)
SELECT {rid}, customer_id, login_event_id, login_at, 40, 'NEW', n || ' failed logins within {int(p.get('window_minutes', 15))} minutes', login_at + INTERVAL '10 seconds'
FROM hit h WHERE rn = 1 AND NOT EXISTS (SELECT 1 FROM risk.fraud_alert x WHERE x.fraud_rule_id = {rid}
      AND x.login_event_id = h.login_event_id AND x.login_event_at = h.login_at)""")
    if "FR_HIGH_RISK_MCC" in R:
        rid, _, p = R["FR_HIGH_RISK_MCC"]
        run("FR_HIGH_RISK_MCC", f"""
INSERT INTO risk.fraud_alert (fraud_rule_id, customer_id, transaction_id, transaction_date, card_transaction_id, authorization_date,
                              alert_score, alert_status, alert_reason, triggered_at)
SELECT {rid}, k.customer_id, ct.transaction_id, ct.transaction_date, ct.card_transaction_id, ct.authorization_date, 55, 'NEW',
       ct.amount || ' spent at ' || m.merchant_name || ' (MCC ' || m.mcc_code || ')', ct.authorized_at + INTERVAL '1 minute'
FROM card.card_transaction ct JOIN card.card k ON k.card_id = ct.card_id JOIN txn.merchant m ON m.merchant_id = ct.merchant_id
WHERE ct.auth_status = 'APPROVED' AND m.mcc_code = ANY(%(mccs)s) AND ct.amount >= {float(p.get('min_amount', 500))}
  AND ct.authorization_date >= %(ad)s AND ct.authorization_date < %(bd)s
  AND NOT EXISTS (SELECT 1 FROM risk.fraud_alert x WHERE x.fraud_rule_id = {rid} AND x.card_transaction_id = ct.card_transaction_id
                  AND x.authorization_date = ct.authorization_date)""", {"mccs": [str(x) for x in p.get("mcc_codes", [])]})
    if "FR_UNUSUAL_AMOUNT" in R:
        rid, _, p = R["FR_UNUSUAL_AMOUNT"]
        run("FR_UNUSUAL_AMOUNT", f"""
WITH base AS (
  SELECT ct.card_transaction_id, ct.authorization_date, ct.transaction_id, ct.transaction_date, k.customer_id, ct.authorized_at, ct.amount,
         avg(ct.amount) OVER w AS avg_prev, count(*) OVER w AS n_prev
  FROM card.card_transaction ct JOIN card.card k ON k.card_id = ct.card_id
  WHERE ct.auth_status = 'APPROVED' AND ct.authorization_date >= %(ad)s - {int(p.get('lookback_days', 90))} AND ct.authorization_date < %(bd)s
  WINDOW w AS (PARTITION BY ct.card_id ORDER BY ct.authorized_at
               RANGE BETWEEN INTERVAL '{int(p.get('lookback_days', 90))} days' PRECEDING AND INTERVAL '1 microsecond' PRECEDING)
)
INSERT INTO risk.fraud_alert (fraud_rule_id, customer_id, transaction_id, transaction_date, card_transaction_id, authorization_date,
                              alert_score, alert_status, alert_reason, triggered_at)
SELECT {rid}, customer_id, transaction_id, transaction_date, card_transaction_id, authorization_date, 60, 'NEW',
       'Purchase of ' || amount || ' is ' || round((amount / avg_prev)::numeric, 1) || 'x the usual ' || round(avg_prev::numeric, 2), authorized_at + INTERVAL '1 minute'
FROM base b WHERE amount >= {float(p.get('min_amount', 1000))} AND n_prev >= 3 AND amount >= {float(p.get('multiplier_vs_avg', 5))} * avg_prev
  AND authorized_at >= %(a)s AND authorized_at < %(b)s
  AND NOT EXISTS (SELECT 1 FROM risk.fraud_alert x WHERE x.fraud_rule_id = {rid} AND x.card_transaction_id = b.card_transaction_id
                  AND x.authorization_date = b.authorization_date)""")
    return out


# ============================================================ AML
def detect_aml(cur, w) -> Counter:
    R, out = _rules(cur, "aml.aml_rule", "aml_rule_id"), Counter()
    cols = ("aml_rule_id, customer_id, account_id, transaction_id, transaction_date, alert_period_start, alert_period_end, "
            "total_amount, txn_count, alert_status, triggered_at")
    cash_in = ", ".join(f"'{c}'" for c in CASH_TYPES)

    def run(code, sql, extra=None):
        if code in R:
            cur.execute(sql, {**w, **(extra or {})})
            out[code] = cur.rowcount

    if "AML_LARGE_CASH_24H" in R:
        rid, _, p = R["AML_LARGE_CASH_24H"]
        run("AML_LARGE_CASH_24H", f"""
INSERT INTO aml.aml_alert ({cols})
SELECT {rid}, h.customer_id, t.account_id, CASE WHEN count(*) = 1 THEN min(t.transaction_id) END, CASE WHEN count(*) = 1 THEN t.transaction_date END,
       t.transaction_date, t.transaction_date, sum(t.amount), count(*), 'NEW', (t.transaction_date + 1)::timestamp AT TIME ZONE 'UTC' + INTERVAL '3 hours'
FROM txn.transaction t {TYPE_JOIN} AND tt.type_code IN ({cash_in}, 'ATM_WITHDRAWAL') {HOLDER}
WHERE t.transaction_status = 'POSTED' AND t.transaction_date >= %(ad)s AND t.transaction_date < %(bd)s
GROUP BY h.customer_id, t.account_id, t.transaction_date
HAVING sum(t.amount) >= {float(p.get('threshold', 10000)) if 'threshold' in p else 10000}
   AND NOT EXISTS (SELECT 1 FROM aml.aml_alert x WHERE x.aml_rule_id = {rid} AND x.customer_id = h.customer_id
                   AND x.account_id = t.account_id AND x.alert_period_start = t.transaction_date)""")
    if "AML_STRUCTURING" in R:
        rid, _, p = R["AML_STRUCTURING"]
        lb = int(p.get("lookback_days", 7)) if "lookback_days" in p else 7
        run("AML_STRUCTURING", f"""
WITH d AS (
  SELECT h.customer_id, t.account_id, t.transaction_id, t.transaction_date, t.amount, (t.transaction_date - DATE '2000-01-01') AS dn
  FROM txn.transaction t {TYPE_JOIN} AND tt.type_code IN ({cash_in}) {HOLDER}
  WHERE t.transaction_status = 'POSTED' AND t.amount BETWEEN {float(p.get('band_low', 8000))} AND {float(p.get('band_high', 9999.99))}
    AND t.transaction_date >= %(ad)s - {lb} AND t.transaction_date < %(bd)s
), w AS (
  SELECT *, count(*) OVER win AS n, sum(amount) OVER win AS s, min(transaction_date) OVER win AS first_d
  FROM d WINDOW win AS (PARTITION BY customer_id ORDER BY dn RANGE BETWEEN {lb - 1} PRECEDING AND CURRENT ROW)
), hit AS (
  SELECT *, lag(transaction_date) OVER (PARTITION BY customer_id ORDER BY transaction_date, transaction_id) AS prev_hit
  FROM w WHERE n >= {int(p.get('min_txn', 3))} AND transaction_date >= %(ad)s AND transaction_date < %(bd)s
)
INSERT INTO aml.aml_alert ({cols})
SELECT {rid}, customer_id, account_id, NULL, NULL, first_d, transaction_date, s, n, 'NEW', (transaction_date + 1)::timestamp AT TIME ZONE 'UTC' + INTERVAL '3 hours'
FROM hit h WHERE (prev_hit IS NULL OR transaction_date - prev_hit > {lb})
  AND NOT EXISTS (SELECT 1 FROM aml.aml_alert x WHERE x.aml_rule_id = {rid} AND x.customer_id = h.customer_id
                  AND x.alert_period_end >= h.transaction_date - {lb} AND x.alert_period_end <= h.transaction_date)""")
    if "AML_RAPID_MOVEMENT" in R:
        rid, _, p = R["AML_RAPID_MOVEMENT"]
        run("AML_RAPID_MOVEMENT", f"""
INSERT INTO aml.aml_alert ({cols})
SELECT {rid}, h.customer_id, t.account_id, t.transaction_id, t.transaction_date, t.transaction_date, t.transaction_date + 1, o.amt, o.n + 1, 'NEW',
       (t.transaction_date + 1)::timestamp AT TIME ZONE 'UTC' + INTERVAL '3 hours'
FROM txn.transaction t {TYPE_JOIN} AND tt.type_code IN ('WIRE_IN', 'ETRANSFER_IN') {HOLDER}
JOIN LATERAL (SELECT COALESCE(sum(x.amount), 0) amt, count(*) n FROM txn.transaction x
              JOIN ref.transaction_type xt ON xt.transaction_type_id = x.transaction_type_id AND xt.type_code IN ('WIRE_OUT', 'ETRANSFER_OUT')
              WHERE x.account_id = t.account_id AND x.transaction_status = 'POSTED' AND x.transaction_date BETWEEN t.transaction_date AND t.transaction_date + 1
                AND x.initiated_at > t.initiated_at AND x.initiated_at <= t.initiated_at + INTERVAL '{int(p.get('window_hours', 24))} hours') o ON true
WHERE t.transaction_status = 'POSTED' AND t.amount >= {float(p.get('threshold', 5000))} AND o.amt >= {float(p.get('min_out_ratio', 0.9))} * t.amount
  AND t.transaction_date >= %(ad)s AND t.transaction_date < %(bd)s
  AND NOT EXISTS (SELECT 1 FROM aml.aml_alert x WHERE x.aml_rule_id = {rid} AND x.transaction_id = t.transaction_id AND x.transaction_date = t.transaction_date)""")
    for code, cond in (("AML_HIGH_RISK_COUNTRY", "c.is_high_risk AND NOT c.is_sanctioned"), ("AML_SANCTIONED_COUNTRY", "c.is_sanctioned")):
        if code in R:
            rid, _, p = R[code]
            run(code, f"""
INSERT INTO aml.aml_alert ({cols})
SELECT {rid}, h.customer_id, t.account_id, t.transaction_id, t.transaction_date, t.transaction_date, t.transaction_date, tr.amount, 1, 'NEW',
       (t.transaction_date + 1)::timestamp AT TIME ZONE 'UTC' + INTERVAL '3 hours'
FROM txn.transfer tr JOIN ref.country c ON c.country_code = tr.destination_country_code
JOIN txn.transaction t ON t.transaction_id = tr.debit_transaction_id AND t.transaction_date = tr.debit_transaction_date {HOLDER}
WHERE {cond} AND tr.transfer_status = 'COMPLETED' AND tr.amount >= {float(p.get('threshold', 0)) if 'threshold' in p else 0}
  AND t.transaction_date >= %(ad)s AND t.transaction_date < %(bd)s
  AND NOT EXISTS (SELECT 1 FROM aml.aml_alert x WHERE x.aml_rule_id = {rid} AND x.transaction_id = t.transaction_id AND x.transaction_date = t.transaction_date)""")
    if "AML_UNUSUAL_VOLUME" in R:
        rid, _, p = R["AML_UNUSUAL_VOLUME"]
        run("AML_UNUSUAL_VOLUME", f"""
WITH v AS (
  SELECT h.customer_id, date_trunc('month', t.transaction_date)::date AS m, sum(t.amount) AS vol, count(*) AS n, max(t.account_id) AS account_id
  FROM txn.transaction t {TYPE_JOIN} AND tt.type_code IN ({cash_in}, 'WIRE_IN', 'WIRE_OUT', 'ETRANSFER_IN', 'ETRANSFER_OUT') {HOLDER}
  WHERE t.transaction_status = 'POSTED' AND t.transaction_date >= date_trunc('month', %(ad)s::date)::date - INTERVAL '4 months' AND t.transaction_date < %(bd)s
  GROUP BY 1, 2
), w AS (
  SELECT *, avg(vol) OVER win AS avg_prev, count(*) OVER win AS n_prev
  FROM v WINDOW win AS (PARTITION BY customer_id ORDER BY m ROWS BETWEEN 3 PRECEDING AND 1 PRECEDING)
)
INSERT INTO aml.aml_alert ({cols})
SELECT {rid}, customer_id, account_id, NULL, NULL, m, (m + INTERVAL '1 month - 1 day')::date, vol, n, 'NEW',
       (m + INTERVAL '1 month')::timestamp AT TIME ZONE 'UTC' + INTERVAL '3 hours'
FROM w x WHERE m >= date_trunc('month', %(ad)s::date)::date AND (m + INTERVAL '1 month')::date <= %(bd)s
  AND vol >= {float(p.get('threshold', 25000)) if 'threshold' in p else 25000} AND n_prev >= 1 AND vol >= {float(p.get('multiplier_vs_avg', 4))} * avg_prev
  AND NOT EXISTS (SELECT 1 FROM aml.aml_alert y WHERE y.aml_rule_id = {rid} AND y.customer_id = x.customer_id AND y.alert_period_start = x.m)""")
    return out


def create_lctr(cur, as_of: datetime, w) -> int:
    """One large cash transaction report per cash transaction of 10,000 or more. Deadline: 15 days after the transaction."""
    cur.execute(f"""
INSERT INTO aml.large_cash_report (transaction_id, transaction_date, customer_id, amount, currency_code, report_date, reporting_deadline,
                                   filing_status, filed_at, fintrac_reference)
SELECT t.transaction_id, t.transaction_date, h.customer_id, t.amount, t.currency_code, t.transaction_date + 1, t.transaction_date + 15,
       CASE WHEN t.transaction_date + 15 < %(asof)s::date THEN CASE WHEN t.transaction_id %% 100 < 94 THEN 'FILED' ELSE 'LATE' END
            WHEN t.transaction_id %% 2 = 0 THEN 'FILED' ELSE 'PENDING' END,
       CASE WHEN t.transaction_date + 15 < %(asof)s::date THEN
              CASE WHEN t.transaction_id %% 100 < 94 THEN (t.transaction_date + 1 + (t.transaction_id %% 10)::int)::timestamp AT TIME ZONE 'UTC' + INTERVAL '14 hours'
                   ELSE (t.transaction_date + 16 + (t.transaction_id %% 5)::int)::timestamp AT TIME ZONE 'UTC' + INTERVAL '14 hours' END
            WHEN t.transaction_id %% 2 = 0 THEN (t.transaction_date + 1)::timestamp AT TIME ZONE 'UTC' + INTERVAL '15 hours' END,
       CASE WHEN t.transaction_date + 15 < %(asof)s::date OR t.transaction_id %% 2 = 0 THEN 'LCTR' || to_char(t.transaction_date, 'YYMMDD') || lpad(t.transaction_id::text, 8, '0') END
FROM txn.transaction t {TYPE_JOIN} AND tt.type_code IN ('DEPOSIT_CASH', 'ATM_DEPOSIT', 'ATM_WITHDRAWAL') {HOLDER}
WHERE t.transaction_status = 'POSTED' AND t.amount >= 10000 AND t.transaction_date >= %(ad)s AND t.transaction_date < %(bd)s
  AND NOT EXISTS (SELECT 1 FROM aml.large_cash_report l WHERE l.transaction_id = t.transaction_id AND l.transaction_date = t.transaction_date)""",
                {**w, "asof": as_of})
    return cur.rowcount


# ============================================================ CASES AND ANALYST WORK
def _staff(cur):
    cur.execute("SELECT role_type, employee_id FROM ops.employee WHERE is_active AND role_type IN ('FRAUD_ANALYST','AML_ANALYST','COMPLIANCE_OFFICER') ORDER BY employee_id")
    s = defaultdict(list)
    for r, e in cur.fetchall():
        s[r].append(e)
    return s


def _truth(cur):
    """customer -> sorted dates on which an injected scenario touched them (used for analyst decisions and evaluation)."""
    cur.execute(f"SELECT DISTINCT h.customer_id, t.transaction_date FROM txn.transaction t {HOLDER} WHERE t.source_system_id LIKE 'SCN-%%'")
    m = defaultdict(list)
    for c, d in cur.fetchall():
        m[c].append(d)
    return m


def _is_true(truth, cust, d0: date, d1: date, pad=3):
    return any(d0 - timedelta(days=pad) <= d <= d1 + timedelta(days=pad) for d in truth.get(cust, ()))


def build_fraud_cases(cur, as_of: datetime) -> Counter:
    out, staff, truth = Counter(), _staff(cur), _truth(cur)
    cur.execute("SELECT a.fraud_alert_id, a.customer_id, a.triggered_at, r.severity, a.card_transaction_id IS NOT NULL "
                "FROM risk.fraud_alert a JOIN risk.fraud_rule r ON r.fraud_rule_id = a.fraud_rule_id "
                "WHERE a.fraud_case_id IS NULL ORDER BY a.customer_id, a.triggered_at")
    clusters, cur_c = [], None
    for aid, cust, trig, sev, is_card in cur.fetchall():
        if cur_c and cur_c["cust"] == cust and trig - cur_c["last"] <= timedelta(days=3):
            cur_c["alerts"].append(aid); cur_c["last"] = trig; cur_c["sev"].append(sev); cur_c["card"] |= is_card
        else:
            cur_c = {"cust": cust, "first": trig, "last": trig, "alerts": [aid], "sev": [sev], "card": is_card}
            clusters.append(cur_c)
    confirmed_ids = []
    for c in clusters:
        r = random.Random(f"fcase{c['alerts'][0]}")
        prio = max((SEV_PRIORITY[s] for s in c["sev"]), key=PRIO_ORDER.index)
        age = (as_of - c["last"]).days
        true = _is_true(truth, c["cust"], c["first"].date(), c["last"].date())
        if age < 3:
            status, closed = "OPEN", None
        elif age < 10:
            status, closed = "INVESTIGATING", None
        else:
            status = ("CONFIRMED_FRAUD" if r.random() < 0.92 else "FALSE_POSITIVE") if true else ("FALSE_POSITIVE" if r.random() < 0.95 else "CLOSED")
            closed = c["last"] + timedelta(days=r.randint(2, 9), hours=r.randint(0, 8))
        analyst = staff["FRAUD_ANALYST"][c["alerts"][0] % len(staff["FRAUD_ANALYST"])] if staff["FRAUD_ANALYST"] else None
        cur.execute("INSERT INTO risk.fraud_case (case_number, customer_id, assigned_employee_id, case_status, priority, opened_at, closed_at, total_fraud_amount, resolution_notes) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,0,%s) RETURNING fraud_case_id",
                    ("T" + secrets.token_hex(9), c["cust"], analyst, status, prio, c["first"] + timedelta(minutes=5), closed,
                     {"CONFIRMED_FRAUD": "Fraud confirmed with the customer; funds recovery started.", "FALSE_POSITIVE": "Customer confirmed the activity was genuine.",
                      "CLOSED": "Closed without further action."}.get(status)))
        cid = cur.fetchone()[0]
        cur.execute("UPDATE risk.fraud_case SET case_number = %s WHERE fraud_case_id = %s", (f"FC{c['first']:%y%m}-{cid:07d}", cid))
        alert_status = {"CONFIRMED_FRAUD": "CONFIRMED", "FALSE_POSITIVE": "FALSE_POSITIVE", "CLOSED": "FALSE_POSITIVE"}.get(status, "UNDER_REVIEW" if status == "INVESTIGATING" else "NEW")
        cur.execute("UPDATE risk.fraud_alert SET fraud_case_id = %s, alert_status = %s, reviewed_at = %s WHERE fraud_alert_id = ANY(%s)",
                    (cid, alert_status, closed or (c["first"] + timedelta(hours=6) if status == "INVESTIGATING" else None), c["alerts"]))
        acts = [("NOTE", "Case opened from automated alerts.", c["first"] + timedelta(minutes=30))]
        if status != "OPEN":
            acts.append(("CUSTOMER_CONTACTED", "Called the customer to verify recent activity.", c["first"] + timedelta(hours=3)))
        if status == "CONFIRMED_FRAUD":
            acts.append(("CARD_BLOCKED" if c["card"] else "ACCOUNT_FROZEN", "Protective block placed.", c["first"] + timedelta(hours=4)))
            confirmed_ids.append(cid)
        if closed:
            acts.append(("CLOSED", "Case closed.", closed))
        if analyst:
            cur.executemany("INSERT INTO risk.fraud_case_action (fraud_case_id, employee_id, action_type, action_notes, action_at) VALUES (%s,%s,%s,%s,%s)",
                            [(cid, analyst, a, n, at) for a, n, at in acts])
        out["cases_" + status.lower()] += 1
    if confirmed_ids:
        cur.execute("""WITH linked AS (
            SELECT DISTINCT a.fraud_case_id, COALESCE(ct.transaction_id, a.transaction_id) tid, COALESCE(ct.transaction_date, a.transaction_date) tdate
            FROM risk.fraud_alert a LEFT JOIN card.card_transaction ct ON ct.card_transaction_id = a.card_transaction_id AND ct.authorization_date = a.authorization_date
            WHERE a.fraud_case_id = ANY(%s))
          UPDATE risk.fraud_case c SET total_fraud_amount = s.amt
          FROM (SELECT l.fraud_case_id, sum(t.amount) amt FROM linked l JOIN txn.transaction t ON t.transaction_id = l.tid AND t.transaction_date = l.tdate GROUP BY 1) s
          WHERE c.fraud_case_id = s.fraud_case_id""", (confirmed_ids,))
    return out


def work_aml_alerts(cur, as_of: datetime) -> Counter:
    out, staff, truth = Counter(), _staff(cur), _truth(cur)
    cur.execute("SELECT a.aml_alert_id, a.customer_id, a.alert_period_start, a.alert_period_end, a.total_amount, a.triggered_at, r.rule_name "
                "FROM aml.aml_alert a JOIN aml.aml_rule r ON r.aml_rule_id = a.aml_rule_id "
                "WHERE a.alert_status = 'NEW' AND a.triggered_at < %s ORDER BY a.aml_alert_id", (as_of - timedelta(days=2),))
    for aid, cust, p0, p1, amt, trig, rule in cur.fetchall():
        r, age = random.Random(f"aml{aid}"), (as_of - trig).days
        true = _is_true(truth, cust, p0 or trig.date(), p1 or trig.date())
        analyst = staff["AML_ANALYST"][aid % len(staff["AML_ANALYST"])] if staff["AML_ANALYST"] else None
        x = r.random()
        if true:
            status = "REPORTED" if x < 0.6 and age >= 8 else "ESCALATED" if x < 0.85 and age >= 5 else "UNDER_REVIEW"
        else:
            status = "DISMISSED" if x < 0.85 and age >= 4 else "UNDER_REVIEW"
        reviewed = trig + timedelta(days=r.randint(1, 6), hours=r.randint(0, 8))
        notes = {"REPORTED": "Pattern consistent with money laundering; STR prepared.", "ESCALATED": "Escalated to compliance for review.",
                 "DISMISSED": "Activity explained by customer profile; no suspicion.", "UNDER_REVIEW": None}[status]
        cur.execute("UPDATE aml.aml_alert SET alert_status = %s, assigned_employee_id = %s, reviewed_at = %s, review_notes = %s WHERE aml_alert_id = %s",
                    (status, analyst, reviewed if status != "UNDER_REVIEW" else None, notes, aid))
        out["aml_" + status.lower()] += 1
        if status == "REPORTED" and analyst:
            approver = staff["COMPLIANCE_OFFICER"][aid % len(staff["COMPLIANCE_OFFICER"])] if staff["COMPLIANCE_OFFICER"] else None
            filed = reviewed + timedelta(days=1)
            done = (as_of - filed).days > 10
            cur.execute("INSERT INTO aml.suspicious_txn_report (aml_alert_id, prepared_by_employee_id, approved_by_employee_id, suspicion_summary, total_amount, "
                        "str_status, filed_at, fintrac_reference) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (aml_alert_id) DO NOTHING",
                        (aid, analyst, approver, f"{rule}: activity of {amt} between {p0} and {p1} does not match the customer's profile.", amt,
                         "ACCEPTED" if done else "SUBMITTED", filed, f"STR{filed:%y%m%d}{aid:08d}"))
            out["str_filed"] += 1
    return out


# ============================================================ ORCHESTRATION
def run_detection(cur, d_from: date, d_to: date, as_of: datetime | None = None) -> dict:
    as_of = as_of or tx.utc_now()
    w = _window(d_from, d_to)
    res = {"fraud_alerts": dict(detect_fraud(cur, w)), "aml_alerts": dict(detect_aml(cur, w))}
    res["lctr_created"] = create_lctr(cur, as_of, w)
    res["fraud_cases"] = dict(build_fraud_cases(cur, as_of))
    res["aml_work"] = dict(work_aml_alerts(cur, as_of))
    return res


EXPECTED = {
    "CARDTEST": ["FR_CARD_TESTING"], "CARDVEL": ["FR_CARD_VELOCITY"], "TRAVEL": ["FR_IMPOSSIBLE_TRAVEL"],
    "TAKEOVER": ["FR_NEW_DEVICE_TRANSFER", "FR_FAILED_LOGINS"], "RISKYMCC": ["FR_HIGH_RISK_MCC"],
    "STRUCT": ["AML_STRUCTURING"], "LARGECASH": ["AML_LARGE_CASH_24H"], "RAPID": ["AML_RAPID_MOVEMENT"],
    "HIGHRISK": ["AML_HIGH_RISK_COUNTRY"], "SANCTION": ["AML_SANCTIONED_COUNTRY"],
}


def evaluate(cur) -> dict:
    """Compare alerts with the injected scenarios: how many cases were caught (recall), how many alerts were real (precision)."""
    exp = ", ".join(f"('{k}', ARRAY[{', '.join(repr(c) for c in v)}])" for k, v in EXPECTED.items())
    base = f"""
WITH cases AS (
  SELECT split_part(t.source_system_id, '-', 2) sc, split_part(t.source_system_id, '-', 3) case_id, h.customer_id,
         min(t.transaction_date) d0, max(t.transaction_date) d1
  FROM txn.transaction t {HOLDER} WHERE t.source_system_id LIKE 'SCN-%%' GROUP BY 1, 2, 3),
alerts AS (
  SELECT fa.fraud_alert_id::text || 'F' id, fa.customer_id, (fa.triggered_at AT TIME ZONE 'UTC')::date d, r.rule_code
  FROM risk.fraud_alert fa JOIN risk.fraud_rule r ON r.fraud_rule_id = fa.fraud_rule_id
  UNION ALL
  SELECT aa.aml_alert_id::text || 'A', aa.customer_id, (aa.triggered_at AT TIME ZONE 'UTC')::date, r.rule_code
  FROM aml.aml_alert aa JOIN aml.aml_rule r ON r.aml_rule_id = aa.aml_rule_id),
expected(sc, codes) AS (VALUES {exp})"""
    cur.execute(base + """
SELECT c.sc, count(*) AS cases,
  count(*) FILTER (WHERE EXISTS (SELECT 1 FROM alerts a, expected e WHERE e.sc = c.sc AND a.customer_id = c.customer_id
        AND a.d BETWEEN c.d0 - 1 AND c.d1 + 4 AND a.rule_code = ANY(e.codes))) AS caught_by_expected_rule,
  count(*) FILTER (WHERE EXISTS (SELECT 1 FROM alerts a WHERE a.customer_id = c.customer_id AND a.d BETWEEN c.d0 - 1 AND c.d1 + 4)) AS caught_by_any_rule
FROM cases c GROUP BY 1 ORDER BY 1""")
    recall = [{"scenario": s, "cases": n, "caught_by_expected_rule": k, "caught_by_any_rule": a,
               "recall_pct": round(100.0 * k / n, 1)} for s, n, k, a in cur.fetchall()]
    cur.execute(base + """
SELECT a.rule_code, count(*) AS alerts,
  count(*) FILTER (WHERE EXISTS (SELECT 1 FROM cases c WHERE c.customer_id = a.customer_id AND a.d BETWEEN c.d0 - 1 AND c.d1 + 4)) AS near_a_real_case
FROM alerts a GROUP BY 1 ORDER BY 1""")
    prec = [{"rule": r, "alerts": n, "near_a_scenario_case": k, "precision_pct": round(100.0 * k / n, 1)} for r, n, k in cur.fetchall()]
    return {"recall_by_scenario": recall, "precision_by_rule": prec}


def counts(cur) -> dict:
    out = {}
    for t in ("risk.fraud_alert", "risk.fraud_case", "risk.fraud_case_action", "aml.aml_alert", "aml.large_cash_report", "aml.suspicious_txn_report"):
        cur.execute(f"SELECT count(*) FROM {t}")
        out[t] = cur.fetchone()[0]
    cur.execute("SELECT case_status, count(*) FROM risk.fraud_case GROUP BY 1")
    out["fraud_cases_by_status"] = dict(cur.fetchall())
    cur.execute("SELECT alert_status, count(*) FROM aml.aml_alert GROUP BY 1")
    out["aml_alerts_by_status"] = dict(cur.fetchall())
    return out