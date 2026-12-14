"""Congressional Record sections for one issue in one week, read from GovInfo (congress_common.record), not from the
tracker's data. Abigail, 2026-11-30: the tracker emails read the Record themselves, as congress-ai-weekly does.

1. Read: every section of every daily Record dated in the week (GovInfo's CREC collection). Boilerplate is skipped
   and counted (bill and cosponsor lists, front matter, the Daily Digest: congress_common.record.skip_reason).
2. Match: a section matches the issue when its text matches the issue's text_patterns (the tracker's own patterns
   for the statute's names and citations, from its data, made to match across the Record's line breaks) or names,
   by number ("H.R. 7934", "S. 3923"), a bill of that Congress the tracker labels `amends` or `exempts` (the bill
   does something to the statute). A bill labelled `references` (it cites the statute or borrows a definition from
   it) doesn't count by number: debate on a veterans' bill that says the Privacy Act still applies is not Privacy
   Act news (checked on the Record of November 2026); a section that names the statute itself still matches.
3. Amendment text ("Text of amendments", "Text of Senate Amendment 6881") goes to amendments.py, which lists only
   amendments that do something to the statute (code, no model).
4. Check: Claude reads every other matching section (the passages around each match, the bills it names and what
   the tracker stored about how each touches the statute) and says whether it is about the statute or one of those
   bills, or only a passing mention (prompts.yaml, record_check). Only kept sections are listed. A section that could
   not be checked (no ANTHROPIC_API_KEY, --no-llm, a failed call) is not listed, the run's JSON lists it, and a send
   is held (run.py).

Each section's speakers come from GovInfo: a member counts as speaking when a match falls in that member's remarks
and is not indented as printed material (congress_common.record.speaker_at); otherwise the section is printed text.

Completeness: the Record's issue numbers run on without a break. If one is missing where it could fall in the week,
a Record day of the week is not on GovInfo yet; the run's JSON says so and a send is held (run.py). A day at the very
end of the week that is missing with no later issue published can't be seen this way.
"""
from __future__ import annotations

import datetime as dt
import re
import sys

from typing import Literal

from pydantic import BaseModel

from congress_common import congress
from congress_common import record as crec

from . import amendments, llm
from . import select as sel

BILL_LABELS = ("amends", "exempts")   # bills matched by number (step 2 above)
LOOK_BACK_DAYS = 21   # issues listed from this long before the week, so a gap at its start shows
WINDOW = 300          # characters either side of a match in a passage
MAX_PASSAGES = 6

# Bill numbers as the Record writes them: "H.R. 7934", "H. R. 7934", "S. 3923", "H. Res. 12", "S.J. Res. 5".
# The Record breaks lines anywhere: "Calendar No. 685, S. \n3923".
LABEL_RE = {"hr": r"H\.\s*R\.", "s": r"S\.", "hres": r"H\.\s*Res\.", "sres": r"S\.\s*Res\.",
            "hjres": r"H\.\s*J\.\s*Res\.", "sjres": r"S\.\s*J\.\s*Res\.", "hconres": r"H\.\s*Con\.\s*Res\.",
            "sconres": r"S\.\s*Con\.\s*Res\."}


_BILL_CASE = re.compile(r"\b([HS])\.(r|res|j\.res|con\.res)\.(?=\s*\d)", re.I)
_BILL_FORM = {"r": "R.", "res": "Res.", "j.res": "J.Res.", "con.res": "Con.Res."}


def record_title(t) -> str:
    """GovInfo's section title, whitespace collapsed, with its bill prefixes in the usual case ("Cost Estimate of
    H.r. 6502" -> "H.R. 6502", "H.j.res. 5" -> "H.J.Res. 5")."""
    t = " ".join(str(t or "").split())
    return _BILL_CASE.sub(lambda m: f"{m.group(1).upper()}.{_BILL_FORM[m.group(2).lower()]}", t)

def statute_patterns(core: dict) -> list[re.Pattern]:
    return [re.compile(crec.loosen(p), re.I) for p in (core.get("issue") or {}).get("text_patterns") or []]


def bill_patterns(core: dict, cong: int) -> dict[str, re.Pattern]:
    """{bill key: pattern} for the bills of Congress `cong` that the tracker labels amends or exempts."""
    out = {}
    for k, b in sel.tracked_bills(core).items():
        c, t, n = k.split("-")
        if int(c) == cong and t in LABEL_RE and b.get("match_type") in BILL_LABELS:
            out[k] = re.compile(rf"(?<![A-Za-z.]){LABEL_RE[t]}\s*{n}(?![\d-])")
    return out


