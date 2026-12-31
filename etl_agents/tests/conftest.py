import os

import pytest

from etl_db import connect


@pytest.fixture(scope="session")
def bank():
    """The real bank, with the ETL agents' own login."""
    try:
        conn = connect(autocommit=True)
    except Exception as e:
        if os.getenv("CI"):
            raise
        pytest.skip(f"no database: {e}")
    yield conn
    conn.close()


@pytest.fixture
def small_table(bank):
    """200 card payments in a temporary table: known rules, one wrong row and one coincidence."""
    with bank.transaction(force_rollback=True):
        bank.execute("SET TRANSACTION READ WRITE")
        bank.execute("""CREATE TEMP TABLE payment ON COMMIT DROP AS
            SELECT i AS payment_id, CASE WHEN i % 4 = 0 THEN 'CLOSED' WHEN i % 4 = 1 THEN 'FROZEN' ELSE 'OPEN' END AS status,
                   DATE '2026-01-01' + i AS opened_date, CASE WHEN i % 4 = 0 THEN DATE '2026-01-01' + i + 5 END AS closed_date,
                   (i * 3)::numeric AS principal, (i % 7 + 1)::numeric AS interest, (i * 3 + i % 7 + 1)::numeric AS total_paid,
                   (i - 50)::numeric AS balance
            FROM generate_series(1, 200) i""")
        bank.execute("UPDATE payment SET principal = -1, total_paid = interest - 1 WHERE payment_id = 7")
        yield bank
