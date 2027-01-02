import pytest
from langgraph.checkpoint.memory import InMemorySaver

from developer import build as project
from developer import agent, graph
from developer.expressions import check_data, check_text, own_choices
from developer.score import compare
from etl_db import BUILDER, WAREHOUSE, connect, login
from profiler.agent import llm
from psycopg import sql

COLUMNS = {"amount": {"type": "numeric"}, "fee": {"type": "numeric"}, "status": {"type": "text", "values": ["POSTED", "FAILED"]}, "opened_at": {"type": "timestamp"}, "closed_at": {"type": "timestamp"}}


@pytest.mark.parametrize("text", [
    "status = 'POSTED'", "CASE WHEN amount < 100 THEN 'small' ELSE 'large' END", "EXTRACT(EPOCH FROM closed_at - opened_at) / 3600", "fee / NULLIF(amount, 0)",
    "closed_at IS NOT NULL", "opened_at::date", "COALESCE(fee, 0) > 0 AND status IN ('POSTED')", "round(amount * 0.05, 2)", "amount > 2000", "date_trunc('month', opened_at)::date"])
def test_useful_expressions_are_accepted(text):
    clean, problem = check_text("new_column", text, COLUMNS, set(COLUMNS))
    assert problem is None and clean


@pytest.mark.parametrize("text, why", [
    ("status = 'Posted'", "never 'Posted'"), ("CASE status WHEN 'DONE' THEN 1 END", "never 'DONE'"), ("amount > balance", "no column balance"),
    ("sum(amount)", "several rows"), ("rank() OVER (ORDER BY amount)", "several rows"), ("current_date - opened_at::date", "current date"), ("now() - opened_at", "current date"), ("AGE(CURRENT_DATE, opened_at)", "current date"),
    ("(SELECT max(fee) FROM ref.x)", "not allowed"), ("pg_sleep(100)", "not allowed"), ("amount; DROP TABLE x", "without ;"), ("{{ env_var('DW_PASSWORD') }}", "without ;"),
    ("2026 - EXTRACT(YEAR FROM opened_at)", "fixed date"), ("'2026-12-31'::date - opened_at::date", "fixed date"),
    ("amount", "only repeats"), ("1 = 1", "only repeats"), ("amount FROM ref.x", "not a query"), ("case when", "not valid SQL")])
def test_wrong_or_dangerous_expressions_are_refused(text, why):
    clean, problem = check_text("new_column", text, COLUMNS, set(COLUMNS))
    assert clean is None and why in problem


def test_a_division_is_repaired(small_table):
    clean, _ = check_text("share", "payment_id / (balance + 1)", {"payment_id": {"type": "bigint"}, "balance": {"type": "numeric"}}, set())
    assert small_table.execute(f"SELECT {clean} FROM (SELECT 1 AS payment_id, 1 AS balance UNION ALL SELECT 1, -1) AS t ORDER BY 1").fetchall() == [(0.5,), (None,)]


def test_limits_and_groups_that_the_llm_made_up_are_reported():
    assert own_choices("CASE WHEN amount < 50 THEN 'small' WHEN fee > 0 THEN 'medium' END") == ["50", "small", "medium"]


def test_the_check_runs_the_sql_that_dbt_runs():
    text = project.plain_sql(project.table_sql(FCT_DAILY, extra_of(FCT_DAILY)))
    assert "{" not in text and "left join acct.account as account_currency" in text and "from ref.fx_rate" in text
    usable = graph.usable_columns(FCT_DAILY, extra_of(FCT_DAILY), PROFILES)
    assert "closing_balance_cad" in usable and "closing_balance" not in usable


def test_names_must_be_new_and_plain():
    assert "already used" in check_text("amount", "fee > 1", COLUMNS, set(COLUMNS))[1]
    assert "lower case" in check_text("Big Amount", "fee > 1", COLUMNS, set(COLUMNS))[1]


def test_a_new_column_must_say_something_new(small_table):
    query, columns = sql.SQL("SELECT * FROM payment"), ["payment_id", "status", "opened_date", "closed_date", "principal", "interest", "total_paid", "balance"]
    assert check_data(small_table, query, "balance < 0", columns) == ("boolean", None)
    assert "same value" in check_data(small_table, query, "payment_id > 0", columns)[1]
    assert "same as the column status" in check_data(small_table, query, "COALESCE(status, 'x')", columns)[1]


