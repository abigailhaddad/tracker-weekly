"""A short written opening for one issue's weekly email, checked in code before it is used.

The code gathers the week's items (the same ones the lists below it show) into a facts document:
each bill's number, title, sponsor, cosponsor count, the tracker's label for how it touches the
statute, the US Code sections and the passage the tracker stored from the bill text, and its actions (as
Congress.gov wrote them and in plain words, actions.py); each Congressional Record section's title, chamber,
speakers and a passage of its text (GovInfo, floor.py). Claude writes one or two short sentences on the week's most consequential item.

The paragraph is dropped, and the email goes without it, if any check fails:
- every number in it appears in the facts; counts of bills, actions or Record sections match a
  count the code computed;
- every bill number (H.R. 7934, S. 12) is one of the week's bills, written with the right type;
- every date (November 18) is a date in the facts, and every weekday is one a week item fell on;
- every capitalised word (names, committees, places) appears in the facts, apart from a short list of
  ordinary words (House, Senate, month names); every "Committee on ..." phrase appears whole;
- each bill it mentions comes with a quote, found word for word in that bill's title, stored passage,
  tracker note or actions, that the description rests on;
- verbs for what a bill does (amend, exempt, repeal, waive) appear somewhere in the facts;
- at most MAX_SENTENCES sentences and MAX_WORDS words; no section numbers or procedural terms (JARGON);
- no prose about its inputs ("the facts provided"), no advice, no hype words, no exclamation marks.
"""
from __future__ import annotations

import datetime as dt
import html
import json
import re

from pydantic import BaseModel

from congress_common import actions as acts
from congress_common.checks import UNNAMED_THE as UNNAMED  # "the Commission" without saying which
from . import llm
from . import money
from . import render
from . import select as sel

STATES = {"AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California", "CO": "Colorado",
          "CT": "Connecticut", "DE": "Delaware", "FL": "Florida", "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho",
          "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana",
          "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota",
          "MS": "Mississippi", "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada",
          "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York", "NC": "North Carolina",
          "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania",
          "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas",
          "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington", "WV": "West Virginia",
          "WI": "Wisconsin", "WY": "Wyoming", "DC": "District of Columbia", "PR": "Puerto Rico", "GU": "Guam",
          "VI": "Virgin Islands", "AS": "American Samoa", "MP": "Northern Mariana Islands"}
PARTIES = {"R": "Republican", "D": "Democrat", "I": "Independent", "ID": "Independent"}
LABELS = {"amends": "amends the statute's text",
          "exempts": "exempts something from the statute's requirements",
          "references": "cites or relies on the statute without changing it"}
BILL_TYPES_SHORT = {k: v for k, v in render.BILL_TYPES.items()}


# ── the passage a bill is described from ──────────────────────────────────

# The tracker stores a window of the bill's text around the statute's name, which can start or end inside another
# clause. H.R. 11055 (BRIDGE AI Act, Nov 18, 2026): "tasks performed under Agency oversight. (F) Provisions requiring
# compliance with all applicable privacy and records management requirements specified in section 552a of title 5
# ..." The first words end clause (E), on what a detailed expert may do; (F) is a term the memorandum of
# understanding for a private-sector detail must include. Read as one, the opening said the bill "would require tasks
# done under agency oversight to follow the Privacy Act's privacy and records rules". statute_passage keeps the
# clauses that name the statute and the words that introduce their list, and nothing of the clauses around them.
CLAUSE = re.compile(r"(?:^|(?<=[.;:—-] )|(?<=--)|(?<=—)|(?<=[.;:]))\s*[`'\"“‘]*\((?:[A-Z]{1,3}|[a-z]{1,4}|\d{1,3})\)\s+(?=[`'\"“‘]*[A-Z(])")
CLAUSE_END = re.compile(r"(?:[.;]|;\s+(?:and|or))\s*$")
FIRST_OF = {"upper": "(A)", "lower": "(a)", "digit": "(1)", "roman": "(i)"}


def clauses(text: str) -> tuple[str, list[str]]:
    """(the words before the first clause marker, [each marked clause]) in a passage of bill text."""
    starts = [m.start() for m in CLAUSE.finditer(text)]
    if not starts:
        return text, []
    bounds = starts + [len(text)]
    return text[:starts[0]], [text[a:b].strip() for a, b in zip(bounds, bounds[1:])]


