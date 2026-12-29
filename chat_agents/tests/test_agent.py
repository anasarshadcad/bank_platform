"""The agent's path from question to answer, with a scripted LLM: retries, refusals and limits."""
from agents import graph

UNDERSTOOD = {"kind": "data", "language": "English", "question_en": "How many customers are there?", "keywords": "customers", "reply": ""}
GOOD = {"ok": True, "problem": "", "answer": "There are 7 customers."}
COUNT = {"sql": "SELECT count(*) AS customers FROM mart.dim_customer"}


def test_answers_a_question(small_bank, script, rows):
    script(understand=UNDERSTOOD, write_sql=COUNT, review=GOOD)
    ran = rows(["customers"], [(7,)])
    s = graph.answer("How many customers are there?")
    assert (s["status"], s["answer"], s["result"]["rows"]) == ("answered", "There are 7 customers.", [(7,)])
    assert ran == [COUNT["sql"]]


def test_a_wrong_join_never_reaches_the_database(small_bank, script, rows):
    wrong = "SELECT count(*) FROM mart.dim_customer c JOIN mart.fct_loans l ON c.customer_id = l.loan_account_id"
    sent = script(understand=UNDERSTOOD, write_sql=[{"sql": wrong}, COUNT], review=GOOD)
    ran = rows(["customers"], [(7,)])
    s = graph.answer("How many customers are there?")
    assert s["status"] == "answered"
    assert ran == [COUNT["sql"]]
    second_try = [user for name, user in sent if name == "write_sql"][1]
    assert wrong in second_try and "Wrong join" in second_try  # the model is told what was wrong


def test_the_reviewer_can_send_a_query_back_once(small_bank, script, rows):
    bad = {"ok": False, "problem": "It counts the wrong thing.", "answer": ""}
    script(understand=UNDERSTOOD, write_sql=COUNT, review=bad)
    rows(["customers"], [(7,)])
    s = graph.answer("How many customers are there?")
    assert s["status"] == "unsure"
    assert "not sure" in s["answer"]


def test_gives_up_after_the_last_attempt(small_bank, script, rows):
    script(understand=UNDERSTOOD, write_sql={"sql": "SELECT 1 FROM mart.dim_customer c JOIN mart.fct_loans l ON true"}, review=GOOD)
    ran = rows(["x"], [(1,)])
    s = graph.answer("How many customers are there?")
    assert s["status"] == "failed"
    assert len(s["attempts"]) == graph.MAX_SQL_ATTEMPTS
    assert ran == []


def test_refuses_to_change_data(small_bank, script, rows):
    script(understand=UNDERSTOOD, write_sql={"sql": "DELETE FROM mart.dim_customer"}, review=GOOD)
    ran = rows(["x"], [])
    s = graph.answer("Delete all customers")
    assert s["status"] == "chat" and "only read" in s["answer"]
    assert ran == []


def test_small_talk_needs_no_query(small_bank, script, rows):
    script(understand={**UNDERSTOOD, "kind": "chat", "reply": "Hello!"})
    ran = rows([], [])
    assert graph.answer("hi")["answer"] == "Hello!"
    assert ran == []
