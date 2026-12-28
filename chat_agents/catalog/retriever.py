"""Finds the few mart views a question needs, so the LLM never sees all 30.

1. Score every view against the question with BM25 (name, synonyms, description, column names and category values).
2. Keep the best ones.
3. If the question names a view outright ("loans", "customers"), make sure that view is there.
4. If two of them do not join directly, add the view that connects them (shortest path in the join graph).

No LLM and no API key: it is instant, free, and gives the same answer every time.
"""
import json
import math
import re
from collections import Counter, deque
from itertools import combinations

from catalog.build import CATALOG_FILE

STOP = set("a an and are as at be been by can did do does each for from give had has have how i in into is it its list many me much my "
           "of on one or our over per please row rows show tell than that the their them there these they this to us use was we were what when "
           "where which who will with would you your not only between during most top highest lowest total number count average avg all any "
           "last past month months week weeks year years today yesterday now compare".split())
# how much a word counts, by where it was found
WEIGHTS = {"name": 4, "synonyms": 3, "description": 2, "columns": 1.5, "values": 1}
K1, B = 1.4, 0.5


def stem(w: str) -> str:
    """Rough singular / base form: transactions -> transaction, declined -> declin, declines -> declin."""
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    for suffix in ("ing", "ed", "es", "s", "e"):
        if w.endswith(suffix) and len(w) - len(suffix) >= 3 and not w.endswith("ss"):
            return w[: -len(suffix)]
    return w


def words(text: str) -> list[str]:
    text = re.sub(r"\be-?\s?transfers?\b", "etransfer", text.lower())
    return [stem(w) for w in re.findall(r"[a-z0-9]+", text) if w not in STOP and len(w) > 1]


class Retriever:
    def __init__(self, catalog: dict):
        self.catalog = catalog
        self.views = catalog["views"]
        self.docs = {n: self._doc(n, v) for n, v in self.views.items()}
        self.avg_len = sum(sum(d.values()) for d in self.docs.values()) / len(self.docs)
        self.df = Counter(w for d in self.docs.values() for w in d)
        self.neighbours = {n: {} for n in self.views}
        for j in catalog["joins"]:
            self.neighbours[j["from"]].setdefault(j["to"], j)
            self.neighbours[j["to"]].setdefault(j["from"], j)

    @classmethod
    def load(cls):
        if not CATALOG_FILE.exists():
            raise FileNotFoundError("catalog.json not found. Run: python catalog/build.py")
        return cls(json.loads(CATALOG_FILE.read_text(encoding="utf-8")))

    @staticmethod
    def _doc(name: str, v: dict) -> Counter:
        fields = {
            "name": name.split("_", 1)[1] if name.startswith(("dim_", "fct_")) else name,
            "synonyms": v["synonyms"],
            "description": v["description"],
            "columns": " ".join(c["name"] for c in v["columns"] if not c["name"].endswith("_id")),
            "values": " ".join(x for c in v["columns"] for x in c.get("values", [])),
        }
        doc = Counter()
        for field, text in fields.items():
            for w in set(words(text.replace("_", " "))):  # once per field, so a long value list cannot win by repetition
                doc[w] += WEIGHTS[field]
        return doc

    def scores(self, question: str) -> list[tuple[str, float]]:
        out = {}
        for name, doc in self.docs.items():
            length = 1 - B + B * sum(doc.values()) / self.avg_len
            s = 0.0
            for w in set(words(question)):
                if doc[w]:
                    idf = math.log(1 + (len(self.docs) - self.df[w] + 0.5) / (self.df[w] + 0.5))
                    s += idf * doc[w] * (K1 + 1) / (doc[w] + K1 * length)
            if s:
                out[name] = round(s, 3)
        return sorted(out.items(), key=lambda x: (-x[1], x[0]))

    def path(self, a: str, b: str) -> list[str]:
        """Views on the shortest join path from a to b, both included. Empty when they cannot be joined."""
        prev, queue = {a: None}, deque([a])
        while queue:
            v = queue.popleft()
            if v == b:
                out = []
                while v:
                    out.append(v)
                    v = prev[v]
                return out[::-1]
            for n in sorted(self.neighbours[v], key=lambda x: (not x.startswith("dim_"), x)):  # prefer joining through a dimension
                if n not in prev:
                    prev[n] = v
                    queue.append(n)
        return []

    def retrieve(self, question: str, k: int = 5, max_views: int = 8, min_share: float = 0.25) -> dict:
        ranked = self.scores(question)
        if not ranked:  # nothing matched: give the overview rather than nothing
            ranked = [("daily_summary", 0.0)]
        best = ranked[0][1]
        chosen = [n for n, s in ranked[:k] if s >= best * min_share]
        asked = set(words(question))
        named = [n for n, _ in ranked[k:] if len(chosen) < max_views and words(n.split("_", 1)[1].replace("_", " ")) and set(words(n.split("_", 1)[1].replace("_", " "))) <= asked]
        chosen += named[:max_views - len(chosen)]
        bridges = []
        for a, b in combinations(chosen[:3], 2):
            for v in self.path(a, b)[1:-1]:
                if v not in chosen + bridges and len(chosen) + len(bridges) < max_views:
                    bridges.append(v)
        names = chosen + bridges
        joins = [f"{j['from']}.{j['from_column']} = {j['to']}.{j['to_column']}" for j in self.catalog["joins"] if j["from"] in names and j["to"] in names]
        return {"views": names, "added_to_connect": bridges, "scores": dict(ranked[:k]), "joins": joins}

    def prompt(self, names: list[str]) -> str:
        """The chosen views as text for the SQL agent's prompt."""
        lines = [f"Data runs until {self.catalog['data_until']}. Treat that date as today.", ""]
        for n in names:
            v = self.views[n]
            lines.append(f"VIEW mart.{n}  ({v['rows']} rows)\n  {v['description']}")
            for c in v["columns"]:
                extra = [c["note"]] if c.get("note") else []
                if c.get("values"):
                    extra.append("values: " + ", ".join(c["values"]))
                if c.get("range"):
                    extra.append(f"from {c['range'][0]} to {c['range'][1]}")
                lines.append(f"  - {c['name']} {c['type']}" + (f": {' | '.join(extra)}" if extra else ""))
            lines.append("")
        joins = [j for j in self.catalog["joins"] if j["from"] in names and j["to"] in names]
        if joins:
            lines.append("JOINS")
            lines += [f"  mart.{j['from']}.{j['from_column']} = mart.{j['to']}.{j['to_column']}" for j in joins]
        return "\n".join(lines)
