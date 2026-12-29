"""The checks in code that catch what a small model does not notice about its own SQL."""
import pytest

from agents import checks


def test_an_allowed_join_passes(catalog):
    assert checks.join_problem("SELECT 1 FROM mart.dim_card d JOIN mart.dim_customer c ON d.customer_id = c.customer_id", catalog) is None


@pytest.mark.parametrize("query", [
    "SELECT 1 FROM mart.dim_card d JOIN mart.dim_customer c ON d.card_id = c.customer_id",
    "SELECT 1 FROM mart.dim_card, mart.dim_customer",
    "SELECT 1 FROM mart.dim_card d JOIN mart.fct_loans l ON d.customer_id = l.customer_id",
])
def test_a_join_outside_the_graph_is_refused(catalog, query):
    assert "Wrong join" in checks.join_problem(query, catalog)


def test_a_column_borrowed_from_the_outer_query(catalog):
    query = "SELECT count(*) FROM mart.fct_loans WHERE customer_id IN (SELECT customer_id FROM mart.dim_card WHERE product_type = 'AUTO_LOAN')"
    assert "product_type" in checks.borrowed_column(query, catalog)


def test_a_value_that_does_not_exist(catalog):
    assert "CREDIT, DEBIT" in checks.unknown_value("SELECT 1 FROM mart.dim_card WHERE card_type = 'CREDIT_CARD'", catalog)
    assert checks.unknown_value("SELECT 1 FROM mart.dim_card WHERE card_type = 'CREDIT'", catalog) is None


def test_half_of_a_rule(catalog):
    assert "auth_status" in checks.half_a_rule("SELECT sum(amount) FROM mart.fct_card_transactions WHERE usage_type = 'PURCHASE'", catalog)


def test_a_filter_that_cancels_itself():
    query = "SELECT count(*) FILTER (WHERE auth_status = 'DECLINED') FROM mart.fct_card_transactions WHERE auth_status = 'APPROVED'"
    assert "auth_status" in checks.cancelled_filter(query)


def test_counting_the_wrong_rows_after_a_join(catalog):
    join = "FROM mart.fct_fraud_alerts a JOIN mart.fct_fraud_cases c ON a.fraud_case_id = c.fraud_case_id GROUP BY 1"
    question = "How many fraud cases are there per rule?"
    assert "DISTINCT" in checks.counts_other_rows(f"SELECT rule_name, count(*) {join}", question, catalog)
    assert checks.counts_other_rows(f"SELECT rule_name, count(DISTINCT a.fraud_case_id) {join}", question, catalog) is None


def test_a_filter_nobody_asked_for(catalog):
    query = "SELECT count(*) FROM mart.dim_card WHERE card_status = 'ACTIVE'"
    assert checks.unasked_filter(query, "How many cards are there?", catalog)
    assert checks.unasked_filter(query, "How many active cards are there?", catalog) is None


def test_a_period_nobody_asked_for(catalog):
    query = "SELECT count(*) FROM mart.fct_fraud_alerts WHERE alert_date >= DATE '2026-12-01'"
    assert checks.unasked_period(query, "How many fraud alerts are there?", catalog)
    assert checks.unasked_period(query, "How many fraud alerts in December?", catalog) is None
