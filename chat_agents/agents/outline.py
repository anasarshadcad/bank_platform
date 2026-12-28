"""Reads a request that says what goes on which page, and turns it into pages > reports > items.

    Bank dashboard
    Page 1 Customers
    Report: Overview
    - pie chart of customers per province
    - table of the top 10 branches by customers
    Page 2 Loans: line chart of new loans per month, donut chart of loans per status

Code reads this layout, not the LLM: every chart the person named must come back, on the page they named, and a small model forgets some.
Only a request that mentions pages without this layout ("3 pages: customers, loans and fraud") is given to the LLM.
"""
import re
from dataclasses import dataclass, field

from pydantic import BaseModel

from agents import charts

MAX_PAGES = 10
MAX_ITEMS = 40

NUMBER = r"(?:\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten|ek|do|teen|char|chaar|panch|paanch)"
ORDINAL = r"(?:\d{1,2}(?:st|nd|rd|th)|first|second|third|fourth|fifth|sixth|last|next|peh?l[aeiy]+|do+sr[aeiy]+|dusr[aeiy]+|tee?sr[aeiy]+|chaut?h[aeiy]+|pan?chw?[aeiy]+n?|aa?khri)"
AFTER = r"(?:\s+(?:is|has|for|about|with|on|mai?n|me|mein|par|pe|per|ka|ki|ke|k)\b)*[\s:.)\-\u2013]*"
PAGE = re.compile(rf"(?:\b(?:on|in|the|and|aur|or|then|phir)\s+)*\b(?:page\s*(?:no\.?|number|#)?\s*{NUMBER}\b|page\s*[:\-\u2013]|{ORDINAL}\s+page\b){AFTER}", re.IGNORECASE)
REPORT = re.compile(rf"(?:\b(?:and|aur)\s+)?\b(?:report\s*(?:no\.?|number|#)?\s*{NUMBER}\b|report\s*[:\-\u2013]|{ORDINAL}\s+report\b){AFTER}", re.IGNORECASE)
PAGES = re.compile(r"\bpages?\b", re.IGNORECASE)
BULLET = re.compile(r"^\s*(?:[-*\u2022\u2013]+|\d{1,2}[.)])\s*")
BARE = re.compile(r"^(?:an?|one|ek|the)?\s*(line|area|column|bar|horizontal bar|ring)s?$", re.IGNORECASE)  # in a list of charts "line" is enough
TOPIC = re.compile(r"^((?:(?!(?:per|by|of|har|in|for|ka|ki|ke|the|top)\b)[^\W\d_]+\s+){1,2}?)((?:line|area|column|bar|pie|donut|table|treemap|heatmap|funnel|gauge|scatter|kpi)s?(?:\s+(?:charts?|graphs?))?\s*(?:,|and\b|aur\b|$).*)", re.IGNORECASE)  # "customers pie, line, table"
JOIN = re.compile(r"\s*,\s*(?:and\s+|aur\s+)?|\s+(?:and|aur|plus)\s+", re.IGNORECASE)
COMMANDS = re.compile(r"\b(?:please|can you|i want|i need|make|create|build|give|show|me|bana\w*|kar\s?do|dikha\w*|mujhy|mujhe|chah\w+|hai|jis|jo|ho|hon|k|ke|ki|ka|ko|ek|a|an|the|with|my|mera|meri)\b|\bdash\s?-?boards?\b|\b\d+\s*pages?\b|\bpages?\b|\bin a\b|\b(?:mein|main|under|ander|andar|sakt\w+|saktay|multiple)\b", re.IGNORECASE)


@dataclass
class Report:
    title: str = ""
    items: list[str] = field(default_factory=list)


@dataclass
class Page:
    title: str
    reports: list[Report] = field(default_factory=list)


@dataclass
class Outline:
    title: str
    pages: list[Page]


class OutlinePage(BaseModel):
    title: str
    items: list[str]


class OutlineDraft(BaseModel):
    """What the LLM fills in when the request has no layout that code can read."""
    title: str
    pages: list[OutlinePage]


def tidy(text: str) -> str:
    text = re.sub(r"\s+", " ", text).strip(" \t\n:;,.-\u2013*\"'")
    return text[:1].upper() + text[1:80]


def spelled(piece: str) -> str:
    """"line" in a list of charts means "line chart"."""
    bare = BARE.match(piece.strip(" .:"))
    return f"{bare[1]} chart" if bare else piece


