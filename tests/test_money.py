"""2026-11-30 (billions to one decimal: 2026-12-01): the newsletter rounding rule for dollar amounts (money.py), and the per-bill sentence's number check
accepting a passage's amount rounded by it while refusing a differently rounded one."""
from tracker_weekly import does, money


def test_rule_boundaries():
    cases = {4.7e6: "$4.7 million", 9.94e6: "$9.9 million", 9.95e6: "$10 million", 10.4e6: "$10 million",
             135.6e6: "$136 million", 999.4e6: "$999 million", 999.6e6: "$1 billion", 1.05e9: "$1.1 billion",
             1.005e9: "$1 billion", 1_533_124_563: "$1.5 billion", 63.55e9: "$63.6 billion", 40e9: "$40 billion",
             -845.2e6: "-$845 million"}
    for x, want in cases.items():
        assert money.round_money(x) == want, (x, money.round_money(x), want)


def test_does_number_check_takes_a_rounded_dollar_amount():
    b = {"key": "119-hr-1", "bill_type": "hr", "number": 1, "title": "Dry Dock Act",
         "excerpt": "exemption to certain floating dry docks in Ingleside, Texas, with $315,700,000 for each fiscal year"}
    q = "exemption to certain floating dry docks in Ingleside, Texas"
    P = lambda t: does.problems(t, does.source(b), q, "Jones Act")  # noqa: E731
    good = "Exempts certain floating dry docks in Ingleside, Texas, from Jones Act rules, with $316 million a year."
    assert not any("numbers" in p for p in P(good)), P(good)
    bad = "Exempts certain floating dry docks in Ingleside, Texas, from Jones Act rules, with $300 million a year."
    assert any("numbers not in the bill's text" in p for p in P(bad))
    assert money.rounded_from("Funds it with $1.5 billion.", "with $1,533,124,563") == ["$1.5 billion"]
    assert money.rounded_from("Funds it with $1.53 billion.", "with $1,533,124,563") == []   # two decimals
