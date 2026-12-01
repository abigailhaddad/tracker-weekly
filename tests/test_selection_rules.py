"""The selection rules, on the real cases from the Nov 23-29, 2026 dry run (data published Nov 30, 23:42 UTC).

- New bills are bills of the sitting Congress introduced during the week. H.R. 4040 (110th), H.R. 2552 (111th) and
  S. 1720 (112th) dropped out of the PRA data on Nov 24 and came back on Nov 25 with first_seen_at reset to Nov 25;
  the email listed them as new bills. A bill from an earlier Congress is never in an email.
- Anything dated before the week goes in "Found this week, dated earlier", with its date, and is never the top item
  or a new bill: S. 69's Nov 18 committee approval (S. 69 first found Nov 24) led the PRA email; H.R. 11055
  (introduced Nov 18, found Nov 25) led the Privacy Act email; H.R. 11100 (introduced Nov 19, found Nov 25) was
  under New bills.
- Sponsor names with a suffix: "Rep. Pallone, Frank, Jr. [D-NJ-6]" came out "Rep. Frank, Jr. Pallone".
"""
import datetime as dt

import pytest

from tracker_weekly import llm, opening, render, run
from tracker_weekly import select as sel

WEEK = dt.date(2026, 11, 23)
AS_OF = dt.datetime(2026, 12, 2, 12, tzinfo=dt.timezone.utc)


def bill(key, introduced, first_seen, title, match_type="references", sponsor="Rep. Doe, Jane [D-NY-1]"):
    c, t, n = key.split("-")
    return {"key": key, "match_type": match_type, "first_seen_at": first_seen, "introduced_date": introduced,
            "title": title, "congress": int(c), "bill_type": t, "number": int(n), "sponsor_name": sponsor,
            "congress_url": f"https://www.congress.gov/bill/{c}th-congress/x/{n}"}


def act(date, text, committees=None):
    return {"date": date, "text": text, **({"committees": committees} if committees else {})}


# as published Nov 30 (dataset commit 92bf608c)
OLD_4040 = bill("110-hr-4040", "2007-11-01", "2026-11-25T20:01:22+00:00", "Consumer Product Safety Improvement Act of 2008",
                sponsor="Rep. Rush, Bobby L. [D-IL-1]")
OLD_2552 = bill("111-hr-2552", "2009-05-21", "2026-11-25T20:01:22+00:00", "Medical Waste Management Act of 2009", "exempts",
                sponsor="Rep. Pallone, Frank, Jr. [D-NJ-6]")
OLD_1720 = bill("112-s-1720", "2011-10-17", "2026-11-25T20:01:22+00:00", "Jobs Through Growth Act",
                sponsor="Sen. McCain, John [R-AZ]")
S69 = bill("119-s-69", "2025-01-09", "2026-11-24T20:44:47+00:00", "COLLUDE Act", sponsor="Sen. Schmitt, Eric [R-MO]")
HR11100 = bill("119-hr-11100", "2026-11-19", "2026-11-25T20:01:22+00:00", "Digital Infrastructure Security Act of 2026",
               "exempts", sponsor="Rep. Harrigan, Pat [R-NC-10]")
HR11157 = bill("119-hr-11157", "2026-11-24", "2026-11-25T20:01:22+00:00", "RSI Safety Act of 2026", "exempts",
               sponsor="Rep. Gottheimer, Josh [D-NJ-5]")
HR11055 = bill("119-hr-11055", "2026-11-18", "2026-11-25T20:01:22+00:00", "BRIDGE AI Act", sponsor="Rep. Fong, Vince [R-CA-20]")
OLD_KNOWN = bill("119-hr-500", "2025-02-01", "2025-09-22T14:00:00+00:00", "Long Known Act")

