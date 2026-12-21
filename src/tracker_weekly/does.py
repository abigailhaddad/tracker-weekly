"""One plain sentence per bill saying what it does on the statute, written by Claude and checked in code.

Claude gets each bill's title and the passage the tracker stored from its text (plus the tracker's note, if
any) and writes one sentence (prompts.yaml, `what_it_does`). A sentence is used only if every check passes:
- one sentence of at most MAX_WORDS words, no exclamation mark;
- every number in it is in the bill's title, passage or note;
- every capitalised word (names, places, agencies) is in them too, apart from a short list of ordinary words;
- verbs for what a bill does (amend, exempt, repeal, waive) appear in the passage;
- it comes with a quote found word for word in the passage or note;
- it is not the title restated, and has no section numbers or legal jargon;
- no prose about its inputs, no advice, no hype words, no he or she.
- no bare "the Commission" or "the Secretary" (UNNAMED); when the passage relies on one, the bill's own definition
  is looked up in its text on GovInfo and given to Claude;
A bill with no stored passage or note gets NO_TEXT and no model call. A sentence that fails is asked for
once more with the problems listed; one that failed only on length both times gets a third ask for SHORTEN_TO words;
if it still fails, the bill is shown without one (and the run log says why).
"""
from __future__ import annotations

import re

from pydantic import BaseModel

from . import llm
from . import money
from . import opening

MAX_WORDS = 25
SHORTEN_TO = 18      # what a sentence that was only too long is asked for the third time: well under MAX_WORDS
TOO_LONG = "too long"
NO_TEXT = llm.CONFIG["text"]["no_text"]   # prompts.yaml
STOP = {"a", "an", "the", "of", "and", "or", "to", "for", "in", "on", "act", "bill", "this", "that", "with", "by", "from",
        "its", "it", "as", "at", "be", "is", "are", "would"}
JARGON = re.compile(r"\b(?:section|sec\.|subsection|paragraph|subparagraph|clause|subchapter|chapter \d|title \d+"
                    r"|u\.?\s?s\.?\s?c\b|united states code|in the nature of a substitute|hereby|thereof|pursuant)\b|§", re.I)
# "the Commission", "the Secretary": which one? A bare reference is refused; the bill's own definition, when the
# passage relies on one, is looked up in the bill text on GovInfo and given to Claude (defined_in_bill_text).
UNNAMED = opening.UNNAMED
DEFINED = re.compile(r"[Tt]he term [`'\"“‘]+([A-Z][\w ]+?)[`'\"”’]+ means (the [^.;]+)")
OK_CAPS = {"House", "Senate", "Congress", "Federal", "U.S.", "United", "States", "American", "Americans", "President"}


class Does(BaseModel):
    bill: str     # as given, e.g. "H.R. 10971"
    does: str
    quote: str


class DoesList(BaseModel):
    bills: list[Does]


def bill_text(b: dict) -> str:
    """The bill's text from GovInfo (the package its govinfo_url names), or "" if it can't be had."""
    import urllib.request
    m = re.search(r"/(BILLS-[\w]+)$", str(b.get("govinfo_url") or ""))
    if not m:
        return ""
    u = f"https://www.govinfo.gov/content/pkg/{m.group(1)}/html/{m.group(1)}.htm"
    try:
        req = urllib.request.Request(u, headers={"User-Agent": "tracker-weekly"})
        return urllib.request.urlopen(req, timeout=20).read().decode("utf-8", "replace")
    except Exception:  # noqa: BLE001 - no definition then; the check still refuses a bare "the Commission"
        return ""


def definitions(b: dict, passage: str, fetch=bill_text) -> dict[str, str]:
    """{"Commission": "the Federal Communications Commission"} for each bare reference in the passage that the
    bill's text defines ("The term ``Commission'' means the Federal Communications Commission.")."""
    terms = set(UNNAMED.findall(passage))
    if not terms:
        return {}
    text = " ".join(fetch(b).split())
    out = {}
    for term, meaning in DEFINED.findall(text):
        if term in terms and term not in out:
            out[term] = meaning.strip()
    return out


def source(b: dict, fetch=bill_text) -> dict:
    """What Claude sees for one bill, and what its sentence is checked against."""
    s = {k: v for k, v in {"bill": opening.short_label(b["key"], b), "title": opening.clean(b.get("title")) or None,
                           "passage_from_bill_text": opening.clean(b.get("passage") or b.get("excerpt")) or None,
                           "tracker_note": opening.clean(b.get("note")) or None}.items() if v}
    d = definitions(b, " ".join([s.get("passage_from_bill_text", ""), s.get("tracker_note", "")]), fetch)
    if d:
        s["defined_in_bill_text"] = d
    return s


