import datetime as dt

import pytest
from topic_mail import checks, how_url

from tracker_weekly import render, run
from tracker_weekly import select as sel

MON = dt.date(2026, 11, 16)


def bill(key, match_type="exempts", first_seen="2026-09-22T14:00:00+00:00", title="A bill", **kw):
    c, t, n = key.split("-")
    return {"key": key, "match_type": match_type, "first_seen_at": first_seen, "title": title, "congress": int(c),
            "bill_type": t, "number": int(n), "introduced_date": "2026-01-01",
            "congress_url": f"https://www.congress.gov/bill/{c}th-congress/x/{n}", **kw}


BACKFILL = bill("119-hr-1", first_seen="2026-09-22T14:00:00+00:00")  # sets the issue's backfill day


def snap(bills, actions=None):
    return {"core": {"bills": [BACKFILL] + bills, "generated_at": "2026-11-23T00:00:00+00:00"},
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


def test_new_bills_are_the_ones_introduced_in_the_week_on_its_edges():
    """New = introduced during the week (Congress.gov's introduced date), Monday and Sunday included; when the
    tracker found the bill decides nothing."""
    bills = [bill("119-hr-3", introduced_date="2026-11-15", first_seen="2026-11-17T15:00:00+00:00"),
             bill("119-hr-4", introduced_date="2026-11-16", first_seen="2026-11-24T15:00:00+00:00"),
             bill("119-hr-5", introduced_date="2026-11-22"),
             bill("119-hr-6", introduced_date="2026-11-23", first_seen="2026-11-18T15:00:00+00:00"),
             bill("119-hr-7", introduced_date=None, first_seen="2026-11-18T15:00:00+00:00")]
    wk = sel.week(snap(bills), None, MON)
    assert [x["bill"]["key"] for x in wk["new_bills"]] == ["119-hr-4", "119-hr-5"]


def test_cli_rejects_a_week_that_has_not_ended(tmp_path):
    with pytest.raises(SystemExit):
        run.main(["--issue", "jones_act", "--week", "2026-11-23", "--as-of", "2026-11-27T12:00:00Z", "--out", str(tmp_path)])


# --- quiet weeks -----------------------------------------------------------------------------

def test_quiet_week_has_no_email(monkeypatch, tmp_path):
    s = snap([bill("119-hr-2")], {"119-hr-2": [act("2026-10-01")]})
    monkeypatch.setattr(run.data, "snapshot", lambda slug, as_of, cache=None: s)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")   # no key would hold the send (test_llm_hold.py); no call is made
    sent = []
    monkeypatch.setattr(run.data, "freshness", lambda c, d, **k: {"ok": True, "problems": []})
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
    s = snap([bill("119-hr-2", "related", first_seen="2026-11-17T15:00:00+00:00", introduced_date="2026-11-17")],
             {"119-hr-2": [act("2026-11-18")]})
    wk = sel.week(s, None, MON)
    assert wk["quiet"] is True
    assert wk["excluded"] == {"actions_on_related_or_none_bills": 1, "actions_on_bills_not_in_bill_list": 0,
                              "actions_on_earlier_congress_bills": 0, "new_bills_related_or_none": 1,
                              "found_this_week_earlier_congress": [], "found_this_week_introduced_earlier": [], "bills_with_only_bookkeeping": []}


# --- related / none exclusion ----------------------------------------------------------------

@pytest.mark.parametrize("match_type,shown", [("amends", True), ("exempts", True), ("references", True),
                                              ("related", False), ("none", False), (None, False)])
def test_related_and_none_bills_are_left_out_everywhere(match_type, shown):
    b = bill("119-hr-2", match_type, first_seen="2026-11-17T15:00:00+00:00", introduced_date="2026-11-17")
    old = bill("119-hr-5", match_type)
    s = snap([b, old], {"119-hr-2": [act("2026-11-18")], "119-hr-5": [act("2026-11-18"), act("2026-11-05", "Late.")]})
    prev = snap([b, old], {"119-hr-5": [act("2026-11-18")]})
    wk = sel.week(s, prev, MON)
    assert (len(wk["new_bills"]) == 1) is shown
    assert any(x["bill"]["key"] == "119-hr-5" for x in wk["actions"]) is shown
    assert any(x["bill"]["key"] == "119-hr-5" for x in wk["late_arriving"]["actions"]) is shown


def test_backfill_day_bills_are_not_new():
    s = snap([bill("119-hr-2", first_seen="2026-09-22T20:00:00+00:00", introduced_date="2025-03-01")])
    assert sel.new_bills(s["core"], dt.date(2026, 9, 21)) == []


def test_new_bill_is_listed_once_with_its_actions_in_the_week():
    b = bill("119-hr-2", first_seen="2026-11-17T15:00:00+00:00", introduced_date="2026-11-17")
    s = snap([b], {"119-hr-2": [act("2026-11-17", "Introduced."), act("2026-11-18", "Referred.")]})
    wk = sel.week(s, snap([]), MON)
    assert [a["text"] for a in wk["new_bills"][0]["actions"]] == ["Introduced.", "Referred."]
    assert wk["actions"] == [] and wk["late_actions"] == []


# --- dated earlier, arrived late: in the next email, with its date -------------------------
# 2026-11-29: an action dated Friday that reached the tracker's data only after Monday's 23:30 UTC run was in no email:
# not that week's (the snapshot didn't have it) and not the next (dated before its week). Until then these were
# only recorded in the run's JSON.

def test_late_action_goes_in_the_next_email_with_its_date():
    """Fri Nov 13's action first appears after the Nov 9 week's email was built: the Nov 16 week's email lists it,
    under its own heading, dated Nov 13, and it alone makes the week worth sending."""
    b = bill("119-hr-2", title="Late Act")
    prev = snap([b], {"119-hr-2": [act("2026-11-12", "Introduced.")]})
    now = snap([b], {"119-hr-2": [act("2026-11-12", "Introduced."), act("2026-11-13", "Referred to subcommittee.")]})
    wk = sel.week(now, prev, MON)
    assert [a["text"] for a in wk["late_actions"][0]["actions"]] == ["Referred to subcommittee."]
    assert wk["late_arriving"]["actions"] == wk["late_actions"]
    assert wk["quiet"] is False
    rec = run.late_record(wk)
    assert rec["actions"][0]["key"] == "119-hr-2" and rec["actions"][0]["actions"][0]["date"] == "2026-11-13"
    body = render.body("pra", "Paperwork Reduction Act", MON, wk, "g", sel.eastern_date)
    late = body.split("## Found this week, dated earlier", 1)[1]
    assert "Dated in the 14 days before this week and added to the tracker's data this week" in late
    assert "Late Act" in late and "- Nov 13: " in late and "Nov 12" not in body   # only the line that arrived late
    assert "## What happened this week" not in body


def test_late_items_beside_real_news_are_listed_after_the_week_and_amendment_text_is_not():
    news, late = bill("119-hr-3", title="News Act"), bill("119-hr-2", title="Late Act")
    amend = {"granule_id": "nov", "date": "2026-11-18", "mention_kind": "inserted_text", "title": "TEXT OF AMENDMENTS",
             "chamber": "SENATE", "url": "https://www.govinfo.gov/x", "bills": ["119-hr-2"]}
    prev = snap([news, late], {"119-hr-2": [act("2026-11-12", "Introduced.")]})
    now = snap([news, late], {"119-hr-2": [act("2026-11-12", "Introduced."), act("2026-11-13", "Referred.")],
                              "119-hr-3": [act("2026-11-18", "Passed/agreed to in House: On passage Passed by voice vote.")]})
    wk = sel.week(now, prev, MON, amendment_candidates=[amend])
    body = render.body("pra", "Paperwork Reduction Act", MON, wk, "g", sel.eastern_date)
    week_part, late_part = body.split("## Found this week, dated earlier", 1)
    assert "News Act" in week_part and "Late Act" not in week_part
    assert "Late Act" in late_part and "- Nov 13: " in late_part
    assert "text of amendments" not in body.lower()            # amendment text goes through amendments.py instead
    assert "late_floor" not in wk and set(wk["late_arriving"]) == {"actions"}   # the Record is read by date (floor.py)


def test_a_bill_listed_this_week_and_late_gives_what_it_does_once():
    b = bill("119-hr-2", title="Both Act")
    prev = snap([b], {"119-hr-2": [act("2026-11-12", "Introduced.")]})
    now = snap([b], {"119-hr-2": [act("2026-11-12", "Introduced."), act("2026-11-13", "Referred."),
                                  act("2026-11-18", "Passed/agreed to in House: On passage Passed by voice vote.")]})
    wk = sel.week(now, prev, MON)
    body = render.body("pra", "Paperwork Reduction Act", MON, wk, "g", sel.eastern_date, does={"119-hr-2": "Does X."})
    week_part, late_part = body.split("## Found this week, dated earlier", 1)
    assert "Nov 18" in week_part and "Nov 13" in late_part and "Nov 13" not in week_part
    assert body.count("Does X.") == 1 and "Does X." in week_part


def test_an_action_already_in_the_previous_snapshot_is_not_repeated():
    b = bill("119-hr-2", title="Late Act")
    both = {"119-hr-2": [act("2026-11-12", "Introduced."), act("2026-11-13", "Referred.")]}
    wk = sel.week(snap([b], both), snap([b], both), MON)
    assert wk["late_actions"] == [] and wk["quiet"] is True


def test_record_citation_added_later_is_not_a_new_action():
    b = bill("119-hr-2")
    prev = snap([b], {"119-hr-2": [act("2026-11-12", "Considered under suspension of the rules.")]})
    now = snap([b], {"119-hr-2": [act("2026-11-12", "Considered under suspension of the rules. (consideration: CR H5913-5924)")]})
    assert sel.week(now, prev, MON)["late_arriving"]["actions"] == []


# --- HTML / Markdown escaping ----------------------------------------------------------------

def test_titles_are_html_escaped():
    out = render.esc('<script>alert("x")</script> R&D Act')
    assert "<" not in out and ">" not in out
    assert "&lt;script&gt;" in out and "R&amp;D" in out


def test_markdown_punctuation_in_titles_is_escaped():
    assert render.esc("A *bold* [link](x) `code` under_score") == r"A \*bold\* \[link\](x) \`code\` under\_score"


def test_rendered_body_escapes_titles_but_keeps_links():
    b = bill("119-hr-2", title="Ships <b>&</b> [Ports] Act", first_seen="2026-11-17T15:00:00+00:00")
    s = snap([b], {"119-hr-2": [act("2026-11-18", "Referred to <Committee> & *others*.")]})
    wk = sel.week(s, None, MON, floor=[{"granule_id": "CREC-2026-11-18-pt1-PgS1", "date": "2026-11-18", "mention_kind": "speech",
                                        "title": "<i>Jones</i> Act", "chamber": "SENATE", "url": "https://www.govinfo.gov/x",
                                        "speakers": [{"name": "Doe, <Jane>", "party": "D", "state": "XX"}]}])
    body = render.body("jones_act", "Jones Act", MON, wk, "2026-11-23", sel.eastern_date)
    assert "<b>" not in body and "<i>" not in body and "<Committee>" not in body and "<Jane>" not in body
    assert "Ships &lt;b&gt;&amp;&lt;/b&gt; \\[Ports\\] Act" in body
    assert "(https://www.congress.gov/bill/119th-congress/x/2)" in body and "/bill/119-hr-2)" not in body   # one link per bill
    assert "(https://www.govinfo.gov/x)" in body and "/speech/" not in body   # one link per Record section


def test_bill_labels():
    assert render.bill_label(bill("119-hr-7934"), 2026) == "H.R. 7934"
    assert render.bill_label(bill("103-sjres-12"), 2026) == "S.J.Res. 12 (103rd Congress)"   # an earlier Congress says so
    assert render.bill_label(bill("111-s-1"), 2010) == "S. 1"


def test_issue_tags_and_names():
    # (Buttondown tag, name in the email): one tag per issue, the issue's short name; the names are what the emails always said
    assert run.ISSUES == {"jones_act": ("Jones Act", "Jones Act"),
                          "pra": ("Paperwork Reduction Act", "Paperwork Reduction Act"),
                          "privacy": ("Privacy Act", "Privacy Act of 1974")}


# --- plain actions, labels, footer, Record titles ---------------------------------------------------

def test_one_passage_listed_seven_ways_is_one_line_and_procedure_is_dropped():
    from congress_common import actions
    raw = ["Considered under suspension of the rules. (consideration: CR H6270-6273)",
           "DEBATE - The House proceeded with forty minutes of debate on H.R. 7934.",
           "Motion to reconsider laid on the table Agreed to without objection.",
           "Mr. Palmer moved to suspend the rules and pass the bill.",
           "On motion to suspend the rules and pass the bill Agreed to by voice vote. (text: CR H6270-6271)",
           "Passed/agreed to in House: On motion to suspend the rules and pass the bill Agreed to by voice vote. (text: CR H6270-6271)"]
    acts = [act("2026-11-18", t) for t in raw] + [act("2026-11-19", "Received in the Senate.")]
    assert actions.lines(acts, "hr") == [("2026-11-18", "Passed the House by voice vote"), ("2026-11-19", "Received in the Senate")]


def test_committee_approval_report_and_calendar_become_one_line():
    from congress_common import actions
    acts = [dict(act("2026-11-18", "Committee on Commerce, Science, and Transportation. Ordered to be reported with an "
                     "amendment in the nature of a substitute favorably."), committees=["Commerce, Science, and Transportation Committee"]),
            act("2026-11-20", "Committee on Commerce, Science, and Transportation. Reported by Senator Cruz with an amendment "
                "in the nature of a substitute. Without written report."),
            act("2026-11-20", "Placed on Senate Legislative Calendar under General Orders. Calendar No. 724.")]
    assert actions.lines(acts, "s") == [("2026-11-18", "Approved by Senate Commerce, with changes")]


def test_introduction_and_referral_merge_and_at_most_two_lines():
    from congress_common import actions
    acts = [act("2026-11-10", "Introduced in House"),
            dict(act("2026-11-10", "Referred to the House Committee on Transportation and Infrastructure."),
                 committees=["Transportation and Infrastructure Committee"])]
    assert actions.lines(acts, "hr") == [("2026-11-10", "Introduced and sent to House Transportation and Infrastructure")]
    more = acts + [act("2026-11-12", "Passed/agreed to in House: On passage Passed by the Yeas and Nays: 400 - 20 (Roll no. 9)."),
                   act("2026-11-13", "Received in the Senate."), act("2026-11-14", "Became Public Law No: 119-99.")]
    assert actions.lines(more, "hr") == [("2026-11-12", "Passed the House, 400–20"), ("2026-11-14", "Became law (Public Law 119-99)")]
    assert actions.plain(act("2026-11-12", "On motion that the House disagree to the Senate amendment, and agree to a "
                             "conference Agreed to without objection.")) is None


def test_procedure_only_week_still_shows_one_line():
    from congress_common import actions
    acts = [act("2026-11-20", "Placed on Senate Legislative Calendar under General Orders. Calendar No. 724.")]
    assert actions.lines(acts, "s") == [("2026-11-20", "Placed on the calendar")]


def test_no_topic_labels_and_code_only_footer():
    b = bill("119-hr-2", match_type="exempts", first_seen="2026-11-17T15:00:00+00:00")
    s = snap([b], {"119-hr-2": [act("2026-11-18", "Introduced in House")]})
    body = render.body("jones_act", "Jones Act", MON, sel.week(s, None, MON), "g", sel.eastern_date)
    assert "exempts from" not in body and "Claude" not in body
    assert not checks.footer_problems(body, how_url("jones-act"), "https://github.com/abigailhaddad/tracker-weekly", claude=False)
    with_does = render.body("jones_act", "Jones Act", MON, sel.week(s, None, MON), "g", sel.eastern_date,
                            does={"119-hr-2": "Exempts things."})
    assert not checks.footer_problems(with_does, how_url("jones-act"), "https://github.com/abigailhaddad/tracker-weekly", claude=True)
    no_text = render.body("jones_act", "Jones Act", MON, sel.week(s, None, MON), "g", sel.eastern_date,
                          does={"119-hr-2": "Text not yet available."})
    assert "Text not yet available." in no_text and "Claude" not in no_text


def test_all_caps_record_titles_get_sentence_case():
    assert render.sentence_case("SETTLEMENT AGREEMENT INFORMATION DATABASE ACT OF 2026",
                                ["Settlement Agreement Information Database Act of 2026"]) == \
        "Settlement Agreement Information Database Act of 2026"
    assert render.sentence_case("WAIVING THE JONES ACT FOR PUERTO RICO", []) == "Waiving the Jones Act for Puerto Rico"
    assert render.sentence_case("Already Mixed", []) == "Already Mixed"
    # a bill's name not in the email's own list keeps Title Case (Nov 16 PRA example: "Weather research and ...")
    assert render.sentence_case("WEATHER RESEARCH AND FORECASTING INNOVATION REAUTHORIZATION ACT OF 2026", []) == \
        "Weather Research and Forecasting Innovation Reauthorization Act of 2026"
    assert render.sentence_case("SURVIVOR JUSTICE TAX PREVENTION ACT--CONTINUED", []) == \
        "Survivor Justice Tax Prevention Act — continued"


def test_the_leads_bill_is_linked_there_and_not_listed_again():
    lead_bill = bill("119-hr-7934", title="Settlement Act", first_seen="2026-09-01T15:00:00+00:00")
    other = bill("119-s-69", title="Other Act", first_seen="2026-09-01T15:00:00+00:00")
    s = snap([lead_bill, other], {"119-hr-7934": [act("2026-11-18", "Passed/agreed to in House: On passage Passed by voice vote.")],
                                  "119-s-69": [act("2026-11-18", "Read twice and referred to the Committee on Finance.")]})
    wk = sel.week(s, None, MON, floor=[{"granule_id": "CREC-1", "date": "2026-11-18", "mention_kind": "text",
                                        "title": "SETTLEMENT ACT", "chamber": "HOUSE", "url": "https://www.govinfo.gov/y",
                                        "bills": ["119-hr-7934"]}])
    body = render.body("pra", "Paperwork Reduction Act", MON, wk, "g", sel.eastern_date,
                       opening="The House passed H.R. 7934 by voice vote on November 18. It would set up a database.")
    assert body.startswith("## Top item\n\nThe House passed [H.R. 7934](https://www.congress.gov/bill/119th-congress/x/7934) by voice")
    parts = body.split("\n\n")
    # 2026-11-30: no link to the issue tracker's site; the footer is last
    assert "legislative-issue-tracker" not in body and parts[-1].startswith("Written with Claude.")
    assert body.count("7934") == 2                       # the lead's text and its link, nothing below
    assert "**[S. 69]" in body and "## What else happened this week" in body   # the lead named a bill
    assert "## On the floor" not in body                 # the Record section was only about the lead's bill
    two = render.body("pra", "Paperwork Reduction Act", MON, wk, "g", sel.eastern_date,
                      opening="H.R. 7934 passed and S. 69 went to committee.")
    assert "**[H.R. 7934]" in two and "**[S. 69]" in two      # a lead naming two bills changes nothing below
    assert "## What else happened this week" in two
    plain = render.body("pra", "Paperwork Reduction Act", MON, wk, "g", sel.eastern_date)
    assert "## What happened this week" in plain and "What else" not in plain             # no lead
    vague = render.body("pra", "Paperwork Reduction Act", MON, wk, "g", sel.eastern_date,
                        opening="Two bills moved on the Paperwork Reduction Act this week.")
    assert "## What happened this week" in vague                                           # a lead naming no bill


# --- held sends fail the run -------------------------------------------------------------------

WRITE_POST = run.posts.write_post


def fake_e():
    meta = {"quiet": False, "topic": "Jones Act", "commit": "abc", "commit_date": "2026-11-20T00:00:00Z",
            "counts": {}, "record": {"hold": []}}
    return {"meta": meta, "subject": "Jones Act: Senate panel approves S. 69", "body": "Body.", "opening": None,
            "coming": {"changes": []}, "rebuild": lambda: "Body."}


@pytest.fixture
def held_env(monkeypatch, tmp_path):
    sent = []
    monkeypatch.setattr(run, "build", lambda *a, **k: fake_e())
    monkeypatch.setattr(run.coming, "recheck", lambda cu: None)
    monkeypatch.setattr(run.data, "freshness", lambda c, d, **k: {"ok": False, "problems": ["tracker data is 50 hours old"]})
    monkeypatch.setattr(run.posts, "write_post", lambda *a, **k: sent.append("post") or tmp_path / "post.md")
    monkeypatch.setitem(__import__("sys").modules, "topic_mail", type("M", (), {
        "send": staticmethod(lambda *a, mode, **k: sent.append(mode) or {"action": mode, "status": "draft"})}))
    args = ["--issue", "jones_act", "--week", "2026-11-16", "--as-of", "2026-11-23T15:00:00Z", "--out", str(tmp_path)]
    return sent, args


def test_held_send_saves_the_draft_and_exits_3(held_env, capsys):
    sent, args = held_env
    assert run.main(args + ["--mode", "send"]) == 3
    assert sent == ["draft"]                         # the draft is still saved; no post
    err = capsys.readouterr().err
    assert "HELD" in err and "50 hours old" in err


def test_example_and_dry_run_never_fail_on_stale_data(held_env):
    sent, args = held_env
    assert run.main(args + ["--mode", "draft", "--example", "--preview-to", "me@example.com"]) == 0
    assert run.main(args + ["--mode", "dry-run"]) == 0
    assert sent == ["draft"]


def test_a_real_send_saves_the_post_with_the_tag(held_env, monkeypatch, tmp_path):
    sent, args = held_env
    monkeypatch.setattr(run.data, "freshness", lambda c, d, **k: {"ok": True, "problems": []})
    monkeypatch.setattr(run.posts, "write_post", WRITE_POST)          # the real one, not the fixture's stub
    monkeypatch.setitem(__import__("sys").modules, "topic_mail", type("M", (), {
        "send": staticmethod(lambda topic, *a, mode, **k: sent.append(topic) or {"action": mode, "status": "sent"})}))
    monkeypatch.chdir(tmp_path)
    assert run.main(args + ["--mode", "send"]) == 0
    assert sent == ["Jones Act"]                       # sent to the tag
    text = (tmp_path / "posts" / "jones-act" / "2026-11-16.md").read_text(encoding="utf-8")
    assert 'topic: "Jones Act"' in text and "bills:" not in text
    assert 'subject: "Jones Act: Senate panel approves S. 69"' in text


def test_a_titles_closing_period_does_not_run_into_the_sponsor():
    t = ("Making appropriations for military construction, the Department of Veterans Affairs, and related agencies "
         "for the fiscal year ending September 30, 2027, and for other purposes.")
    b = bill("119-hr-8469", title=t, sponsor_name="Rep. Carter, John R. [R-TX-31]")
    head = render.bill_block("privacy", {"bill": b, "actions": []}, 2026)[0]
    assert head.endswith(", and for other purposes, from Rep. John R. Carter (R-TX)"), head
    assert render.title_in_line("Settlement Agreement Information Database Act of 2026") == \
        "Settlement Agreement Information Database Act of 2026"                          # no period: unchanged
    assert render.title_in_line("To rename a post office in Washington, D.C.") == "To rename a post office in Washington, D.C."
    assert render.title_in_line("To amend title 46, United States Code.") == "To amend title 46, United States Code"
    assert render.title_in_line("Ports, docks, etc.") == "Ports, docks, etc."


def test_retry_skips_an_issue_already_sent_and_builds_one_that_was_not(monkeypatch, tmp_path):
    """--skip-if-sent (the Wednesday 9:30 am Eastern retry): a sent edition has a post, so nothing is built or sent again."""
    built = []
    monkeypatch.setattr(run, "build", lambda *a, **k: built.append(a[0]) or fake_e())
    monkeypatch.chdir(tmp_path)
    args = ["--week", "2026-11-16", "--as-of", "2026-11-23T15:00:00Z", "--out", str(tmp_path / "out"), "--skip-if-sent"]
    (tmp_path / "posts" / "jones-act").mkdir(parents=True)
    (tmp_path / "posts" / "jones-act" / "2026-11-16.md").write_text("---\ntopic: Jones Act\n---\nsent\n")
    assert run.main(["--issue", "jones_act"] + args) == 0
    assert built == []
    run.main(["--issue", "pra"] + args)              # no post for pra: built (dry-run, nothing sent)
    assert built == ["pra"]


def test_emails_never_link_to_the_issue_trackers_site():
    """2026-11-30 (Abigail): emails link only to sources (Congress.gov, GovInfo) and our own pages. A bill without a
    Congress.gov URL in the data and a Record section without a GovInfo URL still get those, built from their IDs."""
    b = {"key": "119-hr-10971"}
    assert render.bill_link("jones_act", b) == "https://www.congress.gov/bill/119th-congress/house-bill/10971"
    line = render.floor_line("pra", {"granule_id": "CREC-2026-11-18-pt1-PgS5729-6", "date": "2026-11-18",
                                     "chamber": "S", "title": "X", "mention_kind": "printed"})
    assert "https://www.govinfo.gov/app/details/CREC-2026-11-18/CREC-2026-11-18-pt1-PgS5729-6" in line
    assert "legislative-issue-tracker" not in line
    import tracker_weekly
    from pathlib import Path
    src = Path(tracker_weekly.__file__).parent
    for f in list(src.glob("*.py")) + list(src.glob("*.yaml")):
        text = f.read_text(encoding="utf-8")
        assert "vercel.app" not in text, f


def test_quiet_week_on_a_stale_snapshot_fails_instead_of_exiting_0(monkeypatch, tmp_path, capsys):
    """A stalled tracker publish makes the week look quiet. Freshness runs before the quiet exit, so it fails (2026-12-05)."""
    s = snap([bill("119-hr-2")], {"119-hr-2": [act("2026-10-01")]})
    monkeypatch.setattr(run.data, "snapshot", lambda slug, as_of, cache=None: s)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    called = []
    def stale(c, d, **k):
        called.append(k["week_end"])
        return {"ok": False, "problems": ["the newest tracker data (2026-11-20T20:00:00Z) was collected before the week ended"]}
    monkeypatch.setattr(run.data, "freshness", stale)
    args = ["--issue", "jones_act", "--week", "2026-11-16", "--as-of", "2026-11-23T15:00:00Z", "--out", str(tmp_path)]
    assert run.main(args + ["--mode", "send"]) == 3 and len(called) == 1
    err = capsys.readouterr().err
    assert "HELD" in err and "collected before the week ended" in err
    assert run.main(args + ["--mode", "dry-run"]) == 3         # every mode
    monkeypatch.setattr(run.data, "freshness", lambda c, d, **k: {"ok": True, "problems": []})
    assert run.main(args + ["--mode", "send"]) == 0            # fresh and quiet: a real quiet week


def test_a_rerun_after_a_sent_edition_saves_what_buttondown_sent(held_env, monkeypatch, tmp_path):
    sent, args = held_env
    monkeypatch.setattr(run.data, "freshness", lambda c, d, **k: {"ok": True, "problems": []})
    monkeypatch.setattr(run.posts, "write_post", WRITE_POST)
    already = {"action": "skipped: already sent", "status": "sent", "subject": "Sent subject", "body": "Sent body.",
               "publish_date": "2026-11-25T12:00:05Z"}
    monkeypatch.setitem(__import__("sys").modules, "topic_mail", type("M", (), {
        "send": staticmethod(lambda *a, mode, **k: already)}))
    monkeypatch.chdir(tmp_path)
    assert run.main(args + ["--mode", "send"]) == 0
    text = (tmp_path / "posts" / "jones-act" / "2026-11-16.md").read_text(encoding="utf-8")
    assert "Sent body." in text and "Sent subject" in text and "Body." not in text.replace("Sent body.", "")


# --- 2026-12-30 review: bookkeeping and bills that only cite the statute ----------------------

def test_a_bill_with_only_bookkeeping_is_left_out_and_logged():
    """S. 4784, Dec 20, 2026: both tracker emails listed it for "Motion by Senator Thune to reconsider the vote ..."."""
    t = ("Motion by Senator Thune to reconsider the vote (Record Vote No. 195) by which cloture was not invoked on the motion "
         "to proceed to the measure agreed to in Senate by Voice Vote.")
    wk = sel.week(snap([bill("119-s-4784")], {"119-s-4784": [act("2026-11-18", t)]}), None, MON)
    assert wk["actions"] == [] and wk["quiet"] is True
    assert wk["excluded"]["bills_with_only_bookkeeping"] == ["119-s-4784"]


def test_bills_that_only_cite_the_statute_get_one_line_each():
    """Privacy Act, Dec 30, 2026: seven of nine bills only named the Act, one "in passing", at three lines each."""
    does_it = bill("119-hr-2", "exempts", title="Exempting Act")
    cites = bill("119-hr-3", "references", title="Citing Act")
    passed = act("2026-11-18", "Passed/agreed to in House: On passage Passed by voice vote.")
    now = snap([does_it, cites], {"119-hr-2": [passed], "119-hr-3": [act("2026-11-12", "Introduced in House"), passed]})
    prev = snap([does_it, cites], {})
    body = render.body("privacy", "Privacy Act of 1974", MON, sel.week(now, prev, MON), "g", sel.eastern_date,
                       does={"119-hr-2": "Exempts a program."})
    main, rest = body.split("## Bills that cite the Privacy Act of 1974 without changing it\n\n")
    assert "Exempting Act" in main and "Citing Act" not in main
    assert body.count("Citing Act") == 1 and "Citing Act. Nov 18: Passed the House by voice vote" in rest   # its latest action, once


def test_a_bill_that_only_cites_the_statute_is_never_the_lead():
    """Privacy Act, Dec 30, 2026: the top item tried was a bill promising "the same level of privacy the Privacy Act provides"."""
    from tracker_weekly import opening
    passed = act("2026-11-18", "Passed/agreed to in House: On passage Passed by voice vote.")
    cites, exempts = bill("119-hr-3", "references", title="Citing Act"), bill("119-hr-2", "exempts", title="Exempting Act")
    wk = sel.week(snap([cites], {"119-hr-3": [passed]}), None, MON)
    assert wk["quiet"] is False and opening.has_week_items(wk, MON) is False      # still sent, with no top item
    wk = sel.week(snap([cites, exempts], {"119-hr-3": [passed], "119-hr-2": [passed]}), None, MON)
    f = opening.facts("Privacy Act of 1974", MON, wk, {"bills": [cites, exempts]})
    assert opening.has_week_items(wk, MON) and "Citing Act" not in opening.facts_text(f) and "Exempting Act" in opening.facts_text(f)


def test_a_bill_signed_after_its_congress_ended_is_news():
    """48 of the 118th Congress's laws have a latest action of Jan 4, 2025, the 119th's second day."""
    b = bill("119-hr-2", "exempts", title="Signed Late Act")
    wk = sel.week(snap([b], {"119-hr-2": [act("2027-01-05", "Signed by President.")]}), None, dt.date(2027, 1, 4))
    body = render.body("pra", "Paperwork Reduction Act", dt.date(2027, 1, 4), wk, "g", sel.eastern_date)
    assert "H.R. 2 (119th Congress)" in body and "Signed by the President" in body
    assert sel.week(snap([b], {"119-hr-2": [act("2027-02-02", "Signed by President.")]}), None, dt.date(2027, 2, 1))["actions"] == []
