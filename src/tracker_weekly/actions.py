"""Congress.gov's action lines in plain English, plain code, no model.

Each raw action is matched against the rules below and becomes a short plain line ("Passed the House by
voice vote", "Approved by Senate Commerce, Science, and Transportation, with changes", "Introduced and
sent to House Transportation and Infrastructure"), or is dropped as procedure (debate time, motions to
reconsider, calendar numbers, amendments filed, consideration notices). Duplicates collapse: Congress.gov
lists one House passage up to three times ("On motion to suspend the rules and pass the bill Agreed to",
"Passed/agreed to in House: ...", the same with a Record citation), and an introduction and its referral
on the same day are one line.

An email shows at most MAX_LINES per bill: the most significant (law, then the President, then passage,
then committee approval, then introduction), shown in date order. A bill whose actions this week are all
procedure gets one line: its latest action as Congress.gov wrote it, so it never shows up with no line.
"""
from __future__ import annotations

import re

MAX_LINES = 2

CR_CITE = re.compile(r"\s*\((?:[^()]*\bCR\s+[HSDE]\d[^()]*)\)")      # "(consideration: CR H6270-6273)"

# Procedure: dropped (checked before the rules, so "Passed ..." text inside a motion can't match).
PROCEDURAL = re.compile(
    r"motion to reconsider|^DEBATE\b|placed on (?:the )?.*calendar|calendar no\.|considered under suspension"
    r"|moved to suspend the rules|^on motion to suspend the rules|^considered as unfinished business"
    r"|^the house proceeded|^rule (?:h\. ?res|provides)|^rules committee resolution|^pursuant to the provisions"
    r"|^mr\. \w+ (?:moved|asked)|^ms\. \w+ (?:moved|asked)|^the speaker|^the chair|^measure laid before senate"
    r"|^cloture|^motion to proceed|^unanimous consent agreement|^star print|^held at the desk|^message on senate action"
    r"|^amendment|^s\.?amdt|^h\.?amdt|\bamendment (?:sa|no\.)\s*\d|^committee consideration and mark-?up session held"
    r"|^subcommittee consideration|^forwarded by subcommittee|^referred to the subcommittee|^sponsor introductory remarks"
    r"|^submitted in the (?:house|senate)"
    , re.I)


def _committee(a: dict) -> str:
    """'Commerce, Science, and Transportation' from the action's committees field or its text."""
    cs = [re.sub(r"\s+Committee$", "", c).strip() for c in a.get("committees") or []]
    if cs:
        return cs[0] + (" and other committees" if len(cs) > 1 else "")
    m = re.search(r"Committee on ([^.;]+?)(?:[.;]|, and in addition|$)", a.get("text") or "")
    return m.group(1).strip() if m else ""


def _chamber(a: dict, bill_type: str) -> str:
    t = a.get("text") or ""
    if re.search(r"\bHouse Committee\b|\bin House\b|\bthe House\b", t):
        return "House"
    if re.search(r"\bSenate\b|Read twice", t):
        return "Senate"
    src = str(a.get("source") or "")
    if src in ("House", "Senate"):
        return src
    return "Senate" if str(bill_type).lower().startswith("s") else "House"


def _vote(t: str) -> str:
    if re.search(r"voice vote", t, re.I):
        return " by voice vote"
    if re.search(r"unanimous consent|without objection", t, re.I):
        return " by unanimous consent"
    m = re.search(r"(?:Yeas and Nays|Yea-Nay Vote|recorded vote)[^0-9]*(\d+)\s*-\s*(\d+)", t, re.I)
    if m:
        return f", {m.group(1)}–{m.group(2)}"
    return ""


