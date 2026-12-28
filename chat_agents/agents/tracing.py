"""Langfuse: what every agent did, how long it took, how many tokens it used and what that cost.

    python agents/tracing.py        checks the keys in .env

Without LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY in .env everything here does nothing, and the agents work exactly the same.
Spans are sent by a background thread, so a slow or unreachable Langfuse never makes a person wait for an answer.

One chat message is one trace:
    chat
      understand     generation (prompt, reply, tokens, cost)
      retrieve       retriever  (which views)
      write_sql      generation
      run_sql        tool       (the query, the number of rows or the error)
      review         generation
      chart          generation
"""
import os
import sys
from contextlib import contextmanager
from functools import lru_cache, wraps
from pathlib import Path

if __name__ == "__main__":
    sys.path[0] = str(Path(__file__).resolve().parent.parent)

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")


@lru_cache
def client():
    """The Langfuse client, or None when no keys are set."""
    if not (os.getenv("LANGFUSE_PUBLIC_KEY") and os.getenv("LANGFUSE_SECRET_KEY")):
        return None
    from langfuse import Langfuse
    return Langfuse()


class Nothing:
    """Stands in for a span when tracing is off."""
    trace_id = None

    def update(self, **_):
        pass


@contextmanager
def trace(name: str, question: str, session: str | None = None, tags: list[str] | None = None):
    """The outermost span: one per chat message, dashboard or benchmark question."""
    lf = client()
    if lf is None:
        yield Nothing()
        return
    from langfuse import propagate_attributes
    with propagate_attributes(trace_name=name, session_id=session, tags=tags):
        with lf.start_as_current_observation(name=name, as_type="agent", input=question) as span:
            yield span


@contextmanager
def step(name: str, kind: str = "span", input=None, **more):
    """A span inside the current trace. kind: span, generation, tool or retriever."""
    lf = client()
    if lf is None:
        yield Nothing()
        return
    with lf.start_as_current_observation(name=name, as_type=kind, input=input, **more) as span:
        yield span


def traced(kind: str, read, wrote):
    """Decorator for a graph node. read(state) and wrote(change) pick what is worth keeping, so no large results are sent."""
    def wrap(node):
        @wraps(node)
        def run(s):
            with step(node.__name__, kind, read(s)) as span:
                change = node(s)
                span.update(output=wrote(change), **({"level": "WARNING", "status_message": change["feedback"][:500]} if change.get("feedback") else {}))
                return change
        return run
    return wrap


def score(trace_id: str | None, name: str, value, comment: str | None = None):
    """A mark on a finished trace. The same name on the same trace replaces the earlier mark. True and False become a yes/no score."""
    lf = client()
    if lf is not None and trace_id:
        kind = "BOOLEAN" if isinstance(value, bool) else "CATEGORICAL" if isinstance(value, str) else "NUMERIC"
        lf.create_score(trace_id=trace_id, score_id=f"{trace_id}-{name}", name=name, value=float(value) if kind != "CATEGORICAL" else value, data_type=kind, comment=comment)


def flush():
    """Send what is still waiting. A script calls this before it ends."""
    if client() is not None:
        client().flush()


def main() -> int:
    lf = client()
    if lf is None:
        print("Tracing is off: LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY are not set in chat_agents/.env")
        return 1
    where = os.getenv("LANGFUSE_BASE_URL") or "https://cloud.langfuse.com"
    try:
        ok, why = lf.auth_check(), "the keys were refused"
    except Exception as e:
        ok, why = False, f"{type(e).__name__}: {str(e)[:200]}"
    if not ok:
        print(f"Langfuse does not accept this ({where}): {why}\nCheck the keys, and that LANGFUSE_BASE_URL is the region of your account.")
        return 1
    with trace("connection test", "Is Langfuse connected?") as t:
        t.update(output="Yes")
    flush()
    print(f"OK: connected to {where}. A trace named 'connection test' is there now.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
