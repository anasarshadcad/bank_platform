"""One function, ask(), that gets a filled-in Pydantic object back from either a local Ollama model or Claude.

Which one is decided in chat_agents/.env:
    LLM_PROVIDER=ollama              # or: claude
    LLM_MODEL=qwen3.5:9b             # optional, defaults below
Claude also needs ANTHROPIC_API_KEY (or a login made with `ant auth login`).
"""
import os
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv
from pydantic import BaseModel, ValidationError

from agents import tracing

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

DEFAULT_MODEL = {"ollama": "qwen3.5:9b", "claude": "claude-opus-5-6"}
# US dollars per million tokens (input, output), Anthropic list prices of December 2026. A local model costs nothing per token.
PRICES = {"claude-opus-5-6": (4, 20), "claude-opus-5-5": (4, 20), "claude-opus-4-8": (5, 25), "claude-sonnet-5-6": (2, 10), "claude-sonnet-5-5": (2, 10),
          "claude-haiku-5-5": (0.1, 0.5)}
CONTEXT_TOKENS = 8192  # Ollama silently cuts prompts that do not fit; ours are 1,500 to 3,500 tokens


class LLMError(Exception):
    """The model could not be reached or gave nothing usable. The message is meant for the person."""


@dataclass
class Usage:
    model: str
    input_tokens: int
    output_tokens: int
    seconds: float
    cost: float | None  # US dollars. None: the price of this model is not known


def provider() -> str:
    p = (os.getenv("LLM_PROVIDER") or "ollama").strip().lower()
    if p not in DEFAULT_MODEL:
        raise LLMError(f"LLM_PROVIDER in .env must be ollama or claude, not '{p}'")
    return p


def model_name() -> str:
    return (os.getenv("LLM_MODEL") or "").strip() or DEFAULT_MODEL[provider()]


def price(model: str, tokens_in: int, tokens_out: int) -> float | None:
    if provider() == "ollama":
        return 0.0
    known = PRICES.get(model)
    return round((tokens_in * known[0] + tokens_out * known[1]) / 1_000_000, 6) if known else None


def total_cost(usage: list[dict]) -> float | None:
    """Dollars for a list of calls, or None when the price of one of them is not known."""
    return None if any(u["cost"] is None for u in usage) else round(sum(u["cost"] for u in usage), 6)


def ask(system: str, user: str, schema: type[BaseModel], retry: bool = False, name: str = "llm") -> tuple[BaseModel, Usage]:
    """retry = an earlier answer was wrong. A small model at temperature 0 tends to repeat it, so then it gets a little randomness."""
    t0 = time.perf_counter()
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    with tracing.step(name, "generation", messages, model=model_name()) as span:
        try:
            if provider() == "ollama":
                answer, model, tokens_in, tokens_out = _ask_ollama(system, user, schema, temperature=0.4 if retry else 0)
            else:
                answer, model, tokens_in, tokens_out = _ask_claude(system, user, schema)
        except LLMError as e:
            span.update(level="ERROR", status_message=str(e))
            raise
        cost = price(model, tokens_in, tokens_out)
        span.update(output=answer.model_dump(), model=model, usage_details={"input": tokens_in, "output": tokens_out},
                    **({"cost_details": {"total": cost}} if cost is not None else {}))
    return answer, Usage(model, tokens_in, tokens_out, round(time.perf_counter() - t0, 1), cost)


# ---------- Ollama ----------
@lru_cache
def _ollama():
    import ollama
    return ollama.Client(host=os.getenv("OLLAMA_HOST") or "http://127.0.0.1:11434", timeout=300)


def _ask_ollama(system, user, schema, temperature):
    import httpx
    import ollama
    try:
        r = _ollama().chat(model=model_name(), format=schema.model_json_schema(), options={"temperature": temperature, "seed": 1, "num_ctx": CONTEXT_TOKENS},
                           think=False,  # newer models otherwise think for minutes before every answer. Models that cannot think ignore this
                           messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
    except ollama.ResponseError as e:
        hint = f" Run: ollama pull {model_name()}" if e.status_code == 404 else ""
        raise LLMError(f"Ollama error: {e.error}.{hint}") from e
    except httpx.TimeoutException as e:
        raise LLMError(f"{model_name()} took longer than 5 minutes. Try a smaller model in LLM_MODEL.") from e
    except (ConnectionError, httpx.TransportError) as e:
        raise LLMError("Cannot reach Ollama. Is it running? Check http://127.0.0.1:11434 or set OLLAMA_HOST in .env.") from e
    try:
        return schema.model_validate_json(r.message.content or ""), model_name(), r.prompt_eval_count or 0, r.eval_count or 0
    except ValidationError as e:
        raise LLMError(f"{model_name()} did not return valid JSON (stopped because: {r.done_reason})") from e


# ---------- Claude ----------
@lru_cache
def _claude():
    import anthropic
    return anthropic.Anthropic()


def _ask_claude(system, user, schema):
    import anthropic
    try:
        r = _claude().beta.messages.parse(
            model=model_name(), max_tokens=16000, system=system, messages=[{"role": "user", "content": user}],
            output_format=schema, output_config={"effort": "medium"},
            # if the model's safety filter declines a request, the API retries it on another Claude model by itself
            betas=["server-side-fallback-2026-07-01"], fallbacks="default")
    except ValidationError as e:
        raise LLMError("Claude's reply was cut off or not valid JSON") from e
    except anthropic.AuthenticationError as e:
        raise LLMError("Claude rejected the API key. Check ANTHROPIC_API_KEY in .env.") from e
    except anthropic.NotFoundError as e:
        raise LLMError(f"Claude does not know the model '{model_name()}'. Check LLM_MODEL in .env.") from e
    except anthropic.RateLimitError as e:
        raise LLMError("Claude rate limit reached. Wait a minute and try again.") from e
    except anthropic.APIStatusError as e:
        raise LLMError(f"Claude API error {e.status_code}: {e.message}") from e
    except anthropic.APIConnectionError as e:
        raise LLMError("Cannot reach the Claude API. Check the internet connection.") from e
    except anthropic.AnthropicError as e:  # for example no credentials at all
        raise LLMError(f"Claude is not set up: {e}") from e
    if r.stop_reason != "end_turn" or r.parsed_output is None:
        raise LLMError(f"Claude gave no usable answer (stop reason: {r.stop_reason})")
    return r.parsed_output, r.model, r.usage.input_tokens, r.usage.output_tokens