def _passages(text: str, spans: list[tuple[int, int]]) -> list[str]:
    out, last = [], -1
    for i, j in spans:
        lo, hi = max(0, i - WINDOW), min(len(text), j + WINDOW)
        if lo <= last and out:
            continue                     # overlaps the passage before
        out.append(" ".join(text[lo:hi].split()))
        last = hi
        if len(out) >= MAX_PASSAGES:
            break
    return out


def match(g: dict, pats: list[re.Pattern], bills: dict[str, re.Pattern], fill=crec.fill_member) -> dict | None:
    """The section as the email and the check need it, or None if it matches neither the statute nor a bill."""
    text = g["text"]
    s_hits = crec.hits(text, pats)
    b_hits = sorted((m.start(), m.end(), k) for k, p in bills.items() for m in p.finditer(text))
    if not s_hits and not b_hits:
        return None
    spans = sorted([(i, j) for i, j, _ in s_hits] + [(i, j) for i, j, _ in b_hits])
    speakers, spoken = {}, False
    for i, _ in spans:
        who, printed = crec.speaker_at(g, i)
        if who and not printed:
            spoken = True
            key = who.get("bioguide") or who.get("parsed")
            if key not in speakers:
                try:
                    who = fill(who)
                except Exception:  # noqa: BLE001 - the name GovInfo gives is used as is
                    pass
                speakers[key] = {"name": who.get("name") or who.get("parsed"), "party": who.get("party"),
                                 "state": who.get("state"), "bioguide": who.get("bioguide")}
    ps = _passages(text, spans)
    return {"granule_id": g["granule_id"], "date": g["date"], "title": record_title(g.get("title")),
            "chamber": g.get("granule_class") or "", "url": g["url"], "cite": g.get("cite"),
            "mention_kind": "speech" if spoken else "inserted_text", "speakers": list(speakers.values()),
            "statute_matches": sorted({" ".join(h[2].split()).lower() for h in s_hits}),
            "bills": sorted({k for _, _, k in b_hits}), "passages": ps, "excerpt": ps[0] if ps else "",
            "text": " ".join(text.split())}


def gaps(listed: list[dict], start: dt.date, end: dt.date) -> list[int]:
    """Missing issue numbers that could be Record days of the week start..end."""
    out = []
    nums = sorted((x["issue"], x["date"]) for x in listed if x.get("issue") is not None)
    for n in crec.missing_issues(listed):
        before = [d for i, d in nums if i < n]
        after = [d for i, d in nums if i > n]
        if (not before or before[-1] < end) and (not after or after[0] > start):   # one issue a day, numbered in order
            out.append(n)
    return out


def collect(core: dict, start: dt.date, as_of: dt.datetime, read_day=None, list_issues=None, fill=crec.fill_member) -> dict:
    """{"sections": matching sections dated in the week (amendment text included), "days", "issues", "gaps",
    "granules", "skipped": {reason: count}, "errors"}."""
    read_day = read_day or crec.day
    list_issues = list_issues or crec.issues
    end = start + dt.timedelta(days=6)
    errors = []
    try:
        listed = list_issues(start - dt.timedelta(days=LOOK_BACK_DAYS), as_of.astimezone(sel.EASTERN).date())
    except (Exception, SystemExit) as exc:  # noqa: BLE001 - recorded (SystemExit: no CONGRESS_API_KEY); a send is held
        return {"sections": [], "days": [], "issues": [], "gaps": [], "granules": 0, "skipped": {},
                "errors": [f"Record listing: {type(exc).__name__}: {exc}"]}
    week_days = sorted({x["date"] for x in listed if start <= x["date"] <= end})
    pats = statute_patterns(core)
    sections, skipped, n = [], {}, 0
    for d in week_days:
        bills = bill_patterns(core, congress.congress_for(d))
        try:
            gs = read_day(d)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"Record {d}: {type(exc).__name__}: {exc}")
            continue
        n += len(gs)
        for g in gs:
            why = crec.skip_reason(g)
            if why:
                skipped[why] = skipped.get(why, 0) + 1
                continue
            s = match(g, pats, bills, fill)
            if s:
                sections.append(s)
    sections.sort(key=lambda s: (s["date"], s["granule_id"]))
    return {"sections": sections, "days": [str(d) for d in week_days],
            "issues": [{"date": str(x["date"]), "issue": x["issue"]} for x in listed],
            "gaps": gaps(listed, start, end), "granules": n, "skipped": skipped, "errors": errors}