def plain(a: dict, bill_type: str = "") -> tuple[int, str] | None:
    """(significance, plain line) for one raw action, or None when it is procedure."""
    t = CR_CITE.sub("", " ".join(str(a.get("text") or "").split())).strip()
    if not t:
        return None
    if m := re.match(r"Became (Public|Private) Law No:\s*([\d\-]+)", t, re.I):
        return 9, f"Became law ({m.group(1).title()} Law {m.group(2)})"
    if PROCEDURAL.search(t):
        return None
    if re.match(r"Signed by President", t, re.I):
        return 8, "Signed by the President"
    if re.match(r"Vetoed by President", t, re.I):
        return 8, "Vetoed by the President"
    if re.match(r"Presented to President", t, re.I):
        return 7, "Sent to the President"
    if m := re.match(r"Passed/agreed to in (House|Senate)|Passed (House|Senate)\b", t, re.I):
        ch = (m.group(1) or m.group(2)).title()
        return 6, f"Passed the {ch}{_vote(t)}"
    if m := re.match(r"Failed of passage/not agreed to in (House|Senate)", t, re.I):
        return 6, f"Failed in the {m.group(1).title()}{_vote(t)}"
    if re.search(r"conference report agreed to", t, re.I) or re.search(r"agreed to conference report", t, re.I):
        return 6, f"{_chamber(a, bill_type)} approved the final House-Senate version"
    if re.search(r"\bagree to the Senate amendment", t, re.I) and not re.search(r"disagree", t, re.I) and re.search(r"agreed to", t[t.lower().rfind("amendment"):], re.I):
        return 6, "House accepted the Senate's changes"
    if re.search(r"concurred in the House amendment", t, re.I) and not re.search(r"with an amendment", t, re.I):
        return 6, "Senate accepted the House's changes"
    if re.search(r"ordered to be reported", t, re.I):
        changes = ", with changes" if re.search(r"amendment", t, re.I) else ""
        c = _committee(a)
        return 5, f"Approved by {_chamber(a, bill_type)} {c}{changes}" if c else f"Approved in committee{changes}"
    if re.search(r"^Reported (?:by|to|with|without|favorably)|\bReported by (?:Senator|Mr\.|Ms\.)", t, re.I) \
            or re.search(r"\. Reported by\b", t):
        return 3, f"Reported to the {_chamber(a, bill_type)}"
    if re.match(r"Introduced in (House|Senate)", t, re.I):
        return 4, f"Introduced in the {_chamber(a, bill_type)}"
    if re.search(r"\b(?:re)?referred to (?:the )?(?:House |Senate )?Committees? on|Read twice and referred", t, re.I):
        c = _committee(a)
        return 4, f"Sent to {_chamber(a, bill_type)} {c}" if c else f"Sent to committee in the {_chamber(a, bill_type)}"
    if m := re.match(r"Received in the (House|Senate)", t, re.I):
        return 3, f"Received in the {m.group(1).title()}"
    if re.search(r"hearings? held", t, re.I):
        c = _committee(a)
        return 2, f"Hearing in {_chamber(a, bill_type)} {c}" if c else "Committee hearing"
    return None


def lines(actions: list[dict], bill_type: str = "") -> list[tuple[str, str]]:
    """[(date, plain line)] for one bill's actions, deduplicated, at most MAX_LINES, in date order."""
    seen, out = set(), []                     # (significance, date, line)
    for a in sorted(actions, key=lambda a: (a.get("date") or "", a.get("text") or "")):
        p = plain(a, bill_type)
        if p is None:
            continue
        d = str(a.get("date") or "")[:10]
        if (d, p[1]) not in seen:
            seen.add((d, p[1]))
            out.append((p[0], d, p[1]))
    # Introduced and sent to committee on the same day: one line.
    intro = {d: x for s, d, x in out if x.startswith("Introduced in the")}
    merged = []
    for s, d, x in out:
        if x.startswith("Introduced in the") and any(y.startswith("Sent to ") and dd == d for _, dd, y in out):
            continue
        if x.startswith("Sent to ") and d in intro:
            x = "Introduced and sent to " + x[len("Sent to "):]
        merged.append((s, d, x))
    # Committee approval and its report: the approval is the news.
    if any(x.startswith("Approved by") or x.startswith("Approved in") for _, _, x in merged):
        merged = [m for m in merged if not m[2].startswith("Reported to the")]
    if not merged:
        if not actions:
            return []
        last = max(actions, key=lambda a: (a.get("date") or "", a.get("text") or ""))
        t = CR_CITE.sub("", " ".join(str(last.get("text") or "").split())).strip().rstrip(".")
        return [(str(last.get("date") or "")[:10], t)] if t else []
    top = sorted(merged, key=lambda m: (m[0], m[1]), reverse=True)[:MAX_LINES]
    return [(d, x) for _, d, x in sorted(top, key=lambda m: (m[1], -m[0]))]
