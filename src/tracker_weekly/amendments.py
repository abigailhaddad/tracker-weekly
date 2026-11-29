"""Amendment text printed in the Congressional Record ("Text of amendments", "Text of Senate Amendment 6881").

Generic amendment text is not in the email. The exception (Abigail, 2026-11-28): an amendment whose own text does
something to the statute gets a normal entry, whatever its date (an amendment arriving late included), naming the
bill it amends and with a plain sentence on what it does (does.py, the same checks as for bills).

"Does something to the statute": one clause of the amendment's own text names the statute, as the tracker's
text_patterns for the issue match it ("chapter 35 of title 44", "section 55102 of title 46", "Jones Act"), and says
it shall not apply, is amended, repealed or waived, exempts from it, or acts notwithstanding it. Borrowing a
definition from the statute ("as defined in section 3502 of title 44") or naming a tracked bill does not count.

The text is read from GovInfo (the Record section's HTML). A section is split into its amendments at their headers
("SA 6881. Mr. BARRASSO ... proposed an amendment to the bill S. 3923 ..."); one amendment printed over two sections
is read as one. A section that can't be read is recorded, not shown.

Repeats (Abigail, 2026-11-29): an amendment is left out of the email when it qualifies only by repeating a bill's
exemption that this issue has already emailed (SA 6881 repeats S. 3923's Paperwork Reduction Act exemption): the
amendment amends bill B; an earlier sent edition of this issue listed B (posts/<slug>/<week>.md, its `bills` front
matter, posts.emailed_bills); and every passage that made the amendment qualify is, word for word (case, spacing and
punctuation aside), in B's passage as the tracker had it when that edition was sent. drop_repeats does this; what it
leaves out is recorded in the run's JSON (amendment_text.repeats) and the run log, not dropped silently.
"""
from __future__ import annotations

import html
import re

from congress_common import congress

GENERIC_TITLE = re.compile(r"^\s*(?:text of amendments|text of (?:senate|house) amendment(?: no\.)? ?\d+"
                           r"|amendments submitted(?: and proposed)?)\s*$", re.I)
HEADER = re.compile(r"\b(SA|HA) (\d{1,5})\. ")
AMENDS_BILL = re.compile(r"to the (?:bill|joint resolution|concurrent resolution|resolution) "
                         r"((?:H\.\s?R\.|S\.|H\.\s?Res\.|S\.\s?Res\.|H\.\s?J\.\s?Res\.|S\.\s?J\.\s?Res\.|"
                         r"H\.\s?Con\.\s?Res\.|S\.\s?Con\.\s?Res\.)\s?\d+)")
DOES = re.compile(r"shall not apply|does not apply|shall not be subject|is not subject|not be subject to"
                  r"|(?:is|are) (?:hereby )?amended|(?:is|are) (?:hereby )?repealed|waive|exempt|notwithstanding", re.I)
DEFINED = re.compile(r"\((?:as )?defined in [^)]*\)|(?:as defined|within the meaning of|has the meaning given (?:such term|that term|the term)? ?in) "
                     r"[^,;()]*?(?:United States Code|Code)\b", re.I)
# Clauses, not sentences: amendment text runs many provisions together ("... chapter 35 of title 44, United States
# Code.''; and (xi) by adding ... Notwithstanding subparagraph (A) ..."), so the statute and what is done to it must
# be in the same clause: split at sentence ends, semicolons, "--" and the `` '' quote marks.
SENTENCE = re.compile(r"(?<=[a-z0-9\)'])\.\s+(?=[A-Z(`])|;|--|``|''")
CHAMBER = {"SA": "Senate", "HA": "House"}
# Neighbours the tracker's patterns also match: subchapters II and III of chapter 35 of title 44 are information
# security (FISMA) and confidential statistics, not the Paperwork Reduction Act (its subchapter I).
NEIGHBOURS = re.compile(r"subchapters? (?:II|III)(?: and (?:II|III))? of chapter 35 of title 44", re.I)


def is_amendment_text(s: dict) -> bool:
    return bool(GENERIC_TITLE.match(s.get("title") or ""))


def content_url(s: dict) -> str:
    gid = s["granule_id"]
    pkg = re.match(r"(CREC-\d{4}-\d{2}-\d{2})", gid).group(1)
    return f"https://www.govinfo.gov/content/pkg/{pkg}/html/{gid}.htm"


def fetch(s: dict) -> str:
    import urllib.request
    req = urllib.request.Request(content_url(s), headers={"User-Agent": "tracker-weekly"})
    raw = urllib.request.urlopen(req, timeout=60).read().decode("utf-8", "replace")
    return " ".join(html.unescape(re.sub(r"(?s)<[^>]+>", " ", raw)).split())


def split(text: str) -> list[dict]:
    """[{chamber, number, bill (label or None), text}] for each amendment printed in a Record section."""
    marks = list(HEADER.finditer(text))
    out = []
    for i, m in enumerate(marks):
        body = text[m.start(): marks[i + 1].start() if i + 1 < len(marks) else len(text)]
        b = AMENDS_BILL.search(body[:1500])
        label = re.sub(r"\.(\d)", r". \1", re.sub(r"\s+", "", b.group(1))) if b else None   # "S. 3923", "H.R. 2347"
        out.append({"chamber": CHAMBER[m.group(1)], "number": int(m.group(2)), "bill": label, "text": body})
    return out


