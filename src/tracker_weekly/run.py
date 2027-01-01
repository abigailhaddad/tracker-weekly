"""Build (and optionally send) one tracker issue's weekly email.

    tracker-weekly --issue jones_act --week 2026-11-16 --mode dry-run --out out/

--week is the Monday the week starts (default: the last full Monday-Sunday week). --as-of is the
moment whose published data to use (default: now); pass the Wednesday after the week (12:00 UTC, 7:00 am EST) to
see what the scheduled run would have seen. A week with nothing in it is quiet: no email is written or sent.

--mode dry-run (default) writes the email to --out and touches nothing else; with
--check-buttondown it also asks topic-mail to look up the topic's tag and any earlier send of
this edition (reads only, needs BUTTONDOWN_API_KEY). draft saves a checked Buttondown draft;
send sends. A send held back because the tracker data is stale, or the week's Congressional Record is not
complete on GovInfo or could not be checked (floor.py), still saves the draft, then exits 3 so the scheduled run
fails and says why.

The opening paragraph is written by Claude (opening.py) and needs ANTHROPIC_API_KEY. If the paragraph fails any
check, the email is built without it and the run log says why; that is the checks working, and the email still
sends. The facts given to Claude and the result are saved next to the email as <stem>.opening.json.

What holds a send (topic_mail.LLMCheck, one per run; the owner's rule of 2026-12-05): a missing ANTHROPIC_API_KEY, any
Claude call that still fails after its retries (the Record check, the opening, the 'what it does' sentences, the
subject line), a Record listing or day that can't be read or isn't on GovInfo yet (llm.source_down), or more than half
of the run's items failing one by one. The draft is saved (built without what failed) and the run exits HELD_EXIT (3).
One bill whose titles can't be read, one amendment text, one Record section or bill the model gave no answer for, does
not hold: it is left out as before and logged (llm_check.item_failures). The items counted are the week's Record
sections plus the bills listed with actions. A week that looks quiet is held the same way in a send (nothing drafted),
since a failed Record check can make a week look quiet. --no-llm (a test run) builds without any call and doesn't need
the key.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path

from congress_common import http as congress_http
from congress_common import subject as subject_line
import topic_mail
from topic_mail import HELD_EXIT, HeldSend, LLMCheck, posts

from . import amendments, coming, data, does, floor, llm, opening, renamed, render

congress_http.UA = {"User-Agent": "tracker-weekly (github.com/abigailhaddad/tracker-weekly)"}
from . import select as sel

# tracker slug: (Buttondown topic tag, name used in the email), from prompts.yaml (issues)
ISSUES = {slug: (v["tag"], v["name"]) for slug, v in llm.CONFIG["issues"].items()}
TEXT = llm.CONFIG["text"]
# the subject's one call (congress_common.subject: 400 Haiku output tokens) costs well under a cent; with less than this
# much of the run's spending limit left, the run has reached its limit (llm.CapReached)
SUBJECT_RESERVE_USD = 0.01
# exit code when the spending limit is reached: not 3 (a held send, which saves a draft), so the step and the run fail
CAP_EXIT = 4


def parse_as_of(s: str | None) -> dt.datetime:
    if not s:
        return dt.datetime.now(dt.timezone.utc)
    t = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


# A member's title with no name after it: the Nov 23 PRA dry run's subject "Rep. introduces RSI Safety Act, would exempt
# part from PRA" (subject.check passes it: "Rep." is the first word). Such an option is never used.
TITLE_WITHOUT_NAME = re.compile(r"\b(?:Rep|Reps|Sen|Sens|Del)\.?(?=\s+[a-z]|\s*[,;:]|\s*$)")


# The bill's chamber, from its number in the top item: the Nov 16 Privacy Act dry run's subject called H.R. 8469 a
# "Senate bill" (the Senate had moved to take it up).
_HOUSE_BILL = re.compile(r"\bH\.\s?(?:R|Res|J\.\s?Res|Con\.\s?Res)\.\s?\d")
_SENATE_BILL = re.compile(r"(?<![\w.])S\.\s?(?:(?:Res|J\.\s?Res|Con\.\s?Res)\.\s?)?\d")


def wrong_chamber(option: str, top: str) -> bool:
    """An option that calls the top item's bill a Senate bill when every bill it names is a House bill, or the other
    way round."""
    house, senate = bool(_HOUSE_BILL.search(top)), bool(_SENATE_BILL.search(top))
    return ((house and not senate and bool(re.search(r"\bSenate (?:bill|measure|resolution)", option, re.I)))
            or (senate and not house and bool(re.search(r"\bHouse (?:bill|measure|resolution)", option, re.I))))


def ask_subject(name: str, top: str, max_chars: int) -> tuple[list[str], float]:
    """congress_common.subject.ask, without options that give a member's title and no name, or the wrong chamber."""
    opts, usd = subject_line.ask(name, top, max_chars=max_chars)
    return [o for o in opts if not TITLE_WITHOUT_NAME.search(o) and not wrong_chamber(o, top)], usd


