"""The text-to-SQL agent as a LangGraph state machine.

    understand --> retrieve --> write_sql --> run_sql --> review --> END
        |                          ^             |          |
        +--> END (not a data       +-- error ----+          |
             question)             +-- "this does not answer it" (once)

understand, write_sql and review use the LLM. retrieve and run_sql are plain code: the LLM never touches the database itself.

write_sql and review get the same system prompt (the schema) and differ only in the user message. A local model then reads the long
schema once per question instead of at every step.
"""
import operator
import re
from dataclasses import asdict
from typing import Annotated, Literal, TypedDict

import psycopg
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel

from agents import checks, llm, prompts
from agents.tracing import traced
from catalog.retriever import Retriever
from db import run_select

MAX_SQL_ATTEMPTS = 4   # the first try plus three corrections, whatever the reason
MAX_REJECTIONS = 1     # how often the reviewer may send a working query back
ROWS_FOR_REVIEW = 30


class Understanding(BaseModel):
    kind: Literal["data", "chat"]
    language: Literal["English", "Urdu", "Roman Urdu"]
    question_en: str
    keywords: str
    reply: str


class SqlDraft(BaseModel):
    sql: str


class Review(BaseModel):
    ok: bool
    problem: str
    answer: str


class State(TypedDict, total=False):
    question: str
    previous: list[str]                            # earlier questions of the chat, in English, for follow-ups
    language: str
    question_en: str
    keywords: str
    today: str                                     # the last day that has data
    views: list[str]
    schema: str
    sql: str
    result: dict | None
    attempts: Annotated[list[dict], operator.add]  # every query tried, with what was wrong with it (None = it ran)
    rejections: int
    feedback: str | None
    status: str                                    # answered | chat | unsure | failed
    answer: str
    usage: Annotated[list[dict], operator.add]


def _ask(step: str, system: str, user: str, schema: type[BaseModel], retry: bool = False):
    out, usage = llm.ask(system, user, schema, retry, step)
    return out, [{"step": step, **asdict(usage)}]


def _question(s: State) -> str:
    """The English question, plus the person's own words when they wrote in another language: a translation can lose a detail."""
    return s["question_en"] + ("" if s["language"] == "English" else f"\n(asked in {s['language']} as: {s['question']})")


# ---------- nodes ----------
def understand(s: State) -> dict:
    message = s["question"]
    if s.get("previous"):
        message = prompts.FOLLOW_UP.replace("{previous}", "\n".join(f"- {q}" for q in s["previous"][-3:])).replace("{question}", s["question"])
    u, usage = _ask("understand", prompts.UNDERSTAND, message, Understanding)
    if u.kind == "chat":
        return {"status": "chat", "answer": u.reply or "I can answer questions about the bank's data.", "usage": usage}
    return {"question_en": u.question_en or s["question"], "keywords": u.keywords, "language": u.language, "usage": usage}


@traced("retriever", lambda s: f"{s['question_en']} {s['keywords']}", lambda c: c["views"])
def retrieve(s: State) -> dict:
    r = Retriever.load()
    views = r.retrieve(f"{s['question_en']} {s['keywords']}")["views"]
    return {"views": views, "today": r.catalog["data_until"], "schema": f"{prompts.SHARED}\n\nSCHEMA\n{r.prompt(views)}"}


def write_sql(s: State) -> dict:
    parts = [prompts.WRITE_SQL.replace("{today}", s["today"]), f"QUESTION\n{_question(s)}"]
    tried = s.get("attempts", [])
    if tried:
        parts.append("ALREADY TRIED (do not repeat these mistakes)\n" + "\n\n".join(f"{a['sql']}\n-> {a['problem']}" for a in tried if a["problem"]))
        parts.append("Write a corrected query.")
    d, usage = _ask("write_sql", s["schema"], "\n\n".join(parts), SqlDraft, retry=bool(tried))
    return {"sql": d.sql.strip().rstrip(";").strip(), "usage": usage}


def _sent(change: dict):
    result = change.get("result")
    return {"rows": len(result["rows"]), "columns": result["columns"], "first_rows": [[str(v) for v in r] for r in result["rows"][:3]]} if result else change.get("feedback")


@traced("tool", lambda s: s["sql"], _sent)
def run_sql(s: State) -> dict:
    if not re.match(r"[\s(]*(select|with)\b", s["sql"], re.IGNORECASE):  # the database would refuse it too: this only saves the retries
        return {"result": None, "status": "chat", "answer": "I can only read data, not change or delete it.",
                "attempts": [{"sql": s["sql"], "problem": "Not a SELECT, so it was not run."}]}
    catalog = Retriever.load().catalog
    problem = checks.join_problem(s["sql"], catalog)
    if not problem:
        problem = checks.borrowed_column(s["sql"], catalog)
        if problem:
            problem += checks.column_hint(problem, s["sql"], catalog)
    if not problem:  # these MAY be mistakes: each is pointed out once, and if the model sends the same query again it is run
        asked = f"{s['question']} {s['question_en']}"
        doubts = [checks.unknown_value(s["sql"], catalog), checks.cancelled_filter(s["sql"]), checks.half_a_rule(s["sql"], catalog),
                  checks.missing_total(s["sql"], asked, catalog), checks.counts_other_rows(s["sql"], s["question_en"], catalog),
                  checks.unasked_filter(s["sql"], asked, catalog), checks.unasked_period(s["sql"], asked, catalog)]
        said = {a["problem"] for a in s.get("attempts", [])}
        # the last allowed attempt is always run, so a doubt can never be the reason for having no answer
        if queries_run(s) < MAX_SQL_ATTEMPTS - 1:
            problem = next((d for d in doubts if d and d not in said), None)
    if not problem:
        try:
            result = run_select(s["sql"])
        except psycopg.Error as e:
            message = e.diag.message_primary or str(e)
            problem = f"{type(e).__name__}: {message}." + (f" {e.diag.message_hint}" if e.diag.message_hint else "") + checks.column_hint(message, s["sql"], catalog)
    if problem:
        return {"result": None, "feedback": problem, "attempts": [{"sql": s["sql"], "problem": problem}]}
    return {"result": result, "feedback": None, "attempts": [{"sql": s["sql"], "problem": None}]}


