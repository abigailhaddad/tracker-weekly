"""What happened on one issue in one Monday-Sunday week. Plain code, no model.

Three kinds of item, each dated by when it happened, not when the tracker noticed it:

- new bills: bills the tracker first found during the week (first_seen_at, US Eastern date);
- actions: every recorded action on a tracked bill dated in the week;
- floor: Congressional Record sections dated in the week that mention the statute.

The tracker's own rule for "what's new" (pipeline/build.py) is followed: bills labelled
`related` (about a neighbouring statute) or `none` (no passage matched) are left out, and so
are bills found on the issue's first backfill day. Record sections whose every passage was
about a neighbouring statute (mention_kind "none", no passages) are left out for the same reason.

Congress.gov and GovInfo post some things days after they happen, so an action dated Friday
may first appear in the data the next Tuesday, after that week's email; and the tracker's own
searches sometimes reach a Record section months late (in the week of 2026-11-16 it added a
2026-05-12 Senate speech on waiving the Jones Act). The late_* functions find those: items dated
in the LATE_LOOKBACK_DAYS before the week that are in this run's snapshot but were not in the
snapshot the previous email was built from. No earlier email can have listed them (each email lists
only what its snapshot had), so week() puts them in this week's email, under late_actions and
late_floor, each line with its own date, and they make the week worth sending; it also keeps them
in late_arriving, which the run's JSON records. Record sections of amendment text go through
amendments.py instead, like the week's own. Bills found this week are listed once, under new
bills, with their recent actions.
"""
from __future__ import annotations

import datetime as dt
import re
from zoneinfo import ZoneInfo

from . import amendments

EASTERN = ZoneInfo("America/New_York")
EXCLUDED_TYPES = ("related", "none", None)  # as build.py's "what's new"
LATE_LOOKBACK_DAYS = 14  # two weeks before the week; older is backfill, not news (her call, 2026-11-27)
NEW_BILL_ACTION_DAYS = 28  # a newly found bill lists its actions from the week and the 4 weeks before


def week_bounds(start: dt.date) -> tuple[dt.date, dt.date]:
    """Monday through Sunday, both inclusive."""
    if start.weekday() != 0:
        raise ValueError(f"{start} is not a Monday")
    return start, start + dt.timedelta(days=6)


def last_full_week(today: dt.date) -> dt.date:
    """The Monday of the most recent Monday-Sunday week that has ended before `today`."""
    return today - dt.timedelta(days=today.weekday()) - dt.timedelta(days=7)


def eastern_date(ts: str | None) -> dt.date | None:
    if not ts:
        return None
    t = dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.timezone.utc)
    return t.astimezone(EASTERN).date()


def _date(s) -> dt.date | None:
    return dt.date.fromisoformat(str(s)[:10]) if s else None


def _in(d: dt.date | None, lo: dt.date, hi: dt.date) -> bool:
    return d is not None and lo <= d <= hi


def tracked_bills(core: dict) -> dict[str, dict]:
    """key -> bill row, for bills the email may mention."""
    return {b["key"]: b for b in core.get("bills") or [] if b.get("match_type") not in EXCLUDED_TYPES}


def new_bills(core: dict, start: dt.date) -> list[dict]:
    lo, hi = week_bounds(start)
    rows = core.get("bills") or []
    seen = [eastern_date(b.get("first_seen_at")) for b in rows if b.get("first_seen_at")]
    backfill = min(seen) if seen else None
    out = [b for b in tracked_bills(core).values()
           if _in(eastern_date(b.get("first_seen_at")), lo, hi) and eastern_date(b.get("first_seen_at")) != backfill]
    return sorted(out, key=lambda b: (b.get("first_seen_at") or "", b["key"]))


def _bill_actions(core: dict, actions: dict, keep) -> list[dict]:
    """[{bill, actions: [...]}] for tracked bills with at least one action passing keep(bill_key, action)."""
    bills = tracked_bills(core)
    out = []
    for key, acts in actions.items():
        if key not in bills:
            continue
        hits = [a for a in acts if keep(key, a)]
        if hits:
            out.append({"bill": bills[key], "actions": sorted(hits, key=lambda a: (a.get("date") or "", a.get("text") or ""))})
    return sorted(out, key=lambda x: (x["actions"][-1]["date"], x["bill"]["key"]), reverse=True)


def week_actions(core: dict, actions: dict, start: dt.date) -> list[dict]:
    lo, hi = week_bounds(start)
    return _bill_actions(core, actions, lambda k, a: _in(_date(a.get("date")), lo, hi))


# Congress.gov adds a Record page citation to an action after the fact, e.g. "Considered under
# suspension of the rules." becomes "... (consideration: CR H5913-5924)". That is the same action.
CR_CITE = re.compile(r"\s*\([^()]*\bCR\s+[HSDE]\d[^()]*\)\s*$")


def _action_id(key: str, a: dict) -> tuple:
    text = " ".join(str(a.get("text") or "").split())
    return (key, str(a.get("date"))[:10], CR_CITE.sub("", text))


