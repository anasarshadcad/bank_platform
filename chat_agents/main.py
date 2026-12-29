"""Phase 2: chat agents API.   uvicorn main:app --reload --port 8001"""
import json
import logging
import queue
import re
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

import psycopg
from fastapi import FastAPI, HTTPException, Query as Param
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from agents import charts, dashboard, graph, llm, outline, tracing
from catalog import build as catalog_build
from catalog.retriever import Retriever
from db import MAX_ROWS, pool, run_select


@asynccontextmanager
async def lifespan(app: FastAPI):
    pool.open()
    try:  # the simulator may have added days since the catalog was built: the agents must know what "today" is
        if not catalog_build.CATALOG_FILE.exists() or dashboard.last_day() > Retriever.load().catalog["data_until"]:
            build_catalog()
    except Exception as e:
        logging.getLogger("uvicorn.error").warning("Could not check the catalog (%s). Run: python catalog/build.py", e)
    yield
    pool.close()
    tracing.flush()


app = FastAPI(title="Bank Chat Agents", lifespan=lifespan)
WEB = Path(__file__).resolve().parent / "web"
FRESH = {"Cache-Control": "no-cache"}  # the browser asks if a file changed, instead of running an old copy next to a new one


class WebFiles(StaticFiles):
    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers.update(FRESH)
        return response


app.mount("/web", WebFiles(directory=WEB), name="web")


class Query(BaseModel):
    sql: str = Field(examples=["SELECT * FROM mart.daily_summary ORDER BY summary_date DESC"])
    max_rows: int = Field(200, ge=1, le=MAX_ROWS)


class Question(BaseModel):
    question: str = Field(min_length=2, max_length=1000, examples=["Which fraud rule has the most false positives?"])


class LastAnswer(BaseModel):
    question: str = Field(max_length=1000)
    sql: str = Field(max_length=10000)
    title: str | None = Field(None, max_length=300)


class Message(BaseModel):
    message: str = Field(min_length=2, max_length=4000, description="Longer than a question can be, because it may describe a dashboard with several pages")
    dashboard: bool = Field(False, description="Build a dashboard, also when the message does not have that word")
    previous: list[str] = Field([], max_length=10, description="Earlier questions of this chat in English (question_en), so that follow-ups work")
    last: LastAnswer | None = Field(None, description="The answer before this message, so that 'make it a pie chart' can redraw it")
    session: str | None = Field(None, max_length=100, description="One id per chat: groups its messages in Langfuse")


class PanelChange(BaseModel):
    type: Literal[tuple(charts.KINDS)] | None = None
    title: str | None = Field(None, max_length=120)
    page: str | None = Field(None, max_length=40, description="Move the panel to this page")
    report: str | None = Field(None, max_length=60, description="The heading it stands under. Empty for none")


class Title(BaseModel):
    title: str = Field(min_length=1, max_length=60, pattern=r"\S")


class MorePanels(BaseModel):
    request: str = Field(min_length=3, max_length=4000, examples=["pie chart of customers per province\ntable of the top 10 branches by customers"])
    page: str | None = Field(None, description="The page to add them to. Leave out for the first one")
    report: str = Field("", max_length=60)


class Feedback(BaseModel):
    trace_id: str = Field(pattern="^[0-9a-f]{32}$")
    good: bool


class DashboardRequest(BaseModel):
    request: str = Field(min_length=3, max_length=4000, examples=["Fraud dashboard for the risk team"])


class Pin(BaseModel):
    question: str = Field(min_length=2, max_length=1000)
    sql: str
    chart: charts.ChartSpec
    dashboard_id: str | None = Field(None, description="Leave out to start a new dashboard")
    page_id: str | None = Field(None, description="Leave out for the first page")
    title: str = Field("My dashboard", max_length=100)


def code_files() -> dict:
    """When each Python file of the app last changed."""
    here = Path(__file__).parent
    return {str(p): p.stat().st_mtime for p in [*here.glob("*.py"), *here.glob("agents/*.py"), *here.glob("catalog/*.py")]}


LOADED = code_files()  # Python reads its files once, at the start: a file replaced later is not used until a restart


