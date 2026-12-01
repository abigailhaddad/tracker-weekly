"""Coming up: committee meetings in the next days and bills on the House floor schedule that the tracker's own screen
finds relevant. Plain code, no model.

Relevant means, as the tracker decides for everything else:
- a meeting that lists a bill the tracker follows (any label but `related` or `none`, select.tracked_bills), or whose
  title, witnesses or documents match the issue's text_patterns (the tracker's own patterns, from its data);
- a House floor bill the tracker follows, or whose floor-schedule text matches those patterns.

Meetings and the floor schedule are fetched live by congress-common (upcoming.py), as of when the run happens, and
meeting statuses are re-checked right before a draft or send. Committee meetings come from the Congress.gov API and
need CONGRESS_API_KEY; without it only the House floor schedule is checked, and the run's JSON says so.
"""
from __future__ import annotations

import datetime as dt
import os
import re

from congress_common import congress, upcoming

from . import select as sel

MEETINGS_LOOKBACK_DAYS = 45   # meetings updated on Congress.gov in this window (as congress-ai-weekly)


def patterns(core: dict) -> list[re.Pattern]:
    return [re.compile(p, re.I) for p in (core.get("issue") or {}).get("text_patterns") or []]


def matches(text: str, pats: list[re.Pattern]) -> bool:
    return any(p.search(text or "") for p in pats)


def collect(core: dict, now: dt.datetime | None = None) -> dict:
    """{"items", "as_of", "meetings_checked", "note", "errors", "excluded"}; items are congress-common meeting items
    and floor items, each with "why" (which rule found it)."""
    now = now or dt.datetime.now(dt.timezone.utc)
    tracked = sel.tracked_bills(core)
    pats = patterns(core)
    cong = congress.congress_for(now.astimezone(upcoming.EASTERN).date())
    items, errors, excluded, considered = [], [], {}, []
    note = None
    meetings_checked = bool(os.environ.get("CONGRESS_API_KEY", "").strip())
    if not meetings_checked:
        note = "committee meetings not checked: CONGRESS_API_KEY is not set; House floor schedule only"
    else:
        try:
            ms = congress.meetings(cong, now - dt.timedelta(days=MEETINGS_LOOKBACK_DAYS), now)
        except Exception as exc:  # noqa: BLE001 - recorded; the email goes out without meetings
            errors.append(f"committee meetings: {type(exc).__name__}: {exc}")
            meetings_checked, ms = False, []
            note = "committee meetings could not be read; House floor schedule only"
        for mi in upcoming.upcoming_meetings(ms, now, excluded):
            considered.append(f"{mi['date']} {mi['id']}: {mi['title'][:120]}")
            listed = [k for k in mi["related_bills"] if k in tracked]
            if listed:
                mi["why"] = "lists " + ", ".join(congress.bill_label(k) for k in listed)
            elif matches(mi["source"], pats):
                mi["why"] = "matches the issue's text patterns"
            else:
                continue
            mi["upcoming"] = True
            items.append(mi)
    floor = upcoming.floor_entries(now, cong, errors)
    considered += [f"week of {f['week']} {f['key']}: {f['floor_text'][:120]}" for f in floor]
    for f in floor:
        b = tracked.get(f["key"])
        if b is None and not matches(f["floor_text"], pats):
            continue
        items.append({"id": f"floor-{f['key']}", "kind": "bill", "bill_key": f["key"], "label": congress.bill_label(f["key"]),
                      # the schedule's own title when it differs from the tracker's (Congress.gov's display title can
                      # lag: H.R. 5334 stayed "SEED Act" Aug 7 - Sep 19, 2026); upcoming.floor_line_title. The line
                      # has no description, so a bill renamed on the floor shows its floor title too.
                      "title": upcoming.floor_line_title((b or {}).get("title"),
                                                         f.get("floor_title") or congress.floor_title(f["floor_text"]))
                               or f["floor_text"], "url": congress.bill_url(f["key"]),
                      "floor_week": f["week"], "upcoming": True, "senate_changes": f.get("senate_changes", False),
                      "why": "a bill the tracker follows" if b else "matches the issue's text patterns"})
    return {"items": items, "as_of": now.isoformat(timespec="seconds"), "meetings_checked": meetings_checked,
            "note": note, "errors": errors, "excluded": excluded, "rechecked_at": None, "changes": [],
            "considered": considered}


def shown(cu: dict, wk: dict) -> list[dict]:
    """The items for the email: meetings still Scheduled and after today, and floor bills; a bill already in the email
    keeps a line saying when it is on the floor, without repeating its description (upcoming.due)."""
    keys = {x["bill"]["key"] for k in ("new_bills", "actions", "late_actions") for x in wk[k]}
    return upcoming.due(cu["items"], dt.datetime.fromisoformat(cu["as_of"]), keys)


def recheck(cu: dict) -> None:
    """Right before a draft or send: re-check each meeting's status on Congress.gov (needs the key)."""
    if cu["meetings_checked"]:
        cu["changes"], cu["rechecked_at"] = upcoming.refresh(cu["items"])


def record(cu: dict, wk: dict) -> dict:
    """What Coming up found and showed, for the run's JSON."""
    in_email = {x["id"] for x in shown(cu, wk)}
    return {k: cu.get(k) for k in ("as_of", "meetings_checked", "note", "rechecked_at", "changes", "errors", "excluded",
                                   "considered")} | {
        "items": [{"id": x["id"], "kind": x["kind"], "when": x.get("date") or f"week of {x.get('floor_week')}",
                   "title": x.get("title"), "committees": x.get("committees"), "url": x["url"],
                   "status": x.get("status") or "on the House floor schedule", "why": x["why"],
                   "in_email": x["id"] in in_email} for x in cu["items"]]}