COMMERCE = ["Commerce, Science, and Transportation Committee"]
ACTIONS = {
    "110-hr-4040": [act("2008-08-14", "Became Public Law No: 110-314.")],
    "111-hr-2552": [act("2009-05-21", "Introduced in House")],
    "112-s-1720": [act("2011-10-17", "Introduced in Senate")],
    "119-s-69": [act("2025-01-09", "Introduced in Senate"),
                 act("2026-11-18", "Committee on Commerce, Science, and Transportation. Ordered to be reported with an "
                     "amendment in the nature of a substitute favorably.", COMMERCE),
                 act("2026-11-20", "Placed on Senate Legislative Calendar under General Orders. Calendar No. 724.")],
    "119-hr-11100": [act("2026-11-19", "Introduced in House"),
                     act("2026-11-19", "Referred to the House Committee on Energy and Commerce.", ["Energy and Commerce Committee"])],
    "119-hr-11157": [act("2026-11-24", "Introduced in House"),
                     act("2026-11-24", "Referred to the House Committee on Science, Space, and Technology.",
                         ["Science, Space, and Technology Committee"])],
    "119-hr-11055": [act("2026-11-18", "Introduced in House"),
                     act("2026-11-18", "Referred to the House Committee on Homeland Security.", ["Homeland Security Committee"])],
}


def snap(bills, actions):
    return {"core": {"bills": bills, "generated_at": "2026-11-30T23:42:03+00:00"}, "actions": actions,
            "commit": "c", "commit_date": "2026-11-30T23:42:19.000Z", "generated_at": "2026-11-30T23:42:03+00:00"}


NOW = snap([OLD_4040, OLD_2552, OLD_1720, S69, HR11100, HR11157, OLD_KNOWN], ACTIONS)
# the previous email's data (Nov 23): none of the bills found Nov 24-25 (the three old ones had dropped out then)
PREV = snap([OLD_KNOWN], {})


def keys(items):
    return [x["bill"]["key"] for x in items]


def test_earlier_congress_bills_are_never_new_and_never_anywhere_in_the_email():
    wk = sel.week(NOW, PREV, WEEK)
    everything = keys(wk["new_bills"]) + keys(wk["actions"]) + keys(wk["late_actions"])
    for k in ("110-hr-4040", "111-hr-2552", "112-s-1720"):
        assert k not in everything
    assert wk["excluded"]["found_this_week_earlier_congress"] == ["110-hr-4040", "111-hr-2552", "112-s-1720"]
    body = render.body("pra", "Paperwork Reduction Act", WEEK, wk, "g", sel.eastern_date)
    assert "Congress)" not in body and "Consumer Product Safety" not in body and "Pallone" not in body


def test_an_earlier_congress_bill_is_left_out_even_with_an_action_dated_in_the_week():
    odd = bill("118-hr-10500", "2024-12-01", "2026-11-25T20:01:22+00:00", "Old Act")
    s = snap([odd], {"118-hr-10500": [act("2026-11-24", "Something."), act("2026-11-20", "Something earlier.")]})
    wk = sel.week(s, snap([], {}), WEEK)
    assert wk["new_bills"] == wk["actions"] == wk["late_actions"] == [] and wk["quiet"]
    assert wk["excluded"]["actions_on_earlier_congress_bills"] == 1


def test_only_bills_introduced_in_the_week_are_new():
    wk = sel.week(NOW, PREV, WEEK)
    assert keys(wk["new_bills"]) == ["119-hr-11157"]          # introduced Nov 24
    assert wk["excluded"]["found_this_week_introduced_earlier"] == ["119-hr-11100", "119-s-69"]


def test_a_bill_found_this_week_but_introduced_earlier_is_late_with_its_date():
    """H.R. 11100: introduced Nov 19, first in the data Nov 25. Its introduction is in the late section, dated."""
    wk = sel.week(NOW, PREV, WEEK)
    assert "119-hr-11100" in keys(wk["late_actions"]) and "119-hr-11100" not in keys(wk["new_bills"])
    body = render.body("pra", "Paperwork Reduction Act", WEEK, wk, "g", sel.eastern_date)
    week_part, late_part = body.split("## Found this week, dated earlier", 1)
    assert "11100" not in week_part
    assert "- Nov 19: Introduced and sent to House Energy and Commerce" in late_part