@app.get("/health")
def health():
    with pool.connection() as conn:
        user, views = conn.execute("SELECT current_user, (SELECT count(*) FROM pg_views WHERE schemaname = 'mart')").fetchone()
    return {"db": "ok", "user": user, "mart_views": views, "llm": f"{llm.provider()} / {llm.model_name()}", "tracing": "on" if tracing.client() else "off",
            "charts": list(charts.KINDS), "pages": True, "restart_needed": code_files() != LOADED}


@app.get("/mart/views")
def mart_views():
    """Every view the agents can use, with its description and columns."""
    with pool.connection() as conn:
        rows = conn.execute("""
            SELECT c.relname, obj_description(c.oid, 'pg_class'),
                   json_agg(json_build_object('name', a.attname, 'type', format_type(a.atttypid, a.atttypmod),
                                              'note', col_description(c.oid, a.attnum)) ORDER BY a.attnum)
            FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
            JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
            WHERE n.nspname = 'mart' AND c.relkind = 'v' GROUP BY c.oid, c.relname ORDER BY c.relname""").fetchall()
    return [{"view": v, "description": d, "columns": c} for v, d, c in rows]


@app.post("/mart/query")
def mart_query(q: Query):
    """Run one read-only SELECT exactly the way the SQL agent will."""
    try:
        return run_select(q.sql, q.max_rows)
    except psycopg.Error as e:
        raise HTTPException(status_code=400, detail=f"{type(e).__name__}: {e.diag.message_primary or e}")


@app.post("/catalog/build")
def build_catalog():
    """Re-read the views from the database: run after marts/install.py or after new data was generated."""
    with pool.connection() as conn:
        catalog = catalog_build.build(conn)
    catalog_build.save(catalog)
    return {"views": len(catalog["views"]), "joins": len(catalog["joins"]), "join_problems": catalog["join_problems"], "data_until": catalog["data_until"]}


@app.get("/catalog/search")
def catalog_search(q: str = Param(..., min_length=2, examples=["Card spending by customer segment"])):
    """Which views the retriever picks for a question, how they join, and the text the SQL agent will get."""
    try:
        r = Retriever.load()
    except FileNotFoundError as e:
        raise HTTPException(status_code=409, detail=str(e))
    found = r.retrieve(q)
    return {**found, "prompt": r.prompt(found["views"])}


def answer_with_chart(question: str, session: str | None = None, tags: list[str] | None = None, **options) -> dict:
    with tracing.trace("chat", question, session, tags) as t:
        s = graph.answer(question, **options)
        s["chart"] = None
        if s["result"]:
            s["chart"], usage = charts.pick(question, s["result"], fallback=s["question_en"], want=charts.asked(question) or charts.asked(s["question_en"] or ""))
            s["usage"] += usage
        t.update(output=s["answer"])
    tracing.score(t.trace_id, "status", s["status"])
    return {**s, "trace_id": t.trace_id, "tokens": sum(u["input_tokens"] + u["output_tokens"] for u in s["usage"]), "cost": llm.total_cost(s["usage"])}


def about_the_chart(message: str, last: LastAnswer | None) -> dict:
    """"Isko pie bana do" or "which charts can you make?": the numbers are already there, so no LLM is needed."""
    urdu, kinds = charts.in_urdu(message), charts.asked(message)
    out = {"status": "chat", "answer": "", "question_en": None, "sql": None, "result": None, "chart": None, "views": [], "attempts": [], "usage": [], "trace_id": None, "tokens": 0, "cost": None}
    if not kinds or last is None:
        every = charts.names_of(kinds or [k for k in charts.KINDS])
        out["answer"] = (f"Ji, main ye bana sakta hoon: {every}. Bas batayein kis cheez ka, jaise \"customers per province ka pie chart\"." if urdu else
                         f"Yes, I can draw: {every}. Tell me what it should show, for example \"pie chart of customers per province\".")
        return out
    result = run_select(last.sql)
    chart, _ = charts.pick(last.question, result, last.title, want=kinds)
    if chart["type"] in kinds:
        out["answer"] = f"Ye raha {charts.KINDS[chart['type']][0]}." if urdu else f"Here it is as {charts.a(chart['type'])}."
    else:
        other = charts.names_of([k for k in chart["possible"] if k != "table"])
        out["answer"] = f"{chart.pop('note')} " + (f"In numbers se ye ban sakte hain: {other}." if urdu else f"These numbers can be drawn as: {other}.") if other else chart.pop("note")
    return {**out, "status": "answered", "question_en": last.question, "sql": last.sql, "result": result, "chart": chart}