def review(s: State) -> dict:
    res = s["result"]
    shown = res["rows"][:ROWS_FOR_REVIEW]
    table = "\n".join([" | ".join(res["columns"])] + [" | ".join("" if v is None else str(v) for v in row) for row in shown])
    more = "The rows were cut off: the query has more." if res["truncated"] else ""
    note = f"{len(res['rows'])} rows" + (f", the first {len(shown)} are shown" if len(res["rows"]) > len(shown) else "") + f". {more}"
    r, usage = _ask("review", s["schema"],
                    f"{prompts.REVIEW.replace('{language}', s['language']).replace('{today}', s['today'])}\n\nQUESTION\n{_question(s)}\n\n"
                    f"SQL\n{s['sql']}\n\nRESULT ({note.strip()})\n{table}", Review)
    if r.ok:
        return {"status": "answered", "answer": r.answer, "feedback": None, "usage": usage}
    out = {"feedback": r.problem, "rejections": s.get("rejections", 0) + 1, "usage": usage}
    if can_retry({**s, **out}):
        return {**out, "attempts": [{"sql": s["sql"], "problem": f"It runs, but: {r.problem}"}]}
    return {**out, "status": "unsure", "answer": f"I have a result, but I am not sure it answers the question. {r.problem}".strip()}


def give_up(s: State) -> dict:
    return {"status": "failed", "answer": f"I could not write a working query for this. Last error: {s['feedback']}"}


# ---------- edges ----------
def queries_run(s: State) -> int:
    return sum(not (a["problem"] or "").startswith("It runs, but:") for a in s.get("attempts", []))


def can_retry(s: State) -> bool:
    return queries_run(s) < MAX_SQL_ATTEMPTS and s.get("rejections", 0) <= MAX_REJECTIONS


def where_to_start(s: State) -> str:
    return "retrieve" if s.get("question_en") else "understand"  # the dashboard agent already asks in clear English


def after_understand(s: State) -> str:
    return END if s.get("status") == "chat" else "retrieve"


def after_run(s: State) -> str:
    if s.get("status"):
        return END
    if s["result"] is not None:
        return "review"
    return "write_sql" if queries_run(s) < MAX_SQL_ATTEMPTS else "give_up"


def after_review(s: State) -> str:
    return END if s.get("status") else "write_sql"


def build():
    g = StateGraph(State)
    for node in (understand, retrieve, write_sql, run_sql, review, give_up):
        g.add_node(node.__name__, node)
    g.add_conditional_edges(START, where_to_start, ["understand", "retrieve"])
    g.add_conditional_edges("understand", after_understand, ["retrieve", END])
    g.add_edge("retrieve", "write_sql")
    g.add_edge("write_sql", "run_sql")
    g.add_conditional_edges("run_sql", after_run, ["review", "write_sql", "give_up", END])
    g.add_conditional_edges("review", after_review, ["write_sql", END])
    g.add_edge("give_up", END)
    return g.compile()


agent = build()


def answer(question: str, translated: bool = False, previous: list[str] | None = None, progress=lambda text: None) -> dict:
    """Run the whole graph. Raises llm.LLMError when the model cannot be reached. translated = it is already a clear English question.
    progress is called with a short text after every step, so that the person can watch the agent work."""
    start = {"question": question, "previous": previous or [], **({"question_en": question, "keywords": "", "language": "English"} if translated else {})}
    s = dict(start)
    for mode, event in agent.stream(start, stream_mode=["updates", "values"]):
        if mode == "values":
            s = event
        else:
            for step, change in event.items():
                text = describe(step, change)
                if text:
                    progress(text)
    return {k: s.get(k) for k in ("status", "answer", "question_en", "sql", "result", "views", "attempts", "usage")}


def describe(step: str, change: dict) -> str | None:
    if step == "understand":
        return f"Understood: {change['question_en']}" if change.get("question_en") else None
    if step == "retrieve":
        return f"Looking in {', '.join(v.split('_', 1)[1].replace('_', ' ') for v in change['views'])}"
    if step == "write_sql":
        return "Wrote the SQL"
    if step == "run_sql":
        if change.get("feedback"):
            return f"Trying again: {change['feedback'][:160]}"
        return f"The database returned {len(change['result']['rows'])} rows" if change.get("result") else None
    if step == "review":
        return f"Checked, not good enough: {change['feedback'][:160]}" if change.get("feedback") else "Checked the answer"
    return None
