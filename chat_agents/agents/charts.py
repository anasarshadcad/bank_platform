"""The chart agent: which chart shows this result best?

Code first works out which charts are USUAL for the shape of the result (dates, labels, numbers, how many rows). The LLM only chooses
between those, so it can never draw a line through things that have no order. With one usual chart the LLM is not asked at all.

When the person names a chart ("as a pie", "heatmap banao"), that chart is drawn, without asking the LLM. drawable() lists every chart the
numbers allow, which is more than the usual ones. If the asked chart is not among them, the answer says why.

The answer is a small spec that names columns, not numbers. The same spec can be drawn again whenever the query is run again.
"""
import re
from collections import Counter
from dataclasses import asdict
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, create_model

from agents import llm, prompts

MAX_COLUMNS = 30

WHAT = {
    "kpi": "one or a few big numbers",
    "line": "a line over time: a trend",
    "column": "upright bars, one per date or per label: comparing a few periods or ordered groups",
    "bar": "horizontal bars, one per label, longest first: a ranking or a comparison",
    "grouped": "bars side by side: comparing the parts with each other",
    "stacked": "bars stacked on top of each other: the total, and what it is made of",
    "table": "a plain table: many columns, or details to look up",
}
# every kind of chart: its name, the words that ask for it, and what the numbers must look like.
# A bare "bar" or "line" does not count: "kitni bar" means how many times, and "line of credit" is a product.
CHART = r"\s*-?(?:charts?|graphs?|plots?|diagrams?|hart|chrt)"
KINDS = {
    "share": ("100% stacked chart", rf"(?:100\s?%?|percent(?:age)?)\s*(?:stacked\s*)?(?:bars?|columns?|stacked)(?:{CHART})?|stacked percent(?:age)?(?:{CHART})?", "amounts or counts split by two things"),
    "donut": ("donut chart", rf"(?:do(?:ugh)?nut|ring)s?{CHART}|do(?:ugh)?nuts?", "one category with amounts or counts that add up to a whole"),
    "pie": ("pie chart", rf"pies?(?:{CHART})?", "one category with amounts or counts that add up to a whole"),
    "treemap": ("treemap", rf"tree\s?-?maps?(?:{CHART})?", "one category with amounts or counts that add up to a whole"),
    "heatmap": ("heatmap", rf"heat\s?-?maps?(?:{CHART})?", "one number split by two things, such as type and month"),
    "scatter": ("scatter plot", rf"(?:scatter|bubble)(?:{CHART})?", "two different numbers for each item"),
    "funnel": ("funnel", rf"funnels?(?:{CHART})?", "one category with amounts or counts that add up to a whole"),
    "gauge": ("gauge", rf"(?:gauges?|speedo\s?meters?)(?:{CHART})?", "one single percentage"),
    "area": ("area chart", rf"(?:stacked )?areas?{CHART}", "a development over time"),
    "stacked": ("stacked bar chart", rf"stacked(?: (?:bars?|columns?))?(?:{CHART})?", "amounts or counts split by two things"),
    "grouped": ("grouped bar chart", rf"(?:grouped|clustered|side by side)(?: (?:bars?|columns?))?(?:{CHART})?", "a number split by two things, or several numbers for each item"),
    "line": ("line chart", rf"lines?{CHART}|trend\s?lines?", "at least two points in an order"),
    "column": ("column chart", rf"(?:columns?|vertical bars?){CHART}|histograms?", f"one category or period, with at most {MAX_COLUMNS} values"),
    "bar": ("bar chart", rf"(?:horizontal )?bars?{CHART}|horizontal bars?", f"one category or period, with at most {MAX_COLUMNS} values"),
    "kpi": ("big number", r"kpis?(?: cards?)?|big numbers?", "one single row"),
    "table": ("table", r"tables?", ""),
}
ASKED = {k: re.compile(rf"\b(?:{words})(?!\w)", re.IGNORECASE) for k, (_, words, _) in KINDS.items()}
SOME_CHART = re.compile(r"\b(?:charts?|graphs?|plots?|visuali[sz]ations?)\b", re.IGNORECASE)
# words that say nothing about WHICH data is wanted. A message with only these and a chart name is about the answer before it.
FILLER = set("""a about actually again also an and another any are as ask be can change convert could create different do draw for format from give hart have hey hi i in instead into is it its just
kind kinds like make me my need now of ok okay on one other please possible result same show some support switch that the them these this to turn type types use using want what which will with would you your
ab aap abhi agar aik apni aur banado banaen banaein banai banao banaen banana banaye banayen banaden banadein banasakte bana bata batao bhi chahiye chahta chahte de dedo dein dekhao dikha dikhado dikhao dikhayein do ek hai hain
haan han ho iis inko is isay ise isi iska iske iski isko jo ka kar karo kardo karke kaun ke ki ko kon konse kaunse konsa kia kya main marzi me mein mera meri mujhe mujhy nahi ne or phir qism qisam sab sakta sakte saktay sakty
se si tum type us usay usi usko wahi wala wale wali waly ye yeh yehi yahi yar yaar""".split())
URDU = set("aap banao bana banado dikhao dikha isko ise iska iski mein ka ki ke ko hai karo kardo sakte sakty chahiye mujhe mujhy wala wali ye yeh yehi kon kaun konse kaunse".split())
MAX_LABELS = 30   # more bars than this is a table
MAX_SERIES = 8    # more colours than this cannot be told apart