def _kind(clause: str) -> str:
    m = re.match(r"[`'\"“‘]*\(([^)]+)\)", clause)
    k = m.group(1) if m else ""
    return "digit" if k.isdigit() else "upper" if k.isupper() else "roman" if re.fullmatch(r"[ivx]+", k) else "lower"


def list_lead_in(full_text: str, clause: str) -> str:
    """The words that introduce the list a clause belongs to, from the bill's full text ("A detail under subsection
    (b)(2) shall be subject to a written memorandum of understanding ..., which shall include, at a minimum, the
    following:"), or "" when they can't be found."""
    text = clean(re.sub(r"<[^>]+>", " ", html.unescape(full_text or ""))).replace("``", "").replace("''", "")
    probe = clean(clause).replace("``", "").replace("''", "")[:60]
    pos = text.find(probe)
    if pos < 0 or not probe:
        return ""
    first = text.rfind(FIRST_OF[_kind(clause)], 0, pos)
    if first < 0:
        return ""
    head = text[:first].rstrip()
    if not head.endswith((":", "--", "—")):
        return ""
    start = max(head.rfind(". ", 0, len(head) - 1), head.rfind(".--", 0, len(head) - 2) + 2)
    lead = head[start + 1:].strip(" -")
    return lead if 0 < len(lead) <= 400 else ""


def statute_passage(text: str, pats: list, full_text: str = "") -> str:
    """The part of a stored passage a bill may be described from: the marked clauses that name the statute (pats),
    each with the words that introduce its list: the words before the first clause or the clause just before it,
    when they end with ":" or "--", else the lead-in found in full_text (list_lead_in). Words before the first clause
    that end another clause ("... under Agency oversight.") are dropped, as are clauses that don't name the statute;
    " … " stands for what was left out. A passage with no clause markers, or whose statute words are outside its
    clauses, is returned as it is."""
    text = clean(text)
    lead, cs = clauses(text)
    if not any(any(p.search(c) for p in pats) for c in cs) or any(p.search(lead) for p in pats):
        return text
    pieces = ([lead.strip()] if lead.strip() else []) + cs        # in order; adjacent pieces are adjacent in text
    keep = set()
    for i, c in enumerate(pieces):
        if any(p.search(c) for p in pats):
            keep.add(i)
            if i and not CLAUSE_END.search(pieces[i - 1]) and pieces[i - 1].rstrip().endswith((":", "--", "—")):
                keep.add(i - 1)                         # the words that introduce its list
    out, prev = "", None
    if min(keep) > 0 or (lead.strip() and 0 not in keep):
        first = pieces[min(keep)]
        intro = list_lead_in(full_text, first) if full_text and not pieces[min(keep)].endswith((":", "--")) else ""
        out = intro                                     # then " … " before the first kept piece
    for i in sorted(keep):
        sep = " " if prev is not None and i == prev + 1 else " … "
        out = (out + sep + pieces[i]) if out else pieces[i]
        prev = i
    return out.strip()


def joins_clauses(quote: str) -> bool:
    """A quote that runs across a " … " (statute_passage: text left out between clauses) or over a clause marker
    ("oversight. (F) Provisions"): what it says is not one clause's."""
    q = clean(quote).strip(' ."\'…')
    return "…" in q or "..." in q or bool(CLAUSE.search(q, 1))


def add_passages(wk: dict, core: dict, fetch=None) -> None:
    """Each bill in the week's lists gets "passage": its stored passage cut to the clauses that name the statute
    (statute_passage); the bill's full text (fetch(bill), GovInfo) is read only when a dropped fragment leaves the
    clause without the words that introduce it. The opening (bill_fact) and the per-bill sentences (does.source)
    read "passage" when it is there."""
    pats = [re.compile(p, re.I) for p in (core.get("issue") or {}).get("text_patterns") or []]
    for x in wk.get("new_bills", []) + wk.get("actions", []) + wk.get("late_actions", []):
        b = x["bill"]
        ex = clean(b.get("excerpt"))
        if not ex or "passage" in b:
            continue
        cut = statute_passage(ex, pats)
        lead, _ = clauses(ex)
        if cut != ex and fetch is not None and (not lead.strip() or CLAUSE_END.search(lead)):
            cut = statute_passage(ex, pats, fetch(b))   # the clause's list lead-in, from the bill's full text
        b["passage"] = cut


# ── facts ─────────────────────────────────────────────────────────────────

def clean(s) -> str:
    """Whitespace collapsed; UTF-8 read as Latin-1 ("â\\x80\\x94" for an em dash) repaired."""
    s = str(s or "")
    if re.search("[âÃ][\x80-\xbf]", s):
        try:
            s = s.encode("latin-1").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
    return " ".join(s.split())