NEW_BILL = TEXT["subject_new_bill"]
_SUFFIX = {"Jr.", "Sr.", "II", "III", "IV"}
_YEAR = re.compile(r"\s+of\s+\d{4}$")


def lead_new_bill(top: str | None, facts: dict | None) -> dict | None:
    """The bill the opening leads with, when it is a bill introduced this week: of the bills in the opening's facts,
    the one whose number comes first in the opening, if it is one of the week's new bills and the opening's first
    sentence names it and says "introduced". Else None."""
    if not top or not facts:
        return None
    new = facts.get("new_bills_introduced_this_week") or []
    bills = new + (facts.get("actions_this_week") or [])
    first = subject_line.first_sentence(subject_line.norm(top))
    at = {}
    for b in bills:
        m = re.search(rf"(?<![\w.]){re.escape(b['bill'])}(?!\d)", top)
        if m:
            at.setdefault(b["bill"], (m.start(), b))
    if not at:
        return None
    label, (_, b) = min(at.items(), key=lambda kv: kv[1][0])
    if not any(x is b for x in new) or label not in first or not re.search(r"\bintroduced\b", first):
        return None
    return b


def _members(b: dict) -> list[str]:
    """'Rep. Josh Gottheimer' -> ['Rep. Josh Gottheimer', 'Rep. Gottheimer', 'Gottheimer']; [] without a sponsor."""
    name = " ".join(str((b.get("sponsor") or {}).get("name") or "").split())
    words = name.split()
    if len(words) < 2:
        return []
    last = words[-2] if words[-1] in _SUFFIX and len(words) > 2 else words[-1]
    return list(dict.fromkeys([name, f"{words[0]} {last}", last]))


def new_bill_subject(slug: str, top: str | None, facts: dict | None) -> tuple[str | None, list[dict]] | None:
    """The subject's written part for an opening that leads with a bill introduced this week (text.subject_new_bill),
    with no model call: (the first form that fits congress_common.subject.MAX_CHARS and passes its check against the
    opening, or None; the forms that fit but failed, with why). Forms in order, then the bill's name (title, title
    without its year, number), then the sponsor (full, title and surname, surname). None when the opening leads with
    something else."""
    b = lead_new_bill(top, facts)
    if b is None:
        return None
    title = " ".join(str(b.get("title") or "").split())
    names = list(dict.fromkeys(x for x in (title, _YEAR.sub("", title), b["bill"]) if x))
    label = b.get("how_it_touches_the_statute")
    forms = ([NEW_BILL["by_label"][label]] if label in NEW_BILL["by_label"] else []) + [NEW_BILL["plain"]]
    short = NEW_BILL["short"].get(slug) or ISSUES[slug][1]
    turned_down = []
    for form in forms:
        for bill in names:
            for member in _members(b):
                o = form.format(member=member, bill=bill, short=short)
                if len(o) > subject_line.MAX_CHARS:
                    continue
                problems = subject_line.check(o, top)
                # check() skips a subject's first word (sentence case), and the sponsor comes first here
                if not re.search(rf"(?<![\w-]){re.escape(member.split()[-1])}(?![\w-])", top):
                    problems.append(f"sponsor {member!r} not in the top item")
                if TITLE_WITHOUT_NAME.search(o) or wrong_chamber(o, top):
                    problems.append("member title without a name, or the wrong chamber")
                if not problems:
                    return o, turned_down
                turned_down.append({"value": o, "reason": "; ".join(problems)})
    return None, turned_down


