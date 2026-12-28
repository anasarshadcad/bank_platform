"""Step 13: reconciliation, data-quality checks and the change audit trail (schema `audit`).

run_audit() does three things and records them in audit.etl_run_log:
  1. reconciliations  -> audit.reconciliation_result   (ledger vs balance, daily balance vs ledger, GL trial balance)
  2. data-quality checks -> audit.dq_check_result      (null, uniqueness, referential, range, reconciliation, freshness)
  3. nothing else: audit.audit_log is filled by database triggers (install_triggers) whenever a status changes.

A check whose SQL fails is reported in the response and the run is marked FAILED, but the other checks still run.
"""
import secrets
from datetime import date

from engine import transactions as tx

ENTRY = "CASE entry_type WHEN 'CREDIT' THEN amount ELSE -amount END"

# (name, check_type, table, total_sql, failed_sql, level)  level: 'critical' -> FAILED, 'warn' -> WARNING when rows fail
CHECKS = [
    # ---- NULL_CHECK
    ("transaction_account_not_null", "NULL_CHECK", "txn.transaction", "SELECT count(*) FROM txn.transaction",
     "SELECT count(*) FROM txn.transaction WHERE account_id IS NULL", "critical"),
    ("transaction_amount_not_null", "NULL_CHECK", "txn.transaction", "SELECT count(*) FROM txn.transaction",
     "SELECT count(*) FROM txn.transaction WHERE amount IS NULL", "critical"),
    ("customer_home_branch_not_null", "NULL_CHECK", "cust.customer", "SELECT count(*) FROM cust.customer",
     "SELECT count(*) FROM cust.customer WHERE home_branch_id IS NULL", "critical"),
    ("account_balance_not_null", "NULL_CHECK", "acct.account", "SELECT count(*) FROM acct.account",
     "SELECT count(*) FROM acct.account WHERE current_balance IS NULL", "critical"),
    # ---- UNIQUENESS
    ("transaction_source_id_unique", "UNIQUENESS", "txn.transaction", "SELECT count(*) FROM txn.transaction",
     "SELECT count(*) - count(DISTINCT (transaction_date, source_system_id)) FROM txn.transaction", "critical"),
    ("customer_number_unique", "UNIQUENESS", "cust.customer", "SELECT count(*) FROM cust.customer",
     "SELECT count(*) - count(DISTINCT customer_number) FROM cust.customer", "critical"),
    ("account_number_unique", "UNIQUENESS", "acct.account", "SELECT count(*) FROM acct.account",
     "SELECT count(*) - count(DISTINCT account_number) FROM acct.account", "critical"),
    ("card_token_unique", "UNIQUENESS", "card.card", "SELECT count(*) FROM card.card",
     "SELECT count(*) - count(DISTINCT card_token) FROM card.card", "critical"),
    ("loan_number_unique", "UNIQUENESS", "loan.loan_account", "SELECT count(*) FROM loan.loan_account",
     "SELECT count(*) - count(DISTINCT loan_number) FROM loan.loan_account", "critical"),
    # ---- REFERENTIAL (relationships the database itself does not enforce)
    ("active_customer_has_account", "REFERENTIAL", "cust.customer", "SELECT count(*) FROM cust.customer WHERE customer_status = 'ACTIVE'",
     "SELECT count(*) FROM cust.customer c WHERE c.customer_status = 'ACTIVE' AND NOT EXISTS "
     "(SELECT 1 FROM acct.account_holder h WHERE h.customer_id = c.customer_id)", "critical"),
    ("account_has_primary_holder", "REFERENTIAL", "acct.account", "SELECT count(*) FROM acct.account",
     "SELECT count(*) FROM acct.account a WHERE NOT EXISTS (SELECT 1 FROM acct.account_holder h WHERE h.account_id = a.account_id AND h.holder_role = 'PRIMARY')", "critical"),
    ("card_owner_is_account_holder", "REFERENTIAL", "card.card", "SELECT count(*) FROM card.card",
     "SELECT count(*) FROM card.card k WHERE NOT EXISTS (SELECT 1 FROM acct.account_holder h WHERE h.account_id = k.account_id AND h.customer_id = k.customer_id)", "critical"),
    ("loan_has_disbursement", "REFERENTIAL", "loan.loan_account", "SELECT count(*) FROM loan.loan_account",
     "SELECT count(*) FROM loan.loan_account l WHERE NOT EXISTS (SELECT 1 FROM txn.transaction t JOIN ref.transaction_type tt ON tt.transaction_type_id = t.transaction_type_id "
     "WHERE t.account_id = l.account_id AND tt.type_code = 'LOAN_DISBURSEMENT' AND t.transaction_date = l.disbursement_date)", "critical"),
    ("fraud_alert_case_same_customer", "REFERENTIAL", "risk.fraud_alert", "SELECT count(*) FROM risk.fraud_alert WHERE fraud_case_id IS NOT NULL",
     "SELECT count(*) FROM risk.fraud_alert a JOIN risk.fraud_case c ON c.fraud_case_id = a.fraud_case_id WHERE c.customer_id <> a.customer_id", "critical"),
    ("str_alert_is_reported", "REFERENTIAL", "aml.suspicious_txn_report", "SELECT count(*) FROM aml.suspicious_txn_report",
     "SELECT count(*) FROM aml.suspicious_txn_report s JOIN aml.aml_alert a ON a.aml_alert_id = s.aml_alert_id WHERE a.alert_status <> 'REPORTED'", "critical"),
    ("cash_over_10k_has_lctr", "REFERENTIAL", "aml.large_cash_report",
     "SELECT count(*) FROM txn.transaction t JOIN ref.transaction_type tt ON tt.transaction_type_id = t.transaction_type_id "
     "WHERE tt.type_code IN ('DEPOSIT_CASH','ATM_DEPOSIT','ATM_WITHDRAWAL') AND t.transaction_status = 'POSTED' AND t.amount >= 10000",
     "SELECT count(*) FROM txn.transaction t JOIN ref.transaction_type tt ON tt.transaction_type_id = t.transaction_type_id "
     "WHERE tt.type_code IN ('DEPOSIT_CASH','ATM_DEPOSIT','ATM_WITHDRAWAL') AND t.transaction_status = 'POSTED' AND t.amount >= 10000 "
     "AND NOT EXISTS (SELECT 1 FROM aml.large_cash_report l WHERE l.transaction_id = t.transaction_id AND l.transaction_date = t.transaction_date)", "warn"),
    # ---- RANGE
    ("transaction_date_not_in_future", "RANGE", "txn.transaction", "SELECT count(*) FROM txn.transaction",
     "SELECT count(*) FROM txn.transaction WHERE transaction_date > current_date", "critical"),
    ("posted_not_before_initiated", "RANGE", "txn.transaction", "SELECT count(*) FROM txn.transaction WHERE transaction_status = 'POSTED'",
     "SELECT count(*) FROM txn.transaction WHERE transaction_status = 'POSTED' AND posted_at < initiated_at", "critical"),
    ("transaction_after_account_opened", "RANGE", "txn.transaction", "SELECT count(*) FROM txn.transaction",
     "SELECT count(*) FROM txn.transaction t JOIN acct.account a ON a.account_id = t.account_id WHERE t.transaction_date < a.opened_date", "critical"),
    ("card_amount_in_range", "RANGE", "card.card_transaction", "SELECT count(*) FROM card.card_transaction",
     "SELECT count(*) FROM card.card_transaction WHERE amount <= 0 OR amount > 50000", "critical"),
    ("loan_rate_in_range", "RANGE", "loan.loan_account", "SELECT count(*) FROM loan.loan_account",
     "SELECT count(*) FROM loan.loan_account WHERE interest_rate < 0 OR interest_rate > 40", "critical"),
    ("loan_outstanding_in_range", "RANGE", "loan.loan_account", "SELECT count(*) FROM loan.loan_account",
     "SELECT count(*) FROM loan.loan_account WHERE outstanding_principal < 0 OR outstanding_principal > principal_amount", "critical"),
    ("login_not_in_future", "RANGE", "risk.login_event", "SELECT count(*) FROM risk.login_event",
     "SELECT count(*) FROM risk.login_event WHERE login_at > now() + interval '1 hour'", "critical"),
    # ---- RECONCILIATION (business rules across tables)
    ("loan_principal_matches_payments", "RECONCILIATION", "loan.loan_account", "SELECT count(*) FROM loan.loan_account",
     "SELECT count(*) FROM loan.loan_account l LEFT JOIN (SELECT loan_account_id, sum(principal_paid) p FROM loan.loan_payment GROUP BY 1) p "
     "ON p.loan_account_id = l.loan_account_id WHERE abs(l.principal_amount - COALESCE(p.p, 0) - l.outstanding_principal) > 0.01", "critical"),
    ("card_payments_not_above_statement", "RECONCILIATION", "card.card_payment", "SELECT count(*) FROM card.card_statement",
     "SELECT count(*) FROM card.card_statement s JOIN (SELECT card_statement_id, sum(amount) a FROM card.card_payment GROUP BY 1) p "
     "ON p.card_statement_id = s.statement_id WHERE p.a > s.closing_balance + 0.01", "critical"),
]
# freshness: (name, table, SQL returning the age in hours, warn after, fail after)
FRESHNESS = [
    ("latest_transaction_age_hours", "txn.transaction", "SELECT extract(epoch FROM now() - max(initiated_at)) / 3600 FROM txn.transaction", 24, 72),
    ("latest_daily_balance_age_hours", "acct.account_balance_daily",
     "SELECT extract(epoch FROM now() - (max(balance_date) + 1)::timestamptz) / 3600 FROM acct.account_balance_daily", 48, 96),
    ("latest_login_age_hours", "risk.login_event", "SELECT extract(epoch FROM now() - max(login_at)) / 3600 FROM risk.login_event", 24, 72),
]