PERCENT = re.compile(r"(^|_)(pct|percent|percentage|rate|share|ratio|utilization)(_|$)", re.IGNORECASE)
MONEY = re.compile(r"(^|_)(amount|cad|balance|balances|spend|spent|spending|principal|interest|fee|fees|loss|losses|income|expense|expenses|profit|salary|"
                   r"variance|cash|paid|owed|outstanding|deposit|deposits|money|revenue|value|purchases|limit|debt|due|received|withdrawn|transferred|sent)(_|$)", re.IGNORECASE)
COUNT = re.compile(r"(^|_)(count|number|num|hours|days|score|age|months)(_|$)", re.IGNORECASE)
PERIOD_NUMBER = {"year", "month", "quarter", "week", "day", "hour", "weekday", "day_of_week", "month_number"}
ORDERED = re.compile(r"^(under |over |less |more )?[$<>]?\d", re.IGNORECASE)  # 25-34, 30-59, Under 25: keep the order of the query


def is_number(v) -> bool:
    return isinstance(v, (int, float, Decimal)) and not isinstance(v, bool)


def kind(name: str, values: list) -> str:
    """time, number or label."""
    filled = [v for v in values if v is not None]
    if filled and all(isinstance(v, (date, datetime)) for v in filled):
        return "time"
    if filled and all(isinstance(v, str) and re.fullmatch(r"\d{4}-\d{2}(-\d{2})?", v) for v in filled):
        return "time"
    if filled and all(is_number(v) for v in filled) and not name.lower().endswith("_id") and name.lower() not in PERIOD_NUMBER:
        return "number"
    return "label"


def grain(values: list) -> str:
    days = {str(v)[:10] for v in values if v is not None}
    if not all(len(d) == 7 or d.endswith("-01") for d in days):
        return "day"
    return "year" if len(days) > 1 and all(d[5:7] == "01" for d in days) else "month"


def number_format(name: str, values: list, asked_percent: bool = False) -> str:
    """percent, money, count or number. Money columns are numeric(n,2) in this database, so their sums always carry two decimals."""
    filled = [v for v in values if v is not None]
    money_name = MONEY.search(name)
    if PERCENT.search(name) or (asked_percent and not money_name and not all(isinstance(v, int) for v in filled)):
        return "percent"
    whole = all(v == int(v) for v in filled)
    if all(isinstance(v, int) for v in filled) or (COUNT.search(name) and not money_name):
        return "count" if whole else "number"
    if money_name or all(isinstance(v, Decimal) and v.as_tuple().exponent == -2 for v in filled):
        return "money"
    return "count" if whole else "number"