def profile(name, columns, key, links=(), role="event", **values):
    return {"table": name, "rows": 500, "role": role, "purpose": "", "grain": "One row per thing.", "primary_key": key, "unique": [], "links": [{"columns": [c], "to": t, "to_columns": [tc]} for c, t, tc in links],
            "candidates": [], "columns": [{"name": c, "type": t, "kind": "text", "empty": 0, "distinct": 9, **({"values": values[c]} if c in values else {})} for c, t in columns.items()]}


def model(p, name, kind, links=()):
    return {"name": name, "kind": kind, "main": p["table"], "description": f"About {name}.", "grain": p["grain"], "key": p["primary_key"], "joins": [], "links": [{"column": [c], "to": t} for c, t in links],
            "columns": [{"name": c["name"], "from": "main", "column": c["name"], "source": p["table"], "type": c["type"]} for c in p["columns"]]}


ACCOUNT = profile("acct.account", {"account_id": "bigint", "currency_code": "character(3)", "balance": "numeric(18,2)"}, ["account_id"], role="entity", currency_code=["CAD", "USD"])
DAILY = profile("acct.daily", {"account_id": "bigint", "balance_date": "date", "closing_balance": "numeric(18,2)"}, ["account_id", "balance_date"], [("account_id", "acct.account", "account_id")], role="snapshot")
PAYMENT = profile("txn.payment", {"payment_id": "bigint", "account_id": "bigint", "paid_at": "timestamp with time zone", "due_date": "date", "amount": "numeric(18,2)", "currency_code": "character(3)",
                                  "status": "text", "interest_rate": "numeric(6,3)"}, ["payment_id"], [("account_id", "acct.account", "account_id")], currency_code=["CAD", "USD"], status=["DONE", "FAILED"])
PROFILES = {p["table"]: p for p in (ACCOUNT, DAILY, PAYMENT)}
FCT_PAYMENT, FCT_DAILY = model(PAYMENT, "fct_payment", "fact", [("account_id", "dim_account")]), model(DAILY, "fct_daily", "fact", [("account_id", "dim_account")])
DESIGN = {"approved_at": "today", "models": [model(ACCOUNT, "dim_account", "dimension"), FCT_PAYMENT, FCT_DAILY]}


def extra_of(m):
    currency, money = graph.find_money(m, PROFILES)
    return {"day": graph.find_day(m, PROFILES), "currency": currency, "money": money, "derived": []}


def test_amounts_in_several_currencies_get_a_column_in_cad():
    assert [m["name"] for m in extra_of(FCT_PAYMENT)["money"]] == ["amount_cad"]
    daily = extra_of(FCT_DAILY)  # it has no currency of its own: that is the one of the account
    assert daily["currency"]["table"] == "acct.account" and [m["name"] for m in daily["money"]] == ["closing_balance_cad"]


def test_only_numbers_that_can_be_added_up_are_offered():
    choices = graph.summary_choices(FCT_PAYMENT, extra_of(FCT_PAYMENT), PROFILES)
    assert choices["sums"] == ["amount_cad"]  # not the mixed amount, not the rate
    assert "interest_rate" in choices["numbers"] and "amount" not in choices["numbers"]


def test_a_summary_is_checked():
    choices = graph.summary_choices(FCT_PAYMENT, extra_of(FCT_PAYMENT), PROFILES)
    def m(function, column, only="all rows"):
        return {"function": function, "column": column, "filter": only}
    good, wrong = graph.summary_problems({"group_by": ["currency_code"], "measures": [
        m("sum", "amount_cad", "status = DONE"), m("sum", "interest_rate"), m("count", "rows"), m("count", "status", "status = FAILED"), m("sum", "payment_id", "status = DONE"),
        m("count_distinct", "account_id")]}, choices)
    assert [g["name"] for g in good] == ["total_amount_cad_done", "count_failed", "count_done", "distinct_account"]
    assert good[0]["only"] == ["status", "DONE"] and good[1]["column"] == good[2]["column"] == "rows"
    assert [w["name"] for w in wrong] == ["sum of interest_rate"]
    assert "already split" in graph.summary_problems({"group_by": ["status"], "measures": [m("count", "rows", "status = DONE")]}, choices)[1][0]["problem"]