# ── the content check ─────────────────────────────────────────────────────

REASONS = llm.CONFIG["record_check_reasons"]   # prompts.yaml


class Verdict(BaseModel):
    id: str
    keep: bool
    reason: Literal[tuple(REASONS)]  # type: ignore[valid-type]
    quote: str


class Verdicts(BaseModel):
    sections: list[Verdict]


def check_input(s: dict, core: dict) -> dict:
    """What Claude sees for one section."""
    bills = {b["key"]: b for b in core.get("bills") or []}
    named = []
    for k in s["bills"]:
        b = bills.get(k, {})
        named.append({k2: v for k2, v in {"bill": congress.bill_label(k), "title": b.get("title"),
                                           "how_it_touches_the_statute": b.get("match_type"),
                                           "passage_from_bill_text": " ".join(str(b.get("excerpt") or "").split()) or None,
                                           "tracker_note": b.get("note")}.items() if v})
    return {"id": s["granule_id"], "date": s["date"], "chamber": s["chamber"], "title": s["title"],
            "spoken_or_printed": "spoken by a member" if s["mention_kind"] == "speech" else "printed text",
            "statute_words_matched": s["statute_matches"] or None, "followed_bills_named": named or None,
            "passages": s["passages"]}


def check(slug: str, name: str, core: dict, sections: list[dict], ask=None, llmcheck=None) -> dict:
    """Sets s["check"] = {"status": kept|dropped|unchecked, "reason", "quote", "quote_found"} on each section.
    Returns {"problems": [...]}. Only the spending limit (llm.CapReached) raises. llmcheck: the run's
    topic_mail.LLMCheck (rule of 2026-12-05); a call that fails is llm.failed (holds a send); a section the answer
    skips is llm.refused (not listed; counts toward the item share, which the caller counts with llm.items)."""
    import json
    if not sections:
        return {"problems": []}
    ask = ask or (lambda system, user: llm._parse(Verdicts, system, user, effort="medium", max_tokens=8000))
    system = llm.CONFIG["prompts"]["record_check"].format(name=name, false_hits=llm.CONFIG["issues"][slug]["record_false_hits"],
                                                          reasons="\n".join(f"- {r}" for r in REASONS))
    user = json.dumps([check_input(s, core) for s in sections], indent=1, ensure_ascii=False)
    problems = []
    answered = False
    try:
        got = {v.id: v for v in ask(system, user).sections}
        answered = True
        if llmcheck is not None:
            llmcheck.ok()
    except llm.CapReached:   # the spending limit stops the run (run.main): never a send with unchecked sections
        raise
    except Exception as exc:  # noqa: BLE001 - recorded; the sections are not listed and a send is held
        got = {}
        problems.append(f"Record check failed: {type(exc).__name__}: {exc}")
        if llmcheck is not None:
            llmcheck.failed(f"Record check, {len(sections)} section(s)", exc)
    for s in sections:
        v = got.get(s["granule_id"])
        if v is None:
            s["check"] = {"status": "unchecked", "reason": None, "quote": None, "quote_found": None}
            if not problems:
                problems.append(f"no verdict for {s['granule_id']}")
            if answered and llmcheck is not None:
                llmcheck.refused(f"Record check {s['granule_id']}", "no verdict returned")
            continue
        found = llm.quote_in(v.quote, " ".join(s["passages"]), min_len=12)
        if not found:
            problems.append(f"{s['granule_id']}: quote not in the passages: {v.quote[:80]!r}")
        s["check"] = {"status": "kept" if v.keep else "dropped", "reason": v.reason, "quote": v.quote, "quote_found": found}
    return {"problems": problems}


def unchecked(sections: list[dict], why: str) -> None:
    for s in sections:
        s["check"] = {"status": "unchecked", "reason": why, "quote": None, "quote_found": None}


def log(slug: str, r: dict) -> None:
    print(f"{slug}: Record {r['days']}: {r['granules']} sections, skipped {r['skipped']}, "
          f"{len(r['sections'])} match the issue; gaps {r['gaps']}; errors {r['errors']}", file=sys.stderr)


def summary(s: dict) -> dict:
    """A section as the run's JSON keeps it (no full text)."""
    return {k: s.get(k) for k in ("granule_id", "date", "chamber", "title", "url", "mention_kind", "speakers",
                                  "statute_matches", "bills", "check")} | {"is_amendment_text": amendments.is_amendment_text(s)}