@app.post("/ask")
def ask(q: Question):
    """Ask in English, Urdu or Roman Urdu. Returns the answer, the SQL, the rows, a chart, every attempt and the tokens used."""
    try:
        return answer_with_chart(q.question, tags=["api"])
    except llm.LLMError as e:
        raise HTTPException(status_code=503, detail=str(e))
    except FileNotFoundError as e:
        raise HTTPException(status_code=409, detail=str(e))


# ---------- chat ----------
def events(work):
    """Runs work(progress) in its own thread and streams one JSON object per line: steps while it works, then the result or an error."""
    q = queue.Queue()

    def run():
        try:
            q.put(work(lambda text: q.put({"type": "step", "text": text})))
        except HTTPException as e:
            q.put({"type": "error", "text": e.detail})
        except (llm.LLMError, FileNotFoundError, dashboard.NotPossible) as e:
            q.put({"type": "error", "text": str(e)})
        except Exception:
            logging.getLogger("uvicorn.error").exception("chat failed")
            q.put({"type": "error", "text": "Something went wrong here. The terminal of the API shows the details."})
        q.put(None)

    threading.Thread(target=run, daemon=True).start()
    while (event := q.get()) is not None:
        yield json.dumps(jsonable_encoder(event), ensure_ascii=False) + "\n"


@app.post("/chat")
def chat(m: Message):
    """One door for the chat page: a message with the word dashboard, or with "Page 1 ... Page 2 ...", builds one. Anything else is a question."""
    named = re.search(r"\bdash\s?-?boards?\b|\u0688\u06cc\u0634\s?\u0628\u0648\u0631\u0688", m.message, re.IGNORECASE)  # also in Urdu script
    pages = len(outline.PAGE.findall(m.message)) > 1

    def work(progress):
        if m.dashboard or named or pages:
            request = m.message if named or outline.read(m.message) else f"{m.message} dashboard"
            with tracing.trace("dashboard", m.message, m.session, ["chat"]) as t:
                d = dashboard.build(request, progress)
                t.update(output=d["title"], metadata={"panels": len(d["panels"]), "left_out": len(d["skipped"])})
            return {"type": "dashboard", "trace_id": t.trace_id, "tokens": d["input_tokens"] + d["output_tokens"], "cost": d["cost"], "id": d["id"], "title": d["title"], "panels": [p["chart"]["title"] for p in d["panels"]],
                    "pages": [{"title": p["title"], "panels": [x["chart"]["title"] for x in d["panels"] if x["page"] == p["id"]]} for p in d["pages"]],
                    "skipped": d["skipped"], "seconds": d["seconds"]}
        if charts.only_about_the_chart(m.message):
            try:
                return {"type": "answer", **about_the_chart(m.message, m.last)}
            except psycopg.Error:
                pass  # the old query does not run any more: answer it as a new question
        if len(m.message) > 1000:
            return {"type": "error", "text": "That is too long for one question. To build a dashboard from it, switch to Dashboard next to the message box."}
        return {"type": "answer", **answer_with_chart(m.message, m.session, ["chat"], previous=m.previous, progress=progress)}
    return StreamingResponse(events(work), media_type="application/x-ndjson", headers={"Cache-Control": "no-store"})


@app.post("/feedback", status_code=204)
def feedback(f: Feedback):
    """Thumbs up or down from the chat page. It becomes a score on the trace in Langfuse."""
    if tracing.client() is None:
        raise HTTPException(status_code=409, detail="Langfuse is not set up, so there is nowhere to keep this.")
    tracing.score(f.trace_id, "helpful", f.good)


@app.get("/", include_in_schema=False)
def home():
    return FileResponse(WEB / "index.html", headers=FRESH)