def test_a_column_is_not_used_to_split_and_to_filter():
    choices = graph.summary_choices(FCT_PAYMENT, extra_of(FCT_PAYMENT), PROFILES)
    draft = {"group_by": ["status", "currency_code"], "measures": [{"function": "sum", "column": "amount_cad", "filter": "status = DONE"}]}
    groups = graph.split_in_and_out(draft, choices)
    assert groups == ["currency_code"] and graph.summary_problems({**draft, "group_by": groups}, choices)[1] == []


def test_a_table_without_categories_is_not_split():
    """On the laptop the LLM once split the daily balances by product_family, which does not exist."""
    extra = extra_of(FCT_DAILY)
    choices = graph.summary_choices(FCT_DAILY, extra, PROFILES)
    assert choices["group_by"] == [] and "group_by" not in graph.summary_form(choices).model_fields
    assert graph.split_in_and_out({"group_by": ["product_family"], "measures": []}, choices) == []


def test_names_of_measures_read_well():
    assert graph.name_of("sum", "total_credits_cad", None, set()) == "total_credits_cad"
    assert graph.name_of("count", "rows", ["is_cash", "true"], set()) == "count_cash"
    assert graph.name_of("count", "rows", ["is_cash", "false"], set()) == "count_not_cash"


def test_a_summary_that_fails_never_reaches_dbt(bank):
    deal = profile("txn.transaction", {"transaction_id": "bigint", "transaction_date": "date", "channel_id": "smallint"}, ["transaction_id", "transaction_date"])
    m, extra = model(deal, "fct_deal", "fact"), {"day": "transaction_date", "money": [], "derived": []}
    summary = {"name": "agg_deal_daily", "of": "fct_deal", "day": "transaction_date", "group_by": ["channel_id"], "measures": [], "description": "d"}
    assert graph.try_summary(m, extra, summary) is None
    assert "product_family" in graph.try_summary(m, extra, {**summary, "group_by": ["product_family"]})


def test_money_in_and_money_out_are_never_added_together():
    choices = {"group_by": ["direction", "channel"], "filters": {f"direction = {v}": ["direction", v] for v in ("CREDIT", "DEBIT")}}
    total, incoming = {"function": "sum", "column": "amount_cad", "filter": "all rows"}, {"function": "sum", "column": "amount_cad", "filter": "direction = CREDIT"}
    assert graph.split_in_and_out({"group_by": ["channel"], "measures": [total]}, choices) == ["direction", "channel"]
    assert graph.split_in_and_out({"group_by": ["channel"], "measures": [incoming]}, choices) == ["channel"]


def test_text_of_the_llm_cannot_reach_dbt():
    extra = {**extra_of(FCT_PAYMENT), "derived": [{"name": "is_big", "sql": "amount > 10", "description": "x }} {{ env_var('DW_PASSWORD') }}\ndrop table", "type": "boolean"}]}
    text = project.table_sql(FCT_PAYMENT, extra)
    assert "{{ env_var" not in text and "\ndrop" not in text
    assert "to_cad('amount', 'currency_code', 'due_date')" in text


def test_the_workflow_sends_a_wrong_column_back_once(monkeypatch, tmp_path, bank):
    asked = []

    def ask(system, user, schema, retry=False, name=""):
        asked.append((name, retry))
        if name == "write_columns":
            sql_text = "status = 'DONE'" if retry else "status = 'done'"
            answer = schema(columns=[{"name": "is_done", "sql": sql_text, "description": "d"}]) if "fct_payment" in user else schema(columns=[])
        elif name == "choose_summaries":
            answer = schema(tables=["fct_payment"])
        else:
            answer = schema(group_by=["status"], measures=[{"function": "sum", "column": "amount_cad", "filter": "all rows"}])
        return answer, llm.Usage("m", 1, 1, 0.1, 0.0)

    monkeypatch.setattr(graph.llm, "ask", ask)
    monkeypatch.setattr(graph.profiler, "load", lambda: PROFILES)
    monkeypatch.setattr(graph, "check_data", lambda *a: ("numeric", None))
    monkeypatch.setattr(graph, "try_summary", lambda *a: None)
    monkeypatch.setattr(project, "PROJECT", tmp_path)
    monkeypatch.setattr(project, "build", lambda design: {"tables": 4, "tests": 1, "seconds": 1, "problems": []})
    state = graph.build(InMemorySaver()).invoke({"design": DESIGN}, {"configurable": {"thread_id": "1"}, "recursion_limit": 100})
    assert [c["name"] for c in state["extras"]["txn.payment"]["derived"]] == ["is_done"] and not state["rejected"]
    assert asked.count(("write_columns", True)) == 1
    assert state["summaries"][0]["name"] == "agg_payment_daily"
    assert (tmp_path / "models" / "summaries" / "agg_payment_daily.sql").exists()