def passages(text: str, pats: list[re.Pattern]) -> list[str]:
    """The sentences of an amendment's text that do something to the statute (see the module docstring)."""
    out = []
    for sent in SENTENCE.split(text):
        bare = NEIGHBOURS.sub(" ", DEFINED.sub(" ", sent))
        if any(p.search(bare) for p in pats) and DOES.search(bare):
            out.append(sent.strip())
    return list(dict.fromkeys(out))


def bill_key(label: str | None, date: str) -> str | None:
    if not label:
        return None
    m = congress.LEGIS.match(label)
    t = congress.LEGIS_TYPE.get(re.sub(r"\s+", "", m.group(1))) if m else None
    if not t:
        return None
    import datetime as dt
    return congress.bill_key(congress.congress_for(dt.date.fromisoformat(str(date)[:10])), t, m.group(2))


def classify(sections: list[dict], pats: list[re.Pattern], read=None) -> dict:
    """{"qualifying": [entry], "generic": [...], "unreadable": [...]} for the amendment-text sections given.
    An entry: {key, chamber, number, bill, bill_key, date, url, granule_id, passage}."""
    read = read or fetch                                # looked up now, so tests can replace it
    found, unreadable, where = {}, [], {}
    for s in sorted(sections, key=lambda s: (s.get("date") or "", s.get("granule_id") or "")):
        try:
            text = read(s)
        except Exception as exc:  # noqa: BLE001 - recorded; the section is not shown
            unreadable.append({"granule_id": s.get("granule_id"), "title": s.get("title"), "error": type(exc).__name__})
            continue
        for a in split(text):
            k = (a["chamber"], a["number"])
            if k in found:
                found[k]["text"] += " " + a["text"][len(HEADER.match(a["text"]).group(0)):] if HEADER.match(a["text"]) else ""
                found[k]["bill"] = found[k]["bill"] or a["bill"]
            else:
                found[k] = dict(a)
            # the section titled with this amendment's number is its own page; otherwise the first one seen
            own = re.search(rf"amendment(?: no\.)? ?{a['number']}\b", s.get("title") or "", re.I)
            if own or k not in where:
                where[k] = s
    qualifying, generic = [], []
    for k, a in found.items():
        s = where[k]
        ps = passages(a["text"], pats)
        row = {"key": f"{'S' if a['chamber'] == 'Senate' else 'H'}. Amdt. {a['number']}", "chamber": a["chamber"],
               "number": a["number"], "bill": a["bill"], "bill_key": bill_key(a["bill"], s.get("date")),
               "date": s.get("date"), "url": s.get("url"), "granule_id": s.get("granule_id")}
        if ps:
            qualifying.append(row | {"passage": " ".join(ps)[:1500], "passages": ps})
        else:
            generic.append(row)
    qualifying.sort(key=lambda r: (r["date"] or "", r["number"]))
    generic.sort(key=lambda r: (r["date"] or "", r["number"]))
    return {"qualifying": qualifying, "generic": generic, "unreadable": unreadable}


def _words(t: str | None) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", (t or "").lower()))


def repeats(e: dict, bill_passage: str | None) -> bool:
    """Every passage that made amendment e qualify is in the bill's passage (case, spacing, punctuation aside)."""
    have = _words(bill_passage)
    return bool(have) and bool(e.get("passages")) and all(_words(p) in have for p in e["passages"])


def drop_repeats(entries: list[dict], emailed: dict[str, list[dict]], passage_at) -> tuple[list[dict], list[dict]]:
    """(kept, left out). emailed: posts.emailed_bills (bill key -> earlier sent editions listing it, newest first);
    passage_at(bill key, sent_at) -> the bill's passage in the tracker's data at that moment (None if not there).
    An edition whose data can't be read doesn't count, so the amendment stays in."""
    kept, out = [], []
    for e in entries:
        why = None
        for ed in emailed.get(e.get("bill_key") or "", []):
            try:
                p = passage_at(e["bill_key"], ed["sent_at"])
            except Exception as exc:  # noqa: BLE001 - not checked, so not left out; the run log says why
                e = e | {"repeat_check_failed": f"{ed['week']}: {type(exc).__name__}: {exc}"}
                continue
            if repeats(e, p):
                why = {"repeats_bill": e["bill_key"], "emailed_week": ed["week"], "emailed_at": ed["sent_at"],
                       "post": ed["post"], "bill_passage": p}
                break
        if why:
            out.append(e | why)
        else:
            kept.append(e)
    return kept, out


def as_bill(e: dict) -> dict:
    """An amendment in the shape does.write takes, so its sentence goes through the same checks as a bill's."""
    title = f"{e['chamber']} Amendment {e['number']}" + (f" to {e['bill']}" if e.get("bill") else "")
    return {"key": e["key"], "title": title, "excerpt": e["passage"], "note": None, "govinfo_url": None}
