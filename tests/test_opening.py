"""The written opening: facts, the checks that drop it, and the email still going without it.
No test calls the API: llm._parse is replaced by a fake that returns a fixed answer."""
import datetime as dt
import json
import re
from pathlib import Path

import pytest
from topic_mail import checks, how_url

from tracker_weekly import does, llm, opening, render, run
from tracker_weekly import select as sel

FIX = Path(__file__).parent / "fixtures"
MON = dt.date(2026, 11, 9)
AS_OF = dt.datetime(2026, 11, 16, 15, tzinfo=dt.timezone.utc)

# Real facts built by opening.facts() from the tracker's data for these two weeks (dataset commits
# 4b5d7fc and the 2026-11-22 publish).
JONES = json.loads((FIX / "facts_2026-11-09_jones_act.json").read_text())
PRA = json.loads((FIX / "facts_2026-11-16_pra.json").read_text())

GOOD_JONES = ("Rep. Michael Cloud introduced H.R. 10971 on November 10 to provide an exemption to certain "
              "floating dry docks in Ingleside, Texas, from the Jones Act.")
GOOD_JONES_SRC = [{"bill": "H.R. 10971", "quote": "exemption to certain floating dry docks in Ingleside, Texas"}]
GOOD_PRA = ("The House passed H.R. 7934, the Settlement Agreement Information Database Act of 2026, by voice vote "
            "on Wednesday, November 18. It borrows the Paperwork Reduction Act's definition of agency.")
GOOD_PRA_SRC = [{"bill": "H.R. 7934", "quote": "Settlement Agreement Information Database Act"}]
GOOD_DOES = {"bills": [{"bill": "H.R. 10971", "does": "Exempts certain floating dry docks in Ingleside, Texas, from Jones Act rules.",
                        "quote": "exemption to certain floating dry docks in Ingleside, Texas"}]}


def S(**kw):
    return opening.Source(**kw)


def srcs(lst):
    return [S(**x) for x in lst]


# ── the checks, on real facts ────────────────────────────────────────────────

def test_an_opening_that_never_names_the_statute_is_refused():
    # Nov 16 PRA example: "... by voice vote on November 18. It would create a database of information on agency
    # settlement agreements and deferred prosecution agreements." H.R. 7934 only borrows the act's definition of agency
    text = ("The House passed H.R. 7934, the Settlement Agreement Information Database Act of 2026, by voice vote on "
            "Wednesday, November 18.")
    p = opening.problems(text, PRA, srcs(GOOD_PRA_SRC), dt.date(2026, 11, 16))
    assert p == ["statute not named: say how the bill touches the Paperwork Reduction Act"]
    assert not opening.problems(GOOD_JONES, JONES, srcs(GOOD_JONES_SRC), MON)        # "Jones Act" named


def test_good_openings_pass():
    assert opening.problems(GOOD_JONES, JONES, srcs(GOOD_JONES_SRC), MON) == []
    assert opening.problems(GOOD_PRA, PRA, srcs(GOOD_PRA_SRC), dt.date(2026, 11, 16)) == []


@pytest.mark.parametrize("text,why", [
    ("H.R. 7934 passed the House 410-5 on November 18.", "numbers not in the facts"),         # invented vote
    ("The House passed S. 7934 by voice vote on November 18.", "bills not in the facts"),       # wrong bill type
    ("The House passed H.R. 7935 by voice vote on November 18.", "numbers not in the facts"),   # wrong number
    ("The House passed H.R. 7934 by voice vote on November 17.", "date not in the facts"),
    ("The House passed H.R. 7934 by voice vote on Friday.", "weekday not in the facts"),
    ("Based on the facts provided, the House passed H.R. 7934 by voice vote.", "meta prose"),
    ("The passages do not describe what H.R. 7934 does beyond its title.", "meta prose"),
    ("The House passed H.R. 7934 by voice vote!", "exclamation mark"),
    ("In a significant step, the House passed H.R. 7934 by voice vote.", "hype word"),
    ("Readers should watch the Senate, which received H.R. 7934 on November 19.", "advice"),
    ("Rep. Gary J. Palmer and Sen. Warren moved H.R. 7934 through the House by voice vote.", "word not in the facts"),
    ("H.R. 7934 went to the Committee on Oversight and Accountability.", "committee not in the facts"),
    ("The House passed H.R. 7934, which would amend the Paperwork Reduction Act, by voice vote.", "verb not supported"),
    ("The House passed three bills by voice vote, including H.R. 7934.", "count not computed"),
    # Nov 16 Privacy Act dry run: "It would let the department use Social Security numbers ..." (which department?)
    ("The House passed H.R. 7934 by voice vote on November 18. It would let the department keep records.",
     "unnamed reference 'the department'"),
    # Nov 16 Privacy Act, as of Dec 1: "Written agreements for details involving the agency, a private sector entity ..."
    ("The House passed H.R. 7934 by voice vote on November 18. It would let the agency keep records.",
     "unnamed reference 'the agency'"),
])
def test_bad_openings_are_dropped(text, why):
    p = opening.problems(text, PRA, srcs(GOOD_PRA_SRC), dt.date(2026, 11, 16))
    assert any(why in x for x in p), p