def human_date(s) -> str:
    """'2026-11-18' -> '2026-11-18 (Wednesday, November 18, 2026)'."""
    d = sel._date(s)
    return f"{d.isoformat()} ({d:%A}, {d:%B} {d.day}, {d.year})" if d else ""


def short_label(key: str, bill: dict | None = None) -> str:
    b = bill or {}
    try:
        c, t, n = key.split("-")
    except ValueError:
        return key
    t = BILL_TYPES_SHORT.get(str(b.get("bill_type") or t).lower())
    return f"{t} {b.get('number') or n}" if t else key


def sponsor(b: dict) -> dict | None:
    name = clean(b.get("sponsor_name"))
    if not name:
        return None
    out = {"as_listed": name}
    if p := render.parse_member(name):            # "Rep. Pallone, Frank, Jr. [D-NJ-6]" -> "Rep. Frank Pallone Jr."
        out["name"] = f"{p['title']} {p['name']}"
    if b.get("sponsor_party") in PARTIES:
        out["party"] = PARTIES[b["sponsor_party"]]
    if b.get("sponsor_state") in STATES:
        out["state"] = STATES[b["sponsor_state"]]
    return out


def bill_fact(item: dict) -> dict:
    b = item["bill"]
    f = {"bill": short_label(b["key"], b), "congress": f"{render.ordinal(b['congress'])} Congress" if b.get("congress") else None,
         "title": clean(b.get("title")) or None,
         "how_it_touches_the_statute": b.get("match_type"),
         "what_that_means": LABELS.get(b.get("match_type")),
         "sponsor": sponsor(b), "cosponsors": b.get("cosponsor_count"),
         "introduced": human_date(b.get("introduced_date")) or None,
         "became_law": clean(b.get("law")) or None,
         "us_code_sections_it_touches": b.get("sections") or None,
         "passage_from_bill_text": clean(b.get("passage") or b.get("excerpt")) or None,
         "tracker_note": clean(b.get("note")) or None,
         "actions": [{"date": human_date(a.get("date")), "text": clean(a.get("text")),
                      **({"committees": a["committees"]} if a.get("committees") else {})} for a in item["actions"]],
         "what_happened_in_plain_words": [f"{human_date(d)}: {x}" for d, x in acts.lines(item["actions"], b.get("bill_type") or "")]}
    return {k: v for k, v in f.items() if v not in (None, [], "")}


def floor_fact(s: dict, bills: dict) -> dict:
    kind = ("a member's remarks" if s.get("mention_kind") == "speech"
            else render.T["printed_text"])            # the email's words for it (prompts.yaml)
    speakers = []
    for w in s.get("speakers") or []:
        tag = "-".join(x for x in (w.get("party"), w.get("state")) if x)
        speakers.append(clean(w.get("name") or w.get("speaker")) + (f" ({tag})" if tag else ""))
    f = {"date": human_date(s.get("date")),
         "chamber": render.CHAMBERS.get(str(s.get("chamber") or "").upper(), s.get("chamber")),
         "title": clean(s.get("title")), "kind": kind, "speakers": speakers or None,
         "bills_mentioned": [short_label(k, bills.get(k)) for k in s.get("bills") or []] or None,
         "passage_from_record": clean(s.get("excerpt")) or None}
    return {k: v for k, v in f.items() if v not in (None, [], "")}


def floor_in_week(wk: dict, start: dt.date) -> list[dict]:
    """The week's Record sections dated in the week (one dated earlier goes with the late items, render.body)."""
    lo, hi = sel.week_bounds(start)
    return [s for s in wk["floor"] if sel._in(sel._date(s.get("date")), lo, hi)]


def has_week_items(wk: dict, start: dt.date) -> bool:
    """Whether anything is dated in the week itself. Without that there is no lead: an email of only late items
    (dated before the week), or of bills that only cite the statute, has no top item."""
    return bool([x for x in wk["new_bills"] + wk["actions"] if not sel.only_cites(x["bill"])] or floor_in_week(wk, start))


def counts(wk: dict, start: dt.date) -> dict:
    n = lambda items: sum(len(x["actions"]) for x in items)  # noqa: E731
    return {"new_bills_introduced_this_week": len(wk["new_bills"]), "bills_with_actions_this_week": len(wk["actions"]),
            "actions_this_week": n(wk["actions"]), "record_sections_this_week": len(floor_in_week(wk, start))}


