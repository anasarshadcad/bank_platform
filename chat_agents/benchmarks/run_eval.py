"""How often does the agent get the right numbers?   python benchmarks/run_eval.py

Every question has a hand-written correct query. The agent's query and the correct one are both run on the same database, and the
RESULTS are compared (this is called execution accuracy). How the SQL is written does not matter, only the numbers it returns.

    python benchmarks/run_eval.py                 all questions, about 10 to 20 seconds each on a GPU
    python benchmarks/run_eval.py --only 1,5,20   some questions
    python benchmarks/run_eval.py --level hard
    python benchmarks/run_eval.py --check         only test the correct queries, no LLM

There are two sets of questions:
    dev   (questions.json)       its mistakes are read and used to improve the agent
    test  (questions_test.json)  python benchmarks/run_eval.py --set test
Only the test number is a fair accuracy. The agent was improved with the dev questions in mind, so its dev score is too kind. If a test
mistake is ever used to change the agent, move that question to dev and write a new one.
Every finished run adds a line to results/history.csv.

If it is stopped, the same command continues where it was. --fresh starts again, which you need after changing a prompt or the code.
"""
import argparse
import csv
import json
import re
import sys
import time
from datetime import date, datetime
from decimal import Decimal
from itertools import permutations
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from agents import llm, tracing
from agents.graph import answer
from catalog.retriever import Retriever
from db import MAX_ROWS, pool, run_select


# ---------- comparing two results ----------
def norm(v):
    """The same value written in two ways must become equal: Decimal or float, date or midnight timestamp, '2026-07' or 2026-07-01."""
    if isinstance(v, bool) or v is None:
        return v
    if isinstance(v, (int, float, Decimal)):
        return float(v)
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    s = str(v).strip()
    for f in ("%Y-%m", "%b %Y", "%B %Y"):  # a month written as text
        try:
            return datetime.strptime(s, f).date().isoformat()
        except ValueError:
            pass
    return s


def same(a, b) -> bool:
    if isinstance(a, float) and isinstance(b, float):
        rounding = 0.0501 if a == round(a, 1) and b != round(b) else 0.011  # the agent may round to one or two decimals
        return abs(a - b) <= max(rounding, abs(b) * 1e-6)
    return a == b


def sort_key(row):
    return [(x is not None, isinstance(x, str), x if isinstance(x, str) else round(x or 0, 1)) for x in row]


def matches(got: dict, want: dict) -> bool:
    """Same rows, in any order. The agent may return extra columns and may order the columns differently."""
    g = [[norm(v) for v in r] for r in got["rows"]]
    w = [[norm(v) for v in r] for r in want["rows"]]
    if len(g) != len(w):
        return False
    if not w:
        return True
    n_got, n_want = len(g[0]), len(w[0])
    if n_got < n_want or n_got > 8:
        return False
    w_sorted = sorted(w, key=sort_key)
    for cols in permutations(range(n_got), n_want):
        picked = sorted(([r[c] for c in cols] for r in g), key=sort_key)
        if all(same(a, b) for x, y in zip(picked, w_sorted) for a, b in zip(x, y)):
            return True
    return False


# ---------- running ----------
def correct_results(q: dict, today: str) -> list[dict]:
    return [run_select(s.replace("{today}", today), max_rows=MAX_ROWS) for s in [q["sql"], *q.get("also_correct", [])]]


def ask(q: dict, today: str) -> dict:
    t0 = time.perf_counter()
    with tracing.trace("benchmark", q["question"], tags=["benchmark", q["level"], llm.model_name()]) as t:
        s = answer(q["question"])
        t.update(output=s["answer"])
    wants = correct_results(q, today)
    got = s["result"]
    if got and got["truncated"]:
        got = run_select(s["sql"], max_rows=MAX_ROWS)
    right = bool(got) and any(matches(got, w) for w in wants)
    tracing.score(t.trace_id, "correct", right)
    problems = [a["problem"] for a in s["attempts"] or [] if a["problem"]]
    return {"id": q["id"], "level": q["level"], "question": q["question"], "correct": right, "status": s["status"], "sql": s["sql"],
            "problems": problems, "got": [[str(v) for v in r] for r in got["rows"][:5]] if got else None,
            "want": [[str(v) for v in r] for r in wants[0]["rows"][:5]], "views": s["views"],
            "input_tokens": sum(u["input_tokens"] for u in s["usage"]), "output_tokens": sum(u["output_tokens"] for u in s["usage"]),
            "seconds": round(time.perf_counter() - t0, 1)}


def check(questions: list, today: str) -> int:
    bad = 0
    for q in questions:
        try:
            for i, r in enumerate(correct_results(q, today)):
                empty = not r["rows"] or all(v is None for row in r["rows"] for v in row)
                if empty or r["truncated"]:
                    bad += 1
                    print(f"  {q['id']:>2} query {i + 1}: {'no data' if empty else 'too many rows'}   {q['question']}")
        except Exception as e:
            bad += 1
            print(f"  {q['id']:>2} FAILED {type(e).__name__}: {e}")
    print(f"{len(questions)} questions checked, {bad} to look at")
    return 1 if bad else 0


