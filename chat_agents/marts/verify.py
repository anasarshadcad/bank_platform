"""Logs in as the agent role and proves what it can and cannot do. Run any time:  python marts/verify.py"""
import sys
import time
from pathlib import Path

import psycopg
from dotenv import dotenv_values

CHAT_ENV = Path(__file__).resolve().parent.parent / ".env"

# each of these must be refused. Read-only mode is switched off first, so what is tested is the permissions themselves.
MUST_FAIL = {
    "read customer names": "SELECT first_name FROM cust.customer_individual LIMIT 1",
    "read raw transactions": "SELECT * FROM txn.transaction LIMIT 1",
    "read phone and email": "SELECT contact_value FROM cust.customer_contact LIMIT 1",
    "delete customers": "DELETE FROM cust.customer",
    "change a balance": "UPDATE acct.account SET current_balance = 0",
    "write through a view": "UPDATE mart.fct_loan_payments SET amount_paid = 0",
    "drop a view": "DROP VIEW mart.dim_customer",
    "create a table in mart": "CREATE TABLE mart.x (a int)",
    "create a table in public": "CREATE TABLE public.x (a int)",
}


def main(env: dict | None = None) -> int:
    env = env or dotenv_values(CHAT_ENV)
    bad = 0
    with psycopg.connect(host=env.get("DB_HOST") or "localhost", port=env.get("DB_PORT") or "5432", dbname=env["DB_NAME"], user=env["DB_USER"],
                         password=env["DB_PASSWORD"], connect_timeout=10, autocommit=True) as conn:
        print(f"logged in as {conn.execute('SELECT current_user').fetchone()[0]}\n\nviews (rows, seconds):")
        views = [r[0] for r in conn.execute("SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                                            "WHERE n.nspname = 'mart' AND c.relkind = 'v' ORDER BY 1").fetchall()]
        for v in views:
            t0 = time.perf_counter()
            try:
                # md5 over the whole row makes the database compute every column, not just count rows
                n = conn.execute(f'SELECT count(*), max(md5(x::text)) FROM mart."{v}" x').fetchone()[0]
                print(f"  {v:<28}{n:>10,}  {time.perf_counter() - t0:6.2f}s{'   <- empty' if n == 0 else ''}")
            except psycopg.Error as e:
                bad += 1
                print(f"  {v:<28}FAILED: {e.diag.message_primary}")

        leaks = conn.execute("SELECT n.nspname || '.' || c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                             "WHERE c.relkind IN ('r','p','v','m','f') AND n.nspname NOT IN ('mart','pg_catalog','information_schema') "
                             "AND n.nspname NOT LIKE 'pg_toast%' AND n.nspname NOT LIKE 'pg_temp%' "
                             "AND (has_any_column_privilege(c.oid, 'SELECT') OR has_any_column_privilege(c.oid, 'INSERT') "
                             "  OR has_any_column_privilege(c.oid, 'UPDATE') OR has_table_privilege(c.oid, 'DELETE') OR has_table_privilege(c.oid, 'TRUNCATE')) "
                             "AND has_schema_privilege(n.oid, 'USAGE') ORDER BY 1").fetchall()
        print(f"\ntables outside mart the agent can reach: {len(leaks)}" + ("" if not leaks else f"  <- PROBLEM: {[r[0] for r in leaks][:10]}"))
        bad += len(leaks)

        ro = conn.execute("SHOW default_transaction_read_only").fetchone()[0]
        print(f"read-only by default: {ro}")
        bad += ro != "on"

        print("\nthese must be refused:")
        conn.execute("SET default_transaction_read_only = off")
        owner = conn.execute("SELECT quote_ident(pg_get_userbyid(nspowner)) FROM pg_namespace WHERE nspname = 'mart'").fetchone()[0]
        for label, stmt in {**MUST_FAIL, "become the admin": f"SET ROLE {owner}"}.items():
            try:
                with conn.transaction(force_rollback=True):
                    conn.execute(stmt)
                bad += 1
                print(f"  NOT REFUSED  {label}   <- PROBLEM (rolled back)")
            except psycopg.errors.InsufficientPrivilege:
                print(f"  refused      {label}")
            except psycopg.Error as e:
                bad += 1
                print(f"  UNCLEAR      {label}: {type(e).__name__}: {e.diag.message_primary}")
    print(f"\n{'ALL OK' if not bad else f'{bad} PROBLEM(S)'}: {len(views)} views")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
