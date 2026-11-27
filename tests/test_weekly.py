import datetime as dt

import pytest

from tracker_weekly import render, run
from tracker_weekly import select as sel

MON = dt.date(2026, 11, 16)


def bill(key, match_type="references", first_seen="2026-09-22T14:00:00+00:00", title="A bill", **kw):
    c, t, n = key.split("-")
    return {"key": key, "match_type": match_type, "first_seen_at": first_seen, "title": title, "congress": int(c),
            "bill_type": t, "number": int(n), "introduced_date": "2026-01-01",
            "congress_url": f"https://www.congress.gov/bill/{c}th-congress/x/{n}", **kw}


BACKFILL = bill("119-hr-1", first_seen="2026-09-22T14:00:00+00:00")  # sets the issue's backfill day


def snap(bills, actions=None, speeches=None):
    return {"core": {"bills": [BACKFILL] + bills, "speeches": speeches or [], "generated_at": "2026-11-23T00:00:00+00:00"},
            "actions": actions or {}, "commit": "c", "commit_date": "d", "generated_at": "g"}


def act(date, text="Referred to committee."):
    return {"date": date, "text": text}


# --- week boundaries -------------------------------------------------------------------------

def test_week_is_monday_through_sunday_inclusive():
    assert sel.week_bounds(MON) == (dt.date(2026, 11, 16), dt.date(2026, 11, 22))


def test_week_must_start_on_monday():
    with pytest.raises(ValueError):
        sel.week_bounds(dt.date(2026, 11, 17))


@pytest.mark.parametrize("today,expected", [
    (dt.date(2026, 11, 23), MON),             # Monday: the week that ended yesterday
    (dt.date(2026, 11, 27), MON),             # later that week: still the last full week
    (dt.date(2026, 11, 29), MON),             # Sunday: the current week isn't over
    (dt.date(2026, 11, 30), dt.date(2026, 11, 23)),
])
def test_last_full_week(today, expected):
    assert sel.last_full_week(today) == expected


def test_actions_on_the_edges_are_in_and_just_outside_are_out():
    s = snap([bill("119-hr-2")], {"119-hr-2": [act("2026-11-15"), act("2026-11-16"), act("2026-11-22"), act("2026-11-23")]})
    wk = sel.week(s, None, MON)
    assert [a["date"] for a in wk["actions"][0]["actions"]] == ["2026-11-16", "2026-11-22"]


def test_floor_edges():
    sp = [{"granule_id": g, "date": d, "mention_kind": "speech", "title": "T"} for g, d in
          [("a", "2026-11-15"), ("b", "2026-11-16"), ("c", "2026-11-22"), ("d", "2026-11-23")]]
    assert [s["granule_id"] for s in sel.week(snap([], speeches=sp), None, MON)["floor"]] == ["b", "c"]


def test_first_seen_uses_us_eastern_date():
    # 2026-11-23 03:00 UTC is still Sunday 2026-11-22 in Washington; 2026-11-17 04:30 UTC is Monday evening... of the 16th.
    late_sunday = bill("119-hr-3", first_seen="2026-11-23T03:00:00+00:00")
    early_monday_utc = bill("119-hr-4", first_seen="2026-11-16T03:00:00+00:00")  # Sunday 15th, Eastern
    wk = sel.week(snap([late_sunday, early_monday_utc]), None, MON)
    assert [x["bill"]["key"] for x in wk["new_bills"]] == ["119-hr-3"]


def test_cli_rejects_a_week_that_has_not_ended(tmp_path):
    with pytest.raises(SystemExit):
        run.main(["--issue", "jones_act", "--week", "2026-11-23", "--as-of", "2026-11-27T12:00:00Z", "--out", str(tmp_path)])


# --- quiet weeks -----------------------------------------------------------------------------

def test_quiet_week_has_no_email(monkeypatch, tmp_path):
    s = snap([bill("119-hr-2")], {"119-hr-2": [act("2026-10-01")]})
    monkeypatch.setattr(run.data, "snapshot", lambda slug, as_of, cache=None: s)
    sent = []
    monkeypatch.setitem(__import__("sys").modules, "topic_mail", type("M", (), {"send": lambda *a, **k: sent.append(a)}))
    e = run.build("jones_act", MON, dt.datetime(2026, 11, 23, 15, tzinfo=dt.timezone.utc))
    assert e["meta"]["quiet"] and e["body"] is None and e["subject"] is None
    assert run.main(["--issue", "jones_act", "--week", "2026-11-16", "--as-of", "2026-11-23T15:00:00Z",
                     "--mode", "send", "--out", str(tmp_path)]) == 0
    assert sent == []                               # nothing sent in send mode
    assert not (tmp_path / "2026-11-16_jones_act.md").exists()
    assert (tmp_path / "2026-11-16_jones_act.json").exists()   # the run still records that it was quiet


def test_one_action_makes_a_week_not_quiet():
    s = snap([bill("119-hr-2")], {"119-hr-2": [act("2026-11-18")]})
    assert sel.week(s, None, MON)["quiet"] is False


def test_only_excluded_items_is_still_quiet():
    s = snap([bill("119-hr-2", "related", first_seen="2026-11-17T15:00:00+00:00")], {"119-hr-2": [act("2026-11-18")]},
             [{"granule_id": "g", "date": "2026-11-18", "mention_kind": "none", "title": "T"}])
    wk = sel.week(s, None, MON)
    assert wk["quiet"] is True
    assert wk["excluded"] == {"actions_on_related_or_none_bills": 1, "actions_on_bills_not_in_bill_list": 0,
                              "floor_sections_about_neighbour_only": 1, "new_bills_related_or_none": 1}