def facts(name: str, start: dt.date, wk: dict, core: dict) -> dict:
    """Everything the opening may draw on, as one JSON-able dict: the week's own items only. Items dated before the
    week (late_actions, a Record section or amendment dated earlier) are never in it, so are never the lead
    (A bill that only cites the statute has one line near the end, so it is never the lead either.)
    (2026-11-30: the Nov 23 PRA email led with S. 69's Nov 18 committee approval, the Privacy Act email with
    H.R. 11055's Nov 18 introduction)."""
    end = start + dt.timedelta(days=6)
    bills = {b["key"]: b for b in core.get("bills") or []}
    lead = lambda xs: [x for x in xs if not sel.only_cites(x["bill"])]  # noqa: E731
    out = {"statute": name,
           "week": {"from": human_date(start), "through": human_date(end)},
           "counts": counts(wk, start),
           "new_bills_introduced_this_week": [bill_fact(x) for x in lead(wk["new_bills"])],
           # a bill renamed since its stored text (renamed.py) is not described: its passage is the earlier bill's
           "actions_this_week": [bill_fact(x) for x in lead(wk["actions"]) if not x["bill"].get("renamed")],
           "congressional_record_this_week": [floor_fact(s, bills) for s in floor_in_week(wk, start)]}
    return out


def facts_text(f: dict) -> str:
    return json.dumps(f, indent=1, ensure_ascii=False)


# ── the call ──────────────────────────────────────────────────────────────

class Source(BaseModel):
    bill: str     # e.g. "H.R. 10971", as written in the facts
    quote: str    # words copied exactly from that bill's title, passage, note or an action


class Opening(BaseModel):
    paragraph: str
    sources: list[Source]


SYSTEM = llm.CONFIG["prompts"]["opening"]   # prompts.yaml


def _call(name: str, ftext: str, redo: str | None = None, why: list[str] | None = None) -> Opening:
    user = f"Statute: {name}\n\nThis week:\n{ftext}"
    if redo:
        user += (f"\n\nYour previous paragraph was:\n{redo}\n\nRewrite it to fix: " + "; ".join(why or ["too long"])
                 + ". " + llm.CONFIG["prompts"]["opening_redo"])
    return llm._parse(Opening, SYSTEM, user, effort="high", max_tokens=8000)


# ── checks ────────────────────────────────────────────────────────────────

MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December"]
MONTH_ABBR = {m[:3]: i + 1 for i, m in enumerate(MONTHS)} | {"Sept": 9}
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
ALLOWED_CAPS = set(MONTHS) | set(WEEKDAYS) | {
    "House", "Senate", "Congress", "Congressional", "Record", "Representative", "Representatives", "Senator",
    "Senators", "Rep", "Sen", "Del", "Delegate", "Mr", "Ms", "Mrs", "Republican", "Republicans", "Democrat",
    "Democrats", "Democratic", "Independent", "Committee", "Committees", "Subcommittee", "Act", "Acts", "Bill",
    "Jones", "Paperwork", "Reduction", "U", "S", "C", "USC", "United", "States", "Code", "Title", "Section",
    "Sections", "Chapter", "Speaker", "Floor", "Public", "Law", "Federal", "Office", "Management", "Budget", "OMB",
    "H", "R", "J", "Res", "Con", "Sept", "Jan", "Feb", "Mar", "Apr", "Jun", "Jul", "Aug", "Oct", "Nov", "Dec"}
SENTENCE_START_OK = {"a", "an", "the", "this", "that", "these", "those", "it", "its", "two", "three", "four",
                     "five", "six", "seven", "eight", "nine", "ten", "one", "both", "another", "on", "in", "at",
                     "for", "with", "no", "also", "separately", "meanwhile", "during", "by", "after", "before",
                     "earlier", "later", "last", "each", "neither", "of", "under", "as", "and", "but", "new",
                     "his", "her", "their", "there", "they", "he", "she", "all", "none", "only", "same", "from",
                     "if", "when", "while", "since", "until", "among", "other", "such", "most", "more",
                     # 2026-12-01: "Part of the bill would be exempt from the Paperwork Reduction Act." (H.R. 11157)
                     # was dropped for "Part"; ordinary words that start a sentence are not names
                     "part", "parts", "some", "several", "many", "any", "every", "under", "language",
                     "provisions", "sections", "together", "however", "instead"}