def test_description_beyond_the_passage_is_dropped():
    # The passage says "exemption to certain floating dry docks"; it never says the bill extends anything.
    text = "H.R. 10971 would extend the Jones Act exemption for floating dry docks in Ingleside, Texas."
    assert any("verb not supported" in x for x in opening.problems(text, JONES, srcs(GOOD_JONES_SRC), MON))


def test_each_bill_needs_a_quote_from_its_own_text():
    made_up = [{"bill": "H.R. 10971", "quote": "exempts Gulf restoration vessels from the coastwise laws"}]
    p = opening.problems(GOOD_JONES, JONES, srcs(made_up), MON)
    assert any("source quote not in" in x for x in p)
    assert any("without a checked source" in x for x in p)
    assert any("without a checked source" in x for x in opening.problems(GOOD_JONES, JONES, [], MON))


def test_numbers_reads_commas_and_decimals():
    assert llm.numbers("1,037 notices, 4.5 days, GS-15") == {"1037", "4.5", "15"}


def test_mojibake_in_stored_passages_is_repaired():
    assert opening.clean("is amendedâ\u0080\u0094 (1) by") == "is amended— (1) by"
    assert opening.clean("Café plain") == "Café plain"


# ── the whole build, with a fake model ───────────────────────────────────────

def snap():
    b = {"key": "119-hr-10971", "match_type": "exempts", "first_seen_at": "2026-11-11T17:57:28+00:00",
         "congress": 119, "bill_type": "hr", "number": 10971, "title": "Gulf Maritime Restoration Act",
         "introduced_date": "2026-11-10", "sponsor_name": "Rep. Cloud, Michael [R-TX-27]", "sponsor_party": "R",
         "sponsor_state": "TX", "cosponsor_count": 0, "sections": [],
         "excerpt": "exemption to certain floating dry docks in Ingleside, Texas. 1. Short title This Act may be cited as "
                    "the Gulf Maritime Restoration Act . 2. Floating dry dock Section 55122 of title 46, United States "
                    "Code, is amendedâ\u0080\u0094 (1) by redesignating subsection (c)",
         "congress_url": "https://www.congress.gov/bill/119th-congress/house-bill/10971"}
    backfill = {"key": "119-hr-1", "match_type": "references", "first_seen_at": "2026-09-22T14:00:00+00:00",
                "congress": 119, "bill_type": "hr", "number": 1, "title": "Old"}
    acts = {"119-hr-10971": [{"date": "2026-11-10", "text": "Introduced in House"},
                             {"date": "2026-11-10", "text": "Referred to the House Committee on Transportation and Infrastructure.",
                              "committees": ["Transportation and Infrastructure Committee"]}]}
    return {"core": {"bills": [backfill, b], "generated_at": "2026-11-15T17:12:56+00:00"},
            "actions": acts, "commit": "c", "commit_date": "d", "generated_at": "2026-11-15T17:12:56+00:00"}


def fake_parse(result=None, exc=None, calls=None, does_result=None):
    """The opening call returns `result`; the what-it-does call returns `does_result` (default: no sentences)."""
    from tracker_weekly import does
    def f(model_cls, system, user, effort, max_tokens=4000):
        if calls is not None:
            calls.append(user)
        if exc:
            raise exc
        if model_cls is does.DoesList:
            return model_cls(**(does_result or {"bills": []}))
        return model_cls(**result)
    return f


@pytest.fixture
def data(monkeypatch):
    s = snap()
    monkeypatch.setattr(run.data, "snapshot", lambda slug, as_of, cache=None: s)
    return s