def items(text: str) -> list[str]:
    """One item per chart. A line is always its own item. A comma or "and" only starts a new one when both sides name a chart, so
    "table of customers by province, segment and status" stays whole."""
    found = []
    for line in re.split(r"[\n;]+", text):
        line = BULLET.sub("", line).strip(" .,")
        if not line:
            continue
        parts, waiting, last_gap = [], "", ""
        pieces = [spelled(p) for p in JOIN.split(line)]
        gaps = [m.group(0) for m in JOIN.finditer(line)] + [""]
        for piece, gap in zip(pieces, gaps):
            if charts.asked(piece):
                parts.append((waiting + piece).strip())
                waiting = ""
            elif parts and not re.search(r"\b(?:ka|ki|ke|k)\s+\S+(?:\s+\S+)?$", parts[-1], re.IGNORECASE):
                parts[-1] += last_gap + piece  # "pie chart of X per province, segment": more of the item before
            else:
                waiting += piece + gap  # "monthly deposits aur withdrawals ka line chart": the chart is named at the end
            last_gap = gap
        if waiting.strip(" ,"):
            parts.append(waiting.strip(" ,"))
        found += [re.sub(r"\s+", " ", p) for p in parts]
    return found


def sections(text: str) -> list[Report]:
    """The reports of one page. Items before the first report heading belong to a report without a name."""
    reports = [Report()]
    marks = list(REPORT.finditer(text))
    blocks = [(False, text[: marks[0].start()] if marks else text)]
    blocks += [(True, text[m.end(): n.start() if n else len(text)]) for m, n in zip(marks, [*marks[1:], None])]
    for named, block in blocks:
        if named:
            title, block = heading(block)
            reports.append(Report(title or f"Report {len(reports)}"))
        for line in block.split("\n"):
            before, colon, after = line.partition(":")
            before = BULLET.sub("", before)
            if colon and before.strip() and not charts.asked(spelled(before)):  # "Overview:" or "Overview: pie chart of ..."
                reports.append(Report(tidy(before)))
                line = after
            reports[-1].items += items(line)
    return [r for r in reports if r.items or r.title]


def heading(block: str) -> tuple[str, str]:
    """(title, the rest) of what follows "Page 2". The title ends at a colon, at the end of the line, or where the first chart is named."""
    block = block.lstrip()
    line, _, below = block.partition("\n")
    before, colon, after = line.partition(":")
    if colon and not charts.asked(before):
        return tidy(before), f"{after}\n{below}"
    if charts.asked(line) or charts.asked(spelled(line)):
        m = re.match(r"\s*([^,.]{2,40}?)\s*(?:[,.\-\u2013]|\bwith\b)\s+(.*)", line)
        if m and not charts.asked(spelled(m[1])):  # "Customers, pie chart of ..." or "Customers with a pie chart of ..."
            return tidy(m[1]), f"{m[2]}\n{below}"
        m = TOPIC.match(line)
        return (tidy(m[1]), f"{m[2]}\n{below}") if m and not charts.asked(m[1]) else ("", block)
    return tidy(line), below


def read(request: str) -> Outline | None:
    """The outline when the request has a layout that code can read, otherwise None."""
    marks = list(PAGE.finditer(request))
    if marks:
        top, pages = request[: marks[0].start()], []
        for i, (m, n) in enumerate(zip(marks, [*marks[1:], None])):
            title, rest = heading(request[m.end(): n.start() if n else len(request)])
            pages.append(Page(title or f"Page {i + 1}", sections(rest)))
        return Outline(name(top) or "My dashboard", pages)
    lines = [x for x in request.split("\n") if x.strip()]
    if REPORT.search(request) or sum(bool(charts.asked(x)) for x in lines) >= 2 and len(lines) >= 3:
        first, rest = ("", request) if charts.asked(lines[0]) or REPORT.match(lines[0]) else (lines[0], "\n".join(lines[1:]))
        if REPORT.search(first):
            first, rest = first[: REPORT.search(first).start()], request[REPORT.search(request).start():]
        return Outline(name(first) or "My dashboard", [Page("Page 1", sections(rest))])
    return None


def name(text: str) -> str:
    """The name of the dashboard in "make a Bank overview dashboard with 3 pages"."""
    text = tidy(re.sub(r"\s+", " ", COMMANDS.sub(" ", text.strip().split("\n")[0].split(":")[0])))
    return f"{text} dashboard" if 2 < len(text) <= 60 else ""


def from_draft(draft: OutlineDraft, request: str) -> Outline:
    """The LLM's outline, without items it made up: most words of an item must be words of the request."""
    said = set(re.findall(r"\w+", request.lower()))

    def is_said(item: str) -> bool:
        w = re.findall(r"\w+", item.lower())
        return bool(w) and sum(x in said for x in w) >= 0.6 * len(w) and bool(charts.asked(spelled(item)))
    pages = [Page(tidy(p.title) or f"Page {i + 1}", [Report("", [spelled(x) for x in p.items if is_said(x)])]) for i, p in enumerate(draft.pages)]
    for p in pages:
        p.reports = [r for r in p.reports if r.items]
    return Outline(tidy(draft.title) or "My dashboard", pages)
