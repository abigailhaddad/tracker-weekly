"""The subject line (2026-12-01): the issue's readable name and a short, checked version of the top item (the opening
paragraph), never a date; the name alone when there is no opening. congress_common.subject writes and checks it."""
import re

import pytest

from congress_common import subject as S

from tracker_weekly import llm, run

from test_opening import AS_OF, GOOD_DOES, GOOD_JONES, GOOD_JONES_SRC, MON, data, fake_parse  # noqa: F401


def build(monkeypatch, options, new_bill=False):
    """The Jones Act week, its opening led by a new bill. new_bill False: as if it weren't (run.new_bill_subject off),
    so the model's options are what is tested."""
    seen = []
    if not new_bill:
        monkeypatch.setattr(run, "new_bill_subject", lambda *a: None)
    monkeypatch.setattr(llm, "_parse", fake_parse({"paragraph": GOOD_JONES, "sources": GOOD_JONES_SRC},
                                                  does_result=GOOD_DOES))
    monkeypatch.setattr(run, "llm_available", lambda: True)
    monkeypatch.setattr(S, "ask", lambda name, top, max_chars=S.MAX_CHARS: seen.append((name, top)) or (options, 0.002))
    return run.build("jones_act", MON, AS_OF, use_llm=True), seen


def test_written_from_the_opening_and_checked(monkeypatch, data):
    e, seen = build(monkeypatch, ["Cloud bill exempts Ingleside dry docks from the Jones Act",
                                  "Bill would exempt Texas dry docks from Jones Act"])
    assert seen == [("Jones Act", e["opening"]["text"])]             # the opening's text only, as the email shows it
    assert e["opening"]["text"] == GOOD_JONES.replace("Cloud", "Cloud (R-TX)")
    # the first option fits and every name in it is in the opening
    assert e["subject"] == "Jones Act: Cloud bill exempts Ingleside dry docks from the Jones Act"
    assert e["meta"]["subject"]["how"] == "model option, checked" and e["meta"]["subject"]["usd"] == 0.002


def test_an_option_that_fails_a_check_is_turned_down(monkeypatch, data):
    e, _ = build(monkeypatch, ["Jones Act exemption for Ingleside dry docks becomes law",
                               "Cloud bill on 3 Ingleside dry docks",
                               "Bill on Ingleside, Texas dry docks"])
    assert e["subject"] == "Jones Act: Bill on Ingleside, Texas dry docks"
    assert [d["reason"] for d in e["meta"]["subject"]["turned_down"]] == [
        "says 'law', which the top item does not", "number '3' not in the top item"]


def test_nothing_passes_falls_back_to_the_opening_without_its_date(monkeypatch, data):
    e, _ = build(monkeypatch, ["Ingleside dry docks exempt on Nov 10"])
    assert e["subject"] == "Jones Act: " + S.fallback(e["opening"]["text"])
    assert e["subject"] == "Jones Act: Rep. Michael Cloud introduced H.R. 10971"   # no date, no ellipsis, not "to provide"
    assert "…" not in e["subject"]