BILL_RE = re.compile(r"(?<![A-Za-z.])(H\.\s?R\.|H\.\s?Res\.|S\.\s?Res\.|H\.\s?J\.\s?Res\.|S\.\s?J\.\s?Res\.|"
                     r"H\.\s?Con\.\s?Res\.|S\.\s?Con\.\s?Res\.|S\.)\s?(\d+)")
NUM_WORDS = {w: i for i, w in enumerate(["zero", "one", "two", "three", "four", "five", "six", "seven", "eight",
                                         "nine", "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen",
                                         "sixteen", "seventeen", "eighteen", "nineteen", "twenty"])}
COUNT_RE = re.compile(r"\b(\d+|" + "|".join(NUM_WORDS) + r")\s+(?:(?:new|more|other|separate|floor|related|"
                      r"house|senate|tracked|recorded|earlier|additional)\s+)?"
                      r"(bills?|actions?|mentions?|amendments?|speeches|sections?|cosponsors?|co-sponsors?|"
                      r"members?|resolutions?|measures?|items?)\b", re.I)
VERB_STEMS = ("amend", "exempt", "repeal", "waive", "waiver", "prohibit", "eliminat", "expand", "restrict",
              "extend", "requir", "ban")
GENDERED = re.compile(r"\b(?:he|she|him|her|his|hers|himself|herself)\b", re.I)
HYPE = re.compile(r"\b(significant(?:ly)?|major|notabl[ey]|key|landmark|sweeping|historic|dramatic(?:ally)?|"
                  r"crucial|critical|important(?:ly)?|striking(?:ly)?|unprecedented|controversial|sweeping|"
                  r"game-?changer|momentum|signals?|poised)\b", re.I)
ADVICE = re.compile(r"\b(you|your|readers?|subscribers?|should|worth (?:watching|noting|following)|keep an eye|"
                    r"stay tuned|watch for|look out)\b", re.I)


UNNAMED_LOWER = re.compile(r"\bthe (department|agency|secretary|commission|bureau|administrator|director)\b(?! of\b)")
MAX_SENTENCES = 2   # the lead: one or two short sentences on the week's most consequential item
MAX_WORDS = 45
JARGON = re.compile(r"\b(?:section \d|title \d+|subchapter|subsection|u\.?\s?s\.?\s?c\b|united states code"
                    r"|in the nature of a substitute|suspension of the rules|ordered (?:to be )?reported"
                    r"|placed on (?:the )?\w+ (?:legislative )?calendar|calendar no|general orders|motion to)\b|§", re.I)


def _norm_bill(t: str, n: str) -> str:
    return re.sub(r"\s+", "", t) + " " + n


def _bill_texts(f: dict) -> dict[str, str]:
    """bill label -> all text the opening may quote for it (title, passage, note, actions)."""
    out: dict[str, list[str]] = {}
    groups = (f["new_bills_introduced_this_week"], f["actions_this_week"])
    for g in groups:
        for b in g:
            parts = [b.get("title", ""), b.get("passage_from_bill_text", ""), b.get("tracker_note", "")]
            parts += [a["text"] for a in b.get("actions", [])]
            out.setdefault(b["bill"], []).extend(parts)
    for s in f["congressional_record_this_week"]:
        for lbl in s.get("bills_mentioned", []):
            out.setdefault(lbl, []).extend([s.get("title", ""), s.get("passage_from_record", "")])
    return {k: " \n ".join(v) for k, v in out.items()}


def _allowed_counts(f: dict) -> set[int]:
    vals = {1} | {v for v in f["counts"].values() if isinstance(v, int)}
    for g in (f["new_bills_introduced_this_week"], f["actions_this_week"]):
        for b in g:
            if isinstance(b.get("cosponsors"), int):
                vals.add(b["cosponsors"])
            vals.add(len(b.get("actions", [])))
    for k in ("new_bills_introduced_this_week", "actions_this_week"):  # bills by label within a group
        labels = [b.get("how_it_touches_the_statute") for b in f[k]]
        vals |= {labels.count(x) for x in set(labels)}
    recs = f["congressional_record_this_week"]
    vals |= {sum(1 for s in recs if s.get("chamber") == c) for c in ("House", "Senate")}
    vals |= {sum(1 for s in recs if s.get("kind") == k) for k in {s.get("kind") for s in recs}}
    vals.add(len(f["new_bills_introduced_this_week"]) + len(f["actions_this_week"]))
    return vals


def _phrase_ok(phrase: str, ftext_norm: str) -> bool:
    phrase = re.sub(r"^(?:the|house|senate)\s+", "", phrase.strip(" ,"), flags=re.I)
    return llm.norm(phrase) in ftext_norm