# --- related / none exclusion ----------------------------------------------------------------

@pytest.mark.parametrize("match_type,shown", [("amends", True), ("exempts", True), ("references", True),
                                              ("related", False), ("none", False), (None, False)])
def test_related_and_none_bills_are_left_out_everywhere(match_type, shown):
    b = bill("119-hr-2", match_type, first_seen="2026-11-17T15:00:00+00:00")
    old = bill("119-hr-5", match_type)
    s = snap([b, old], {"119-hr-2": [act("2026-11-18")], "119-hr-5": [act("2026-11-18"), act("2026-11-05", "Late.")]})
    prev = snap([b, old], {"119-hr-5": [act("2026-11-18")]})
    wk = sel.week(s, prev, MON)
    assert (len(wk["new_bills"]) == 1) is shown
    assert any(x["bill"]["key"] == "119-hr-5" for x in wk["actions"]) is shown
    assert any(x["bill"]["key"] == "119-hr-5" for x in wk["late_actions"]) is shown


def test_backfill_day_bills_are_not_new():
    s = snap([bill("119-hr-2", first_seen="2026-09-22T20:00:00+00:00")])
    assert sel.new_bills(s["core"], dt.date(2026, 9, 21)) == []


def test_new_bill_is_listed_once_with_its_recent_actions():
    b = bill("119-hr-2", first_seen="2026-11-17T15:00:00+00:00")
    s = snap([b], {"119-hr-2": [act("2026-01-01", "Old."), act("2026-11-01", "Introduced."), act("2026-11-18", "Referred.")]})
    wk = sel.week(s, snap([]), MON)
    assert [a["text"] for a in wk["new_bills"][0]["actions"]] == ["Introduced.", "Referred."]
    assert wk["actions"] == [] and wk["late_actions"] == []


# --- found late ------------------------------------------------------------------------------

def test_late_action_is_reported_once():
    b = bill("119-hr-2")
    prev = snap([b], {"119-hr-2": [act("2026-11-12", "Introduced.")]})
    now = snap([b], {"119-hr-2": [act("2026-11-12", "Introduced."), act("2026-11-13", "Referred to subcommittee.")]})
    wk = sel.week(now, prev, MON)
    assert [a["text"] for a in wk["late_actions"][0]["actions"]] == ["Referred to subcommittee."]
    assert wk["quiet"] is False


def test_record_citation_added_later_is_not_a_new_action():
    b = bill("119-hr-2")
    prev = snap([b], {"119-hr-2": [act("2026-11-12", "Considered under suspension of the rules.")]})
    now = snap([b], {"119-hr-2": [act("2026-11-12", "Considered under suspension of the rules. (consideration: CR H5913-5924)")]})
    assert sel.week(now, prev, MON)["late_actions"] == []


def test_late_floor_section_and_lookback():
    sp_old = {"granule_id": "old", "date": "2024-01-01", "mention_kind": "inserted_text", "title": "T"}
    sp_may = {"granule_id": "may", "date": "2026-05-12", "mention_kind": "speech", "title": "Waiving the Jones Act"}
    sp_new = {"granule_id": "nov", "date": "2026-11-05", "mention_kind": "speech", "title": "T"}
    sp_edge = {"granule_id": "edge", "date": "2026-11-01", "mention_kind": "speech", "title": "T"}  # 15 days before
    wk = sel.week(snap([], speeches=[sp_old, sp_may, sp_new, sp_edge]), snap([]), MON)
    assert [s["granule_id"] for s in wk["late_floor"]] == ["nov"]   # only the two weeks before the week


# --- HTML / Markdown escaping ----------------------------------------------------------------

def test_titles_are_html_escaped():
    out = render.esc('<script>alert("x")</script> R&D Act')
    assert "<" not in out and ">" not in out
    assert "&lt;script&gt;" in out and "R&amp;D" in out


def test_markdown_punctuation_in_titles_is_escaped():
    assert render.esc("A *bold* [link](x) `code` under_score") == r"A \*bold\* \[link\](x) \`code\` under\_score"


def test_rendered_body_escapes_titles_but_keeps_links():
    b = bill("119-hr-2", title="Ships <b>&</b> [Ports] Act", first_seen="2026-11-17T15:00:00+00:00")
    s = snap([b], {"119-hr-2": [act("2026-11-18", "Referred to <Committee> & *others*.")]},
             [{"granule_id": "CREC-2026-11-18-pt1-PgS1", "date": "2026-11-18", "mention_kind": "speech",
               "title": "<i>Jones</i> Act", "chamber": "SENATE", "url": "https://www.govinfo.gov/x",
               "speakers": [{"name": "Doe, <Jane>", "party": "D", "state": "XX"}]}])
    wk = sel.week(s, None, MON)
    body = render.body("jones_act", "Jones Act", MON, wk, "2026-11-23", sel.eastern_date)
    assert "<b>" not in body and "<i>" not in body and "<Committee>" not in body and "<Jane>" not in body
    assert "Ships &lt;b&gt;&amp;&lt;/b&gt; \\[Ports\\] Act" in body
    assert "()" in body
    assert "()" in body


def test_bill_labels():
    assert render.bill_label(bill("119-hr-7934")) == "H.R. 7934 (119th Congress)"
    assert render.bill_label(bill("103-sjres-12")) == "S.J.Res. 12 (103rd Congress)"
    assert render.bill_label(bill("111-s-1")) == "S. 1 (111th Congress)"


def test_issue_topics():
    assert run.ISSUES["jones_act"][0] == "Jones Act"
    assert run.ISSUES["pra"][0] == "Paperwork Reduction Act"