def test_good_text_is_kept_and_rendered_first(monkeypatch, data, capsys):
    calls = []
    monkeypatch.setattr(llm, "_parse", fake_parse({"paragraph": GOOD_JONES, "sources": GOOD_JONES_SRC}, calls=calls,
                                                  does_result=GOOD_DOES))
    e = run.build("jones_act", MON, AS_OF, use_llm=True)
    assert e["opening"]["status"] == "kept", e["opening"]["problems"]
    lead = GOOD_JONES.replace("Rep. Michael Cloud", "Rep. Michael Cloud (R-TX)").replace(
        "H.R. 10971", "[H.R. 10971](https://www.congress.gov/bill/119th-congress/house-bill/10971)")
    assert e["body"].startswith("## Top item\n\n" + lead)                                # the lead's bill is linked there...
    assert not checks.footer_problems(e["body"], how_url("jones-act"), "https://github.com/abigailhaddad/tracker-weekly", claude=True)   # one footer line
    assert "*" + "Opening paragraph" not in e["body"]
    from pathlib import Path
    assert "Claude: writes" in (Path(__file__).resolve().parents[1] / "methods" / "jones-act.md").read_text()
    assert "- **[H.R. 10971]" not in e["body"] and "## New bills" not in e["body"]   # ...and not listed again
    assert "floating dry docks in Ingleside, Texas" in calls[0]        # the stored passage reached the model
    assert "â" not in calls[0]                                         # repaired before it was sent
    assert "opening paragraph kept" in capsys.readouterr().err


@pytest.mark.parametrize("paragraph", [
    "Rep. Michael Cloud introduced H.R. 10971 on November 10 with 12 cosponsors.",   # invented number
    "Rep. Michael Cloud introduced H.R. 10972 on November 10.",                     # invented bill
    "The facts provided show that Rep. Michael Cloud introduced H.R. 10971.",       # meta prose
])
def test_failing_text_is_dropped_and_the_email_still_renders(monkeypatch, data, capsys, paragraph):
    monkeypatch.setattr(llm, "_parse", fake_parse({"paragraph": paragraph, "sources": GOOD_JONES_SRC}))
    e = run.build("jones_act", MON, AS_OF, use_llm=True)
    assert e["opening"]["status"] == "dropped" and e["opening"]["problems"]
    assert paragraph not in e["body"] and render.esc(paragraph) not in e["body"]
    assert (not e["body"].startswith("## Top item") and "legislative-issue-tracker" not in e["body"])
    assert "Written with Claude" not in e["body"]
    assert "**[H.R. 10971]" in e["body"]
    assert e["meta"]["opening"]["status"] == "dropped"
    assert "opening paragraph left out (dropped)" in capsys.readouterr().err


def test_llm_failure_means_no_opening_but_the_email_renders(monkeypatch, data, capsys):
    monkeypatch.setattr(llm, "_parse", fake_parse(exc=RuntimeError("no usable answer (stop_reason=refusal)")))
    e = run.build("jones_act", MON, AS_OF, use_llm=True)
    assert e["opening"]["status"] == "error" and e["subject"] == "Jones Act"   # no top item: the name alone
    assert (not e["body"].startswith("## Top item") and "legislative-issue-tracker" not in e["body"])
    assert "refusal" in capsys.readouterr().err


def test_missing_key_builds_without_the_opening_and_says_so(monkeypatch, data, capsys):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(llm, "_parse", fake_parse(exc=AssertionError("must not be called")))
    e = run.build("jones_act", MON, AS_OF)
    assert e["opening"]["status"] == "skipped" and (not e["body"].startswith("## Top item") and "legislative-issue-tracker" not in e["body"])
    assert "ANTHROPIC_API_KEY is not set" in capsys.readouterr().err


def test_quiet_week_calls_no_model(monkeypatch, data):
    calls = []
    monkeypatch.setattr(llm, "_parse", fake_parse({"paragraph": "x", "sources": []}, calls=calls))
    e = run.build("jones_act", dt.date(2026, 11, 16), dt.datetime(2026, 11, 23, 15, tzinfo=dt.timezone.utc), use_llm=True)
    assert e["meta"]["quiet"] and e["body"] is None and calls == []


def test_opening_text_is_escaped(monkeypatch, data):
    p = "Rep. Michael Cloud introduced H.R. 10971 on November 10 <b>[link](x)</b>."
    body = render.body("jones_act", "Jones Act", MON, sel.week(snap(), None, MON), "g", sel.eastern_date, opening=p)
    assert "<b>" not in body and "\\[link\\]" in body


ONE_ITEM = {"new_bills": [{"bill": {"key": "119-hr-1"}, "actions": []}], "actions": [], "late_actions": [], "floor": []}