# Periods that end an abbreviation, not a sentence: H.R. 7934, S. 69, Rep. Palmer, U.S. Code, No. 724.
_ABBREV = re.compile(r"\b(?:H\.\s?R|H\.\s?J\.\s?Res|S\.\s?J\.\s?Res|H\.\s?Res|S\.\s?Res|H\.\s?Con\.\s?Res|S\.\s?Con\.\s?Res"
                     r"|U\.\s?S\.\s?C|U\.\s?S|S|Rep|Reps|Sen|Sens|Del|Mr|Ms|Mrs|Dr|Jr|Sr|No|Nos|St|Gen|Lt|Col|Sec|Inc|Co|[A-Z])\.")


def count_sentences(t: str) -> list[str]:
    masked = _ABBREV.sub(lambda m: m.group(0).replace(".", "\x00"), t)
    return [x for x in re.split(r"(?<=[.?])\s+(?=[A-Z])", masked) if x.strip()]


def problems(text: str, f: dict, sources: list[Source] | None = None, week_start: dt.date | None = None) -> list[str]:
    """Every reason the paragraph can't be used; empty means it passes."""
    ftext = facts_text(f)
    fnorm = llm.norm(ftext)
    out = []
    t = text.strip()
    if not t:
        return ["empty"]
    if "!" in t:
        out.append("exclamation mark")
    sentences = count_sentences(t)
    if len(sentences) > MAX_SENTENCES or len(t.split()) > MAX_WORDS:
        out.append(f"too long ({len(sentences)} sentences, {len(t.split())} words)")
    if m := llm.META.search(t):
        out.append(f"meta prose: {m.group(0)!r}")
    if m := JARGON.search(t):
        out.append(f"jargon: {m.group(0)!r}")
    if m := UNNAMED.search(t):
        out.append(f"jargon: unnamed reference {m.group(0)!r}")
    # the same in lower case, when the paragraph never names it: "It would let the department use Social Security
    # numbers" (Nov 16 Privacy Act dry run; the bill is the military construction and VA spending bill)
    for m in UNNAMED_LOWER.finditer(t):
        if not re.search(rf"\b{m.group(1).capitalize()}\b", t):
            out.append(f"jargon: unnamed reference {m.group(0)!r}")
    short = re.sub(r" of \d{4}$", "", str(f.get("statute") or ""))
    if short and not re.search(re.escape(short), t, re.I):
        # the Nov 16 PRA example led with H.R. 7934's database and never said what it has to do with the Paperwork
        # Reduction Act (it borrows the act's definition of agency)
        out.append(f"statute not named: say how the bill touches the {short}")
    if m := GENDERED.search(re.sub(r'"[^"]*"|“[^”]*”', " ", t)):
        out.append(f"gendered pronoun: {m.group(0)} (name the member or say the sponsor)")
    if m := HYPE.search(t):
        out.append(f"hype word: {m.group(0)!r}")
    if m := ADVICE.search(t):
        out.append(f"advice or reader address: {m.group(0)!r}")
    if extra := llm.numbers(money.strip_rounded(t, ftext)) - llm.numbers(ftext):   # $316 million for $315,700,000
        out.append(f"numbers not in the facts: {sorted(extra)}")
    allowed = _allowed_counts(f)
    for m in COUNT_RE.finditer(t):
        v = m.group(1).lower()
        v = NUM_WORDS[v] if v in NUM_WORDS else int(v)
        if v not in allowed:
            out.append(f"count not computed by the code: {m.group(0)!r}")
    known = {_norm_bill(*m.groups()) for m in BILL_RE.finditer(ftext)}
    cited = {_norm_bill(*m.groups()) for m in BILL_RE.finditer(t)}
    if bad := cited - known:
        out.append(f"bills not in the facts: {sorted(bad)}")
    # dates: month + day (+ year) must be a date in the facts
    fdates = {sel._date(d) for d in re.findall(r"\d{4}-\d{2}-\d{2}", ftext)}
    for m in re.finditer(r"\b(" + "|".join(MONTHS) + r"|" + "|".join(MONTH_ABBR) + r")\.?\s+(\d{1,2})(?:st|nd|rd|th)?"
                         r"(?:,?\s+(\d{4}))?\b", t):
        mon = MONTHS.index(m.group(1)) + 1 if m.group(1) in MONTHS else MONTH_ABBR[m.group(1)]
        day, yr = int(m.group(2)), m.group(3)
        if not any(d and d.month == mon and d.day == day and (not yr or d.year == int(yr)) for d in fdates):
            out.append(f"date not in the facts: {m.group(0)!r}")
    if week_start is not None:
        lo, hi = sel.week_bounds(week_start)
        days = {d.strftime("%A") for d in fdates if d and lo - dt.timedelta(days=sel.LATE_LOOKBACK_DAYS) <= d <= hi}
        for w in WEEKDAYS:
            if re.search(rf"\b{w}\b", t) and w not in days:
                out.append(f"weekday not in the facts: {w}")
    # capitalised words: names, committees, places
    fwords = set(re.findall(r"[A-Za-z][A-Za-z'’]*", ftext))
    flower = {w.lower() for w in fwords}
    for s in sentences:
        toks = re.findall(r"[A-Za-z][A-Za-z'’]*", s)
        for i, w in enumerate(toks):
            w = re.sub(r"['’]s$", "", w)
            if not w[0].isupper() or w in fwords or w in ALLOWED_CAPS:
                continue
            if i == 0 and (w.lower() in SENTENCE_START_OK or w.lower() in flower):
                continue
            out.append(f"word not in the facts: {w!r}")
    # committee phrases must appear whole
    for m in re.finditer(r"Committee on ((?:[A-Z][\w'’-]*|and|the|of|,)(?:\s+(?:[A-Z][\w'’-]*|and|the|of|,))*)", t):
        ph = re.sub(r"(?:\s+(?:and|the|of|,))+$", "", "Committee on " + m.group(1))
        if not _phrase_ok(ph, fnorm):
            out.append(f"committee not in the facts: {ph!r}")
    for m in re.finditer(r"((?:[A-Z][\w'’-]*(?:\s+(?:and|of|the|,))*\s+)+)Committee\b", t):
        ph = m.group(1).strip()
        if ph.split()[0] in ("The", "A", "House", "Senate") and len(ph.split()) == 1:
            continue
        if not _phrase_ok(ph, fnorm):
            out.append(f"committee not in the facts: {ph + ' Committee'!r}")
    # verbs for what a bill does must appear in the facts
    for stem in VERB_STEMS:
        if re.search(rf"\b{stem}", t, re.I) and not re.search(rf"\b{stem}", ftext, re.I):
            out.append(f"verb not supported by the facts: {stem}")
    # sources: each mentioned bill needs a real quote from its own text
    if sources is not None:
        texts = {_norm_bill(*m.groups()): v for k, v in _bill_texts(f).items() if (m := BILL_RE.fullmatch(k))}
        good = set()
        for src in sources:
            m = BILL_RE.fullmatch(src.bill.strip())
            key = _norm_bill(*m.groups()) if m else None
            if key is None or key not in texts:
                out.append(f"source for an unknown bill: {src.bill!r}")
            elif not llm.quote_in(src.quote, texts[key], min_len=12):
                out.append(f"source quote not in {src.bill}'s text: {src.quote!r}")
            elif joins_clauses(src.quote):
                out.append(f"source quote joins separate clauses of {src.bill}: {src.quote!r}")
            else:
                good.add(key)
        if missing := cited - good:
            out.append(f"bills mentioned without a checked source: {sorted(missing)}")
    return out


