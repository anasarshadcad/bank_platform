"""The dashboard agent: one sentence in, a saved dashboard out.

    python agents/dashboard.py "fraud dashboard for the risk team"
    python agents/dashboard.py --list

    request --> plan (LLM) --> for every panel: the SQL agent --> the chart agent --> layout (code) --> save

A dashboard has pages, a page has reports, and a report has panels: charts, tables and big numbers. When the person says what goes where,
outline.py reads it and every named item is made as it was named. A page with only a name is planned by the LLM, like a whole dashboard.

The LLM is needed once, to build it. A saved dashboard is only SQL and chart specs, so opening it again shows fresh numbers in a
moment and costs no tokens. "Last 30 days" keeps moving too: today's date is saved as {today} and filled in on every refresh.
"""
import argparse
import json
import re
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import psycopg
from pydantic import BaseModel, create_model

from agents import charts, graph, llm, outline, prompts, tracing
from catalog.retriever import Retriever, words
from db import run_select

FOLDER = Path(__file__).resolve().parent.parent / "dashboards"
MAX_PANELS = 6  # the plan has a few more, as spares for panels that are left out
PANEL_ROWS = 400
PAGE_PANELS, REPORT_PANELS = 4, 3  # what the plan adds to a page or a report that has only a name
WHOLE_BANK = re.compile(r"\b(?:overview|summary|home|main|general|bank|kpis?|executive|highlights?)\b", re.IGNORECASE)  # page names that mean a bit of everything
LOCK = threading.Lock()  # one change of a saved file at a time: a report can be building while the person renames a page
GENERIC = set(words("dashboard dashboards create make build show give display chart charts data new please"))
NEEDS = {"share": "How many X per Y and Z? (two categories)", "stacked": "How many X per Y and Z? (two categories)", "grouped": "How many X per Y and Z? (two categories)",
         "heatmap": "How many X per Y and Z? (two categories, or a category and the month)", "scatter": "What are the number of X and the total amount of X for each Y? (two numbers per item)",
         "gauge": "What percentage of X are Y? (one percentage)", "kpi": "How many X are there? (one number)", "line": "What is the total X per month?", "area": "What is the total X per month?"}


class PlannedPanel(BaseModel):
    title: str
    question: str
    chart: str = "auto"


class Plan(BaseModel):
    title: str
    panels: list[PlannedPanel]


class BarePanel(BaseModel):
    title: str
    question: str


class BarePlan(BaseModel):
    """What the model fills in when the request names no charts."""
    title: str
    panels: list[BarePanel]


class NotPossible(Exception):
    """No dashboard could be made. The message is meant for the person."""


# ---------- today's date in saved SQL ----------
def keep_today_open(sql: str, question: str, today: str) -> str:
    """DATE '2026-12-21' becomes DATE '{today}', unless the person named that date themselves."""
    return sql if today in question else sql.replace(f"'{today}'", "'{today}'")


def last_day() -> str:
    """The newest day with data, asked from the database because the simulator may have added days since the catalog was built."""
    return str(run_select("SELECT max(summary_date) FROM mart.daily_summary")["rows"][0][0])


# ---------- building ----------
def plan(request: str) -> tuple[Plan, list[dict]]:
    r = Retriever.load()
    u, usage = graph._ask("understand", prompts.UNDERSTAND, request, graph.Understanding)
    # without the word "dashboard" itself: it would always find daily_summary, whatever the person asked for
    data = charts.without_charts(request), charts.without_charts(u.question_en)
    wanted = " ".join(w for w in f"{data[0]} {data[1]} {u.keywords}".split() if not set(words(w)) & GENERIC)
    topic = " ".join(set(words(data[1] or data[0])) - GENERIC)
    if topic and not r.scores(topic):  # "a dashboard" alone gets the overview, "a weather dashboard" is refused
        raise NotPossible("I can only build dashboards about the bank's data: customers, accounts, transactions, cards, loans, fraud and compliance.")
    schema = f"{prompts.SHARED}\n\nSCHEMA\n{r.prompt(r.retrieve(wanted)['views'])}"
    task, shape = prompts.PLAN, BarePlan
    kinds = charts.asked(request)
    if kinds:  # only then the model has to think about charts: a plain request is planned as before
        needs = "\n".join(f"- {k}: {NEEDS.get(k, 'How many X are there per Y? (one category)')}" for k in kinds)
        task += "\n\n" + prompts.PLAN_CHARTS.replace("{charts}", ", ".join(kinds)).replace("{needs}", needs)
        panel = create_model("ChartPanel", chart=(Literal[("auto", *kinds)], ...), title=(str, ...), question=(str, ...))
        shape = create_model("ChartPlan", title=(str, ...), panels=(list[panel], ...))
    p, more = graph._ask("plan", schema, f"{task}\n\nREQUEST\n{request}" + (f"\n({u.question_en})" if u.question_en else ""), shape)
    return Plan(**p.model_dump()), usage + more


