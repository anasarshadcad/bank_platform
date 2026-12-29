"""Is the simulated bank a correct bank? Needs a database filled by bootstrap.py."""
import os

import pytest

from db import pool
from engine import audit, detectors, partitions


@pytest.fixture(scope="module")
def cur():
    pool.open()
    try:
        with pool.connection(timeout=5) as conn, conn.cursor() as c:
            if not c.execute("SELECT EXISTS (SELECT 1 FROM txn.transaction)").fetchone()[0]:
                pytest.fail("The bank is empty. Run: python bootstrap.py")
            yield c
    except Exception as e:
        if os.getenv("CI"):
            raise
        pytest.skip(f"no database: {e}")
    finally:
        pool.close()


def number(cur, query):
    return cur.execute(query).fetchone()[0]


def test_every_transaction_balances(cur):
    """Double entry: within one transaction the debits equal the credits, in every currency."""
    assert number(cur, """SELECT count(*) FROM (
        SELECT transaction_id, currency_code FROM txn.ledger_entry GROUP BY 1, 2
        HAVING sum(CASE entry_type WHEN 'DEBIT' THEN amount ELSE -amount END) <> 0) x""") == 0


def test_posted_transactions_have_ledger_entries(cur):
    assert number(cur, """SELECT count(*) FROM txn.transaction t WHERE t.transaction_status = 'POSTED' AND NOT EXISTS (
        SELECT 1 FROM txn.ledger_entry e WHERE e.transaction_id = t.transaction_id AND e.transaction_date = t.transaction_date)""") == 0


def test_balances_match_the_ledger(cur):
    rows = audit.summary(cur)["reconciliation"]
    assert {r["type"] for r in rows} == {"LEDGER_VS_BALANCE", "DAILY_BALANCE", "GL_TRIAL"}
    assert [r for r in rows if r["status"] != "MATCHED"] == []


def test_no_critical_data_quality_check_failed(cur):
    s = audit.summary(cur)
    assert sum(s["checks_by_status"].values()) >= 30
    assert [c for c in s["not_passed"] if c["status"] == "FAILED"] == []


def test_detectors_catch_the_injected_cases(cur):
    found = detectors.evaluate(cur)["recall_by_scenario"]
    cases, caught = sum(r["cases"] for r in found), sum(r["caught_by_expected_rule"] for r in found)
    assert cases > 0
    assert caught / cases >= 0.8, found


def test_partitions_cover_today(cur):
    assert partitions.status(cur)


def test_no_failed_backfill_day(cur):
    """Every day between the first and the last has balances: no hole in the history."""
    assert number(cur, """SELECT count(*) FROM generate_series((SELECT min(balance_date) FROM acct.account_balance_daily),
        (SELECT max(balance_date) FROM acct.account_balance_daily), '1 day') d
        WHERE NOT EXISTS (SELECT 1 FROM acct.account_balance_daily b WHERE b.balance_date = d::date)""") == 0