# ── members: who they are, added by code ──────────────────────────────────

_SPEAKER = re.compile(r"^(?:(?:Rep|Sen|Mr|Ms|Mrs)\.\s+)?([^,(]+?)(?:,\s*([^(]+?))?\s*\(([A-Z]{1,2})-([A-Z]{2})\)$")
_TITLED = re.compile(r"\b(?:Rep|Sen|Del|Mr|Ms|Mrs)\.\s+((?:[A-Z][\w.'’-]*\s+){0,3}[A-Z][\w'’-]+)"
                     r"|\b(?:Senator|Representative|Delegate|Congressman|Congresswoman)\s+((?:[A-Z][\w.'’-]*\s+){0,3}[A-Z][\w'’-]+)")


_PARTY_WORDS = re.compile(r"\b(?:Republicans?|Democrats?|Democratic|Independent)\b|\([RDI]-[A-Z]{2}\)")


def members(f) -> dict[str, str]:
    """{surname: "R-AL"} for every sponsor and Record speaker in the facts, from Congress.gov's own listing
    ("Rep. Palmer, Gary J. [R-AL-6]") or the tracker's speaker tag ("Cassidy, Bill (R-LA)")."""
    out = {}
    def walk(o):
        if isinstance(o, dict):
            sp = o.get("sponsor")
            if isinstance(sp, dict) and (p := render.parse_member(sp.get("as_listed"))):
                out[p["surname"].split()[-1]] = f"{p['party']}-{p['state']}"
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                if isinstance(v, str) and (m := _SPEAKER.match(v.strip())):
                    out[m.group(1).strip().split()[-1]] = f"{m.group(3)}-{m.group(4)}"
                else:
                    walk(v)
    walk(f)
    return out