def _content(words: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9']+", words.lower()) if w not in STOP]


def problems(text: str, src: dict, quote: str, statute: str) -> list[str]:
    t = " ".join(text.split())
    if not t:
        return ["empty"]
    out = []
    body = " \n ".join([src.get(k, "") for k in ("title", "passage_from_bill_text", "tracker_note")]
                       + list((src.get("defined_in_bill_text") or {}).values()))
    passage = " \n ".join(src.get(k, "") for k in ("passage_from_bill_text", "tracker_note"))
    if "!" in t:
        out.append("exclamation mark")
    if len(opening.count_sentences(t)) != 1:
        out.append("not one sentence")
    if len(t.split()) > MAX_WORDS:
        out.append(f"{TOO_LONG} ({len(t.split())} words)")
    if extra := llm.numbers(money.strip_rounded(t, body)) - llm.numbers(body):   # $316 million for $315,700,000
        out.append(f"numbers not in the bill's text: {sorted(extra)}")
    words = set(re.findall(r"[A-Za-z][A-Za-z'’.]*", body)) | set(re.findall(r"[A-Za-z][A-Za-z'’]*", body))
    allowed = OK_CAPS | set(statute.split()) | opening.ALLOWED_CAPS
    for i, w in enumerate(re.findall(r"[A-Za-z][A-Za-z'’.]*[A-Za-z]|[A-Z]", t)):
        w = re.sub(r"['’]s$", "", w)
        if i == 0 or not w[0].isupper() or w in words or w.rstrip(".") in words or w in allowed:
            continue
        out.append(f"word not in the bill's text: {w!r}")
    for stem in opening.VERB_STEMS:
        if re.search(rf"\b{stem}", t, re.I) and not re.search(rf"\b{stem}", passage, re.I):
            out.append(f"verb not supported by the passage: {stem}")
    if not llm.quote_in(quote, passage, min_len=12):
        out.append(f"quote not in the passage: {quote!r}")
    elif opening.joins_clauses(quote):
        out.append(f"quote joins separate clauses: {quote!r} (quote one clause, the one that names the statute)")
    title = src.get("title", "")
    if title:
        tw, sw = set(_content(title)), _content(t)
        if llm.norm(title) in llm.norm(t) or (sw and sum(w in tw for w in sw) / len(sw) >= 0.6):
            out.append("restates the title")
    if m := UNNAMED.search(t):
        out.append(f"unnamed reference: {m.group(0)!r} (name it, or say which kind, e.g. 'a federal commission')")
    if m := JARGON.search(t):
        out.append(f"jargon: {m.group(0)!r}")
    if m := llm.META.search(t):
        out.append(f"meta prose: {m.group(0)!r}")
    if m := opening.GENDERED.search(t):
        out.append(f"gendered pronoun: {m.group(0)}")
    if m := opening.HYPE.search(t):
        out.append(f"hype word: {m.group(0)!r}")
    if m := opening.ADVICE.search(t):
        out.append(f"advice or reader address: {m.group(0)!r}")
    return out


def _ask(statute: str, srcs: list[dict], redo: dict[str, tuple[str, list[str]]] | None = None) -> dict[str, Does]:
    import json
    user = f"Statute: {statute}\n\nBills:\n" + json.dumps(srcs, indent=1, ensure_ascii=False)
    if redo:
        user += "\n\nYour previous sentences failed these checks; write each again, same rules:\n" + "\n".join(
            f"- {k}: {old!r}: {'; '.join(p)}" for k, (old, p) in redo.items())
    r = llm._parse(DoesList, llm.CONFIG["prompts"]["what_it_does"].format(max_words=MAX_WORDS), user,
                   effort="medium", max_tokens=4000)
    return {d.bill.strip(): d for d in r.bills}


def write(statute: str, bills: list[dict], fetch=bill_text, llmcheck=None) -> dict:
    """{"lines": {bill key: sentence}, "problems": {bill key: [...]}}. Bills without text get NO_TEXT; bills
    whose sentence fails twice are left out of "lines". Only the spending limit (llm.CapReached) raises.
    llmcheck: the run's topic_mail.LLMCheck (rule of 2026-12-05). A call that fails (llm.failed) holds a send. A bill
    with no sentence returned on either try is llm.refused: it counts toward the item share (the caller, run.build,
    counts the items) and goes out without a sentence. A sentence the checks turn down twice is not a failure."""
    lines, probs = {}, {}
    srcs = {}
    for b in bills:
        s = source(b, fetch)
        if "passage_from_bill_text" in s or "tracker_note" in s:
            srcs[b["key"]] = s
        else:
            lines[b["key"]] = NO_TEXT
    if not srcs:
        return {"lines": lines, "problems": probs}
    todo, redo = dict(srcs), None
    raised = False
    for attempt in range(3):
        asked = todo
        if attempt == 2:
            # a third ask only for sentences whose one problem, both times, was length (privacy, Dec 7 week: H.R.
            # 9237 went out with no sentence over "too long (26 words)"), told to aim well under the limit; the
            # answer gets every check again
            asked = {k: s for k, s in todo.items() if probs.get(k) and all(x.startswith(TOO_LONG) for x in probs[k])}
            if not asked:
                break
            redo = {s["bill"]: (redo[s["bill"]][0], [f"{TOO_LONG} ({len(redo[s['bill']][0].split())} words): write it "
                                                      f"in {SHORTEN_TO} words or fewer"]) for s in asked.values()}
        try:
            got = _ask(statute, list(asked.values()), redo)
        except llm.CapReached:   # the spending limit stops the run (run.main)
            raise
        except Exception as exc:  # noqa: BLE001 - those bills go without a sentence (drafts); llmcheck holds a send
            for k in asked:
                probs[k] = [f"{type(exc).__name__}: {exc}"]
            if llmcheck is not None:
                llmcheck.failed(f"what it does, {len(asked)} bill(s)", exc)
            raised = True
            break
        if llmcheck is not None:
            llmcheck.ok()
        redo, nxt = {}, {}
        for k, s in asked.items():
            d = got.get(s["bill"])
            if d is None:
                p, txt = ["no sentence returned"], ""
            else:
                txt = " ".join(d.does.split())
                p = problems(txt, s, d.quote, statute)
            if p:
                probs[k] = p
                redo[s["bill"]] = (txt, p)
                nxt[k] = s
            else:
                lines[k] = txt
                probs.pop(k, None)
        todo = {**{k: s for k, s in todo.items() if k not in asked}, **nxt}   # bills not asked this time stay as they were
        if not todo:
            break
    if llmcheck is not None and not raised:
        for k in todo:
            if probs.get(k) == ["no sentence returned"]:     # asked twice, answered neither time
                llmcheck.refused(f"what it does {k}", "no sentence returned, after asking again")
    return {"lines": lines, "problems": probs}
