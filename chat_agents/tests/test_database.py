"""Against the real database, with the agents' read-only login. The LLM is scripted."""
import json
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient

from agents import dashboard
from benchmarks import run_eval
from catalog.retriever import Retriever
from db import run_select
from marts import verify

pytestmark = pytest.mark.usefixtures("database")
BENCHMARKS = Path(__file__).resolve().parents[1] / "benchmarks"


@pytest.fixture
def api(database, tmp_path, monkeypatch):
    import main
    monkeypatch.setattr(dashboard, "FOLDER", tmp_path)
    monkeypatch.setattr(main.pool, "open", lambda: None)  # the pool is already open, and the other tests still need it
    monkeypatch.setattr(main.pool, "close", lambda: None)
    with TestClient(main.app) as client:
        yield client


def test_the_agents_can_read_the_views_and_nothing_else(database, capsys):
    with database.connection() as conn:
        i = conn.info
        login = {"DB_HOST": i.host, "DB_PORT": i.port, "DB_NAME": i.dbname, "DB_USER": i.user, "DB_PASSWORD": i.password}
    assert login["DB_USER"] == "agent_reader"
    assert verify.main(login) == 0, capsys.readouterr().out


@pytest.mark.parametrize("query", [
    "DELETE FROM mart.dim_customer",
    "SELECT 1; SELECT 2",
    "SELECT 1) AS q; DROP VIEW mart.dim_customer; --",
    "SET default_transaction_read_only = off",
    "SELECT * FROM cust.customer_individual",
])
def test_dangerous_queries_are_refused(query):
    with pytest.raises(psycopg.Error):
        run_select(query)


def test_the_fraud_answer_key_is_not_in_the_views(database):
    with database.connection() as conn:
        columns = {r[0] for r in conn.execute("SELECT column_name FROM information_schema.columns WHERE table_schema = 'mart'").fetchall()}
    assert columns and not columns & {"source_system_id", "description", "first_name", "last_name"}


def test_the_catalog_fits_the_database():
    c = Retriever.load().catalog
    assert len(c["views"]) == 30
    assert c["join_problems"] == []


@pytest.mark.parametrize("file", ["questions.json", "questions_test.json"])
def test_every_benchmark_answer_runs(file):
    """Only that they run: how many rows they return depends on how much history the bank has."""
    today = Retriever.load().catalog["data_until"]
    for q in json.loads((BENCHMARKS / file).read_text(encoding="utf-8")):
        run_eval.correct_results(q, today)


def test_health(api):
    h = api.get("/health").json()
    assert (h["db"], h["user"], h["mart_views"]) == ("ok", "agent_reader", 30)


def test_a_dashboard_with_pages_is_built_saved_and_refreshed(api, script):
    per_segment = "SELECT segment, count(*) AS customers FROM mart.dim_customer GROUP BY segment"
    asked = [{"kind": "data", "language": "English", "question_en": q, "keywords": "", "reply": ""} for q in ("How many customers per segment?", "How many loans are there?")]
    script(understand=asked, write_sql=[{"sql": per_segment}, {"sql": "SELECT count(*) AS loans FROM mart.fct_loans"}], review={"ok": True, "problem": "", "answer": "Done."})
    text = "Small dashboard\nPage 1 Customers\nReport: Who\ndonut chart of customers per segment\nPage 2 Loans\nkpi number of loans"
    lines = [json.loads(x) for x in api.post("/chat", json={"message": text, "dashboard": True}).text.splitlines()]
    done = lines[-1]
    assert done["type"] == "dashboard", done
    assert [p["title"] for p in done["pages"]] == ["Customers", "Loans"]

    d = api.get(f"/dashboards/{done['id']}").json()  # a refresh: the scripted LLM has no replies left, so it cannot have been used
    assert [(p["chart"]["type"], bool(p["result"]["rows"])) for p in d["panels"]] == [("donut", True), ("kpi", True)]
    assert api.delete(f"/dashboards/{done['id']}").status_code == 204
    assert api.get("/dashboards").json() == []
