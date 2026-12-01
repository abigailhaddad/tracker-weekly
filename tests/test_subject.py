"""The subject line (2026-12-01): the issue's readable name and a short, checked version of the top item (the opening
paragraph), never a date; the name alone when there is no opening. congress_common.subject writes and checks it."""
import re

from congress_common import subject as S

from tracker_weekly import llm, run

from test_opening import AS_OF, GOOD_DOES, GOOD_JONES, GOOD_JONES_SRC, MON, data, fake_parse  # noqa: F401


def build(monkeypatch, options):
    seen = []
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
    assert 'posts.write_post(Path("."), e["meta"]["topic"], a.issue.replace("_", "-"), str(start), e["subject"]' in src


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