def _unquoted_spans(t: str) -> list[tuple[int, int]]:
    spans, last = [], 0
    for m in re.finditer(r'"[^"]*"|“[^”]*”', t):
        spans.append((last, m.start()))
        last = m.end()
    return spans + [(last, len(t))]


def member_problems(t: str, known: dict[str, str]) -> list[str]:
    """A titled member the data has no party and state for can't be labeled, so can't be named."""
    out = []
    for a, b in _unquoted_spans(t):
        for m in _TITLED.finditer(t[a:b]):
            words = [re.sub(r"['’]s$", "", w) for w in (m.group(1) or m.group(2)).split()]
            if not any(w in known for w in words):
                out.append(f"member without a party and state in the data: {m.group(0)!r} (leave them out)")
        if mm := _PARTY_WORDS.search(t[a:b]):
            out.append(f"party written out ({mm.group(0)!r}); code adds (R-AL) after the name")
    return out


def label_members(t: str, known: dict[str, str]) -> str:
    """After the first unquoted mention of each member, add "(R-AL)": party and state from Congress.gov."""
    for surname, tag in known.items():
        for a, b in _unquoted_spans(t):
            m = re.search(rf"\b{re.escape(surname)}\b(?:['’]s\b)?", t[a:b])
            if m:
                end = a + m.end()
                if not re.match(r"\s*\(", t[end:]):
                    if m.group(0).endswith(("'s", "’s")):      # "Schmitt's bill" -> "Schmitt (R-MO)'s" reads badly
                        end = a + m.start() + len(surname)
                    t = t[:end] + f" ({tag})" + t[end:]
                break
    return t


def write(name: str, start: dt.date, wk: dict, core: dict, llmcheck=None) -> dict:
    """{"status": kept|dropped|error, "text", "problems", "facts"}. A failure means no opening; only the spending
    limit (llm.CapReached) raises. llmcheck: the run's topic_mail.LLMCheck; a call that fails (the paragraph or its
    rewrite) is recorded there and holds a send. A paragraph the checks turn down is not a failure."""
    f = facts(name, start, wk, core)
    if not has_week_items(wk, start):
        return {"status": "skipped", "text": None, "problems": ["nothing dated in the week: no lead"], "facts": f}
    try:
        o = _call(name, facts_text(f))
    except llm.CapReached:   # the spending limit stops the run (run.main); never an email without its opening
        raise
    except Exception as exc:  # noqa: BLE001 - no opening in the draft; llmcheck holds a send
        if llmcheck is not None:
            llmcheck.failed("opening", exc)
        return {"status": "error", "text": None, "problems": [f"{type(exc).__name__}: {exc}"], "facts": f}
    if llmcheck is not None:
        llmcheck.ok()
    known = members(f)
    text = " ".join(o.paragraph.split())
    p = problems(text, f, o.sources, start) + member_problems(text, known)
    # fixable wording problems: ask once for a rewrite naming them, check it again (2026-12-01: "word not in the facts"
    # added; the Nov 23 PRA opening was dropped over a sentence-initial "Part" and the email went without one)
    if p and all(x.startswith(("too long", "jargon", "member without", "party written", "statute not named",
                               "word not in the facts")) for x in p):
        try:
            o = _call(name, facts_text(f), redo=text, why=p)
            if llmcheck is not None:
                llmcheck.ok()
            text = " ".join(o.paragraph.split())
            p = problems(text, f, o.sources, start) + member_problems(text, known)
        except llm.CapReached:
            raise
        except Exception as exc:  # noqa: BLE001 - no opening in the draft; llmcheck holds a send
            p = p + [f"shorter rewrite failed: {type(exc).__name__}: {exc}"]
            if llmcheck is not None:
                llmcheck.failed("opening rewrite", exc)
    if not p:
        text = label_members(text, known)
    return {"status": "kept" if not p else "dropped", "text": text, "problems": p, "facts": f,
            "sources": [s.model_dump() for s in o.sources]}