def test_too_long_is_rewritten_once_then_checked(monkeypatch):
    from tracker_weekly import opening
    calls = []
    def fake(name, ftext, redo=None, why=None):
        calls.append(redo)
        return orig_good if redo else orig_long
    import datetime as dt
    good_text = "Nothing."
    orig_long = opening.Opening(paragraph=" ".join(["One sentence here."] * 8), sources=[])
    orig_good = opening.Opening(paragraph=good_text, sources=[])
    monkeypatch.setattr(opening, "_call", fake)
    monkeypatch.setattr(opening, "facts", lambda *a: {})
    monkeypatch.setattr(opening, "facts_text", lambda f: "")
    monkeypatch.setattr(opening, "problems", lambda t, f, s, st: ["too long (8 sentences, 24 words)"] if t != good_text else [])
    r = opening.write("Jones Act", dt.date(2026, 11, 9), ONE_ITEM, {})
    assert r["status"] == "kept" and r["text"] == good_text and len(calls) == 2 and calls[1]


def test_an_opening_without_the_statute_gets_one_rewrite(monkeypatch):
    calls = []
    good, bad = "It borrows the Paperwork Reduction Act's definition.", "It creates a database."
    monkeypatch.setattr(opening, "_call", lambda name, ftext, redo=None, why=None: (
        calls.append(why), opening.Opening(paragraph=good if redo else bad, sources=[]))[1])
    monkeypatch.setattr(opening, "facts", lambda *a: {})
    monkeypatch.setattr(opening, "facts_text", lambda f: "")
    monkeypatch.setattr(opening, "problems", lambda t, f, s, st: [] if t == good else
                        ["statute not named: say how the bill touches the Paperwork Reduction Act"])
    r = opening.write("Paperwork Reduction Act", dt.date(2026, 11, 16), ONE_ITEM, {})
    assert r["status"] == "kept" and r["text"] == good and calls[1][0].startswith("statute not named")


def test_sentence_count_ignores_bill_and_title_abbreviations():
    from tracker_weekly import opening
    t = ("H.R. 7934 from Rep. Gary J. Palmer passed on November 18. Sen. Eric Schmitt's S. 69 was reported. "
         "It amends 46 U.S.C. 55122 and is Calendar No. 724. Rep. Pat Harrigan introduced H.R. 11100.")
    assert len(opening.count_sentences(t)) == 4


def test_members_labeled_by_code_from_congress_listing():
    from tracker_weekly import opening
    f = {"actions_this_week": [
            {"sponsor": {"as_listed": "Rep. Palmer, Gary J. [R-AL-6]"}},
            {"sponsor": {"as_listed": "Sen. Schmitt, Eric [R-MO]"}}],
         "congressional_record_this_week": [{"speakers": ["Cassidy, Bill (R-LA)"]}]}
    known = opening.members(f)
    assert known == {"Palmer": "R-AL", "Schmitt": "R-MO", "Cassidy": "R-LA"}
    t = ("H.R. 7934 from Rep. Gary J. Palmer passed. Sen. Eric Schmitt's COLLUDE Act was reported; "
         "Palmer moved to suspend. Sen. Bill Cassidy spoke on \"Palmer\" and the Jones Act.")
    out = opening.label_members(t, known)
    assert "Rep. Gary J. Palmer (R-AL) passed" in out
    assert "Sen. Eric Schmitt (R-MO)'s COLLUDE" in out
    assert out.count("(R-AL)") == 1                      # first mention only
    assert "Sen. Bill Cassidy (R-LA) spoke" in out
    assert opening.member_problems(t, known) == []
    assert opening.member_problems("It was reported by Senator Cruz.", known)   # no party/state in the data


def test_member_without_label_triggers_one_rewrite(monkeypatch):
    from tracker_weekly import opening
    import datetime as dt
    calls = []
    def fake(name, ftext, redo=None, why=None):
        calls.append(why)
        txt = "Reported by Senator Cruz." if redo is None else "The bill was reported."
        return opening.Opening(paragraph=txt, sources=[])
    monkeypatch.setattr(opening, "_call", fake)
    monkeypatch.setattr(opening, "facts", lambda *a: {})
    monkeypatch.setattr(opening, "facts_text", lambda f: "")
    monkeypatch.setattr(opening, "problems", lambda *a: [])
    r = opening.write("PRA", dt.date(2026, 11, 16), ONE_ITEM, {})
    assert r["status"] == "kept" and r["text"] == "The bill was reported." and calls[1]


# H.R. 11055 (BRIDGE AI Act, Nov 18, 2026): the stored passage starts with the end of clause (E). The Nov 16 Privacy
# Act example's opening read it as one: "It would require tasks done under agency oversight to follow the Privacy
# Act's privacy and records rules." Clause (F) is a term of the memorandum of understanding for a private-sector detail.
BRIDGE = ("tasks performed under Agency oversight. (F) Provisions requiring compliance with all applicable privacy and "
          "records management requirements specified in section 552a of title 5, United States Code (commonly known as "
          "the Privacy Act of 1974 ), and chapters 21, 29, 31, and 33 of title 44, United States Code (commonly referred to as")
