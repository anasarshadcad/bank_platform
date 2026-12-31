import pytest

from profiler import agent
from profiler.measure import measure
from profiler.rules import find_rules
from profiler.score import covers, read_check, score


@pytest.fixture
def rules(small_table):
    return {r["text"]: r for r in find_rules(small_table, measure(small_table, "pg_temp.payment"))}


def test_measure_counts(small_table):
    p = measure(small_table, "pg_temp.payment")
    col = {c["name"]: c for c in p["columns"]}
    assert (p["rows"], col["closed_date"]["empty"], col["opened_date"]["min"]) == (200, 150, "2026-01-02")
    assert col["status"]["values"] == ["OPEN", "CLOSED", "FROZEN"]  # the most common one first


def test_rules_that_hold_are_found(rules):
    assert "closed_date is filled exactly when status is CLOSED" in rules
    assert "closed_date is on or after opened_date" in rules
    assert "interest > 0" in rules
    assert "total_paid = principal + interest" in rules


def test_rules_that_do_not_hold_are_not(rules):
    assert "opened_date is on or after closed_date" not in rules
    assert not [t for t in rules if t.startswith(("balance", "payment_id"))]


def test_a_rare_exception_is_counted_not_hidden(small_table):
    small_table.execute("UPDATE payment SET closed_date = opened_date - 1 WHERE payment_id = 8")
    small_table.execute("INSERT INTO payment SELECT payment_id + 1000, status, opened_date, closed_date, principal, interest, total_paid, balance"
                        " FROM payment, generate_series(1, 3) WHERE payment_id <> 8")
    found = {r["text"]: r for r in find_rules(small_table, measure(small_table, "pg_temp.payment"))}
    assert found["closed_date is on or after opened_date"]["exceptions"] == 1


def test_a_few_gaps_are_not_a_rule(small_table):
    small_table.execute("UPDATE payment SET opened_date = NULL WHERE payment_id = 5")
    assert not [r for r in find_rules(small_table, measure(small_table, "pg_temp.payment")) if r["kind"] != "order" and "opened_date" in r["columns"]]


def test_an_empty_table_has_no_rules(small_table):
    small_table.execute("DELETE FROM payment")
    assert find_rules(small_table, measure(small_table, "pg_temp.payment")) == []


PROFILE = {"table": "card.card", "rows": 10, "primary_key": ["card_id"], "unique": [], "links": [], "columns": [
    {"name": "card_id", "type": "bigint", "kind": "number", "distinct": 10, "min": "1", "max": "10", "empty": 0}],
    "candidates": [{"id": i, "kind": "sign", "text": f"rule {i}", "columns": ["x"], "op": ">", "rows": 10, "exceptions": 0} for i in (1, 2, 3, 4)]}


def test_verdicts_of_the_llm(monkeypatch):
    def ask(system, user, schema, name):
        assert "4. rule 4" in user
        return schema(purpose="p", grain="One row per card", role="entity", rules=[1, 3, 99], coincidences=[2, 3]), agent.llm.Usage("scripted", 1, 1, 0.0, 0.0)
    monkeypatch.setattr(agent.llm, "ask", ask)
    p = agent.interpret({**PROFILE, "candidates": [dict(r) for r in PROFILE["candidates"]]})
    assert [r["verdict"] for r in p["candidates"]] == ["rule", "coincidence", "undecided", "undecided"]  # 3 is in both lists, 4 in none
    assert "rule 1" in agent.report({"card.card": p}).split("not a rule")[0]


@pytest.mark.parametrize("definition, expected", [
    ("CHECK ((amount > (0)::numeric))", ("sign", ("amount",), ">")),
    ("CHECK (((valid_to IS NULL) OR (valid_to >= valid_from)))", ("order", ("valid_from", "valid_to"), None)),
    ("CHECK (((transaction_id IS NULL) = (transaction_date IS NULL)))", ("together", ("transaction_date", "transaction_id"), None)),
    ("CHECK ((((account_status)::text = 'CLOSED'::text) = (closed_date IS NOT NULL)))", ("filled_exactly_when", ("closed_date", "account_status"), "CLOSED")),
    ("CHECK ((((card_type)::text <> 'CREDIT'::text) OR (credit_limit IS NOT NULL)))", ("filled_when", ("credit_limit", "card_type"), "CREDIT")),
    ("CHECK ((amount_paid = ((principal_paid + interest_paid) + late_fee_paid)))", ("sum", ("amount_paid", "interest_paid", "late_fee_paid", "principal_paid"), None)),
    ("CHECK ((amount >= (10000)::numeric))", None),
    ("CHECK ((from_currency_code <> to_currency_code))", None),
])
def test_reading_check_constraints(definition, expected):
    assert read_check(definition) == expected


def test_a_weaker_rule_does_not_count():
    assert not covers({"kind": "sign", "columns": ["amount"], "op": ">="}, ("sign", ("amount",), ">"))
    assert covers({"kind": "sign", "columns": ["amount"], "op": ">"}, ("sign", ("amount",), ">="))
    assert not covers({"kind": "order", "columns": ["valid_to", "valid_from"]}, ("order", ("valid_from", "valid_to"), None))


def test_score_counts_a_dropped_rule_as_missed():
    p = {**PROFILE, "candidates": [{"kind": "sign", "columns": ["amount"], "op": ">", "verdict": "coincidence"}]}
    s = score({"card.card": p}, [("card.card", "CHECK ((amount > (0)::numeric))"), ("card.other", "CHECK ((amount > (0)::numeric))")])
    assert (s["in_reach"], s["found"], s["kept"]) == (1, 0, 0)


@pytest.mark.parametrize("definition", ["CHECK (((status)::text = ANY (ARRAY[('A'::character varying)::text])))",
                                        "CHECK (((status)::text = ANY ((ARRAY['A'::character varying])::text[])))"])  # the text depends on how the schema was loaded
def test_lists_of_allowed_values_are_not_scored(definition):
    s = score({"card.card": {**PROFILE, "candidates": []}}, [("card.card", definition)])
    assert (s["in_reach"], s["out_of_reach"]["values"], s["out_of_reach"]["other_kind"]) == (0, 1, [])
