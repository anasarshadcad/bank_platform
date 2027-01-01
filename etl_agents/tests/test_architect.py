import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from architect import agent, graph, joins
from architect.score import read_views, score
from profiler.agent import llm
from profiler.measure import measure


def table(name, columns, key, links=(), rows=100, role="entity", unique=(), values=None):
    return {"table": name, "rows": rows, "role": role, "purpose": f"About {name}.", "grain": "One row per thing.", "primary_key": key, "unique": list(unique),
            "links": [{"columns": c, "to": t, "to_columns": tc} for c, t, tc in links], "candidates": [{"text": "amount > 0", "columns": ["amount"], "verdict": "rule"}],
            "columns": [{"name": c, "type": "text", "kind": "text", "empty": 0, "distinct": 5, **({"values": values[c]} if values and c in values else {})} for c in columns]}


BANK = {p["table"]: p for p in [
    table("a.customer", ["customer_id", "status", "segment_id", "created_at"], ["customer_id"], [(["segment_id"], "a.segment", ["segment_id"])]),
    table("a.segment", ["segment_id", "segment_name", "description"], ["segment_id"], role="reference"),
    table("a.account", ["account_id", "balance"], ["account_id"]),
    table("a.holder", ["holder_id", "account_id", "customer_id", "holder_role"], ["holder_id"],
          [(["account_id"], "a.account", ["account_id"]), (["customer_id"], "a.customer", ["customer_id"])]),
    table("b.card", ["card_id", "customer_id", "account_id"], ["card_id"], [(["customer_id"], "a.customer", ["customer_id"]), (["account_id"], "a.account", ["account_id"])]),
    table("b.payment", ["payment_id", "card_id", "amount", "currency_code"], ["payment_id"],
          [(["card_id"], "b.card", ["card_id"]), (["currency_code"], "b.currency", ["currency_code"])], role="event"),
    table("b.currency", ["currency_code", "currency_name"], ["currency_code"], role="reference"),
    table("b.dispute", ["dispute_id"], ["dispute_id"], rows=0),
]}
SINGLES = {"a.account": [{"table": "a.holder", "columns": ["account_id"], "to_columns": ["account_id"], "where": [["holder_role", "=", "PRIMARY"]]}]}
GOOD = {"a.customer": "dimension", "a.segment": "fold", "a.account": "dimension", "a.holder": "fold", "b.card": "dimension", "b.payment": "fact", "b.currency": "fold", "b.dispute": "skip"}


def decided(**changes):
    return {t: {"decision": d, "reason": "r"} for t, d in {**GOOD, **{k.replace("_", ".", 1): v for k, v in changes.items()}}.items()}


def offered(main, **changes):
    columns, all_joins = joins.available(BANK, decided(**changes), SINGLES, main)
    return {c["name"]: c for c in columns}, all_joins


# ---------- the columns a table can have ----------
def test_a_folded_lookup_brings_its_columns():
    columns, _ = offered("a.customer")
    assert set(columns) == {"customer_id", "status", "segment_name", "segment_description"}  # no created_at, no key of the lookup


def test_a_lookup_with_its_own_table_only_leaves_its_key():
    columns, _ = offered("a.customer", a_segment="dimension")
    assert set(columns) == {"customer_id", "status", "segment_id"} and columns["segment_id"]["fixed"]


def test_the_primary_holder_of_an_account_becomes_its_customer():
    columns, all_joins = offered("a.account")
    assert columns["customer_id"]["source"] == "a.holder" and columns["customer_id"]["fixed"]
    assert all_joins[0]["where"] == [["holder_role", "=", "PRIMARY"]]


def test_keys_behind_the_card_are_offered_on_the_payment():
    columns, _ = offered("b.payment")
    assert {"customer_id", "account_id"} <= set(columns) and not columns["customer_id"]["fixed"]


def test_a_name_that_several_tables_use_gets_the_name_of_its_table():
    bank = {**BANK, "a.account": table("a.account", ["account_id", "description", "type_code"], ["account_id"])}
    bank["b.payment_type"] = table("b.payment_type", ["type_code", "description"], ["type_code"], role="reference")
    bank["b.payment"] = table("b.payment", ["payment_id", "payment_kind"], ["payment_id"], [(["payment_kind"], "b.payment_type", ["type_code"])], role="event")
    columns, _ = joins.available(bank, {**decided(), "b.payment_type": {"decision": "fold"}}, {}, "b.payment")
    assert "payment_type_description" in {c["name"] for c in columns}
    bank["b.payment_type"]["columns"][1]["name"] = "type_name"
    bank["a.account"]["columns"][1]["name"] = "type_name"
    columns, _ = joins.available(bank, {**decided(), "b.payment_type": {"decision": "fold"}}, {}, "b.payment")
    assert "payment_type_name" in {c["name"] for c in columns}  # not payment_type_type_name


