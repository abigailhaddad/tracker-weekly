"""What happened on one issue in one Monday-Sunday week. Plain code, no model.

Everything is dated by when it happened (Congress.gov's dates), never by when the tracker noticed it, and only bills
of the Congress sitting that week are listed: the tracker's data also holds bills from every earlier Congress back to
the 1970s, and a bill from an earlier Congress is never news, however it reaches the data (but for the one that just
ended, in January: sitting()).

- new bills: bills of the sitting Congress introduced during the week (introduced_date);
- actions: every recorded action dated in the week on a tracked bill of the sitting Congress;
- late actions: see below.

The tracker's own exclusions (pipeline/build.py) are followed: bills labelled `related` (about a neighbouring
statute) or `none` (no passage matched) are left out.

When the tracker first found a bill (first_seen_at) decides nothing. 2026-11-30: three PRA bills from the 110th-112th
Congresses (H.R. 4040, H.R. 2552, S. 1720) dropped out of the Nov 24 data and came back Nov 25 with first_seen_at
reset to Nov 25, and S. 69 (introduced Jan 2025) was first found Nov 24; the email listed all four as new bills and
led with S. 69's Nov 18 committee approval as that week's news.

The Congressional Record is not taken from the tracker's data: floor.py reads it from GovInfo and checks each
matching section, and week() is given the sections to list (floor) and the amendment text to classify.

Congress.gov posts some actions days after they happen, and the tracker finds some bills days or weeks after they are
introduced, so an action dated before the week may first appear in the data this week. late_actions finds those:
actions dated in the LATE_LOOKBACK_DAYS before the week that are in this run's snapshot but were not in the snapshot
the previous email was built from (a bill the tracker found this week counts, with its introduction). week() puts
them under late_actions, which the email lists in its own section, "Found this week, dated earlier", each line with
its date; they are never the week's news (the opening, opening.py, is written from the week's own items only) and
never new bills. Emails stand alone, so a late item can be one an earlier email (or an example edition) also had.
"""
from __future__ import annotations

import datetime as dt
import re
from zoneinfo import ZoneInfo

from congress_common import actions as acts
from congress_common import congress

EASTERN = ZoneInfo("America/New_York")
EXCLUDED_TYPES = ("related", "none", None)  # as build.py's "what's new"
LATE_LOOKBACK_DAYS = 14  # two weeks before the week; older is backfill, not news (her call, 2026-11-27)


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
    """key -> bill row, for bills of any Congress the tracker follows (Coming up and floor.py match on these)."""
    return {b["key"]: b for b in core.get("bills") or [] if b.get("match_type") not in EXCLUDED_TYPES}


def bill_congress(b: dict) -> int | None:
    c = b.get("congress") or str(b.get("key") or "").split("-")[0]
    try:
        return int(c)
    except (TypeError, ValueError):
        return None


def sitting(start: dt.date) -> set[int]:
    """The Congress(es) whose bills the week lists: the sitting one, and in January of an odd year the one that just ended
    too, while its last bills are signed (congress_common.congress.congresses_for)."""
    lo, hi = week_bounds(start)
    return set(congress.congresses_for(lo, hi))


def current_bills(core: dict, start: dt.date) -> dict[str, dict]:
    """key -> bill row, for tracked bills of the Congress sitting that week: the only bills an email lists."""
    now = sitting(start)
    return {k: b for k, b in tracked_bills(core).items() if bill_congress(b) in now}


def new_bills(core: dict, start: dt.date) -> list[dict]:
    """Tracked bills of the sitting Congress introduced during the week. A bill with no introduced_date is never new."""
    lo, hi = week_bounds(start)
    out = [b for b in current_bills(core, start).values() if _in(_date(b.get("introduced_date")), lo, hi)]
    return sorted(out, key=lambda b: (str(b.get("introduced_date")), b["key"]))


def _bill_actions(core: dict, actions: dict, start: dt.date, keep) -> list[dict]:
    """[{bill, actions: [...]}] for tracked bills of the week's Congress with at least one action passing
    keep(bill_key, action)."""
    bills = current_bills(core, start)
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
    return _bill_actions(core, actions, start, lambda k, a: _in(_date(a.get("date")), lo, hi))


# Congress.gov adds a Record page citation to an action after the fact, e.g. "Considered under
# suspension of the rules." becomes "... (consideration: CR H5913-5924)". That is the same action.
CR_CITE = re.compile(r"\s*\([^()]*\bCR\s+[HSDE]\d[^()]*\)\s*$")


def _action_id(key: str, a: dict) -> tuple:
    text = " ".join(str(a.get("text") or "").split())
    return (key, str(a.get("date"))[:10], CR_CITE.sub("", text))


def late_actions(core: dict, actions: dict, prev_core: dict, prev_actions: dict, start: dt.date,
                 lookback: int = LATE_LOOKBACK_DAYS) -> list[dict]:
    """Actions dated in the `lookback` days before the week that the previous snapshot lacked, on bills of the
    week's Congress, including bills the previous snapshot did not have at all (found this week, introduced
    earlier: H.R. 11100, introduced Nov 19, first in the data Nov 25). prev_core is not needed: an action is
    judged by whether the previous snapshot's actions had it."""
    lo, hi = start - dt.timedelta(days=lookback), start - dt.timedelta(days=1)
    before = {_action_id(k, a) for k, acts in prev_actions.items() for a in acts}
    return _bill_actions(core, actions, start, lambda k, a: _in(_date(a.get("date")), lo, hi)
                         and _action_id(k, a) not in before)