def _one(cur, sql, params=None):
    cur.execute(sql, params)
    return cur.fetchone()[0]


def _status(failed, level):
    return "PASSED" if failed == 0 else ("FAILED" if level == "critical" else "WARNING")


def reconcile(cur, run_id, day: date) -> dict:
    out = {}
    cur.execute("DELETE FROM audit.reconciliation_result WHERE recon_date = %s AND recon_type IN ('LEDGER_VS_BALANCE','DAILY_BALANCE','GL_TRIAL')", (day,))
    # 1. every account: balance on the account = sum of its ledger entries
    cur.execute(f"""
INSERT INTO audit.reconciliation_result (recon_date, recon_type, account_id, run_id, expected_amount, actual_amount, recon_status)
SELECT %s, 'LEDGER_VS_BALANCE', a.account_id, %s, COALESCE(l.bal, 0), a.current_balance,
       CASE WHEN COALESCE(l.bal, 0) = a.current_balance THEN 'MATCHED' ELSE 'MISMATCH' END
FROM acct.account a LEFT JOIN (SELECT account_id, sum({ENTRY}) bal FROM txn.ledger_entry WHERE account_id IS NOT NULL GROUP BY 1) l ON l.account_id = a.account_id""",
                (day, run_id))
    out["LEDGER_VS_BALANCE"] = cur.rowcount
    # 2. closing balance in the daily snapshot = ledger up to that day
    cur.execute(f"""
INSERT INTO audit.reconciliation_result (recon_date, recon_type, account_id, run_id, expected_amount, actual_amount, recon_status)
SELECT %(d)s, 'DAILY_BALANCE', b.account_id, %(r)s, COALESCE(l.bal, 0), b.closing_balance,
       CASE WHEN COALESCE(l.bal, 0) = b.closing_balance THEN 'MATCHED' ELSE 'MISMATCH' END
FROM acct.account_balance_daily b
LEFT JOIN (SELECT account_id, sum({ENTRY}) bal FROM txn.ledger_entry WHERE account_id IS NOT NULL AND transaction_date <= %(d)s GROUP BY 1) l ON l.account_id = b.account_id
WHERE b.balance_date = %(d)s""", {"d": day, "r": run_id})
    out["DAILY_BALANCE"] = cur.rowcount
    # 3. trial balance: total debits = total credits over the whole ledger
    cur.execute("""
INSERT INTO audit.reconciliation_result (recon_date, recon_type, account_id, run_id, expected_amount, actual_amount, recon_status)
SELECT %s, 'GL_TRIAL', NULL, %s, d, c, CASE WHEN d = c THEN 'MATCHED' ELSE 'MISMATCH' END
FROM (SELECT COALESCE(sum(amount) FILTER (WHERE entry_type = 'DEBIT'), 0) d, COALESCE(sum(amount) FILTER (WHERE entry_type = 'CREDIT'), 0) c FROM txn.ledger_entry) s""",
                (day, run_id))
    out["GL_TRIAL"] = cur.rowcount
    return out