def numbers(result: dict) -> list:
    """What a panel really shows. "51 cases" and "51 cases with status CONFIRMED" are the same panel twice."""
    return sorted(str(v) for row in result["rows"] for v in row if charts.is_number(v))


def new_panel(question: str, s: dict, chart: dict, today: str, asked: bool, request: str) -> dict:
    """The keys that start with _ are only needed while the dashboard is built."""
    return {"id": uuid.uuid4().hex[:8], "question": question, "sql": keep_today_open(s["sql"], request, today), "chart": chart,
            "_numbers": numbers(s["result"]), "_result": s["result"], "_asked": asked}


def trouble(s: dict) -> str | None:
    """Why an answer cannot become a panel."""
    if s["status"] != "answered":
        return s["answer"]
    if not s["result"]["rows"] or all(v is None for row in s["result"]["rows"] for v in row):
        return "The query returned no data."
    return None


def planned_panels(request: str, most: int, today: str, usage: list, skipped: list, progress, only: list[str] | None = None) -> tuple[str, list[dict]]:
    """(title, panels). The LLM decides what to show. Panels without a trustworthy answer are left out and listed in skipped.
    only = the person named just these kinds of chart, so nothing else is added."""
    p, more = plan(request)
    usage += more
    ideas = p.panels
    if only:
        first = []
        for k in only:  # one panel per named chart, and the other ideas as spares
            first += [x for x in ideas if x.chart == k and x not in first][:1]
        ideas = first + [x for x in ideas if x not in first]
        most = len(only)
    progress(f"plan: {p.title}, {len(ideas)} ideas, the first {most} good ones are used")
    panels, left = [], []
    for idea in ideas:
        if len(panels) == most:
            break
        with tracing.step(f"panel: {idea.title}", "agent", idea.question) as span:
            s = graph.answer(idea.question, translated=True)
            span.update(output=s["answer"], metadata={"status": s["status"]})
        usage += s["usage"]
        problem = trouble(s) or ("The same numbers as another panel." if any(numbers(s["result"]) == x["_numbers"] for x in panels) else None)
        if problem:
            left.append({"title": idea.title, "question": idea.question, "reason": problem})
            progress(f"left out: {idea.title} ({problem[:100]})")
            continue
        want = [] if idea.chart == "auto" else [idea.chart]
        chart, more = charts.pick(idea.question, s["result"], idea.title.strip(), want=want)
        chart.pop("note", None)
        usage += more
        panels.append(new_panel(idea.question, s, chart, today, chart["type"] in want, request))
        progress(f"{chart['type']:<8} {idea.title}")
    for k in (only or charts.asked(request)) if panels else []:  # the plan forgot a chart, or its numbers did not fit: use it for another panel that it does fit
        if any(x["_asked"] and x["chart"]["type"] == k for x in panels):
            continue
        fits = next((x for x in panels if not x["_asked"] and k in x["chart"]["possible"]), None)
        if fits:
            fits["chart"]["type"], fits["_asked"] = k, True
        else:
            left.append({"title": charts.KINDS[k][0], "question": "", "reason": f"It needs {charts.KINDS[k][2]}."})
    charts.vary(panels)
    skipped += left
    return p.title.strip(), layout(panels)