def make_subject(name: str, slug: str, top: str | None, facts: dict | None, use_model: bool,
                 llmcheck=None) -> tuple[str, dict]:
    """(the subject, how it was written). An opening that leads with a bill introduced this week: fixed words
    (new_bill_subject), no model call. Otherwise, or when none of those passes: congress_common.subject.write (one cheap
    call, checked; its fallback is the opening's own words)."""
    nb = new_bill_subject(slug, top, facts)
    if nb is not None and nb[0]:
        written, turned_down = nb
        rec = {"top": subject_line.norm(top), "how": "new bill in the opening: fixed wording, no model call",
               "options": [written], "turned_down": turned_down, "usd": 0.0, "written": written}
        return subject_line.compose(name, written), rec
    subject, rec = subject_line.write(name, top, use_model=use_model, ask_fn=ask_subject, llm=llmcheck)
    if nb is not None:
        rec["new_bill_turned_down"] = nb[1]
    return subject, rec


def llm_available() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY", "").strip())


def make_opening(slug: str, name: str, start: dt.date, wk: dict, core: dict, use_llm: bool | None,
                 llmcheck=None) -> dict:
    """The opening paragraph and why it was or wasn't kept. use_llm None means: if the key is set."""
    if use_llm is None:
        use_llm = llm_available()
        if not use_llm:
            print(f"{slug}: ANTHROPIC_API_KEY is not set; building the email without the opening paragraph (a send is "
                  f"held)", file=sys.stderr)
    if not use_llm:
        return {"status": "skipped", "text": None, "problems": [], "facts": opening.facts(name, start, wk, core)}
    o = opening.write(name, start, wk, core, llmcheck=llmcheck)
    if o["status"] == "kept":
        print(f"{slug}: opening paragraph kept", file=sys.stderr)
    else:
        print(f"{slug}: opening paragraph left out ({o['status']}): {'; '.join(o['problems'])}", file=sys.stderr)
    return o


def make_does(slug: str, name: str, wk: dict, use_llm: bool | None, llmcheck=None) -> dict | None:
    """One checked plain sentence per bill (does.py), or None when the model is off."""
    if use_llm is None:
        use_llm = llm_available()
    if not use_llm:
        return None
    bills = [x["bill"] for x in wk["new_bills"] + wk["actions"] + wk["late_actions"]
             if not x["bill"].get("renamed")             # renamed since its stored text (renamed.py): no sentence
             and not render.only_cites(x["bill"])]       # one line, with no sentence
    bills += [amendments.as_bill(e) for e in wk.get("amendments", [])]
    r = does.write(name, bills, llmcheck=llmcheck)
    for k, p in r["problems"].items():
        print(f"{slug}: no 'what it does' sentence for {k}: {'; '.join(p)}", file=sys.stderr)
    return r


def late_record(wk: dict) -> dict:
    """Actions dated before the week that first appeared in this week's data; in the email, each with its date."""
    return {"note": "dated before the week, first in the tracker's data this week; in the email, each with its date",
            "actions": [{"bill": render.bill_label(x["bill"]), "key": x["bill"]["key"], "title": x["bill"].get("title"),
                         "label": x["bill"].get("match_type"),
                         "actions": [{"date": a.get("date"), "text": a.get("text")} for a in x["actions"]]}
                        for x in wk["late_arriving"]["actions"]]}