def run_audit(conn, cur, day: date | None = None) -> dict:
    now = tx.utc_now()
    if day is None:
        day = _one(cur, "SELECT max(balance_date) FROM acct.account_balance_daily") or now.date()
    run_id = _one(cur, "INSERT INTO audit.etl_run_log (batch_id, pipeline_name, layer_from, layer_to, run_status, started_at) "
                       "VALUES (%s,'source_audit','SOURCE','SOURCE','RUNNING',%s) RETURNING run_id",
                  (f"AUD-{now:%Y%m%d%H%M%S}-{secrets.token_hex(3)}", now))
    errors, results, read, failed_rows = [], [], 0, 0
    recon = reconcile(cur, run_id, day)
    # data-quality checks, each in its own savepoint so one bad query cannot stop the others
    for name, ctype, table, total_sql, failed_sql, level in CHECKS:
        try:
            with conn.transaction():
                total, failed = _one(cur, total_sql), _one(cur, failed_sql)
        except Exception as e:
            errors.append(f"{name}: {type(e).__name__}: {str(e).splitlines()[0][:150]}")
            continue
        results.append((name, ctype, table, total, failed, _status(failed, level)))
    for name, table, sql, warn_h, fail_h in FRESHNESS:
        try:
            with conn.transaction():
                age = _one(cur, sql)
        except Exception as e:
            errors.append(f"{name}: {type(e).__name__}: {str(e).splitlines()[0][:150]}")
            continue
        age = float(age) if age is not None else 1e9
        results.append((name, "FRESHNESS", table, 1, 1 if age > warn_h else 0, "FAILED" if age > fail_h else "WARNING" if age > warn_h else "PASSED"))
    # reconciliation summaries become DQ results as well
    for rtype in ("LEDGER_VS_BALANCE", "DAILY_BALANCE", "GL_TRIAL"):
        total = _one(cur, "SELECT count(*) FROM audit.reconciliation_result WHERE run_id = %s AND recon_type = %s", (run_id, rtype))
        failed = _one(cur, "SELECT count(*) FROM audit.reconciliation_result WHERE run_id = %s AND recon_type = %s AND recon_status = 'MISMATCH'", (run_id, rtype))
        results.append((f"recon_{rtype.lower()}", "RECONCILIATION", "audit.reconciliation_result", total, failed, _status(failed, "critical")))
    skipped = [r[0] for r in results if r[3] == 0]  # an empty table has nothing to check (and would divide by zero)
    rows = [r for r in results if r[3] > 0]
    cur.executemany("INSERT INTO audit.dq_check_result (run_id, check_name, check_type, target_layer, target_table, rows_checked, rows_failed, check_status, checked_at) "
                    "VALUES (%s,%s,%s,'SOURCE',%s,%s,%s,%s,%s)",
                    [(run_id, n, ct, t, tot, f, st, now) for n, ct, t, tot, f, st in rows])
    read, failed_rows = sum(r[3] for r in rows), sum(r[4] for r in rows)
    cur.execute("UPDATE audit.etl_run_log SET run_status = %s, ended_at = %s, rows_read = %s, rows_written = %s, rows_rejected = %s, error_message = %s WHERE run_id = %s",
                ("FAILED" if errors else "SUCCESS", tx.utc_now(), read, sum(recon.values()) + len(rows), failed_rows, "; ".join(errors)[:2000] or None, run_id))
    by = {}
    for r in rows:
        by[r[5]] = by.get(r[5], 0) + 1
    return {"run_id": run_id, "recon_date": str(day), "reconciliations_written": recon, "checks_run": len(rows), "checks_by_status": by,
            "failed_or_warning": [{"check": n, "type": ct, "rows_checked": tot, "rows_failed": f, "status": st} for n, ct, t, tot, f, st in rows if st != "PASSED"],
            "skipped_empty_tables": skipped, "errors": errors}


