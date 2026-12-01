import datetime as dt

import pytest

from congress_common import congress, upcoming
from tracker_weekly import coming, render
from tracker_weekly import select as sel

NOW = dt.datetime(2026, 11, 28, 17, 0, tzinfo=dt.timezone.utc)
CORE = {"issue": {"text_patterns": ["paperwork reduction act", r"chapter 35 of title 44"]},
        "bills": [{"key": "119-hr-7934", "match_type": "amends", "title": "Settlement Agreement Information Database Act"},
                  {"key": "119-s-500", "match_type": "related", "title": "Neighbour Act"},
                  {"key": "119-hr-12", "match_type": "exempts", "title": "Farm Forms Act"}]}


def raw_meeting(i, date, title, bills=(), status="Scheduled", committee="House Oversight and Government Reform"):
    return {"date": date, "meetingStatus": status, "chamber": "House", "eventId": i, "congress": 119, "title": title,
            "type": "Hearing", "committees": [{"name": committee}],
            "relatedItems": {"bills": [{"congress": 119, "type": t, "number": n} for t, n in bills]}}


@pytest.fixture
def fetchers(monkeypatch):
    monkeypatch.setenv("CONGRESS_API_KEY", "x")
    ms = [raw_meeting(1, "2026-12-02T15:00:00Z", "Markup of H.R. 7934", bills=[("HR", 7934)]),
          raw_meeting(2, "2026-12-03T15:00:00Z", "Cutting red tape: the Paperwork Reduction Act at 45",
                      committee="House Oversight and Government Reform Subcommittee on Economic Growth, Energy Policy, and Regulatory Affairs"),
          raw_meeting(3, "2026-12-03T15:00:00Z", "Neighbour hearing", bills=[("S", 500)]),          # related: not relevant
          raw_meeting(4, "2026-12-04T15:00:00Z", "Unrelated hearing"),
          raw_meeting(5, "2026-12-02T15:00:00Z", "Markup of H.R. 12", bills=[("HR", 12)], status="Postponed")]
    monkeypatch.setattr(congress, "meetings", lambda c, since, until: ms)
    monkeypatch.setattr(upcoming, "floor_entries", lambda now, c, errors: [
        {"key": "119-hr-12", "floor_text": "Farm Forms Act", "week": "2026-11-30"},   # the schedule's floor-text: the title alone
        {"key": "119-hr-99", "floor_text": "H.R. 99 - Post Office naming", "week": "2026-11-30"},
        {"key": "119-hr-98", "floor_text": "H.R. 98 - amends chapter 35 of title 44", "week": "2026-12-07",
         "senate_changes": True}])


@pytest.mark.real_collect
def test_relevant_by_the_trackers_own_screen(fetchers):
    cu = coming.collect(CORE, NOW)
    got = {x["id"]: x["why"] for x in cu["items"]}
    assert got == {"meeting-house-1": "lists H.R. 7934", "meeting-house-2": "matches the issue's text patterns",
                   "floor-119-hr-12": "a bill the tracker follows", "floor-119-hr-98": "matches the issue's text patterns"}
    assert cu["excluded"] == {"Coming up: meeting not Scheduled": 1} and cu["meetings_checked"] and cu["note"] is None


@pytest.mark.real_collect
def test_without_the_key_only_the_floor_is_checked_and_recorded(fetchers, monkeypatch):
    monkeypatch.delenv("CONGRESS_API_KEY")
    monkeypatch.setattr(congress, "meetings", lambda *a: pytest.fail("meetings fetched without a key"))
    cu = coming.collect(CORE, NOW)
    assert [x["id"] for x in cu["items"]] == ["floor-119-hr-12", "floor-119-hr-98"]
    assert not cu["meetings_checked"] and "CONGRESS_API_KEY" in cu["note"]
    assert coming.record(cu, {"new_bills": [], "actions": [], "late_actions": []})["note"] == cu["note"]


