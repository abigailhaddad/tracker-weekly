"""A short written opening for one issue's weekly email, checked in code before it is used.

The code gathers the week's items (the same ones the lists below it show) into a facts document:
each bill's number, title, sponsor, cosponsor count, the tracker's label for how it touches the
statute, the US Code sections and the passage the tracker stored from the bill text, and its actions;
each Congressional Record section's title, chamber, speakers and stored passage. Claude writes two
to four sentences from that and nothing else.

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
- no prose about its inputs ("the facts provided"), no advice, no hype words, no exclamation marks.
"""
from __future__ import annotations

import datetime as dt
import json
import re

from pydantic import BaseModel

from . import llm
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
    m = re.match(r"(Rep|Sen|Del|Resident Commissioner)\.?\s+([^,\[]+),\s*([^\[]+?)\s*\[", name)
    if m:
        out["name"] = f"{m.group(1)}. {m.group(3).strip()} {m.group(2).strip()}"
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
         "passage_from_bill_text": clean(b.get("excerpt")) or None,
         "tracker_note": clean(b.get("note")) or None,
         "actions": [{"date": human_date(a.get("date")), "text": clean(a.get("text")),
                      **({"committees": a["committees"]} if a.get("committees") else {})} for a in item["actions"]]}
    return {k: v for k, v in f.items() if v not in (None, [], "")}


def floor_fact(s: dict, bills: dict) -> dict:
    kind = ("a member's remarks" if s.get("mention_kind") == "speech"
            else "text printed in the Record, not a member's remarks")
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


def counts(wk: dict) -> dict:
    n = lambda items: sum(len(x["actions"]) for x in items)  # noqa: E731
    return {"new_bills_found": len(wk["new_bills"]), "bills_with_actions_this_week": len(wk["actions"]),
            "actions_this_week": n(wk["actions"]), "record_sections_this_week": len(wk["floor"]),
            "found_late_bills_with_actions": len(wk["late_actions"]), "found_late_actions": n(wk["late_actions"]),
            "found_late_record_sections": len(wk["late_floor"])}


def facts(name: str, start: dt.date, wk: dict, core: dict) -> dict:
    """Everything the opening may draw on, as one JSON-able dict. Built from the same `wk` the lists use."""
    end = start + dt.timedelta(days=6)
    bills = {b["key"]: b for b in core.get("bills") or []}
    out = {"statute": name,
           "week": {"from": human_date(start), "through": human_date(end)},
           "counts": counts(wk),
           "new_bills_found_this_week": [bill_fact(x) for x in wk["new_bills"]],
           "actions_this_week": [bill_fact(x) for x in wk["actions"]],
           "congressional_record_this_week": [floor_fact(s, bills) for s in wk["floor"]],
           "found_this_week_but_dated_earlier": {
               "actions": [bill_fact(x) for x in wk["late_actions"]],
               "congressional_record": [floor_fact(s, bills) for s in wk["late_floor"]]}}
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


SYSTEM = """You write the opening paragraph of a weekly email for people who follow one federal statute
(the Jones Act, or the Paperwork Reduction Act) in Congress: advocates, lawyers, reporters, staff.
Below the paragraph the email lists every bill, action and Congressional Record section of the week.

Write two to four plain sentences that say what happened this week and why it matters to someone who
follows the statute. Lead with the most consequential event: a bill passing a chamber or becoming law,
a floor vote, a committee markup or report, then new bills, then referrals. Good openings name the bill,
its sponsor, the committee it went to, and say concretely what it does to the statute, for example
"A House bill would exempt certain floating dry docks in Ingleside, Texas, from the coastwise rules"
or "H.R. 7934 passed the House by voice vote on November 18."

Rules:
- Use only what the input says. Every number, date, bill number, member name and committee you write
  must appear in it, written the same way. Write dates as "November 18" and bills as "H.R. 7934".
- Describe what a bill does only from its title, passage_from_bill_text, tracker_note or actions. If they
  don't say what it does, name it by its title and say only what happened to it. how_it_touches_the_statute
  tells you whether it amends, exempts from, or only cites the statute; never say a bill amends or exempts
  when it is "references".
- Items under found_this_week_but_dated_earlier happened before this week; mention them only if they
  matter more than this week's items, and give their dates. Many Record sections are amendment texts
  printed in the Record; don't describe those as debate or speeches.
- Don't mention the tracker, its labels, the input, or what the input lacks. Don't count things unless
  the count is in "counts" or a cosponsor count.
- No adjectives of judgment (significant, major, notable, key, landmark, sweeping), no advice to the
  reader, no exclamation marks, no closing summary, no Markdown. Name only members who are a bill's sponsor or a Record speaker in the facts, as "Rep. Gary J. Palmer" or
  "Sen. Eric Schmitt"; don't name anyone else (not the member who reported a bill, for example), and don't
  write their party or state: code adds "(R-AL)" after the first mention. Never use he, she, his or her for a member;
  repeat the name or say "the sponsor".

sources: for each bill you mention, give its bill number exactly as in the input and a short quote
(at least four words) copied character for character from that bill's title, passage_from_bill_text,
tracker_note or one of its action texts, that your sentence about it rests on."""