def test_two_ways_to_the_same_lookup_get_two_names():
    bank = {**BANK, "a.country": table("a.country", ["country_code", "country_name"], ["country_code"], role="reference"),
            "a.passport": table("a.passport", ["customer_id", "issued_by"], ["customer_id"], [(["issued_by"], "a.country", ["country_code"])]),
            "a.address": table("a.address", ["customer_id", "lives_in"], ["customer_id"], [(["lives_in"], "a.country", ["country_code"])])}
    singles = {"a.customer": [{"table": t, "columns": ["customer_id"], "to_columns": ["customer_id"], "where": []} for t in ("a.passport", "a.address")]}
    columns, _ = joins.available(bank, {**decided(), **{t: {"decision": "fold"} for t in ("a.country", "a.passport", "a.address")}}, singles, "a.customer")
    assert {"passport_country_name", "address_country_name"} <= {c["name"] for c in columns}


def test_only_the_joins_that_are_needed():
    columns, all_joins = joins.available(BANK, decided(), SINGLES, "b.payment")
    chosen = [c for c in columns if c["name"] in ("payment_id", "currency_name")]
    assert [j["table"] for j in joins.needed_joins(all_joins, chosen)] == ["b.currency"]


def test_options():
    o = joins.options(BANK, SINGLES)
    assert o["b.dispute"] == ["skip"] and "fold" not in o["b.payment"] and "fold" in o["a.holder"]


def test_small_lookups_never_get_their_own_table():
    c = joins.house_rules(BANK, joins.options(BANK, SINGLES), {})
    assert c["a.segment"] == ["fold", "skip"] and "dimension" in c["a.account"]


# ---------- on a real database ----------
@pytest.fixture
def accounts(bank):
    with bank.transaction(force_rollback=True):
        bank.execute("SET TRANSACTION READ WRITE")
        bank.execute("CREATE TEMP TABLE account ON COMMIT DROP AS SELECT i AS account_id FROM generate_series(1, 50) i")
        bank.execute("""CREATE TEMP TABLE holder ON COMMIT DROP AS
            SELECT i AS account_id, 'PRIMARY' AS holder_role, i * 10 AS customer_id FROM generate_series(1, 50) i UNION ALL SELECT i, 'JOINT', i FROM generate_series(1, 20) i""")
        bank.execute("ALTER TABLE account ADD PRIMARY KEY (account_id)")
        profiles = {t: {**measure(bank, t), "role": "entity"} for t in ("pg_temp.account", "pg_temp.holder")}
        profiles["pg_temp.holder"]["links"] = [{"columns": ["account_id"], "to": "pg_temp.account", "to_columns": ["account_id"]}]
        yield bank, profiles


def test_the_filter_to_one_row_is_found_in_the_data(accounts):
    conn, profiles = accounts
    found = joins.one_per_parent(conn, profiles)
    assert found["pg_temp.account"][0]["where"] == [["holder_role", "=", "PRIMARY"]]


def test_who_checked_something_is_not_its_owner(accounts):
    conn, profiles = accounts
    profiles["pg_temp.holder"]["links"][0]["columns"] = ["customer_id"]
    assert joins.one_per_parent(conn, profiles) == {}


def test_events_that_folding_would_lose(accounts):
    conn, profiles = accounts
    conn.execute("DELETE FROM holder WHERE account_id > 30")
    profiles["pg_temp.account"]["role"] = "event"  # say these are applications, and 20 of them never got a holder
    lost = joins.events_lost(conn, profiles, {})
    assert lost == {"pg_temp.account": 20}
    assert joins.events_lost(conn, profiles, {"pg_temp.account": [{"table": "pg_temp.holder"}]}) == {"pg_temp.account": 50}  # only its own details point at it
    assert joins.house_rules(profiles, {"pg_temp.account": ["fact", "fold", "skip"]}, lost)["pg_temp.account"] == ["fact", "skip"]


def test_a_join_that_doubles_rows_is_caught(accounts):
    conn, _ = accounts
    model = {"name": "dim_account", "main": "pg_temp.account", "columns": [{"name": "customer_id", "from": "holder", "column": "customer_id"}],
             "joins": [{"alias": "holder", "table": "pg_temp.holder", "left": "main", "on": [["account_id", "account_id"]], "where": [["holder_role", "=", "PRIMARY"]]}]}
    assert joins.check_rows(conn, model, 50) is None
    model["joins"][0]["where"] = []
    assert joins.check_rows(conn, model, 50) == "dim_account has 70 rows, its main table 50"


# ---------- the whole workflow, with a scripted LLM ----------
@pytest.fixture
def run(monkeypatch):
    class NoDatabase:
        def __enter__(self): return self
        def __exit__(self, *_): pass
        def execute(self, _): return self
        def fetchone(self): return [100]
    monkeypatch.setattr(graph.profiler, "load", lambda: BANK)
    monkeypatch.setattr(graph, "connect", lambda **_: NoDatabase())
    monkeypatch.setattr(joins, "one_per_parent", lambda *_: SINGLES)
    monkeypatch.setattr(joins, "events_lost", lambda *_: {})
    monkeypatch.setattr(joins, "check_rows", lambda *_: None)

    def use(plans, change=None):
        asked = []

        def ask(system, user, schema, retry=False, name="llm"):
            asked.append((name, user))
            if name == "plan_schema":
                tables = [line.split(" ")[1].rstrip(":") for line in user.split("\n\n")[0].splitlines() if line[0].isdigit()]
                plan = {**GOOD, **(plans.pop(0) if plans else {})}
                reply = {"decisions": [{"number": i, "decision": plan[t], "reason": "because"} for i, t in enumerate(tables, 1) if plan[t]]}
            elif name == "change_columns":
                reply = change
            else:
                reply = {"description": "Good for reports.", "keep": [1, 99]}
            return schema(**reply), llm.Usage("scripted", 1, 1, 0.0, 0.0)
        monkeypatch.setattr(llm, "ask", ask)
        g = graph.build(InMemorySaver())
        g.invoke({}, agent.CONFIG)
        return g, asked
    return use


