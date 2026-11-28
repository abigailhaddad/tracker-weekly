"""The Claude call and the generic checks, copied from usajobs-weekly's llm.py.

Model and prompts: prompts.yaml. Structured outputs (Pydantic), with the server-side refusal fallback on.
opening.py builds the facts, asks for the paragraph and checks it in code before it is used.
"""
from __future__ import annotations

import re
from pathlib import Path

import yaml

CONFIG = yaml.safe_load(Path(__file__).with_name("prompts.yaml").read_text(encoding="utf-8"))
MODEL = CONFIG["model"]
FALLBACK = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}

_client = None


def client():
    global _client
    if _client is None:
        import anthropic  # imported here so the rest of the package works without the SDK configured
        _client = anthropic.Anthropic()
    return _client


def norm(s: str) -> str:
    s = (s or "").replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    s = s.replace("—", "-").replace("–", "-")
    return re.sub(r"\s+", " ", s).strip().lower()


def quote_in(quote: str, text: str, min_len: int = 20) -> bool:
    q = norm(quote).strip(' ."\'…')
    return len(q) >= min_len and q in norm(text)


def _parse(model_cls, system: str, user: str, effort: str, max_tokens: int = 4000):
    r = client().beta.messages.parse(
        model=MODEL, max_tokens=max_tokens, system=system,
        messages=[{"role": "user", "content": user}],
        output_config={"effort": effort}, output_format=model_cls, **FALLBACK)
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