def _call(name: str, ftext: str, redo: str | None = None, why: list[str] | None = None) -> Opening:
    user = f"Statute: {name}\n\nThis week:\n{ftext}"
    if redo:
        user += (f"\n\nYour previous paragraph was:\n{redo}\n\nRewrite it to fix: " + "; ".join(why or ["too long"])
                 + ". At most 5 sentences and 150 words, keeping only what matters most. Same rules.")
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
                     "if", "when", "while", "since", "until", "among", "other", "such", "most", "more"}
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


def _norm_bill(t: str, n: str) -> str:
    return re.sub(r"\s+", "", t) + " " + n


def _bill_texts(f: dict) -> dict[str, str]:
    """bill label -> all text the opening may quote for it (title, passage, note, actions)."""
    out: dict[str, list[str]] = {}
    groups = (f["new_bills_found_this_week"], f["actions_this_week"], f["found_this_week_but_dated_earlier"]["actions"])
    for g in groups:
        for b in g:
            parts = [b.get("title", ""), b.get("passage_from_bill_text", ""), b.get("tracker_note", "")]
            parts += [a["text"] for a in b.get("actions", [])]
            out.setdefault(b["bill"], []).extend(parts)
    for s in f["congressional_record_this_week"] + f["found_this_week_but_dated_earlier"]["congressional_record"]:
        for lbl in s.get("bills_mentioned", []):
            out.setdefault(lbl, []).extend([s.get("title", ""), s.get("passage_from_record", "")])
    return {k: " \n ".join(v) for k, v in out.items()}


def _allowed_counts(f: dict) -> set[int]:
    vals = {1} | {v for v in f["counts"].values() if isinstance(v, int)}
    for g in (f["new_bills_found_this_week"], f["actions_this_week"], f["found_this_week_but_dated_earlier"]["actions"]):
        for b in g:
            if isinstance(b.get("cosponsors"), int):
                vals.add(b["cosponsors"])
            vals.add(len(b.get("actions", [])))
    for k in ("new_bills_found_this_week", "actions_this_week"):  # bills by label within a group
        labels = [b.get("how_it_touches_the_statute") for b in f[k]]
        vals |= {labels.count(x) for x in set(labels)}
    recs = f["congressional_record_this_week"]
    vals |= {sum(1 for s in recs if s.get("chamber") == c) for c in ("House", "Senate")}
    vals |= {sum(1 for s in recs if s.get("kind") == k) for k in {s.get("kind") for s in recs}}
    vals.add(len(f["new_bills_found_this_week"]) + len(f["actions_this_week"]))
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
    if len(sentences) > 5 or len(t.split()) > 150:
        out.append(f"too long ({len(sentences)} sentences, {len(t.split())} words)")
    if m := llm.META.search(t):
        out.append(f"meta prose: {m.group(0)!r}")
    if m := GENDERED.search(re.sub(r'"[^"]*"|“[^”]*”', " ", t)):
        out.append(f"gendered pronoun: {m.group(0)} (name the member or say the sponsor)")
    if m := HYPE.search(t):
        out.append(f"hype word: {m.group(0)!r}")
    if m := ADVICE.search(t):
        out.append(f"advice or reader address: {m.group(0)!r}")
    if extra := llm.numbers(t) - llm.numbers(ftext):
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
            else:
                good.add(key)
        if missing := cited - good:
            out.append(f"bills mentioned without a checked source: {sorted(missing)}")
    return out


# ── members: who they are, added by code ──────────────────────────────────

_AS_LISTED = re.compile(r"^(?:Rep|Sen|Del|Res\.\s*Comm)\.?\s+([^,\[]+?),\s*([^\[]+?)\s*\[([A-Z]{1,2})-([A-Z]{2})(?:-\d+)?\]")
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
            if isinstance(sp, dict) and (m := _AS_LISTED.match(str(sp.get("as_listed") or ""))):
                out[m.group(1).strip().split()[-1]] = f"{m.group(3)}-{m.group(4)}"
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


def write(name: str, start: dt.date, wk: dict, core: dict) -> dict:
    """{"status": kept|dropped|error, "text", "problems", "facts"}. Never raises: a failure means no opening."""
    f = facts(name, start, wk, core)
    try:
        o = _call(name, facts_text(f))
    except Exception as exc:  # noqa: BLE001 - any failure means the email goes without an opening
        return {"status": "error", "text": None, "problems": [f"{type(exc).__name__}: {exc}"], "facts": f}
    known = members(f)
    text = " ".join(o.paragraph.split())
    p = problems(text, f, o.sources, start) + member_problems(text, known)
    if p and all(x.startswith(("too long", "member without", "party written")) for x in p):   # only length: ask once for a shorter one, check it again
        try:
            o = _call(name, facts_text(f), redo=text, why=p)
            text = " ".join(o.paragraph.split())
            p = problems(text, f, o.sources, start) + member_problems(text, known)
        except Exception as exc:  # noqa: BLE001
            p = p + [f"shorter rewrite failed: {type(exc).__name__}: {exc}"]
    if not p:
        text = label_members(text, known)
    return {"status": "kept" if not p else "dropped", "text": text, "problems": p, "facts": f,
            "sources": [s.model_dump() for s in o.sources]}