def late_actions(core: dict, actions: dict, prev_core: dict, prev_actions: dict, start: dt.date,
                 lookback: int = LATE_LOOKBACK_DAYS) -> list[dict]:
    """Actions dated in the `lookback` days before the week that the previous snapshot lacked.
    Bills the previous snapshot did not have at all are skipped: their history is new to the
    tracker, and the bill itself is listed under new bills."""
    lo, hi = start - dt.timedelta(days=lookback), start - dt.timedelta(days=1)
    prev_keys = {b["key"] for b in prev_core.get("bills") or []}
    before = {_action_id(k, a) for k, acts in prev_actions.items() for a in acts}
    return _bill_actions(core, actions, lambda k, a: k in prev_keys and _in(_date(a.get("date")), lo, hi)
                         and _action_id(k, a) not in before)


def _floor_ok(s: dict) -> bool:
    return s.get("mention_kind") != "none"


def week_floor(core: dict, start: dt.date) -> list[dict]:
    lo, hi = week_bounds(start)
    out = [s for s in core.get("speeches") or [] if _floor_ok(s) and _in(_date(s.get("date")), lo, hi)]
    return sorted(out, key=lambda s: (s.get("date") or "", s.get("granule_id") or ""))


def late_floor(core: dict, prev_core: dict, start: dt.date, lookback: int = LATE_LOOKBACK_DAYS) -> list[dict]:
    lo, hi = start - dt.timedelta(days=lookback), start - dt.timedelta(days=1)
    before = {s.get("granule_id") for s in prev_core.get("speeches") or []}
    out = [s for s in core.get("speeches") or [] if _floor_ok(s) and _in(_date(s.get("date")), lo, hi)
           and s.get("granule_id") not in before]
    return sorted(out, key=lambda s: (s.get("date") or "", s.get("granule_id") or ""))


def excluded_counts(core: dict, actions: dict, start: dt.date) -> dict:
    """What the exclusions dropped this week, for the run log."""
    lo, hi = week_bounds(start)
    by_key = {b["key"]: b for b in core.get("bills") or []}
    seen = [eastern_date(b.get("first_seen_at")) for b in by_key.values() if b.get("first_seen_at")]
    backfill = min(seen) if seen else None
    acts = [(k, a) for k, v in actions.items() for a in v if _in(_date(a.get("date")), lo, hi)]
    return {
        "actions_on_related_or_none_bills": sum(1 for k, a in acts if k in by_key and by_key[k].get("match_type") in EXCLUDED_TYPES),
        "actions_on_bills_not_in_bill_list": sum(1 for k, a in acts if k not in by_key),
        "floor_sections_about_neighbour_only": sum(1 for s in core.get("speeches") or []
                                                   if not _floor_ok(s) and _in(_date(s.get("date")), lo, hi)),
        "new_bills_related_or_none": sum(1 for b in core.get("bills") or [] if b.get("match_type") in EXCLUDED_TYPES
                                         and _in(eastern_date(b.get("first_seen_at")), lo, hi)
                                         and eastern_date(b.get("first_seen_at")) != backfill),
    }


def new_bill_items(core: dict, actions: dict, start: dt.date) -> list[dict]:
    """[{bill, actions}] for bills found this week; actions dated from NEW_BILL_ACTION_DAYS
    before the week through its end (may be empty: an old bill found late)."""
    lo, hi = start - dt.timedelta(days=NEW_BILL_ACTION_DAYS), week_bounds(start)[1]
    out = []
    for b in new_bills(core, start):
        acts = [a for a in actions.get(b["key"]) or [] if _in(_date(a.get("date")), lo, hi)]
        out.append({"bill": b, "actions": sorted(acts, key=lambda a: (a.get("date") or "", a.get("text") or ""))})
    return out


def week(snap: dict, prev: dict | None, start: dt.date) -> dict:
    core, actions = snap["core"], snap["actions"]
    new = new_bill_items(core, actions, start)
    new_keys = {x["bill"]["key"] for x in new}
    out = {"new_bills": new,
           "actions": [x for x in week_actions(core, actions, start) if x["bill"]["key"] not in new_keys],
           "floor": [s for s in week_floor(core, start) if not amendments.is_amendment_text(s)],
           "late_actions": [], "late_floor": [],
           "excluded": excluded_counts(core, actions, start)}
    # Items dated before the week that first appeared in this week's data. 2026-11-29: they go in the email (until
    # then they were recorded only, and an action dated Friday that reached the data after Monday's run was in no
    # email at all). late_arriving keeps the full lists for the run's JSON.
    out["late_arriving"] = {"actions": [], "floor": []}
    if prev is not None:
        out["late_arriving"]["actions"] = [x for x in late_actions(core, actions, prev["core"], prev["actions"], start)
                                           if x["bill"]["key"] not in new_keys]
        out["late_arriving"]["floor"] = late_floor(core, prev["core"], start)
    out["late_actions"] = out["late_arriving"]["actions"]
    out["late_floor"] = [s for s in out["late_arriving"]["floor"] if not amendments.is_amendment_text(s)]
    # Amendment text ("Text of amendments", "Text of Senate Amendment 6881"), dated in the week or arriving late, is
    # not listed as such; run.py reads each one's text and lists only those that do something to the statute
    # (amendments.py), which then make the week worth sending.
    out["amendment_candidates"] = ([s for s in week_floor(core, start) if amendments.is_amendment_text(s)]
                                   + [s for s in out["late_arriving"]["floor"] if amendments.is_amendment_text(s)])
    out["amendments"] = []
    out["quiet"] = not any(out[k] for k in ("new_bills", "actions", "floor", "late_actions", "late_floor"))
    return out
