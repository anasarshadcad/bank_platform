"""Reading what a person wrote: dashboard outlines, chart names, and the words that find the right views."""
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from agents import charts, outline
from benchmarks.run_eval import matches
from catalog.retriever import Retriever

EXAMPLE = Path(__file__).resolve().parents[2] / "docs" / "example_dashboard.txt"


def test_the_example_dashboard_is_read_completely():
    o = outline.read(EXAMPLE.read_text(encoding="utf-8"))
    assert [p.title for p in o.pages] == ["Overview", "Customers", "Cards", "Loans", "Fraud"]
    named = [i for p in o.pages for r in p.reports for i in r.items]
    assert len(named) == 37
    assert all(charts.asked(i) for i in named)  # every line names a kind of chart


def test_a_plain_sentence_is_not_an_outline():
    assert outline.read("Fraud dashboard for the risk team") is None


@pytest.mark.parametrize("text, kinds", [
    ("pie chart of customers per province", ["pie"]),
    ("donut chart of cards per network", ["donut"]),
    ("stacked bar chart of alerts by severity and status", ["stacked"]),
    ("a heatmap and then a line chart", ["heatmap", "line"]),
    ("how many customers are there", []),
])
def test_named_charts(text, kinds):
    assert charts.asked(text) == kinds


@pytest.mark.parametrize("text, title", [
    ("Create a pie chart of customers per province", "Customers per province"),
    ("gauge of the percentage of card purchases that are declined", "Percentage of card purchases that are declined"),
])
def test_titles(text, title):
    assert charts.clean_title(text) == title


@pytest.mark.parametrize("text, only", [("isko pie bana do", True), ("make it a treemap", True), ("pie chart of customers per province", False)])
def test_a_request_that_is_only_about_the_chart(text, only):
    assert charts.only_about_the_chart(text) is only


def test_retriever_finds_and_connects_views(catalog):
    r = Retriever(catalog)
    assert r.retrieve("How many loans are there?")["views"][0] == "fct_loans"
    assert r.path("fct_fraud_alerts", "dim_customer") == ["fct_fraud_alerts", "fct_fraud_cases", "dim_customer"]


def result(*rows):
    return {"rows": list(rows)}


def test_benchmark_compares_results_not_spelling():
    want = result((date(2026, 7, 1), Decimal("10.00")), (date(2026, 8, 1), Decimal("20.50")))
    assert matches(result((20.5, datetime(2026, 8, 1)), (10, datetime(2026, 7, 1))), want)  # other column order, row order and types
    assert matches(result(("Jul 2026", 10.0), ("2026-08", 20.5)), want)
    assert not matches(result((date(2026, 7, 1), 10)), want)
    assert not matches(result((date(2026, 7, 1), 11), (date(2026, 8, 1), 20.5)), want)