def excluded_counts(core: dict, actions: dict, start: dt.date) -> dict:
    """What the exclusions dropped this week, for the run log."""
    lo, hi = week_bounds(start)
    by_key = {b["key"]: b for b in core.get("bills") or []}
    now = sitting(start)
    acts = [(k, a) for k, v in actions.items() for a in v if _in(_date(a.get("date")), lo, hi)]
    tracked = tracked_bills(core)
    return {
        "actions_on_related_or_none_bills": sum(1 for k, a in acts if k in by_key and by_key[k].get("match_type") in EXCLUDED_TYPES),
        "actions_on_bills_not_in_bill_list": sum(1 for k, a in acts if k not in by_key),
        "actions_on_earlier_congress_bills": sum(1 for k, a in acts if k in tracked and bill_congress(tracked[k]) not in now),
        "new_bills_related_or_none": sum(1 for b in core.get("bills") or [] if b.get("match_type") in EXCLUDED_TYPES
                                         and bill_congress(b) in now and _in(_date(b.get("introduced_date")), lo, hi)),
        # first found this week but not new: an earlier Congress (never listed), or introduced before the week (its
        # actions dated in the week or the LATE_LOOKBACK_DAYS before it are listed, with their dates)
        "found_this_week_earlier_congress": sorted(k for k, b in tracked.items() if bill_congress(b) not in now
                                                   and _in(eastern_date(b.get("first_seen_at")), lo, hi)),
        "found_this_week_introduced_earlier": sorted(k for k, b in tracked.items() if bill_congress(b) in now
                                                     and _in(eastern_date(b.get("first_seen_at")), lo, hi)
                                                     and not _in(_date(b.get("introduced_date")), lo, hi)),
    }


def new_bill_items(core: dict, actions: dict, start: dt.date) -> list[dict]:
    """[{bill, actions}] for bills introduced this week, with their actions dated in the week (may be empty: the
    data can have the bill before its actions)."""
    lo, hi = week_bounds(start)
    out = []
    for b in new_bills(core, start):
        acts = [a for a in actions.get(b["key"]) or [] if _in(_date(a.get("date")), lo, hi)]
        out.append({"bill": b, "actions": sorted(acts, key=lambda a: (a.get("date") or "", a.get("text") or ""))})
    return out


def only_cites(b: dict) -> bool:
    """The tracker's label: the bill cites or relies on the statute without changing it or exempting anything from it."""
    return b.get("match_type") == "references"


def sayable(items: list[dict]) -> list[dict]:
    """The bills with something to say about their actions. One whose only action is bookkeeping has no line
    (congress_common.actions.lines) and is left out: S. 4784, Dec 20, 2026, a motion to reconsider a failed vote."""
    return [x for x in items if acts.lines(x["actions"], x["bill"].get("bill_type") or "")]


def week(snap: dict, prev: dict | None, start: dt.date, floor: list[dict] | None = None,
         amendment_candidates: list[dict] | None = None) -> dict:
    """floor: the week's Record sections to list (floor.py, checked); amendment_candidates: the week's amendment text
    in the Record that matches the issue (run.py has amendments.py classify it)."""
    core, actions = snap["core"], snap["actions"]
    new = new_bill_items(core, actions, start)
    new_keys = {x["bill"]["key"] for x in new}
    moved = [x for x in week_actions(core, actions, start) if x["bill"]["key"] not in new_keys]
    out = {"new_bills": new, "actions": sayable(moved),
           "floor": list(floor or []), "late_actions": [],
           "excluded": excluded_counts(core, actions, start)}
    # Actions dated before the week that first appeared in this week's data. 2026-11-29: they go in the email (until
    # then they were recorded only, and an action dated Friday that reached the data after Monday's run was in no
    # email at all). late_arriving keeps the full list for the run's JSON.
    out["late_arriving"] = {"actions": []}
    if prev is not None:
        out["late_arriving"]["actions"] = [x for x in late_actions(core, actions, prev["core"], prev["actions"], start)
                                           if x["bill"]["key"] not in new_keys]
    out["late_actions"] = sayable(out["late_arriving"]["actions"])
    out["excluded"]["bills_with_only_bookkeeping"] = sorted(
        {x["bill"]["key"] for x in moved + out["late_arriving"]["actions"]}
        - {x["bill"]["key"] for x in out["actions"] + out["late_actions"]})
    # Amendment text ("Text of amendments", "Text of Senate Amendment 6881") is not listed as such; run.py reads each
    # one's text and lists only those that do something to the statute (amendments.py), which then make the week
    # worth sending.
    out["amendment_candidates"] = list(amendment_candidates or [])
    out["amendments"] = []
    out["quiet"] = not any(out[k] for k in ("new_bills", "actions", "floor", "late_actions"))
    return out
