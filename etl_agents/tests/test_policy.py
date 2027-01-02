import psycopg
import pytest

from etl_db import BUILDER, connect, login
from install import source_columns, verify
from source_policy import BLOCKED, allowed_columns

DATABASE = {t: [*cs, "some_id"] for t, cs in BLOCKED.items()}


def test_blocked_columns_are_left_out():
    allowed = allowed_columns(DATABASE)
    assert allowed["cust.customer_individual"] == ["some_id"]


def test_a_new_column_that_sounds_personal_stops_the_install():
    with pytest.raises(RuntimeError, match="cust.customer.spouse_name sounds personal"):
        allowed_columns({**DATABASE, "cust.customer": ["closure_reason", "spouse_name"]})


def test_a_renamed_blocked_column_stops_the_install():
    with pytest.raises(RuntimeError, match="txn.payee.payee_name is blocked but does not exist"):
        allowed_columns({**DATABASE, "txn.payee": ["payee_account_ref", "recipient"]})


def test_words_that_only_contain_a_blocked_word_are_fine():
    assert allowed_columns({**DATABASE, "x.y": ["ownership_percent", "citizenship_country_code"]})["x.y"]


def test_the_database_refuses_everything_that_is_blocked(bank):
    assert verify(bank, allowed_columns(source_columns(bank))) == []


@pytest.mark.parametrize("query", ["SELECT first_name FROM cust.customer_individual", "SELECT * FROM txn.transaction", "SELECT count(*) FROM mart.fct_transactions",
                                   "SELECT c FROM cust.customer_individual c"])
def test_there_is_no_way_around_it(bank, query):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        bank.execute(query)


def test_the_builder_can_only_write_in_the_warehouse(bank):
    with connect(login(BUILDER), autocommit=True) as conn:
        assert verify(conn, allowed_columns(source_columns(bank)), builder=True) == []