PRIVACY = [re.compile(p, re.I) for p in ["privacy act of 1974", r"\b552a\b"]]


def test_the_passage_is_the_clause_that_names_the_statute_with_its_lead_in():
    from pathlib import Path
    cut = opening.statute_passage(BRIDGE, PRIVACY)
    assert cut.startswith("(F) Provisions requiring compliance") and "oversight" not in cut
    full = (Path(__file__).parent / "fixtures" / "BILLS-119hr11055ih.excerpt.htm").read_text(encoding="utf-8")
    cut = opening.statute_passage(BRIDGE, PRIVACY, full)
    assert cut.startswith("A detail under subsection (b)(2) shall be subject to a written memorandum of understanding")
    assert "which shall include, at a minimum, the following: … (F) Provisions requiring compliance" in cut
    assert "oversight" not in cut


def test_clause_cutting_keeps_a_lead_in_and_leaves_plain_passages_alone():
    pra = [re.compile(r"chapter 35 of title 44|\b3502\b", re.I)]
    t = ("voters on or off the campus; and''. (e) Definitions.--In this section: (1) Agency.--The term ``agency'' has the "
         "meaning given the term in section 3502(1) of title 44, United States Code. (2) Appropriate congressional "
         "committees.--The term means-- (A) the Committee on Rules")
    assert opening.statute_passage(t, pra) == ("(e) Definitions.--In this section: (1) Agency.--The term ``agency'' has "
                                               "the meaning given the term in section 3502(1) of title 44, United States Code.")
    plain = "Notwithstanding section 552a of title 5, the Commissioner shall make records available."
    assert opening.statute_passage(plain, PRIVACY) == plain
    inside = "the Secretary, consistent with section 552a of title 5. (2) Other.--The Secretary shall report."
    assert opening.statute_passage(inside, PRIVACY) == inside          # the statute is in the words before the clauses


def test_a_quote_across_clauses_is_refused():
    assert opening.joins_clauses("tasks performed under Agency oversight. (F) Provisions requiring compliance")
    assert opening.joins_clauses("the following: … (F) Provisions requiring compliance")
    assert not opening.joins_clauses("Provisions requiring compliance with all applicable privacy and records management")
    src = {"bill": "H.R. 11055", "title": "BRIDGE AI Act", "passage_from_bill_text": "x … " + BRIDGE}
    p = does.problems("Requires agency tasks to follow the Privacy Act.", src,
                      "tasks performed under Agency oversight. (F) Provisions requiring compliance", "Privacy Act of 1974")
    assert any("joins separate clauses" in x for x in p)


def test_add_passages_reads_the_full_text_only_when_the_lead_in_is_missing():
    calls = []
    b = {"key": "119-hr-11055", "excerpt": BRIDGE}
    wk = {"new_bills": [{"bill": b, "actions": []}], "actions": [], "late_actions": []}
    core = {"issue": {"text_patterns": ["privacy act of 1974", r"\b552a\b"]}}
    opening.add_passages(wk, core, lambda bill: calls.append(bill["key"]) or "")
    assert calls == ["119-hr-11055"] and b["passage"].startswith("(F) Provisions")
    assert opening.bill_fact({"bill": b, "actions": []})["passage_from_bill_text"].startswith("(F) Provisions")
    assert does.source(b, lambda bill: "")["passage_from_bill_text"].startswith("(F) Provisions")


def test_a_word_not_in_the_facts_gets_one_rewrite(monkeypatch):
    # Nov 23, 2026 PRA preview: the opening was dropped over one word, and the email went without one
    from tracker_weekly import opening
    import datetime as dt
    calls = []
    bad, good = "Gottheimer met Smith.", "The bill was introduced."
    def fake(name, ftext, redo=None, why=None):
        calls.append(why)
        return opening.Opening(paragraph=good if redo else bad, sources=[])
    monkeypatch.setattr(opening, "_call", fake)
    monkeypatch.setattr(opening, "facts", lambda *a: {})
    monkeypatch.setattr(opening, "facts_text", lambda f: "")
    monkeypatch.setattr(opening, "problems", lambda t, *a: ["word not in the facts: 'Smith'"] if t == bad else [])
    r = opening.write("PRA", dt.date(2026, 11, 23), ONE_ITEM, {})
    assert r["status"] == "kept" and r["text"] == good and calls[1] == ["word not in the facts: 'Smith'"]


def test_part_can_start_a_sentence():
    from tracker_weekly import opening
    assert "part" in opening.SENTENCE_START_OK and "several" in opening.SENTENCE_START_OK