def state(g):
    return g.get_state(agent.CONFIG).values


def test_it_stops_for_a_person(run):
    g, asked = run([])
    assert g.get_state(agent.CONFIG).next == ("human",) and not state(g)["approved"]
    assert {m["name"] for m in state(g)["models"].values()} == {"dim_customer", "dim_account", "dim_card", "fct_payment"}
    assert "b.dispute" not in asked[1][1].split("Used by")[0]  # an empty table is not even asked about
    g.invoke(Command(resume={"approve": True}), agent.CONFIG)
    assert state(g)["approved"] and not g.get_state(agent.CONFIG).next


def test_an_impossible_plan_goes_back_once(run):
    g, asked = run([{}, {"b.payment": "fold"}])
    assert "b.payment cannot be 'fold', only dimension or fact or skip" in asked[2][1]
    assert state(g)["decisions"]["b.payment"]["decision"] == "fact"


def test_a_plan_that_stays_wrong_becomes_a_question(run):
    g, _ = run([{}, {"b.payment": None}, {"b.payment": None}])
    assert state(g)["decisions"]["b.payment"] == {"decision": "fact", "reason": "the plan could not be used, set by code", "by": "code"}
    assert "b.payment has no decision. I made it 'fact'. Is that right?" in state(g)["questions"]


def test_a_comment_changes_only_that_table(run):
    g, asked = run([], change={"add": ["currency_name"], "remove": ["amount"], "note": ""})
    before, asked_before = state(g)["models"], len(asked)
    assert "amount" in [c["name"] for c in before["b.payment"]["columns"]]
    g.invoke(Command(resume={"change": {"b.payment": "currency name instead of the amount"}}), agent.CONFIG)
    after = state(g)["models"]
    assert len(asked) == asked_before + 1 and "In the table now: amount\n" in asked[-1][1] and "The reviewer says: currency name instead" in asked[-1][1]
    names = [c["name"] for c in after["b.payment"]["columns"]]
    assert "amount" not in names and "currency_name" in names
    assert all(after[t] == before[t] for t in after if t != "b.payment")
    assert g.get_state(agent.CONFIG).next == ("human",)


def test_a_comment_without_effect_is_reported(run):
    g, _ = run([], change={"add": [], "remove": [], "note": "There is no shoe size."})
    g.invoke(Command(resume={"change": {"b.payment": "add the shoe size"}}), agent.CONFIG)
    assert "fct_payment was not changed by your comment. There is no shoe size." in state(g)["questions"]


def test_the_person_overrules_the_architect(run):
    g, _ = run([])
    g.invoke(Command(resume={"set": {"a.segment": "dimension", "b.card": "skip"}}), agent.CONFIG)
    models = state(g)["models"]
    assert "a.segment" in models and "b.card" not in models
    assert "segment_id" in [c["name"] for c in models["a.customer"]["columns"]]  # the customer table was designed again
    assert state(g)["decisions"]["b.card"]["by"] == "person"


def test_the_report_shows_who_approved(run):
    g, _ = run([])
    text = agent.report(state(g), None)
    assert "waiting for approval" in text and "fct_payment --> dim_card" in text
    assert "Approved by a person on 2026" in agent.report(state(g), "2026-12-31 10:00 UTC")


# ---------- score ----------
def test_score_against_hand_written_views():
    views = read_views("""CREATE VIEW mart.fct AS SELECT p.payment_id, p.amount, c.city FROM txn.payment p LEFT JOIN txn.shop c ON c.id = p.shop_id;
                          CREATE VIEW mart.other AS SELECT x.a FROM txn.x x; CREATE VIEW mart.total AS SELECT count(*) FROM mart.fct f""")
    assert views["fct"] == {"main": "txn.payment", "columns": {("txn.payment", "payment_id"), ("txn.payment", "amount"), ("txn.shop", "city")}}
    column = {"source": "txn.payment", "column": "amount"}
    design = {"models": [{"name": "fct_payment", "main": "txn.payment", "columns": [column], "joins": [], "links": [{"to": "dim_shop"}]},
                         {"name": "dim_shop", "main": "txn.shop", "columns": [{"source": "txn.shop", "column": "city"}], "joins": [], "links": []}]}
    s = score(design, views)
    assert (s["views"], s["found"], s["extra"], s["not_compared"]) == (2, 1, ["dim_shop"], ["total"])
    assert s["rows"][0]["missing"] == ["txn.payment.payment_id"]
