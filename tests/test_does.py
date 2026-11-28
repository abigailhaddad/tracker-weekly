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