def pretty(name: str) -> str:
    text = re.sub(r"\b(cad|pct)\b", lambda m: {"cad": "CAD", "pct": "%"}[m.group().lower()], name.replace("_", " ").strip(), flags=re.IGNORECASE)
    return text[:1].upper() + text[1:]


def options(result: dict, question: str = "") -> tuple[list[str], dict]:
    """The charts this result can be drawn as, the most usual one first, and the columns they use."""
    names, rows = result["columns"], result["rows"]
    kinds = {n: kind(n, [r[i] for r in rows]) for i, n in enumerate(names)}
    column = {n: [r[i] for r in rows] for i, n in enumerate(names)}
    asked_percent = bool(re.search(r"\b(percent\w*|share|rate)\b|%", question, re.IGNORECASE))
    times, labels, numbers = ([n for n in names if kinds[n] == k] for k in ("time", "label", "number"))
    spec = {"x": None, "series": None, "sort": False,
            "y": [{"column": n, "label": pretty(n), "format": number_format(n, column[n], asked_percent)} for n in numbers]}
    table = (["table"], spec)
    if not rows or not numbers or len(set(names)) < len(names):
        return table
    if len(rows) == 1:
        return (["kpi"], spec) if len(numbers) <= 4 and len(names) <= 5 else table

    axes = times + labels
    if not axes or len(axes) > 2:
        return table
    x = axes[0]
    if len(axes) == 1 and len(set(map(str, column[x]))) < len(rows):
        return table  # the same label on several rows: these are details, not totals
    spec["x"] = {"column": x, "label": pretty(x), "kind": "time" if x in times else "label", **({"grain": grain(column[x])} if x in times else {})}
    points = len(set(map(str, column[x])))

    if len(axes) == 2:  # one row per x and per group
        if len(times) == 2 or len({(str(a), str(b)) for a, b in zip(column[x], column[axes[1]])}) < len(rows):
            return table
        other = axes[1]
        if x in labels and len(set(map(str, column[other]))) > points:
            x, other = other, x  # the column with fewer values becomes the colours
            spec["x"].update(column=x, label=pretty(x))
            points = len(set(map(str, column[x])))
        if len(set(map(str, column[other]))) > MAX_SERIES or points > (400 if x in times else MAX_LABELS):
            return table
        spec["series"], spec["y"] = other, spec["y"][:1]
        many = ["stacked", "grouped"] if adds_up(spec["y"][0]) else ["grouped"]
        if x in times:
            return (["line"] if points >= 3 else []) + (many if points <= 24 else []) + ["table"], spec
        return many + ["table"], spec

    unit = spec["y"][0]["format"]
    same = [y for y in spec["y"] if (y["format"] == "percent") == (unit == "percent") and (y["format"] == "money") == (unit == "money")]
    if len(same) < len(spec["y"]) and len(spec["y"]) > 1:
        same = same[:1]  # never two scales in one chart: draw the first number, the table shows the rest
    spec["y"] = same[:MAX_SERIES]
    several = len(spec["y"]) > 1
    if x in times:
        return (["line"] if points >= 3 else []) + ([] if points > 24 else ["grouped"] if several else ["column"]) + ["table"], spec
    if points > MAX_LABELS:
        return table
    ordered = x.lower() in PERIOD_NUMBER or sum(bool(ORDERED.match(str(v))) for v in column[x]) > points / 2
    spec["sort"] = not ordered
    if several:
        return ["grouped", "table"], spec
    return (["column", "bar", "table"] if ordered else ["bar", "column", "table"] if points <= 8 else ["bar", "table"]), spec


def adds_up(y: dict) -> bool:
    """Counts and sums can be stacked. Averages and percentages cannot."""
    return y["format"] in ("count", "money") and not re.search(r"(^|_)(avg|average|mean|median|max|min)(_|$)", y["column"], re.IGNORECASE)