def read_record(slug: str, name: str, core: dict, start: dt.date, as_of: dt.datetime, use_llm: bool,
                llmcheck=None) -> dict:
    """The week's Record from GovInfo (floor.py): sections to list, amendment text to classify, and what holds a send."""
    rec = floor.collect(core, start, as_of)
    floor.log(slug, rec)
    amend = [s for s in rec["sections"] if amendments.is_amendment_text(s)]
    other = [s for s in rec["sections"] if not amendments.is_amendment_text(s)]
    for s in amend:
        s["check"] = {"status": "amendment text, classified by amendments.py", "reason": None, "quote": None,
                      "quote_found": None}
    problems = []
    if use_llm:
        problems = floor.check(slug, name, core, other, llmcheck=llmcheck)["problems"]
    else:
        floor.unchecked(other, "no model: ANTHROPIC_API_KEY is not set, or --no-llm")
    for p in problems:
        print(f"{slug}: {p}", file=sys.stderr)
    kept = [s for s in other if s["check"]["status"] == "kept"]
    # a Record issue not on GovInfo, or a listing or day that can't be read: the source is partial, so the send holds
    hold = [f"Record issue {n} is not on GovInfo yet (it may be a day of this week)" for n in rec["gaps"]]
    hold += rec["errors"]
    if llmcheck is not None:
        for h in hold:
            llmcheck.source_down("Congressional Record", h)
        llmcheck.items(len(other) + len(amend))     # the Record sections the run tried to read
    # a section the model gave no verdict for was llm.refused above (not listed, counted toward the item share); one
    # whose check call failed was llm.failed, which holds. Neither is in `hold`.
    unchecked = sum(1 for s in other if s["check"]["status"] == "unchecked")
    if unchecked and not use_llm:     # no model at all (no key, or --no-llm): nothing was checked, so a send holds
        hold.append(f"{unchecked} Record section(s) matching the issue could not be checked, so are not listed")
    if unchecked:
        print(f"{slug}: {unchecked} Record section(s) matching the issue could not be checked, so are not listed",
              file=sys.stderr)
    print(f"{slug}: Record: {len(other)} sections checked, {len(kept)} kept; {len(amend)} amendment text", file=sys.stderr)
    return {"floor": kept, "amendment_candidates": amend, "hold": hold,
            "meta": {"source": "GovInfo, Congressional Record (CREC), read by floor.py", "days": rec["days"],
                     "issues": rec["issues"], "gaps": rec["gaps"], "sections_read": rec["granules"],
                     "skipped_boilerplate": rec["skipped"], "errors": rec["errors"], "check_problems": problems,
                     "hold": hold, "sections": [floor.summary(s) for s in rec["sections"]]}}


