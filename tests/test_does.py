"""The plain 'what it does' sentence per bill: the checks that drop it, and bills without text."""
import pytest

from tracker_weekly import does, llm

JONES = {"key": "119-hr-10971", "bill_type": "hr", "number": 10971, "title": "Gulf Maritime Restoration Act",
         "excerpt": "exemption to certain floating dry docks in Ingleside, Texas. 1. Short title This Act may be cited as "
                    "the Gulf Maritime Restoration Act . 2. Floating dry dock Section 55122 of title 46, United States Code, is amended"}
PRA = {"key": "119-hr-7934", "bill_type": "hr", "number": 7934, "title": "Settlement Agreement Information Database Act of 2026",
       "excerpt": "(1) Agency The term agency has the meaning given the term in section 3502 of title 44. (2) Covered settlement "
                  "agreement (A) In general The term covered settlement agreement means a settlement agreement or deferred "
                  "prosecution agreement that"}
Q_J = "exemption to certain floating dry docks in Ingleside, Texas"
Q_P = "has the meaning given the term in section 3502"


def P(text, b=JONES, q=Q_J, statute="Jones Act"):
    return does.problems(text, does.source(b), q, statute)


def test_good_sentences_pass():
    assert P("Exempts certain floating dry docks in Ingleside, Texas, from Jones Act rules.") == []
    assert P("Borrows the Paperwork Reduction Act's definition of agency for a database of settlement agreements.",
             PRA, Q_P, "Paperwork Reduction Act") == []


@pytest.mark.parametrize("text,why", [
    ("Exempts certain floating dry docks in Ingleside, Texas, from Jones Act rules for 10 years.", "numbers not in"),
    ("Exempts floating dry docks in Corpus Christi, Texas, from Jones Act rules.", "word not in"),
    ("Repeals the Jones Act for floating dry docks in Ingleside, Texas.", "verb not supported"),
    ("The Gulf Maritime Restoration Act.", "restates the title"),
    ("Amends section 55122 of title 46 for floating dry docks.", "jargon"),
    ("Exempts dry docks. It also does more.", "not one sentence"),
    ("Exempts " + "very " * 25 + "certain floating dry docks.", "too long"),
    ("The passage says it exempts floating dry docks in Ingleside, Texas.", "meta prose"),
    ("Exempts certain floating dry docks in Ingleside, Texas, from Jones Act rules!", "exclamation"),
])
def test_bad_sentences_are_dropped(text, why):
    assert any(why in p for p in P(text)), P(text)


def test_quote_must_be_in_the_passage():
    assert any("quote not in" in p for p in P("Exempts certain floating dry docks in Ingleside, Texas, from Jones Act rules.",
                                               q="exempts Gulf vessels from the coastwise laws"))


def test_no_text_means_no_call_and_a_fixed_line(monkeypatch):
    monkeypatch.setattr(llm, "_parse", lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not be called")))
    r = does.write("Jones Act", [{"key": "119-hr-1", "bill_type": "hr", "number": 1, "title": "A bill"}])
    assert r["lines"] == {"119-hr-1": does.NO_TEXT}


def test_failing_sentence_is_asked_again_then_left_out(monkeypatch):
    calls = []
    def fake(model_cls, system, user, effort, max_tokens=4000):
        calls.append(user)
        return model_cls(bills=[{"bill": "H.R. 10971", "does": "Repeals the Jones Act.", "quote": Q_J}])
    monkeypatch.setattr(llm, "_parse", fake)
    r = does.write("Jones Act", [JONES])
    assert r["lines"] == {} and "119-hr-10971" in r["problems"] and len(calls) == 2 and "failed these checks" in calls[1]


def test_bare_commission_is_refused_and_the_bills_definition_is_found():
    b = {"key": "119-hr-11100", "bill_type": "hr", "number": 11100, "title": "Digital Infrastructure Security Act of 2026",
         "govinfo_url": "https://www.govinfo.gov/app/details/BILLS-119hr11100ih",
         "excerpt": "Not later than 180 days after the date of the enactment of this Act, the Commission shall promulgate "
                    "regulations to implement this section. (e) Paperwork Reduction Act exemption Subchapter I of chapter 35 "
                    "of title 44, United States Code, does not apply to any collection"}
    text = ("(2) Commission.--The term ``Commission'' means the Federal \n        Communications Commission. "
            "(3) Covered entity.--The term ``covered entity'' means the following:")
    src = does.source(b, fetch=lambda bill: text)
    assert src["defined_in_bill_text"] == {"Commission": "the Federal Communications Commission"}
    q = "the Commission shall promulgate regulations"
    bad = "Exempts information collections under the Commission's new rules from the Paperwork Reduction Act."
    assert any("unnamed reference" in p for p in does.problems(bad, src, q, "Paperwork Reduction Act"))
    good = ("Exempts information collections under new Federal Communications Commission rules from the Paperwork "
            "Reduction Act.")
    assert does.problems(good, src, q, "Paperwork Reduction Act") == []
    plain = "Exempts information collections under a federal commission's new rules from the Paperwork Reduction Act."
    assert does.problems(plain, does.source(b, fetch=lambda bill: ""), q, "Paperwork Reduction Act") == []
    assert "defined_in_bill_text" not in does.source(b, fetch=lambda bill: "")       # GovInfo down: no definition


def test_no_lookup_when_the_passage_names_everything():
    calls = []
    does.source(JONES, fetch=lambda bill: calls.append(1) or "")
    assert calls == []


def test_a_sentence_only_too_long_twice_gets_a_third_shorter_ask(monkeypatch):
    """privacy, Dec 7 week: H.R. 9237 went out with no sentence because both tries were 26 words (the limit is 25).
    A third ask, for SHORTEN_TO words, only when length was the one problem; its answer is checked like any other."""
    long_ = "Exempts " + "very " * 25 + "certain floating dry docks in Ingleside, Texas, from Jones Act rules."
    good = "Exempts certain floating dry docks in Ingleside, Texas, from Jones Act rules."
    calls = []
    def fake(model_cls, system, user, effort, max_tokens=4000):
        calls.append(user)
        return model_cls(bills=[{"bill": "H.R. 10971", "does": long_ if len(calls) < 3 else good, "quote": Q_J}])
    monkeypatch.setattr(llm, "_parse", fake)
    r = does.write("Jones Act", [JONES])
    assert r["lines"] == {"119-hr-10971": good} and len(calls) == 3, (r, len(calls))
    assert f"{does.SHORTEN_TO} words or fewer" in calls[2]
    assert r["problems"] == {}


def test_a_third_ask_is_not_made_for_other_problems(monkeypatch):
    calls = []
    def fake(model_cls, system, user, effort, max_tokens=4000):
        calls.append(user)
        return model_cls(bills=[{"bill": "H.R. 10971", "does": "Repeals " + "very " * 25 + "the Jones Act.", "quote": Q_J}])
    monkeypatch.setattr(llm, "_parse", fake)
    r = does.write("Jones Act", [JONES])
    assert r["lines"] == {} and len(calls) == 2