def drawable(result: dict, spec: dict) -> list[str]:
    """Every chart these numbers can honestly be drawn as. The page offers all of them, the usual ones are only the suggestions."""
    names, rows = result["columns"], result["rows"]
    found = []
    x, y = spec["x"], spec["y"]
    if len(rows) == 1 and y and not x:
        if len(y) <= 4 and len(names) <= 5:
            found.append("kpi")
        if len(y) == 1 and y[0]["format"] == "percent" and rows[0][names.index(y[0]["column"])] is not None and 0 <= rows[0][names.index(y[0]["column"])] <= 100:
            found.append("gauge")
    elif x and y and x["column"] in names and all(c["column"] in names for c in y):
        points = len({str(r[names.index(x["column"])]) for r in rows})
        time = x["kind"] == "time"
        values = [r[names.index(c["column"])] for c in y for r in rows]
        positive = all(v is None or v >= 0 for v in values) and any(values)
        whole = positive and all(adds_up(c) for c in y)
        if points >= 2 and (time or points <= MAX_COLUMNS):
            found.append("line")
        if time and points >= 3 and (whole or (not spec["series"] and len(y) == 1)):
            found.append("area")
        if spec["series"] or len(y) > 1:
            if points <= MAX_COLUMNS:
                found += ["grouped"] + (["stacked", "share"] if whole else [])
            if spec["series"] and points <= 60:
                found.append("heatmap")
        else:
            if points <= MAX_COLUMNS:
                found += ["column", "bar"]
            total = sum(v or 0 for v in values)
            if points >= 2 and (whole or (positive and y[0]["format"] == "percent" and 98 <= total <= 102)):
                found += ["pie", "donut", "treemap"] + (["funnel"] if points <= 12 else [])
    if spec.get("xy") and len(rows) >= 3:
        found.append("scatter")
    return found + ["table"]


def two_numbers(result: dict) -> dict | None:
    """The first two different numbers of every row, for a scatter plot, and the column that names the row."""
    column = {n: [r[i] for r in result["rows"]] for i, n in enumerate(result["columns"])}
    kinds = {n: kind(n, v) for n, v in column.items()}
    numbers = [n for n in column if kinds[n] == "number"]
    if len(numbers) < 2:
        return None
    return {"columns": [{"column": n, "label": pretty(n), "format": number_format(n, column[n])} for n in numbers[:2]], "name": next((n for n in column if kinds[n] != "number"), None)}


# ---------- what the person asked for ----------
def asked(text: str) -> list[str]:
    """The kinds of chart named in a message, in the order they are named."""
    found, taken = [], []
    for k, pattern in ASKED.items():  # "100% stacked" and "donut" come before "stacked" and "pie", and each word is used once
        for m in pattern.finditer(text):
            if not any(m.start() < end and start < m.end() for start, end in taken):
                taken.append(m.span())
                found.append((m.start(), k))
    return list(dict.fromkeys(k for _, k in sorted(found)))


def only_about_the_chart(text: str) -> bool:
    """"Make it a pie chart", "isko donut bana do", "which charts can you draw?": nothing in it says which data."""
    if not asked(text) and not SOME_CHART.search(text):
        return False
    return not set(re.findall(r"[^\W\d_]+", without_charts(text).lower())) - FILLER


def without_charts(text: str) -> str:
    for pattern in [*ASKED.values(), SOME_CHART]:
        text = pattern.sub(" ", text)
    return text


def in_urdu(text: str) -> bool:
    return bool(set(re.findall(r"[a-z]+", text.lower())) & URDU)


def names_of(kinds: list[str]) -> str:
    return ", ".join(KINDS[k][0] for k in kinds)


def a(kind_: str) -> str:
    """"a pie chart", "an area chart"."""
    return ("an " if KINDS[kind_][0][0] in "aeiou" else "a ") + KINDS[kind_][0]


def why_not(wanted: str, used: str) -> str:
    return f"{a(wanted).capitalize()} needs {KINDS[wanted][2]}. This result does not have that, so I used {a(used)}."