def test_a_person_can_take_out_a_column():
    derived = [{"name": "is_big", "sql": "amount > 10"}, {"name": "is_done", "sql": "status = 'DONE'"}]
    measures = [{"name": "count_big", "column": "rows", "only": ["is_big", "true"]}, {"name": "total", "column": "amount_cad", "only": None}]
    state = {"design": DESIGN, "extras": {"txn.payment": {"derived": derived}},
             "summaries": [{"name": "agg", "of": "fct_payment", "group_by": ["is_big", "status"], "measures": measures, "description": "fct_payment per day and is_big and status."}]}
    left = agent.without(state, ["fct_payment.is_big"])
    assert [c["name"] for c in left["extras"]["txn.payment"]["derived"]] == ["is_done"]
    assert left["summaries"][0]["group_by"] == ["status"] and [m["name"] for m in left["summaries"][0]["measures"]] == ["total"]
    for wrong in ("fct_payment.amount", "fct_x.is_big"):  # a column of the approved design, and a table that does not exist
        with pytest.raises(SystemExit):
            agent.without(state, [wrong])


def test_dbt_builds_a_dimension_a_fact_and_a_summary(monkeypatch, tmp_path, bank):
    """The real thing on the real bank, under names of its own."""
    channel = profile("ref.channel", {"channel_id": "smallint", "channel_code": "text"}, ["channel_id"], role="reference")
    deal = profile("txn.transaction", {"transaction_id": "bigint", "transaction_date": "date", "channel_id": "smallint", "amount": "numeric(18,2)", "currency_code": "character(3)"},
                   ["transaction_id", "transaction_date"], [("channel_id", "ref.channel", "channel_id")], currency_code=["CAD", "USD"])
    monkeypatch.setattr(project, "PROJECT", tmp_path)
    models = [model(channel, "zz_test_channel", "dimension"), model(deal, "zz_test_deal", "fact", [("channel_id", "zz_test_channel")])]
    design, summary = {"models": models}, {"name": "zz_test_daily", "of": "zz_test_deal", "day": "transaction_date", "group_by": ["channel_id"], "description": "d",
                                           "measures": [{"name": "total_cad", "function": "sum", "column": "amount_cad", "only": None, "description": "d"}]}
    currency, money = graph.find_money(models[1], {"ref.channel": channel, "txn.transaction": deal})
    try:
        project.write(design, {"txn.transaction": {"day": "transaction_date", "currency": currency, "money": money, "derived": []}}, [summary])
        result = project.build(design)
        assert result == {**result, "tables": 3, "tests": 4, "problems": []}  # two keys, one link, one summary that adds up
        right = bank.execute("SELECT sum(amount) FROM txn.transaction WHERE currency_code = 'CAD'").fetchone()[0]
        assert bank.execute(f"SELECT sum(amount_cad) FROM {WAREHOUSE}.zz_test_deal WHERE currency_code = 'CAD'").fetchone()[0] == right
        assert bank.execute(f"SELECT count(*) FROM {WAREHOUSE}.zz_test_deal WHERE amount_cad IS NULL").fetchone()[0] == 0
    finally:
        with connect(login(BUILDER)) as conn:
            for t in ("zz_test_daily", "zz_test_deal", "zz_test_channel"):
                conn.execute(f"DROP TABLE IF EXISTS {WAREHOUSE}.{t}")


def test_the_score_compares_values_and_skips_empty_columns():
    found, missing = compare({"a": (3, 3, 11), "b": (3, 3, 12), "c": (3, 0, 0)}, {"x": (3, 3, 11), "b": (3, 3, 99)})
    assert found == {"a": "x"} and missing == ["b"]