def named_panel(item: str, today: str, usage: list, skipped: list, progress) -> list[dict]:
    """One chart or table that the person named, such as "pie chart of customers per province"."""
    want = charts.asked(item)
    best = None
    questions = [item] + ([f"{item} (the result must have {charts.KINDS[want[0]][2]})"] if want and charts.KINDS[want[0]][2] else [])
    for question in questions:  # the second try tells the SQL agent what this kind of chart needs
        with tracing.step(f"panel: {item[:80]}", "agent", question) as span:
            s = graph.answer(question)
            span.update(output=s["answer"], metadata={"status": s["status"]})
        usage += s["usage"]
        problem = trouble(s)
        if problem:
            best = best or problem
            if s["status"] == "chat":
                break
            continue
        plain = s["question_en"] if charts.in_urdu(item) and s.get("question_en") else item
        plain = re.sub(r"^how many (.+?) (?:are|do we have)(?: there)?(?: in| for| per)? (?:each|every|per) (.+?)\??$", r"\1 per \2", plain, flags=re.IGNORECASE)
        chart, more = charts.pick(item, s["result"], fallback=re.sub(r"^(?:tables?|list) (?:of|for|with) (?:the )?", "", plain, flags=re.IGNORECASE), want=want)
        usage += more
        good = not want or chart["type"] in want
        if good or not isinstance(best, dict):
            best = new_panel(item, s, chart, today, bool(want), item)
        if good:
            break
    if not isinstance(best, dict):
        skipped.append({"title": item[:100], "question": item, "reason": best})
        progress(f"left out: {item[:80]} ({best[:100]})")
        return []
    progress(f"{best['chart']['type']:<8} {best['chart']['title']}")
    return [best]


def fill(page: outline.Page, today: str, usage: list, skipped: list, progress) -> list[dict]:
    """The panels of one page, every one with the name of its report."""
    panels = []
    for report in page.reports or [outline.Report()]:
        topic = " ".join(dict.fromkeys(x for x in (page.title, report.title) if x and not re.fullmatch(r"(?:Page|Report) \d+", x)))
        progress(f"PAGE {page.title}" + (f", report {report.title}" if report.title else ""))
        made, only = [], []
        for item in report.items:
            if charts.only_about_the_chart(item):
                only += charts.asked(item) or ["bar"]  # "pie, line, table": the kind is named, the plan finds data that fits it
            else:
                made += named_panel(item, today, usage, skipped, progress)
        if only or not report.items:
            if topic:
                about = "Bank overview: customers, accounts, transactions, cards and loans" if WHOLE_BANK.search(topic) and not WHOLE_BANK.sub("", topic).strip() else topic
                request = f"{about} dashboard" + (f" with {charts.names_of(only)}" if only else "")
                try:
                    made += planned_panels(request, REPORT_PANELS if len(page.reports) > 1 else PAGE_PANELS, today, usage, skipped, progress, only)[1]
                except NotPossible as e:
                    skipped.append({"title": topic, "question": "", "reason": str(e)})
                    progress(f"left out: {topic} ({e})")
            else:
                skipped.append({"title": charts.names_of(only) or page.title, "question": "", "reason": "It does not say what to show. For example: pie chart of customers per province."})
        for x in made:
            x["report"] = report.title
        panels += made
    return panels


def outline_of(request: str, usage: list) -> outline.Outline | None:
    """What goes on which page, or None when the request does not say."""
    found = outline.read(request)
    if found is None and outline.PAGES.search(request):
        draft, more = graph._ask("outline", prompts.OUTLINE, request, outline.OutlineDraft)
        usage += more
        found = outline.from_draft(draft, request)
    if found and len(found.pages) > outline.MAX_PAGES:
        raise NotPossible(f"A dashboard can have {outline.MAX_PAGES} pages at most.")
    if found and sum(len(r.items) for p in found.pages for r in p.reports) > outline.MAX_ITEMS:
        raise NotPossible(f"That is more than {outline.MAX_ITEMS} charts in one go. Build a part first, then add the rest on the dashboard page.")
    return found if found and found.pages else None


