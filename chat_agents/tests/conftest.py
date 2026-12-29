import copy
import os

import pytest

from agents import graph, llm
from catalog.retriever import Retriever


def _view(description, synonyms="", **columns):
    cols = []
    for name, kind in columns.items():
        c = {"name": name, "type": "text" if isinstance(kind, list) else kind, "note": None}
        if isinstance(kind, list):
            c["values"] = kind
        cols.append(c)
    return {"description": description, "synonyms": synonyms, "rows": 100, "columns": cols}


CATALOG = {
    "data_until": "2026-12-21",
    "views": {
        "dim_customer": _view("One row per customer.", "client", customer_id="bigint", segment=["PREMIUM", "RETAIL"], province_code=["ON", "QC"],
                              customer_status=["ACTIVE", "DORMANT"], onboarding_date="date"),
        "dim_card": _view("One row per card.", "", card_id="bigint", customer_id="bigint", card_type=["CREDIT", "DEBIT"], card_status=["ACTIVE", "BLOCKED"]),
        "fct_loans": _view("One row per loan.", "borrowing", loan_account_id="bigint", customer_id="bigint", product_type=["AUTO_LOAN", "PERSONAL_LOAN"],
                           outstanding_principal="numeric"),
        "fct_fraud_cases": _view("One row per fraud case.", "", fraud_case_id="bigint", customer_id="bigint", case_status=["OPEN", "CLOSED"]),
        "fct_fraud_alerts": _view("One row per fraud alert.", "", fraud_alert_id="bigint", fraud_case_id="bigint", rule_name="text", alert_date="date"),
        "fct_card_transactions": _view("One row per card transaction. For card spending filter usage_type = 'PURCHASE' and auth_status = 'APPROVED'.", "spending",
                                       card_id="bigint", amount="numeric", usage_type=["ATM_CASH", "PURCHASE"], auth_status=["APPROVED", "DECLINED"]),
    },
    "joins": [
        {"from": "dim_card", "from_column": "customer_id", "to": "dim_customer", "to_column": "customer_id"},
        {"from": "fct_loans", "from_column": "customer_id", "to": "dim_customer", "to_column": "customer_id"},
        {"from": "fct_fraud_cases", "from_column": "customer_id", "to": "dim_customer", "to_column": "customer_id"},
        {"from": "fct_fraud_alerts", "from_column": "fraud_case_id", "to": "fct_fraud_cases", "to_column": "fraud_case_id"},
        {"from": "fct_card_transactions", "from_column": "card_id", "to": "dim_card", "to_column": "card_id"},
    ],
}


@pytest.fixture
def catalog():
    """A small catalog, so that most tests need no database."""
    return copy.deepcopy(CATALOG)


@pytest.fixture
def small_bank(monkeypatch, catalog):
    monkeypatch.setattr(Retriever, "load", classmethod(lambda cls: cls(catalog)))


@pytest.fixture
def script(monkeypatch):
    """Replaces the LLM with a list of prepared replies per step, and records what the agent sent to it."""
    def use(**replies):
        sent = []

        def ask(system, user, schema, retry=False, name="llm"):
            sent.append((name, user))
            reply = replies[name].pop(0) if isinstance(replies[name], list) else replies[name]
            return schema(**reply), llm.Usage("scripted", 1, 1, 0.0, 0.0)
        monkeypatch.setattr(llm, "ask", ask)
        return sent
    return use


@pytest.fixture
def rows(monkeypatch):
    """The database of the graph returns these rows. Records the queries that reached it."""
    ran = []

    def use(columns, data):
        def run_select(sql, *_, **__):
            ran.append(sql)
            return {"columns": columns, "rows": data, "truncated": False}
        monkeypatch.setattr(graph, "run_select", run_select)
        return ran
    return use


@pytest.fixture(scope="session")
def database():
    """The real database, with the agents' own login."""
    from db import pool
    pool.open()
    try:
        with pool.connection(timeout=5) as conn:
            conn.execute("SELECT 1 FROM mart.dim_customer LIMIT 1")
    except Exception as e:
        if os.getenv("CI"):
            raise
        pytest.skip(f"no database: {e}")
    yield pool
    pool.close()
