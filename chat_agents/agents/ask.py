"""Ask from the terminal and watch the agent work:   python agents/ask.py "How many fraud alerts per rule?" """
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agents import llm, tracing
from agents.graph import agent
from db import pool


def main() -> int:
    question = " ".join(sys.argv[1:]).strip() or input("Question: ").strip()
    tokens, t0, final = [0, 0], time.perf_counter(), {}
    pool.open()
    try:
        print(f"model: {llm.provider()} / {llm.model_name()}\n")
        with tracing.trace("ask", question, tags=["terminal"]) as t:
            for event in agent.stream({"question": question}, stream_mode="updates"):
                for step, change in event.items():
                    final.update(change)
                    for u in change.get("usage", []):
                        tokens[0] += u["input_tokens"]
                        tokens[1] += u["output_tokens"]
                    print(f"[{time.perf_counter() - t0:5.1f}s] {step}")
                    if step == "understand" and change.get("question_en"):
                        print(f"         {change['question_en']}\n         keywords: {change['keywords']}")
                    elif step == "retrieve":
                        print(f"         {', '.join(change['views'])}")
                    elif step == "write_sql":
                        print("         " + change["sql"].replace("\n", "\n         "))
                    elif step == "run_sql":
                        print(f"         {change.get('feedback') or change.get('answer') or str(len(change['result']['rows'])) + ' rows'}")
                    elif step == "review" and change.get("feedback"):
                        print(f"         not accepted: {change['feedback']}")
            t.update(output=final.get("answer"))
    except (llm.LLMError, FileNotFoundError) as e:
        print(f"\nSTOPPED: {e}")
        return 1
    finally:
        pool.close()
        tracing.flush()
    if final.get("result"):
        print("\n" + " | ".join(final["result"]["columns"]))
        for row in final["result"]["rows"][:20]:
            print(" | ".join("" if v is None else str(v) for v in row))
        if len(final["result"]["rows"]) > 20:
            print(f"... {len(final['result']['rows'])} rows")
    print(f"\n{final['status'].upper()}: {final['answer']}\n\n{tokens[0]:,} tokens in, {tokens[1]:,} out, {time.perf_counter() - t0:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