def build(slug: str, start: dt.date, as_of: dt.datetime, cache: Path | None = None,
          use_llm: bool | None = None, cap: float | None = None, llmcheck=None) -> dict:
    """The week's email for one issue. Raises llm.CapReached when the run's Claude spending limit is reached (main
    then stops before anything is drafted or sent). llmcheck: the run's topic_mail.LLMCheck; every model call made
    here records into it, and so does amendment text that could not be read."""
    topic, name = ISSUES[slug]
    llm.LEDGER = llm.Ledger(llm.CAP_USD if cap is None else cap)   # this run's spending, from zero
    snap = data.snapshot(slug, as_of, cache)
    try:
        prev = data.snapshot(slug, as_of - dt.timedelta(days=7), cache)
    except data.NoSnapshot as exc:  # only before the dataset's history begins
        print(f"no previous snapshot ({exc}); late-arriving items are not recorded", file=sys.stderr)
        prev = None
    if use_llm is None:
        use_llm = llm_available()
        if not use_llm:
            print(f"{slug}: ANTHROPIC_API_KEY is not set; building the email without the opening paragraph, the "
                  f"'what it does' sentences and the Record check; a send is held", file=sys.stderr)
    rec = read_record(slug, name, snap["core"], start, as_of, use_llm, llmcheck)
    wk = sel.week(snap, prev, start, floor=rec["floor"], amendment_candidates=rec["amendment_candidates"])
    am = amendments.classify(wk["amendment_candidates"], coming.patterns(snap["core"]), read=lambda s: s["text"]) \
        if wk["amendment_candidates"] else {"qualifying": [], "generic": [], "unreadable": []}
    wk["amendments"] = am["qualifying"]
    wk["quiet"] = wk["quiet"] and not wk["amendments"]
    for u in am["unreadable"]:
        print(f"{slug}: amendment text could not be read, not shown: {u}", file=sys.stderr)
        if llmcheck is not None:   # one amendment dropping out of the email: held only past half the items
            llmcheck.item_failed(f"amendment text {u.get('granule_id')}", u.get("error"))
    meta = {"issue": slug, "topic": topic, "week_start": start.isoformat(),
            "week_end": (start + dt.timedelta(days=6)).isoformat(), "as_of": as_of.isoformat(),
            "commit": snap["commit"], "commit_date": snap["commit_date"], "generated_at": snap["generated_at"],
            "prev_commit": prev and prev["commit"], "prev_commit_date": prev and prev["commit_date"],
            "quiet": wk["quiet"],
            "counts": {"new_bills": len(wk["new_bills"]),
                       "new_bill_actions": sum(len(x["actions"]) for x in wk["new_bills"]),
                       "actions": sum(len(x["actions"]) for x in wk["actions"]),
                       "bills_with_actions": len(wk["actions"]), "floor": len(wk["floor"]),
                       "late_arriving_actions": sum(len(x["actions"]) for x in wk["late_arriving"]["actions"])},
            "late_arriving": late_record(wk),
            "record": rec["meta"],
            "amendment_text": {"note": "amendment text in the Record; only amendments that do something to the statute "
                                       "are in the email", **am},
            "excluded": wk["excluded"]}
    if wk["quiet"]:  # quiet weeks send nothing, and no other model is called
        meta["spend"] = spend_record(slug)
        meta["renamed"] = {"checked": 0, "renamed": [], "retitled": [], "hold": []}
        return {"meta": meta, "subject": None, "body": None, "week": wk, "opening": None}
    # a bill renamed since the text its passage is from is shown by its current title, not described (renamed.py)
    meta["renamed"] = renamed.mark(wk, does.bill_text)
    for r in meta["renamed"]["renamed"]:
        print(f"{slug}: {r['bill']} renamed since its stored text ({r['stale_title']!r}): shown as {r['title']!r}, "
              f"not described", file=sys.stderr)
    for h in meta["renamed"]["hold"]:
        print(f"{slug}: {h}", file=sys.stderr)
        if llmcheck is not None:   # one bill whose titles couldn't be read: held only past half the items
            llmcheck.item_failed("bill titles", h)
    if llmcheck is not None:       # the bills listed with actions (those checked, and those that couldn't be)
        llmcheck.items(meta["renamed"]["checked"] + len(meta["renamed"]["hold"]))
    if use_llm is not False and llm_available():
        opening.add_passages(wk, snap["core"], does.bill_text)   # each bill's passage cut to the statute's clauses
    op = make_opening(slug, name, start, wk, snap["core"], use_llm, llmcheck)
    meta["opening"] = {k: op.get(k) for k in ("status", "problems")}
    dz = make_does(slug, name, wk, use_llm, llmcheck)
    meta["what_it_does"] = dz
    cu = coming.collect(snap["core"])
    pats = coming.patterns(snap["core"])
    opening_text = op["text"] if op["status"] == "kept" else None
    # the subject (2026-12-01, no date): the readable name and a short, checked version of the top item (the opening),
    # or the name alone when there is no opening; fixed words for a new bill, else one cheap call (make_subject)
    subject_model = bool(use_llm) and llm_available()
    if subject_model and opening_text and llm.LEDGER.cap - llm.LEDGER.usd < SUBJECT_RESERVE_USD:
        raise llm.CapReached(f"Claude spend ${llm.LEDGER.usd:.3f} leaves less than ${SUBJECT_RESERVE_USD:.2f} of the "
                             f"run's limit ${llm.LEDGER.cap:.2f} for the subject line")
    subject, meta["subject"] = make_subject(name, slug, opening_text, op.get("facts") if opening_text else None,
                                            use_model=subject_model, llmcheck=llmcheck)
    if meta["subject"].get("usd"):
        llm.LEDGER.add(meta["subject"]["usd"], "subject line")   # congress_common's price (subject.yaml)
    meta["spend"] = spend_record(slug)
    def write_body() -> str:   # again after the re-check right before a draft or send
        meta["coming_up"] = coming.record(cu, wk)
        return render.body(slug, name, start, wk, snap["generated_at"], sel.eastern_date,
                           opening=opening_text, does=dz["lines"] if dz else None,
                           coming=coming.shown(cu, wk), in_scope=lambda t: coming.matches(t, pats))
    body = write_body()
    if cu["note"]:
        print(f"{slug}: Coming up: {cu['note']}", file=sys.stderr)
    print(f"{slug}: Coming up: {len(cu['items'])} relevant, {len(coming.shown(cu, wk))} in the email", file=sys.stderr)
    return {"meta": meta, "subject": subject, "body": body, "week": wk, "opening": op, "coming": cu,
            "rebuild": write_body}


