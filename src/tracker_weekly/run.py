"""Build (and optionally send) one tracker issue's weekly email.

    tracker-weekly --issue jones_act --week 2026-11-16 --mode dry-run --out out/

--week is the Monday the week starts (default: the last full Monday-Sunday week). --as-of is the
moment whose published data to use (default: now); pass the Monday after the week to see what a
run that morning would have seen. A week with nothing in it is quiet: no email is written or sent.

--mode dry-run (default) writes the email to --out and touches nothing else; with
--check-buttondown it also asks topic-mail to look up the topic's tag and any earlier send of
this edition (reads only, needs BUTTONDOWN_API_KEY). draft saves a checked Buttondown draft;
send sends.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

from . import data, posts, render
from . import select as sel

ISSUES = {  # tracker slug: (Buttondown topic tag, name used in the email)
    "jones_act": ("Jones Act", "Jones Act"),
    "pra": ("Paperwork Reduction Act", "Paperwork Reduction Act"),
}


def parse_as_of(s: str | None) -> dt.datetime:
    if not s:
        return dt.datetime.now(dt.timezone.utc)
    t = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def build(slug: str, start: dt.date, as_of: dt.datetime, cache: Path | None = None) -> dict:
    topic, name = ISSUES[slug]
    snap = data.snapshot(slug, as_of, cache)
    try:
        prev = data.snapshot(slug, as_of - dt.timedelta(days=7), cache)
    except data.NoSnapshot as exc:  # only before the dataset's history begins
        print(f"no previous snapshot ({exc}); the 'found this week, dated earlier' section is skipped", file=sys.stderr)
        prev = None
    wk = sel.week(snap, prev, start)
    meta = {"issue": slug, "topic": topic, "week_start": start.isoformat(),
            "week_end": (start + dt.timedelta(days=6)).isoformat(), "as_of": as_of.isoformat(),
            "commit": snap["commit"], "commit_date": snap["commit_date"], "generated_at": snap["generated_at"],
            "prev_commit": prev and prev["commit"], "prev_commit_date": prev and prev["commit_date"],
            "quiet": wk["quiet"],
            "counts": {"new_bills": len(wk["new_bills"]),
                       "new_bill_actions": sum(len(x["actions"]) for x in wk["new_bills"]),
                       "actions": sum(len(x["actions"]) for x in wk["actions"]),
                       "bills_with_actions": len(wk["actions"]), "floor": len(wk["floor"]),
                       "late_actions": sum(len(x["actions"]) for x in wk["late_actions"]),
                       "late_floor": len(wk["late_floor"])},
            "excluded": wk["excluded"]}
    if wk["quiet"]:
        return {"meta": meta, "subject": None, "body": None, "week": wk}
    subject = f"{name}: week of {render.week_label(start)}"
    body = render.body(slug, name, start, wk, snap["generated_at"], sel.eastern_date)
    return {"meta": meta, "subject": subject, "body": body, "week": wk}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="tracker-weekly")
    ap.add_argument("--issue", required=True, choices=list(ISSUES))
    ap.add_argument("--week", help="Monday the week starts (default: last full week)")
    ap.add_argument("--as-of", help="use the data published at this moment (ISO, default now)")
    ap.add_argument("--mode", choices=["dry-run", "draft", "send"], default="dry-run")
    ap.add_argument("--out", type=Path, default=Path("out"))
    ap.add_argument("--cache", type=Path, help="cache downloaded snapshots here (by commit id)")
    ap.add_argument("--check-buttondown", action="store_true",
                    help="in dry-run, also have topic-mail look up the tag and earlier sends (reads only)")
    ap.add_argument("--preview-to", action="append", default=[],
                    help="with --mode draft: also email a test copy of the draft to this address (repeatable)")
    ap.add_argument("--example", action="store_true",
                    help="label the draft an example (subject and edition), so it never counts as that week's edition")
    a = ap.parse_args(argv)
    if a.preview_to and a.mode != "draft":
        ap.error("--preview-to needs --mode draft (a test copy of a draft, never a send)")
    as_of = parse_as_of(a.as_of)
    start = dt.date.fromisoformat(a.week) if a.week else sel.last_full_week(as_of.astimezone(sel.EASTERN).date())
    if start.weekday() != 0:
        ap.error("--week must be a Monday")
    if as_of.astimezone(sel.EASTERN).date() <= start + dt.timedelta(days=6):
        ap.error(f"--as-of {as_of.isoformat()} is before the week ends; the week would be incomplete")

    e = build(a.issue, start, as_of, a.cache)
    a.out.mkdir(parents=True, exist_ok=True)
    stem = a.out / f"{start}_{a.issue}"
    stem.with_suffix(".json").write_text(json.dumps(e["meta"], indent=2))
    if e["meta"]["quiet"]:
        print(json.dumps({"issue": a.issue, "week": str(start), "quiet": True, "counts": e["meta"]["counts"]}))
        return 0
    stem.with_suffix(".md").write_text(e["subject"] + "\n\n" + e["body"] + "\n")
    print(json.dumps({"issue": a.issue, "week": str(start), "quiet": False, "counts": e["meta"]["counts"],
                      "file": str(stem.with_suffix(".md"))}))
    if a.mode != "dry-run" or a.check_buttondown:
        from topic_mail import send
        subject = ("[Example] " if a.example else "") + e["subject"]
        edition = f"{start}-example" if a.example else str(start)
        r = send(e["meta"]["topic"], subject[:250], e["body"], edition=edition, mode=a.mode,
                 preview_to=a.preview_to or None)
        print(json.dumps({"topic": e["meta"]["topic"], **{x: r.get(x) for x in ("action", "id", "status", "tag_id")}}))
        if a.mode == "send" and not a.example and posts.was_sent(r):
            p = posts.write_post(Path("."), e["meta"]["topic"], a.issue.replace("_", "-"), str(start), e["subject"], e["body"])
            print(json.dumps({"post": str(p)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