def test_s69s_committee_approval_dated_before_the_week_is_late_not_the_weeks_news():
    wk = sel.week(NOW, PREV, WEEK)
    late = {x["bill"]["key"]: x for x in wk["late_actions"]}
    assert [a["date"] for a in late["119-s-69"]["actions"]] == ["2026-11-18", "2026-11-20"]   # not the 2025 introduction
    assert "119-s-69" not in keys(wk["actions"]) + keys(wk["new_bills"])
    f = opening.facts("Paperwork Reduction Act", WEEK, wk, NOW["core"])
    text = opening.facts_text(f)
    assert "S. 69" not in text and "11100" not in text and "2026-11-18" not in text
    assert "found_this_week_but_dated_earlier" not in f


def test_a_bill_found_this_week_with_an_action_in_the_week_is_listed_under_that_action():
    found = bill("119-hr-900", "2026-03-01", "2026-11-25T20:01:22+00:00", "Found Late Act")
    s = snap([found], {"119-hr-900": [act("2026-03-01", "Introduced in House"),
                                      act("2026-11-25", "Passed/agreed to in House: On passage Passed by voice vote.")]})
    wk = sel.week(s, snap([], {}), WEEK)
    assert keys(wk["actions"]) == ["119-hr-900"] and wk["new_bills"] == [] and wk["late_actions"] == []
    assert [a["date"] for a in wk["actions"][0]["actions"]] == ["2026-11-25"]


def test_late_items_need_no_absence_from_earlier_emails():
    """Emails stand alone: a late line is judged only against the previous email's data, so one an example edition
    (posts/) already showed can be listed again, in the late section, never as this week's news."""
    wk = sel.week(NOW, PREV, WEEK)
    assert "119-s-69" in keys(wk["late_actions"])
    in_prev = sel.week(NOW, snap(NOW["core"]["bills"], ACTIONS), WEEK)   # the previous email's data had them
    assert in_prev["late_actions"] == []


# --- the lead: only from the week's own items ----------------------------------------------------

def only_late():
    """The Privacy Act data for Nov 23-29: H.R. 11055 (introduced Nov 18) is the only item, found Nov 25."""
    return snap([HR11055], {"119-hr-11055": ACTIONS["119-hr-11055"]})


def test_an_email_of_only_late_items_has_no_top_item_and_calls_no_model_for_one(monkeypatch):
    s = only_late()
    monkeypatch.setattr(run.data, "snapshot", lambda slug, as_of, cache=None: s if as_of > dt.datetime(
        2026, 11, 26, tzinfo=dt.timezone.utc) else snap([], {}))
    asked = []
    from tracker_weekly import does

    def fake(model_cls, system, user, effort, max_tokens=4000):
        asked.append(model_cls.__name__)
        if model_cls is does.DoesList:
            return model_cls(bills=[])
        raise AssertionError("the opening must not be written from late items")
    monkeypatch.setattr(llm, "_parse", fake)
    monkeypatch.setattr(opening, "add_passages", lambda *a, **k: None)
    e = run.build("privacy", WEEK, AS_OF, use_llm=True)
    assert e["meta"]["quiet"] is False
    assert e["opening"]["status"] == "skipped" and "Opening" not in asked
    assert "## Top item" not in e["body"] and "## New bills" not in e["body"]
    late = e["body"].split("## Found this week, dated earlier", 1)[1]
    assert "H.R. 11055" in late and "- Nov 18: Introduced and sent to House Homeland Security" in late
    assert e["subject"] == "Privacy Act of 1974"                        # no top item: the name alone