# ---------- dashboards ----------
def found(action, *args):
    try:
        return action(*args)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=f"There is no {e.args[0]}")
    except dashboard.NotPossible as e:
        raise HTTPException(status_code=409, detail=str(e))


@app.post("/dashboards", status_code=201)
def create_dashboard(r: DashboardRequest):
    """Plan, build and save a dashboard from one sentence. Takes about a minute with a local model."""
    try:
        with tracing.trace("dashboard", r.request, tags=["api"]) as t:
            d = dashboard.build(r.request)
            t.update(output=d["title"])
        return d
    except llm.LLMError as e:
        raise HTTPException(status_code=503, detail=str(e))
    except FileNotFoundError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except dashboard.NotPossible as e:
        raise HTTPException(status_code=422, detail=str(e))


@app.get("/dashboards")
def list_dashboards():
    return dashboard.list_all()


@app.get("/dashboards/{dashboard_id}")
def open_dashboard(dashboard_id: str, page: str | None = None):
    """The saved dashboard with fresh numbers: every query runs again, the LLM is not used. With a page id, or "first", only that page is loaded."""
    return found(dashboard.refresh, dashboard_id, page)


@app.post("/dashboards/empty", status_code=201)
def empty_dashboard(t: Title):
    """A new dashboard without panels, to fill by hand."""
    return dashboard.create(t.title)


@app.post("/dashboards/{dashboard_id}/add")
def add_panels(dashboard_id: str, m: MorePanels):
    """Add charts and tables by name to a page, one per line. Streams the steps like /chat, then {"type": "added"}."""
    found(dashboard.load, dashboard_id)

    def work(progress):
        with tracing.trace("dashboard", m.request, tags=["add"]) as t:
            done = found(dashboard.add, dashboard_id, m.page, m.report.strip(), m.request, progress)
            t.update(output=", ".join(done["added"]))
        return {"type": "added", **done}
    return StreamingResponse(events(work), media_type="application/x-ndjson", headers={"Cache-Control": "no-store"})


@app.post("/dashboards/{dashboard_id}/pages", status_code=201)
def add_page(dashboard_id: str, t: Title):
    return found(dashboard.add_page, dashboard_id, t.title)


@app.patch("/dashboards/{dashboard_id}/pages/{page_id}", status_code=204)
def rename_page(dashboard_id: str, page_id: str, t: Title):
    found(dashboard.rename_page, dashboard_id, page_id, t.title)


@app.delete("/dashboards/{dashboard_id}/pages/{page_id}", status_code=204)
def delete_page(dashboard_id: str, page_id: str):
    """Deletes the page and its panels."""
    found(dashboard.delete_page, dashboard_id, page_id)


@app.delete("/dashboards/{dashboard_id}", status_code=204)
def delete_dashboard(dashboard_id: str):
    found(dashboard.delete, dashboard_id)


@app.post("/dashboards/pin", status_code=201)
def pin(p: Pin):
    """Put an answer from /ask on a dashboard."""
    try:
        run_select(p.sql, 1)  # the same read-only door as everything else: refuse a query that does not run
    except psycopg.Error as e:
        raise HTTPException(status_code=400, detail=f"{type(e).__name__}: {e.diag.message_primary or e}")
    return found(dashboard.pin, p.dashboard_id, p.question, p.sql, p.chart.model_dump(), p.title, p.page_id)


@app.delete("/dashboards/{dashboard_id}/panels/{panel_id}")
def unpin(dashboard_id: str, panel_id: str):
    return found(dashboard.unpin, dashboard_id, panel_id)


@app.patch("/dashboards/{dashboard_id}/panels/{panel_id}", status_code=204)
def change_panel(dashboard_id: str, panel_id: str, c: PanelChange):
    """Draw a panel as another kind of chart, rename it, or move it to another page or report."""
    found(dashboard.change_panel, dashboard_id, panel_id, c.type, c.title, c.page, c.report)


@app.get("/view/{dashboard_id}", include_in_schema=False)
def view(dashboard_id: str):
    return FileResponse(WEB / "dashboard.html", headers=FRESH)