def test_no_opening_means_the_name_alone(monkeypatch, data):
    monkeypatch.setattr(llm, "_parse", fake_parse(exc=RuntimeError("no usable answer")))
    monkeypatch.setattr(run, "llm_available", lambda: True)
    monkeypatch.setattr(S, "ask", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no call without a top item")))
    e = run.build("jones_act", MON, AS_OF, use_llm=True)
    assert e["subject"] == "Jones Act" and e["meta"]["subject"]["top"] is None


def test_no_week_or_date_in_the_subject(monkeypatch, data):
    for opts in (["Bill would exempt Texas dry docks from Jones Act"], []):
        e, _ = build(monkeypatch, opts)
        assert not re.search(r"week of|\b(?:Nov|November) \d", e["subject"]), e["subject"]


def test_edition_is_the_week_not_the_subject():
    # run.main sends edition str(start) and writes posts/<issue>/<week>.md: neither reads the subject
    src = (run.__file__ and open(run.__file__).read())
    assert 'edition = f"{start}-example" if a.example else str(start)' in src
    assert 'posts.write_post(Path("."), e["meta"]["topic"], a.issue.replace("_", "-"), str(start), sent_subject,' in src


def test_a_title_without_a_name_is_never_used(monkeypatch, data):
    """Nov 23 PRA dry run: "Rep. introduces RSI Safety Act, would exempt part from PRA" was chosen."""
    e, _ = build(monkeypatch, ["Rep. introduces Gulf Maritime Restoration Act on dry docks",
                               "Cloud bill on Ingleside dry docks"])
    assert e["subject"] == "Jones Act: Cloud bill on Ingleside dry docks"
    for bad in ["Rep. introduces X", "Bill from Sen., would exempt", "Del. bill", "Rep."]:
        assert run.TITLE_WITHOUT_NAME.search(bad), bad
    for ok in ["Rep. Fong introduces BRIDGE AI Act", "Sen. Schmitt bill", "Gottheimer bill would exempt part"]:
        assert not run.TITLE_WITHOUT_NAME.search(ok), ok


def test_a_house_bill_is_never_called_a_senate_bill():
    top = ("The Senate moved on November 20 to take up H.R. 8469, the military construction and veterans spending bill. "
           "It would let the department use Social Security numbers only when necessary.")
    assert run.wrong_chamber("Senate bill would limit use of Social Security numbers", top)
    assert not run.wrong_chamber("Senate moves to take up veterans spending bill", top)
    assert not run.wrong_chamber("House bill would create database", "The House passed H.R. 7934 on November 18.")
    assert run.wrong_chamber("House bill on censorship", "The Senate Commerce Committee approved S. 69, the COLLUDE Act.")
    assert not run.wrong_chamber("Senate bill on censorship", "The Senate Commerce Committee approved S. 69, the COLLUDE Act.")


# ---- a bill introduced this week leads: fixed words, no model call (2026-12-01) ----
import json  # noqa: E402
from pathlib import Path  # noqa: E402

REAL = json.loads((Path(__file__).parent / "fixtures" / "subject_2026-11-23_pra.json").read_text())


@pytest.mark.parametrize("top", REAL["pra_2026_11_23"]["openings"])
def test_pra_nov_23_new_bill_gets_fixed_words(top):
    """Nov 23 PRA: Haiku's options ran over 60 characters or said "law"; the subjects were "Rep. Josh Gottheimer
    introduced H.R. 11157" (fallback) and "Bill would exempt part from paperwork rules"."""
    subject, rec = run.make_subject("Paperwork Reduction Act", "pra", top, REAL["pra_2026_11_23"]["facts"],
                                    use_model=True)
    assert subject == "Paperwork Reduction Act: Gottheimer introduces RSI Safety Act, with a PRA exemption"
    assert rec["how"] == "new bill in the opening: fixed wording, no model call" and rec["usd"] == 0.0
    assert not S.check(rec["written"], top) and len(rec["written"]) <= S.MAX_CHARS


def test_new_bill_subject_makes_no_model_call(monkeypatch, data):
    monkeypatch.setattr(S, "ask", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no call for a new bill")))
    e, _ = build(monkeypatch, [], new_bill=True)
    # the fixture's opening doesn't give the bill's title, so the number stands in; "Rep. Michael Cloud ..." is too long
    assert e["subject"] == "Jones Act: Rep. Cloud introduces H.R. 10971, with a Jones Act exemption"
    assert e["meta"]["subject"]["how"].startswith("new bill in the opening")


def test_jones_nov_9_real_opening():
    top = REAL["jones_act_2026_11_09_opening"]
    facts = {"new_bills_introduced_this_week": [{"bill": "H.R. 10971", "title": "Gulf Maritime Restoration Act",
                                                 "how_it_touches_the_statute": "exempts",
                                                 "sponsor": {"name": "Rep. Michael Cloud"}}], "actions_this_week": []}
    assert run.new_bill_subject("jones_act", top, facts)[0] == "Rep. Cloud introduces H.R. 10971, with a Jones Act exemption"


def facts_for(label, title="RSI Safety Act of 2026", sponsor="Rep. Josh Gottheimer", bill="H.R. 11157", actions=()):
    return {"new_bills_introduced_this_week": [{"bill": bill, "title": title, "how_it_touches_the_statute": label,
                                                "sponsor": {"name": sponsor}}],
            "actions_this_week": list(actions)}


TOP = ("Rep. Josh Gottheimer (D-NJ) introduced H.R. 11157, the RSI Safety Act of 2026, on November 24. It would exempt "
       "one part of the bill from the Paperwork Reduction Act.")


@pytest.mark.parametrize("label,want", [
    ("exempts", "Gottheimer introduces RSI Safety Act, with a PRA exemption"),
    ("amends", "Rep. Gottheimer introduces RSI Safety Act to amend the PRA"),
    ("references", "Gottheimer introduces RSI Safety Act, which cites the PRA"),
    (None, "Rep. Josh Gottheimer introduces RSI Safety Act of 2026"),
])
def test_each_label(label, want):
    assert run.new_bill_subject("pra", TOP, facts_for(label))[0] == want


def test_suffix_and_short_names():
    assert run._members({"sponsor": {"name": "Rep. Frank Pallone Jr."}}) == [
        "Rep. Frank Pallone Jr.", "Rep. Pallone", "Pallone"]
    assert run._members({"sponsor": None}) == []


def test_not_a_new_bill_lead_goes_to_the_model():
    passed = ("The House passed H.R. 7934, the Settlement Agreement Information Database Act of 2026, by voice vote on "
              "November 18. It would set up a database of information on agency settlement agreements.")
    f = {"new_bills_introduced_this_week": [], "actions_this_week": [{"bill": "H.R. 7934", "title": "x"}]}
    assert run.new_bill_subject("pra", passed, f) is None
    # a new bill named only after an action bill: the action bill leads
    f2 = facts_for("exempts", actions=[{"bill": "H.R. 7934", "title": "x"}])
    assert run.new_bill_subject("pra", passed + " Rep. Josh Gottheimer introduced H.R. 11157.", f2) is None
    # H.R. 1115 is not H.R. 11157
    assert run.lead_new_bill(TOP, facts_for("exempts", bill="H.R. 1115")) is None


def test_nothing_fits_falls_back_to_the_model_path(monkeypatch):
    long = facts_for("exempts", title="A Very Long Title That Will Never Fit Inside The Subject Act of 2026",
                     sponsor="Rep. Alexandria Ocasio-Cortez", bill="H.R. 11157")
    top = ("Rep. Alexandria Ocasio-Cortez (D-NY) introduced H.R. 11157, the A Very Long Title That Will Never Fit Inside "
           "The Subject Act of 2026, on November 24. It would exempt part of the bill from the Paperwork Reduction Act.")
    r = run.new_bill_subject("pra", top, long)
    assert r[0] == "Ocasio-Cortez introduces H.R. 11157, with a PRA exemption"
    # a sponsor the opening doesn't name fails the check on every form: the model path is used
    monkeypatch.setattr(S, "ask", lambda name, t, max_chars=S.MAX_CHARS: (["Bill would exempt part from PRA"], 0.001))
    subject, rec = run.make_subject("Paperwork Reduction Act", "pra", TOP, facts_for("exempts", sponsor="Rep. Jane Roe"),
                                    use_model=True)
    assert subject == "Paperwork Reduction Act: Bill would exempt part from PRA" and rec["new_bill_turned_down"]