# ------------------------------------------------------------------ audit trail
TRIGGER_FN = """
CREATE OR REPLACE FUNCTION audit.log_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  INSERT INTO audit.audit_log (schema_name, table_name, record_pk, operation, old_values, new_values, changed_by, client_ip)
  VALUES (TG_TABLE_SCHEMA, TG_TABLE_NAME,
          COALESCE(to_jsonb(NEW) ->> TG_ARGV[0], to_jsonb(OLD) ->> TG_ARGV[0]), TG_OP,
          CASE WHEN TG_OP = 'INSERT' THEN NULL ELSE to_jsonb(OLD) END,
          CASE WHEN TG_OP = 'DELETE' THEN NULL ELSE to_jsonb(NEW) END,
          current_user, inet_client_addr());
  RETURN NULL;
END $$;"""
# table, primary key column, column whose change is recorded
TRIGGERS = [("cust.customer", "customer_id", "customer_status"), ("acct.account", "account_id", "account_status"),
            ("card.card", "card_id", "card_status"), ("loan.loan_account", "loan_account_id", "loan_status"),
            ("risk.fraud_case", "fraud_case_id", "case_status"), ("aml.aml_alert", "aml_alert_id", "alert_status")]


def install_triggers(cur) -> list:
    cur.execute(TRIGGER_FN)
    done = []
    for table, pk, col in TRIGGERS:
        name = "trg_audit_" + table.split(".")[1]
        cur.execute(f"DROP TRIGGER IF EXISTS {name} ON {table}")
        cur.execute(f"CREATE TRIGGER {name} AFTER UPDATE OF {col} ON {table} FOR EACH ROW "
                    f"WHEN (OLD.{col} IS DISTINCT FROM NEW.{col}) EXECUTE FUNCTION audit.log_change('{pk}')")
        done.append(f"{table}.{col}")
    return done