def clean_title(text: str) -> str:
    """"Create a pie chart of customers per province" is a request, "Customers per province" is a title."""
    for pattern in ASKED.values():
        if pattern is not ASKED["table"]:
            text = re.sub(rf"(?:\b(?:as|in|using|with) )?(?:\ban? )?{pattern.pattern}(?: (?:of|for|showing|that shows|with|to show))?", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"^\s*(?:please )?(?:make|create|draw|show|give|display)(?: me)?\b", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"^\s*what (?:is|are|was|were) (?:the )?", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+", " ", text).strip(" ?.,:")
    text = re.sub(r"^(?:tables? of )?the (?=\S+ \S)", "", text, flags=re.IGNORECASE)
    return text[:1].upper() + text[1:]


def pick(question: str, result: dict, title: str | None = None, fallback: str | None = None, want: list[str] | None = None) -> tuple[dict, list[dict]]:
    """(chart spec, LLM usage). want is the kind of chart the person asked for, read from the question when it is not given. fallback is the title when the LLM is not asked. Falls back to the most usual chart when the model gives nothing usable."""
    possible, spec = options(result, question)
    spec["xy"] = two_numbers(result)
    everything = drawable(result, spec)
    usage, kind_, note = [], possible[0], None
    want = asked(question) if want is None else want
    match = next((w for w in want if w in everything), None)
    if match:
        return {"type": match, "title": title or clean_title(fallback or question), "possible": everything, **spec}, usage
    real = [p for p in possible if p != "table"]
    if len(real) > 1 or (real and re.search(r"\b(table|list)\b", question, re.IGNORECASE)):
        choice = create_model("ChartChoice", chart=(Literal[tuple(possible)], ...), title=(str, ...))
        user = (f"QUESTION\n{question}\n\nRESULT: {len(result['rows'])} rows, columns {', '.join(result['columns'])}\n\nPOSSIBLE CHARTS\n"
                + "\n".join(f"- {p}: {WHAT[p]}" for p in possible))
        try:
            c, u = llm.ask(prompts.CHART, user, choice, name="chart")
            kind_, title = c.chart, title or c.title.strip()
            usage = [{"step": "chart", **asdict(u)}]
        except llm.LLMError:
            pass  # a chart is an extra: never lose a good answer because of it
    if want:
        note = why_not(want[0], kind_)
    return {"type": kind_, "title": title or clean_title(fallback or question), "possible": everything, "note": note, **spec}, usage


def suitable(spec: dict, result: dict) -> list[str]:
    """The kinds that read well for this panel, best first. Fewer than drawable(): 30 slices can be drawn, but not by our own choice."""
    points = len(result["rows"])
    possible = set(spec["possible"])
    if spec["type"] in ("kpi", "table", "scatter"):
        return [spec["type"]]
    if spec["series"]:
        good = ["line", "area", "stacked", "heatmap"] if spec["x"]["kind"] == "time" else ["stacked", "heatmap", "grouped"]
    elif len(spec["y"]) > 1:
        good = [spec["type"]]
    elif spec["x"]["kind"] == "time":
        good = ["line", "area"] + (["column"] if points <= 24 else [])
    elif not spec["sort"]:
        good = ["column", "bar"]  # age bands and other groups with an order
    elif points <= 6:
        good = ["donut", "bar", "column", "treemap"]
    else:
        good = ["bar", "treemap"] + (["column"] if points <= 8 else [])
    return [g for g in good if g in possible] or [spec["type"]]


def vary(panels: list[dict]):
    """Give a dashboard different kinds of charts: every panel takes the suitable kind that is used least so far. Panels with a chart that
    the person asked for ("_asked") stay as they are. A panel is {"chart": spec, "_result": result, "_asked": bool}."""
    used = Counter(p["chart"]["type"] for p in panels if p["_asked"])
    for p in panels:
        if not p["_asked"]:
            good = suitable(p["chart"], p["_result"])
            p["chart"]["type"] = min(good, key=lambda k: (used[k], good.index(k)))
            used[p["chart"]["type"]] += 1


class ChartSpec(BaseModel):
    """What the API accepts when a chart is pinned to a dashboard."""
    type: Literal[tuple(KINDS)]
    title: str
    possible: list[str] = []
    x: dict | None = None
    y: list[dict] = []
    series: str | None = None
    sort: bool = False
    xy: dict | None = None  # the two numbers of a scatter plot