def spend_record(slug: str) -> dict:
    """The run's Claude spend for out/<week>_<issue>.json, also printed to the log (the evidence for the limit)."""
    d = {**llm.LEDGER.as_dict(), "retry_waited_s": round(topic_mail.retry_waited(), 1)}   # seconds waiting to retry model calls
    print(f"{slug}: Claude spend ${d['usd']:.4f} in {d['calls']} calls (limit ${d['cap_usd']:.2f})", file=sys.stderr)
    return d


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="tracker-weekly")
    ap.add_argument("--issue", required=True, choices=list(ISSUES))
    ap.add_argument("--week", help="Monday the week starts (default: last full week)")
    ap.add_argument("--as-of", help="use the data published at this moment (ISO, default now)")
    ap.add_argument("--mode", choices=["dry-run", "draft", "send"], default="dry-run")
    ap.add_argument("--out", type=Path, default=Path("out"))
    ap.add_argument("--cache", type=Path, help="cache downloaded snapshots (by commit id) and Record days here "
                                               "(default: Record days only, in .cache)")
    ap.add_argument("--check-buttondown", action="store_true",
                    help="in dry-run, also have topic-mail look up the tag and earlier sends (reads only)")
    ap.add_argument("--preview-to", action="append", default=[],
                    help="with --mode draft: also email a test copy of the draft to this address (repeatable)")
    ap.add_argument("--example", action="store_true",
                    help="label the draft an example (subject and edition), so it never counts as that week's edition")
    ap.add_argument("--no-llm", action="store_true", help="build without the written opening paragraph")
    ap.add_argument("--cap", type=float, help="this run's Claude spending limit in USD (default: cap_usd_per_run in "
                                              "prompts.yaml)")
    ap.add_argument("--skip-if-sent", action="store_true",
                    help="do nothing if this week's edition already has a post (it was sent): the Wednesday 9:30 am "
                         "Eastern retry run, which sends only what the 7:00 am run held back")
    a = ap.parse_args(argv)
    if a.preview_to and a.mode != "draft":
        ap.error("--preview-to needs --mode draft (a test copy of a draft, never a send)")
    # the day's Record is one zip on GovInfo, read for each issue: kept on disk so the next issue's run reuses it
    congress_http.CACHE = (a.cache or Path(".cache")) / "govinfo"
    as_of = parse_as_of(a.as_of)
    start = dt.date.fromisoformat(a.week) if a.week else sel.last_full_week(as_of.astimezone(sel.EASTERN).date())
    if start.weekday() != 0:
        ap.error("--week must be a Monday")
    if as_of.astimezone(sel.EASTERN).date() <= start + dt.timedelta(days=6):
        ap.error(f"--as-of {as_of.isoformat()} is before the week ends; the week would be incomplete")

    if a.skip_if_sent and posts.has_post(Path("."), a.issue.replace("_", "-"), str(start)):
        print(json.dumps({"issue": a.issue, "week": str(start), "skipped": "already sent (posts/ has it)"}))
        return 0
    # one per run: a missing ANTHROPIC_API_KEY or a failed call holds a send. --no-llm (a test run) needs no key.
    llmcheck = LLMCheck(required=not a.no_llm)
    try:
        e = build(a.issue, start, as_of, a.cache, use_llm=False if a.no_llm else None, cap=a.cap, llmcheck=llmcheck)
    except llm.CapReached as exc:
        # nothing written, drafted, sent or posted; the run fails and the notify job opens an issue
        print(f"::error::SPEND CAP REACHED, nothing sent: {a.issue}: {exc}. The limit is set well above real spend "
              f"(cap_usd_per_run in src/tracker_weekly/prompts.yaml), so find out why the run cost that much before "
              f"rerunning (--cap raises it for one run).", file=sys.stderr)
        return CAP_EXIT
    a.out.mkdir(parents=True, exist_ok=True)
    stem = a.out / f"{start}_{a.issue}"
    e["meta"]["llm_check"] = {**llmcheck.summary(), "problems": llmcheck.problems, "notes": llmcheck.notes}
    stem.with_suffix(".json").write_text(json.dumps(e["meta"], indent=2))
    record_hold = e["meta"]["record"]["hold"]
    week_end = dt.datetime.combine(start + dt.timedelta(days=7), dt.time(), sel.EASTERN)
    if e["meta"]["quiet"]:
        print(json.dumps({"issue": a.issue, "week": str(start), "quiet": True, "counts": e["meta"]["counts"]}))
        # quiet only as far as can be told: a stale or half-empty snapshot, a failed Record check, or no key can all
        # make a week look quiet. Freshness runs first (the same check a send gets); any problem fails the run.
        f = data.freshness(e["meta"]["commit"], e["meta"]["commit_date"], week_end=week_end)
        print(json.dumps({"freshness": f}), file=sys.stderr)
        return topic_mail.quiet_exit(f["problems"] + record_hold + llmcheck.problems + llmcheck.item_failures, a.issue)
    stem.with_suffix(".md").write_text(e["subject"] + "\n\n" + e["body"] + "\n")
    stem.with_suffix(".opening.json").write_text(json.dumps(e["opening"], indent=2, ensure_ascii=False))
    print(json.dumps({"issue": a.issue, "week": str(start), "quiet": False, "counts": e["meta"]["counts"],
                      "file": str(stem.with_suffix(".md"))}))
    held = []
    if a.mode == "send":
        # Check the data is current right before sending; if not, save a draft instead and say why.
        f = data.freshness(e["meta"]["commit"], e["meta"]["commit_date"], week_end=week_end)
        print(json.dumps({"freshness": f}), file=sys.stderr)
        problems = f["problems"] + record_hold
        if problems:
            print("NOT SENDING, saving a draft instead: " + "; ".join(problems), file=sys.stderr)
            a.mode = "draft"
            held = problems
    if a.mode in ("draft", "send"):
        coming.recheck(e["coming"])                     # meetings canceled since the build are dropped
        e["body"] = e["rebuild"]()
        if e["coming"]["changes"]:
            print(f"Coming up re-check: {e['coming']['changes']}", file=sys.stderr)
        stem.with_suffix(".json").write_text(json.dumps(e["meta"], indent=2))
        stem.with_suffix(".md").write_text(e["subject"] + "\n\n" + e["body"] + "\n")
    if a.mode != "dry-run" or a.check_buttondown:
        from topic_mail import send
        subject = (TEXT["example_prefix"] if a.example else "") + e["subject"]
        edition = f"{start}-example" if a.example else str(start)
        try:
            r = send(e["meta"]["topic"], subject[:250], e["body"], edition=edition, mode=a.mode,
                     preview_to=a.preview_to or None, llm=llmcheck)
        except HeldSend as exc:
            # mode send and a Claude call failed (or no key): topic-mail saved the draft instead of sending
            print(f"HELD: {a.issue} was saved as a draft, not sent: {exc}", file=sys.stderr)
            return HELD_EXIT
        print(json.dumps({"topic": e["meta"]["topic"], **{x: r.get(x) for x in ("action", "id", "status", "tag_id")}}))
        if a.mode == "send" and not a.example and posts.was_sent(r):
            sent_subject, sent_body, sent_at = posts.sent_copy(r, e["subject"], e["body"])   # on a rerun, what Buttondown sent
            p = posts.write_post(Path("."), e["meta"]["topic"], a.issue.replace("_", "-"), str(start), sent_subject,
                                 sent_body, sent_at=sent_at)
            print(json.dumps({"post": str(p)}))
    if held:
        # the draft is saved, but the run fails (the workflow opens an issue). 3, not 2: argparse exits 2 on a
        # usage error, and the workflow treats 3 as "held"
        print(f"HELD: {a.issue} was saved as a draft, not sent: " + "; ".join(held + llmcheck.problems), file=sys.stderr)
        return HELD_EXIT
    return 0


if __name__ == "__main__":
    sys.exit(main())