def test_has_week_items():
    assert not opening.has_week_items(sel.week(only_late(), snap([], {}), WEEK), WEEK)
    assert opening.has_week_items(sel.week(NOW, PREV, WEEK), WEEK)     # H.R. 11157, introduced Nov 24
    early_floor = {"granule_id": "CREC-2026-11-20-pt1-PgS1", "date": "2026-11-20", "chamber": "SENATE", "title": "X"}
    wk = sel.week(only_late(), snap([], {}), WEEK, floor=[early_floor])
    assert not opening.has_week_items(wk, WEEK)                       # a Record section dated before the week


def test_a_lead_on_a_bill_keeps_that_bills_late_lines_in_the_late_section():
    b = bill("119-hr-700", "2026-01-05", "2025-09-22T14:00:00+00:00", "Both Act")
    prev = snap([b], {"119-hr-700": [act("2026-01-05", "Introduced in House")]})
    now = snap([b], {"119-hr-700": [act("2026-01-05", "Introduced in House"),
                                    act("2026-11-20", "Received in the Senate."),
                                    act("2026-11-25", "Passed/agreed to in Senate: Passed Senate without amendment by "
                                        "Unanimous Consent.")]})
    wk = sel.week(now, prev, WEEK)
    body = render.body("pra", "Paperwork Reduction Act", WEEK, wk, "g", sel.eastern_date,
                       opening="The Senate passed H.R. 700 on November 25. It cites the Paperwork Reduction Act.",
                       does={"119-hr-700": "Cites the act."})
    top, late = body.split("## Found this week, dated earlier", 1)
    assert "[H.R. 700](" in top and "Nov 25" not in late
    assert "- Nov 20: Received in the Senate" in late
    assert "Cites the act." not in body                                 # the lead already says what it does


# --- member names --------------------------------------------------------------------------------

@pytest.mark.parametrize("listed,shown", [
    ("Rep. Pallone, Frank, Jr. [D-NJ-6]", "Rep. Frank Pallone Jr. (D-NJ)"),
    ("Sen. King, Angus S., Jr. [I-ME]", "Sen. Angus S. King Jr. (I-ME)"),
    ("Rep. Kennedy, Joseph P., III [D-MA-4]", "Rep. Joseph P. Kennedy III (D-MA)"),
    ("Rep. Weber, Randy K., Sr. [R-TX-14]", "Rep. Randy K. Weber Sr. (R-TX)"),
    ("Rep. Carney, John C., Jr. [D-DE-At Large]", "Rep. John C. Carney Jr. (D-DE)"),
    ("Rep. Hageman, Harriet M. [R-WY-At Large]", "Rep. Harriet M. Hageman (R-WY)"),
    ("Del. Norton, Eleanor Holmes [D-DC-At Large]", "Del. Eleanor Holmes Norton (D-DC)"),
    ("Rescom. Hernández, Pablo [D-PR-At Large]", "Resident Commissioner Pablo Hernández (D-PR)"),
    ("Rep. Cloud, Michael [R-TX-27]", "Rep. Michael Cloud (R-TX)"),
    ("Sen. Schmitt, Eric [R-MO]", "Sen. Eric Schmitt (R-MO)"),
    ("Rep. Herseth Sandlin, Stephanie [D-SD-At Large]", "Rep. Stephanie Herseth Sandlin (D-SD)"),
])
def test_member_names(listed, shown):
    assert render.member(listed) == shown


def test_the_lead_names_suffixed_and_at_large_members_as_the_list_does():
    f = {"x": [{"sponsor": opening.sponsor({"sponsor_name": "Rep. Pallone, Frank, Jr. [D-NJ-6]"})},
               {"sponsor": opening.sponsor({"sponsor_name": "Rep. Hageman, Harriet M. [R-WY-At Large]"})}]}
    assert f["x"][0]["sponsor"]["name"] == "Rep. Frank Pallone Jr."
    assert opening.members(f) == {"Pallone": "D-NJ", "Hageman": "R-WY"}
    assert opening.label_members("Rep. Harriet M. Hageman introduced it.", opening.members(f)) == \
        "Rep. Harriet M. Hageman (R-WY) introduced it."
