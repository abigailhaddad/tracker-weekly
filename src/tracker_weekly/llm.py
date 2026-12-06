"""The Claude call and the generic checks, copied from usajobs-weekly's llm.py.

Model and prompts: prompts.yaml. Structured outputs (Pydantic), with the server-side refusal fallback on.
opening.py builds the facts, asks for the paragraph and checks it in code before it is used.

Spend limit (Abigail, Dec 1, 2026): each run (one issue) may spend at most cap_usd_per_run (prompts.yaml; --cap for
one run). Before each call, _parse estimates its worst case (the prompt at 3 characters a token, plus max_tokens of
output) and refuses if that could take the run past the limit; after it, the real cost from the response's usage is
added up. Either way CapReached is raised: run.main stops before anything is drafted, sent, posted or saved, and exits
4, so the workflow step fails and the notify job opens an issue. No partial email.
"""
from __future__ import annotations

import math
import re
from pathlib import Path

import yaml

CONFIG = yaml.safe_load(Path(__file__).with_name("prompts.yaml").read_text(encoding="utf-8"))
MODEL = CONFIG["model"]
FALLBACK = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
# USD per million tokens (input, output) by model (prompts.yaml price_per_mtok); a model missing here fails at import
PRICES = {m: (float(v[0]), float(v[1])) for m, v in CONFIG["price_per_mtok"].items()}
PRICE = PRICES[MODEL]
CAP_USD = float(CONFIG["cap_usd_per_run"])
CHARS_PER_TOKEN = 3   # for the up-front estimate; English prose runs about 4, so 3 overestimates the input


class CapReached(RuntimeError):
    """The run's Claude spending limit (cap_usd_per_run, or --cap) was reached, or the next call could pass it."""


class Ledger:
    """What this run's Claude calls cost so far, against its limit. run.build starts a new one for each run."""

    def __init__(self, cap: float = CAP_USD):
        self.cap, self.usd, self.calls, self.tokens_in, self.tokens_out = float(cap), 0.0, 0, 0, 0

    def check(self, est_usd: float, what: str) -> None:
        """Refuse up front: raise if a call estimated at est_usd (its worst case) could take the run past the cap."""
        if self.usd + est_usd > self.cap:
            raise CapReached(f"{what}: the next call (worst case ${est_usd:.3f}) could take Claude spend from "
                             f"${self.usd:.3f} past the run's limit ${self.cap:.2f}")

    def add(self, usd: float, what: str, tokens_in: int = 0, tokens_out: int = 0) -> None:
        """Add what a call really cost; raise if the run's total has passed the cap."""
        self.usd += float(usd)
        self.calls += 1
        self.tokens_in += tokens_in
        self.tokens_out += tokens_out
        if self.usd > self.cap:
            raise CapReached(f"{what}: Claude spend ${self.usd:.3f} passed the run's limit ${self.cap:.2f} "
                             f"after {self.calls} calls")

    def as_dict(self) -> dict:
        return {"model": MODEL, "calls": self.calls, "input_tokens": self.tokens_in, "output_tokens": self.tokens_out,
                "usd": round(self.usd, 4), "cap_usd": self.cap}


LEDGER = Ledger()


def estimate(system: str, user: str, max_tokens: int) -> float:
    """The most a call can cost: the prompt at CHARS_PER_TOKEN, plus every output token max_tokens allows."""
    pin, pout = PRICE
    return (math.ceil((len(system) + len(user)) / CHARS_PER_TOKEN) * pin + max_tokens * pout) / 1e6


def cost(usage) -> tuple[float, int, int]:
    """(USD, input tokens, output tokens) from a response's usage; cache reads and writes at the full input price."""
    pin, pout = PRICE
    tin = sum(int(getattr(usage, k, 0) or 0) for k in ("input_tokens", "cache_read_input_tokens",
                                                        "cache_creation_input_tokens"))
    tout = int(getattr(usage, "output_tokens", 0) or 0)
    return (tin * pin + tout * pout) / 1e6, tin, tout

_client = None


def client():
    global _client
    if _client is None:
        from topic_mail import anthropic_client  # imported here so the rest of the package works without the SDK configured
        _client = anthropic_client()   # retries overload and rate limits for minutes before a call counts as failed
    return _client


def norm(s: str) -> str:
    s = (s or "").replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    s = s.replace("—", "-").replace("–", "-")
    return re.sub(r"\s+", " ", s).strip().lower()


def quote_in(quote: str, text: str, min_len: int = 20) -> bool:
    q = norm(quote).strip(' ."\'…')
    return len(q) >= min_len and q in norm(text)


def _parse(model_cls, system: str, user: str, effort: str, max_tokens: int = 4000):
    what = model_cls.__name__
    LEDGER.check(estimate(system, user, max_tokens), what)   # CapReached: no call
    r = client().beta.messages.parse(
        model=MODEL, max_tokens=max_tokens, system=system,
        messages=[{"role": "user", "content": user}],
        output_config={"effort": effort}, output_format=model_cls, **FALLBACK)
    usd, tin, tout = cost(r.usage)
    LEDGER.add(usd, what, tin, tout)                          # CapReached once the run's total passes the limit
    if r.stop_reason == "refusal" or r.parsed_output is None:
        raise RuntimeError(f"no usable answer (stop_reason={r.stop_reason})")
    return r.parsed_output


# Prose about the model's own inputs ("the facts provided", "the passage does not describe") is dropped.
# Extended from usajobs-weekly with the words this repo's inputs use (excerpt, tracker label, data).
META = re.compile(r"\b(?:facts?|passages?|provided|excerpts?|stored|the data|in the data|tracker label|label(?:s|led|ed)?|"
                  r"does not (?:describe|say|include|specify|state)|do not (?:describe|say|specify|state)|"
                  r"cannot be compared|no (?:figures|data|details?)|not (?:given|available|specified|stated)|"
                  r"unclear|unspecified|it is not known)\b", re.I)


def numbers(s: str) -> set[str]:
    return {n.replace(",", "") for n in re.findall(r"\d[\d,]*(?:\.\d+)?", s)}