def build(request: str, progress=lambda text: None) -> dict:
    """Plan it, answer every panel, save it."""
    t0 = time.perf_counter()
    usage, skipped, pages, panels = [], [], [], []
    today = Retriever.load().catalog["data_until"]
    found = outline_of(request, usage)
    if found:
        title = found.title
        progress(f"{len(found.pages)} pages: {', '.join(p.title for p in found.pages)}")
        for p in found.pages:
            pages.append(new_page(p.title))
            for x in fill(p, today, usage, skipped, progress):
                panels.append({**x, "page": pages[-1]["id"]})
    else:
        title, made = planned_panels(request, MAX_PANELS, today, usage, skipped, progress)
        pages.append(new_page("Page 1"))
        panels = [{**x, "page": pages[0]["id"], "report": ""} for x in made]
    if not panels:
        raise NotPossible("None of the panels got a trustworthy answer. Try a more specific request, for example: fraud alerts and losses by month.")
    d = {"id": new_id(title), "title": title, "request": request, "created_at": now(), "pages": pages, "panels": panels, "skipped": skipped,
         "model": f"{llm.provider()} / {llm.model_name()}", "seconds": round(time.perf_counter() - t0, 1), **spent(usage)}
    arrange(d)
    save(d)
    return d


def add(dashboard_id: str, page_id: str | None, report: str, request: str, progress=lambda text: None) -> dict:
    """Add charts and tables to a page of a saved dashboard. Every one is saved as soon as it is ready, so nothing is lost when a later one fails."""
    d, today, usage, skipped, added = load(dashboard_id), Retriever.load().catalog["data_until"], [], [], []
    page = next((p for p in d["pages"] if p["id"] == page_id), d["pages"][0])
    found = outline.read(request) if outline.PAGE.search(request) else None
    plan_ = found.pages if found else [outline.Page(page["title"], [r if r.title else outline.Report(report, r.items) for r in outline.sections(request)])]
    if sum(len(r.items) for p in plan_ for r in p.reports) > outline.MAX_ITEMS:
        raise NotPossible(f"That is more than {outline.MAX_ITEMS} charts in one go.")
    for p in plan_:
        target = page["id"]
        if found:  # "Page 3 Cards: ..." typed here makes that page, or adds to the page with that name
            target = next((x["id"] for x in d["pages"] if x["title"].lower() == p.title.lower()), None) or add_page(dashboard_id, p.title)["id"]
        for r in p.reports or [outline.Report()]:
            kinds = [i for i in r.items if charts.only_about_the_chart(i)]  # "pie, line": one plan finds data for all of them
            for one in [outline.Report(r.title, [i]) for i in r.items if i not in kinds] + ([outline.Report(r.title, kinds)] if kinds or not r.items else []):
                for x in fill(outline.Page(p.title, [one]), today, usage, skipped, progress):
                    x = {**x, "page": target}
                    with change(dashboard_id) as now_:
                        if not any(y["id"] == target for y in now_["pages"]):
                            raise NotPossible("This page was deleted in the meantime.")
                        now_["panels"].append(x)
                    added.append(x["chart"]["title"])
                    progress(f"saved: {x['chart']['title']}")
    return {"added": added, "skipped": skipped, "page": target, **spent(usage)}


def spent(usage: list[dict]) -> dict:
    return {"input_tokens": sum(x["input_tokens"] for x in usage), "output_tokens": sum(x["output_tokens"] for x in usage), "cost": llm.total_cost(usage)}


def arrange(d: dict):
    """Panels in the order of the pages and their reports, with a width for each. Drops what was only needed while building."""
    groups = {}
    for p in d["pages"]:
        for x in d["panels"]:
            if x["page"] == p["id"]:
                groups.setdefault((p["id"], x["report"]), []).append({k: v for k, v in x.items() if not k.startswith("_")})
    d["panels"] = [x for group in groups.values() for x in layout(group, keep=True)]