@pytest.mark.real_collect
def test_email_section_house_rules(fetchers):
    cu = coming.collect(CORE, NOW)
    wk = {"new_bills": [], "actions": [{"bill": {"key": "119-hr-12"}}], "late_actions": []}   # H.R. 12 already above
    items = coming.shown(cu, wk)
    # by date; H.R. 12, already above, keeps its floor line (nothing else in the email says it is coming to the floor)
    assert [x["id"] for x in items] == ["floor-119-hr-12", "meeting-house-1", "meeting-house-2", "floor-119-hr-98"]
    lines = [l for x in items for l in upcoming.coming_up_block(x, "")]
    assert lines == [
        "- Week of Nov 30 · House floor · [H.R. 12](https://www.congress.gov/bill/119th-congress/house-bill/12) Farm Forms Act",
        "- Wed Dec 2 · House Oversight · Markup of H.R. 7934 ([House markup](https://www.congress.gov/event/119th-congress/house-event/1))",
        "- Thu Dec 3 · House Oversight (subcommittee hearing) · Cutting red tape: the Paperwork Reduction Act at 45 "
        "([House hearing](https://www.congress.gov/event/119th-congress/house-event/2))",
        "- Week of Dec 7 · House floor · Vote on the Senate's changes to [H.R. 98](https://www.congress.gov/bill/119th-congress/house-bill/98) "
        "H.R. 98 - amends chapter 35 of title 44"]
    assert not any("Hearing:" in l or "Subcommittee on" in l or "  \n" in l for l in lines)
    rec = coming.record(cu, wk)
    assert {x["id"]: x["in_email"] for x in rec["items"]}["floor-119-hr-12"] is True   # its Coming up line


@pytest.mark.real_collect
def test_recheck_drops_a_meeting_canceled_before_send(fetchers, monkeypatch):
    cu = coming.collect(CORE, NOW)
    monkeypatch.setattr(congress, "meeting_detail_fresh", lambda m: {"meetingStatus": "Canceled" if m["eventId"] == 1 else "Scheduled"})
    coming.recheck(cu)
    wk = {"new_bills": [], "actions": [], "late_actions": []}
    assert "meeting-house-1" not in [x["id"] for x in coming.shown(cu, wk)] and cu["rechecked_at"]
    assert cu["changes"] == ["meeting-house-1: Scheduled -> Canceled"]


def test_section_sits_after_the_lists_and_before_the_footer():
    s = {"core": {"bills": [{"key": "119-hr-1", "match_type": "amends", "title": "One Act", "bill_type": "hr", "number": 1,
                             "first_seen_at": "2026-01-01T00:00:00+00:00"}]},
         "actions": {"119-hr-1": [{"date": "2026-11-18", "text": "Passed/agreed to in House: On passage Passed by voice vote."}]}}
    mon = dt.date(2026, 11, 16)
    wk = sel.week(s, None, mon)
    item = {"id": "floor-119-hr-2", "kind": "bill", "bill_key": "119-hr-2", "label": "H.R. 2", "title": "Two Act",
            "url": "https://www.congress.gov/bill/119th-congress/house-bill/2", "floor_week": "2026-11-30"}
    body = render.body("pra", "Paperwork Reduction Act", mon, wk, "g", sel.eastern_date, coming=[item])
    lines = body.splitlines()
    i = lines.index("## Coming up")
    assert lines[i + 2] == "- Week of Nov 30 · House floor · [H.R. 2](https://www.congress.gov/bill/119th-congress/house-bill/2) Two Act"
    assert lines[-1].startswith("[How this is made]") and i > lines.index("## What happened this week")
    assert "## Coming up" not in render.body("pra", "Paperwork Reduction Act", mon, wk, "g", sel.eastern_date)


@pytest.mark.real_collect
def test_everything_considered_is_recorded(fetchers):
    cu = coming.collect(CORE, NOW)
    rec = coming.record(cu, {"new_bills": [], "actions": [], "late_actions": []})
    assert len(rec["considered"]) == 4 + 3                    # meetings in the window and Scheduled, then floor bills
    assert rec["considered"][0] == "2026-12-02 meeting-house-1: Markup of H.R. 7934"


@pytest.mark.real_collect
def test_a_floor_bill_shows_the_schedules_title_when_the_trackers_is_stale(fetchers, monkeypatch):
    # Congress.gov's display title can lag (H.R. 5334 stayed "SEED Act" Aug 7 - Sep 19, 2026 though its text changed).
    # Made-up schedule: the tracker still has the old title; the House schedule names the bill by its new one.
    monkeypatch.setattr(upcoming, "floor_entries", lambda now, c, errors: [
        {"key": "119-hr-12", "floor_text": "Farm and Ranch Forms Act of 2026, as amended",
         "floor_title": "Farm and Ranch Forms Act of 2026", "week": "2026-11-30"}])
    x = next(x for x in coming.collect(CORE, NOW)["items"] if x["id"] == "floor-119-hr-12")
    assert x["title"] == "Farm and Ranch Forms Act of 2026"
    monkeypatch.setattr(upcoming, "floor_entries", lambda now, c, errors: [
        {"key": "119-hr-12", "floor_text": "Farm Forms Act of 2026, as amended", "week": "2026-11-30"}])
    x = next(x for x in coming.collect(CORE, NOW)["items"] if x["id"] == "floor-119-hr-12")
    assert x["title"] == "Farm Forms Act"       # same title (title_key ignores the year): the tracker's kept