def summary(cur) -> dict:
    cur.execute("SELECT max(run_id) FROM audit.etl_run_log WHERE pipeline_name = 'source_audit'")
    run_id = cur.fetchone()[0]
    if not run_id:
        return {"message": "No audit run yet. Call POST /audit/run."}
    cur.execute("SELECT run_status, started_at, rows_read, rows_rejected, error_message FROM audit.etl_run_log WHERE run_id = %s", (run_id,))
    st, started, read, rej, err = cur.fetchone()
    cur.execute("SELECT check_status, count(*) FROM audit.dq_check_result WHERE run_id = %s GROUP BY 1", (run_id,))
    by = dict(cur.fetchall())
    cur.execute("SELECT check_name, check_type, rows_checked, rows_failed, check_status FROM audit.dq_check_result WHERE run_id = %s AND check_status <> 'PASSED' ORDER BY 1", (run_id,))
    bad = [dict(zip(("check", "type", "rows_checked", "rows_failed", "status"), r)) for r in cur.fetchall()]
    cur.execute("SELECT recon_type, recon_status, count(*) FROM audit.reconciliation_result WHERE run_id = %s GROUP BY 1, 2 ORDER BY 1, 2", (run_id,))
    recon = [{"type": a, "status": b, "rows": c} for a, b, c in cur.fetchall()]
    cur.execute("SELECT table_name, operation, count(*) FROM audit.audit_log GROUP BY 1, 2 ORDER BY 1, 2")
    log = [{"table": a, "operation": b, "changes": c} for a, b, c in cur.fetchall()]
    return {"run_id": run_id, "run_status": st, "started_at": started, "rows_checked": read, "rows_failed": rej, "error_message": err,
            "checks_by_status": by, "not_passed": bad, "reconciliation": recon, "audit_log_changes": log}