def layout(panels: list[dict], keep: bool = False) -> list[dict]:
    """Big numbers on top, then trends, then comparisons, then tables. Widths are columns out of 12. keep = only the big numbers move, the
    rest stays in the order it has: the person chose it, or it was sorted before."""
    order = {"kpi": 0, "gauge": 0, **({} if keep else {"line": 1, "area": 1, "table": 3})}
    panels = sorted(panels, key=lambda p: order.get(p["chart"]["type"], 2))
    kpis = [p for p in panels if p["chart"]["type"] in ("kpi", "gauge")]
    for i, p in enumerate(kpis):
        row = kpis[i // 4 * 4: i // 4 * 4 + 4]
        p["width"] = 12 // len(row)
    rest = [p for p in panels if p not in kpis]
    for p in rest:
        p["width"] = 6
    if len(rest) % 2:
        rest[0]["width"] = 12  # an odd number: the first one, usually the trend, gets the full width
    return panels


# ---------- saving ----------
def new_id(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40].strip("-") or "dashboard"
    return f"{slug}-{uuid.uuid4().hex[:6]}"


def new_page(title: str) -> dict:
    return {"id": uuid.uuid4().hex[:8], "title": title.strip()[:60] or "Page"}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def path(dashboard_id: str) -> Path:
    if not re.fullmatch(r"[a-z0-9-]{1,60}", dashboard_id):  # the id comes from a URL and becomes a file name
        raise KeyError(dashboard_id)
    return FOLDER / f"{dashboard_id}.json"


def save(d: dict):
    FOLDER.mkdir(exist_ok=True)
    f = path(d["id"])
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(f)  # never a half-written file


def load(dashboard_id: str) -> dict:
    f = path(dashboard_id)
    if not f.exists():
        raise KeyError(dashboard_id)
    return with_pages(json.loads(f.read_text(encoding="utf-8")))


def with_pages(d: dict) -> dict:
    """Dashboards that were saved before there were pages get one page with everything on it."""
    if not d.get("pages"):
        d["pages"] = [{"id": "p1", "title": "Page 1"}]
    for x in d["panels"]:
        x.setdefault("page", d["pages"][0]["id"])
        x.setdefault("report", "")
    return d


@contextmanager
def change(dashboard_id: str):
    """Load, change, save, with nobody else in between."""
    with LOCK:
        d = load(dashboard_id)
        yield d
        arrange(d)
        save(d)


def delete(dashboard_id: str):
    with LOCK:
        load(dashboard_id)
        path(dashboard_id).unlink()


def list_all() -> list[dict]:
    found = [with_pages(json.loads(f.read_text(encoding="utf-8"))) for f in FOLDER.glob("*.json")] if FOLDER.exists() else []
    return [{"id": d["id"], "title": d["title"], "request": d["request"], "created_at": d["created_at"], "pages": d["pages"], "panels": len(d["panels"])}
            for d in sorted(found, key=lambda d: d["created_at"], reverse=True)]


def create(title: str) -> dict:
    """An empty dashboard with one page."""
    d = {"id": new_id(title), "title": title.strip(), "request": "", "created_at": now(), "pages": [new_page("Page 1")], "panels": [], "skipped": []}
    save(d)
    return d


def pin(dashboard_id: str | None, question: str, sql: str, chart: dict, title: str = "My dashboard", page_id: str | None = None) -> dict:
    """Add one answer from the chat to a page of a dashboard, or start a new dashboard with it."""
    with change(dashboard_id or create(title)["id"]) as d:
        page = next((p for p in d["pages"] if p["id"] == page_id), d["pages"][0])
        d["panels"].append({"id": uuid.uuid4().hex[:8], "question": question, "sql": keep_today_open(sql, question, Retriever.load().catalog["data_until"]), "chart": chart,
                            "page": page["id"], "report": ""})
    return d


def pick_one(rows: list[dict], id_: str) -> dict:
    found = next((x for x in rows if x["id"] == id_), None)
    if found is None:
        raise KeyError(id_)
    return found


def unpin(dashboard_id: str, panel_id: str) -> dict:
    with change(dashboard_id) as d:
        d["panels"].remove(pick_one(d["panels"], panel_id))
    return d


def change_panel(dashboard_id: str, panel_id: str, kind: str | None = None, title: str | None = None, page_id: str | None = None, report: str | None = None) -> dict:
    """Draw a panel as another kind of chart, rename it, or move it to another page or report. What is None stays as it is."""
    with change(dashboard_id) as d:
        panel = pick_one(d["panels"], panel_id)
        if kind:
            panel["chart"]["type"] = kind
            panel["chart"].pop("note", None)
        if title and title.strip():
            panel["chart"]["title"] = title.strip()
        if report is not None:
            panel["report"] = report.strip()
        if page_id and page_id != panel["page"]:
            panel["page"] = pick_one(d["pages"], page_id)["id"]
            d["panels"].remove(panel)
            d["panels"].append(panel)  # last on its new page
    return d


# ---------- pages ----------
def add_page(dashboard_id: str, title: str) -> dict:
    with change(dashboard_id) as d:
        if len(d["pages"]) >= outline.MAX_PAGES:
            raise NotPossible(f"A dashboard can have {outline.MAX_PAGES} pages at most.")
        d["pages"].append(new_page(title))
    return d["pages"][-1]


def rename_page(dashboard_id: str, page_id: str, title: str):
    with change(dashboard_id) as d:
        pick_one(d["pages"], page_id)["title"] = title.strip()


def delete_page(dashboard_id: str, page_id: str):
    """The page and everything on it."""
    with change(dashboard_id) as d:
        page = pick_one(d["pages"], page_id)
        if len(d["pages"]) == 1:
            raise NotPossible("This is the only page. A dashboard needs at least one.")
        d["pages"].remove(page)
        d["panels"] = [x for x in d["panels"] if x["page"] != page_id]


# ---------- opening ----------
def refresh(dashboard_id: str, page: str | None = None) -> dict:
    """The dashboard with fresh numbers. No LLM. One broken panel does not break the others. With a page, only the queries of that page run
    ("first", or an id that no longer exists, is the first page)."""
    d, today = load(dashboard_id), last_day()
    for p in d["pages"]:
        p["panels"] = sum(x["page"] == p["id"] for x in d["panels"])
    if page:
        d["page"] = page if any(p["id"] == page for p in d["pages"]) else d["pages"][0]["id"]
        d["panels"] = [x for x in d["panels"] if x["page"] == d["page"]]
    for p in d["panels"]:
        p["sql"] = p["sql"].replace("{today}", today)
        try:
            p["result"], p["error"] = run_select(p["sql"], max_rows=PANEL_ROWS), None
            p["chart"]["xy"] = charts.two_numbers(p["result"])
            p["chart"]["possible"] = charts.drawable(p["result"], {"x": None, "series": None, "y": [], **p["chart"]})
        except psycopg.Error as e:
            p["result"], p["error"] = None, f"{type(e).__name__}: {e.diag.message_primary or e}"
    return {**d, "data_until": today, "refreshed_at": now()}


def main() -> int:
    from db import pool
    a = argparse.ArgumentParser()
    a.add_argument("request", nargs="*")
    a.add_argument("--list", action="store_true")
    args = a.parse_args()
    if args.list:
        for d in list_all():
            print(f"{d['created_at'][:16]}  {d['panels']} panels  {d['title']}\n                  http://localhost:8001/view/{d['id']}")
        return 0
    request = " ".join(args.request).strip() or input("Which dashboard? ").strip()
    t0 = time.perf_counter()
    pool.open()
    try:
        print(f"model: {llm.provider()} / {llm.model_name()}\n")
        with tracing.trace("dashboard", request, tags=["terminal"]) as t:
            d = build(request, lambda text: print(f"[{time.perf_counter() - t0:5.1f}s] {text}", flush=True))
            t.update(output=d["title"])
        t1 = time.perf_counter()
        fresh = refresh(d["id"])
        broken = [p for p in fresh["panels"] if p["error"]]
        print(f"\nSAVED: {d['title']}, {len(d['pages'])} pages, {len(d['panels'])} panels, {len(d['skipped'])} left out, {d['input_tokens']:,} tokens in, {d['output_tokens']:,} out, {d['seconds']}s")
        print(f"refresh without LLM: {time.perf_counter() - t1:.1f}s, {len(broken)} broken panels")
        print(f"open: http://localhost:8001/view/{d['id']}   (the API must be running: uvicorn main:app --port 8001)")
    except (llm.LLMError, NotPossible, FileNotFoundError) as e:
        print(f"\nSTOPPED: {e}")
        return 1
    finally:
        pool.close()
        tracing.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