def pct(n, of):
    return f"{n}/{of} ({100 * n / of:.0f}%)" if of else "-"


def report(rows: list, model: str, name: str):
    print(f"\n{'=' * 60}\n{model}, {name} questions\n{'=' * 60}")
    print(f"correct:            {pct(sum(r['correct'] for r in rows), len(rows))}")
    for level in ("easy", "medium", "hard"):
        part = [r for r in rows if r["level"] == level]
        if part:
            print(f"  {level:<17} {pct(sum(r['correct'] for r in part), len(part))}")
    confident = [r for r in rows if r["status"] == "answered"]
    print(f"answered, but wrong: {pct(sum(not r['correct'] for r in confident), len(confident))}   <- the dangerous ones: the agent did not notice")
    print(f"gave up or unsure:  {pct(len(rows) - len(confident), len(rows))}")
    fixed = [r for r in rows if r["problems"] and r["correct"]]
    print(f"fixed itself:       {len(fixed)} answers were wrong at first and correct in the end")
    print(f"bad joins stopped:  {sum(p.startswith('Wrong join') for r in rows for p in r['problems'])}")
    print(f"doubts raised:      {sum(p.startswith(('The filter ', 'The question ', 'The notes say', 'WHERE ', chr(39))) for r in rows for p in r['problems'])} times the code asked the model to look again")
    print(f"per question:       {sum(r['seconds'] for r in rows) / len(rows):.1f}s, {sum(r['input_tokens'] for r in rows) // len(rows):,} tokens in, "
          f"{sum(r['output_tokens'] for r in rows) // len(rows):,} out")
    wrong = [r for r in rows if not r["correct"]]
    if wrong:
        print("\nnot correct:")
    for r in wrong:
        print(f"  {r['id']:>2} [{r['status']}] {r['question']}\n     sql:  {' '.join((r['sql'] or '-').split())[:300]}\n     got:  {str(r['got'])[:150]}\n     want: {str(r['want'])[:150]}")


def remember(rows: list, model: str, name: str, file: Path):
    """One line per complete run, so that later versions of the agent can be compared."""
    new = not file.exists()
    with file.open("a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["finished_at", "model", "set", "questions", "correct", "accuracy_pct", "answered_but_wrong", "seconds_per_question"])
        w.writerow([datetime.now().isoformat(timespec="seconds"), model, name, len(rows), sum(r["correct"] for r in rows),
                    round(100 * sum(r["correct"] for r in rows) / len(rows), 1), sum(r["status"] == "answered" and not r["correct"] for r in rows),
                    round(sum(r["seconds"] for r in rows) / len(rows), 1)])


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--set", choices=["dev", "test"], default="dev", dest="name")
    p.add_argument("--only", help="question ids, for example 1,5,20")
    p.add_argument("--level", choices=["easy", "medium", "hard"])
    p.add_argument("--check", action="store_true")
    p.add_argument("--fresh", action="store_true")
    a = p.parse_args()

    questions = json.loads((HERE / ("questions.json" if a.name == "dev" else "questions_test.json")).read_text(encoding="utf-8"))
    everything = len(questions)
    if a.only:
        ids = {int(x) for x in a.only.split(",")}
        questions = [q for q in questions if q["id"] in ids]
    if a.level:
        questions = [q for q in questions if q["level"] == a.level]
    today = Retriever.load().catalog["data_until"]

    pool.open()
    try:
        if a.check:
            return check(questions, today)
        model = f"{llm.provider()} / {llm.model_name()}"
        out = HERE / "results" / (f"{a.name}_" + re.sub(r"[^\w.-]+", "_", model) + ".json")
        out.parent.mkdir(exist_ok=True)
        done = {r["id"]: r for r in json.loads(out.read_text(encoding="utf-8"))} if out.exists() else {}
        if a.fresh:
            for q in questions:
                done.pop(q["id"], None)
        asked = 0
        for i, q in enumerate(questions, 1):
            if q["id"] not in done:
                asked += 1
                try:
                    done[q["id"]] = ask(q, today)
                except llm.LLMError as e:
                    print(f"\nSTOPPED at question {q['id']}: {e}\nRun the same command again to continue.")
                    return 1
                out.write_text(json.dumps(sorted(done.values(), key=lambda r: r["id"]), indent=1, ensure_ascii=False), encoding="utf-8")
            r = done[q["id"]]
            print(f"{i:>2}/{len(questions)} {'ok   ' if r['correct'] else 'WRONG'} {r['seconds']:>6.1f}s  {q['question'][:90]}", flush=True)
        report([done[q["id"]] for q in questions], model, a.name)
        if asked and len(questions) == everything:
            remember([done[q["id"]] for q in questions], model, a.name, out.parent / "history.csv")
        print(f"\nsaved in {out}")
    finally:
        pool.close()
        tracing.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
