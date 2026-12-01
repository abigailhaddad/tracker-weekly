"""Reaching the Claude spending limit fails the run and nothing is sent (Abigail, Dec 1, 2026): no partial email, no
draft, no post, no note. Both ways of reaching it count: the worst-case estimate before a call (refused up front) and
the running tally of what the calls cost. run.main exits CAP_EXIT (4, not the held-send 3), so the workflow step fails
and the notify job opens an issue. No test calls the API: llm.client() is a fake that returns fixed answers and usage."""
import json
from types import SimpleNamespace as NS

import pytest
from congress_common import subject as S

from tracker_weekly import does, floor, llm, opening, run

from test_opening import AS_OF, GOOD_DOES, GOOD_JONES, GOOD_JONES_SRC, MON, data  # noqa: F401


class FakeClient:
    """Stands in for anthropic.Anthropic(): every parse call answers like the model and reports `tokens_out` output
    tokens (Opus 5.5 at $20 per million: 100,000 tokens = $2.00)."""

    def __init__(self, tokens_in=1_000, tokens_out=500):
        self.calls, self.tokens_in, self.tokens_out = [], tokens_in, tokens_out
        self.beta = NS(messages=NS(parse=self.parse))

    def parse(self, *, model, max_tokens, system, messages, output_format, **k):
        self.calls.append(output_format.__name__)
        if output_format is does.DoesList:
            out = does.DoesList(**GOOD_DOES)
        elif output_format is opening.Opening:
            out = opening.Opening(paragraph=GOOD_JONES, sources=GOOD_JONES_SRC)
        else:
            out = output_format(sections=[])
        return NS(stop_reason="end_turn", parsed_output=out,
                  usage=NS(input_tokens=self.tokens_in, output_tokens=self.tokens_out, cache_read_input_tokens=0,
                           cache_creation_input_tokens=0))


@pytest.fixture
def fake(monkeypatch):
    def make(**k):
        c = FakeClient(**k)
        monkeypatch.setattr(llm, "client", lambda: c)
        monkeypatch.setattr(run, "llm_available", lambda: True)
        return c
    return make


def test_estimate_over_the_limit_refuses_before_any_call(fake, monkeypatch):
    c = fake()
    monkeypatch.setattr(llm, "LEDGER", llm.Ledger(0.10))            # an opening call's worst case alone is 8,000 output tokens = $0.16
    with pytest.raises(llm.CapReached, match="could take Claude spend"):
        opening._call("Jones Act", "facts")
    assert c.calls == []


def test_running_tally_over_the_limit_raises(fake, monkeypatch):
    fake(tokens_out=100_000)                 # the estimate lets the call through; what it really cost ($2.00) does not
    monkeypatch.setattr(llm, "LEDGER", llm.Ledger(1.0))
    with pytest.raises(llm.CapReached, match="passed the run's limit"):
        opening._call("Jones Act", "facts")
    assert llm.LEDGER.usd == pytest.approx(2.004)


@pytest.mark.parametrize("cap, stops_at", [(0.17, "Opening"), (0.30, "DoesList")])
def test_the_limit_stops_the_build_instead_of_leaving_parts_out(fake, data, cap, stops_at):
    # opening.write and does.write turn any other failure into "no opening" / "no sentence"; the limit goes through
    c = fake(tokens_out=8_000)               # $0.164 a call
    with pytest.raises(llm.CapReached):
        run.build("jones_act", MON, AS_OF, use_llm=True, cap=cap)
    assert c.calls[-1] == stops_at


def test_the_record_check_does_not_swallow_the_limit(fake, monkeypatch):
    fake()
    monkeypatch.setattr(llm, "LEDGER", llm.Ledger(0.01))
    core = {"bills": []}
    sec = {"granule_id": "CREC-1", "date": "2026-11-12", "chamber": "House", "title": "T", "mention_kind": "speech",
           "statute_matches": ["Jones Act"], "bills": [], "passages": ["the Jones Act"]}
    with pytest.raises(llm.CapReached):
        floor.check("jones_act", "Jones Act", core, [sec])


def test_no_room_left_for_the_subject_raises_before_the_subject_call(fake, data, monkeypatch):
    fake(tokens_out=0, tokens_in=0)          # the opening and what-it-does calls cost nothing...
    monkeypatch.setattr(S, "ask", lambda *a, **k: pytest.fail("subject call made past the limit"))
    real = llm.Ledger.add

    def add(self, usd, what, *a):            # ...except that they leave less than a cent of a $1.00 limit
        real(self, 0.995 if what == "DoesList" else usd, what, *a)
    monkeypatch.setattr(llm.Ledger, "add", add)
    with pytest.raises(llm.CapReached, match="subject line"):
        run.build("jones_act", MON, AS_OF, use_llm=True, cap=1.0)


def test_under_the_limit_the_spend_is_recorded(fake, data, monkeypatch):
    fake(tokens_in=1_000, tokens_out=500)    # $0.014 a call
    monkeypatch.setattr(run, "new_bill_subject", lambda *a: None)   # the model writes the subject (test_subject.py)
    monkeypatch.setattr(S, "ask", lambda name, top, max_chars=S.MAX_CHARS: (["Bill would exempt Texas dry docks from Jones Act"], 0.002))
    e = run.build("jones_act", MON, AS_OF, use_llm=True)
    assert e["subject"] == "Jones Act: Bill would exempt Texas dry docks from Jones Act"
    sp = e["meta"]["spend"]
    assert sp["calls"] == 3 and sp["usd"] == pytest.approx(2 * 0.014 + 0.002) and sp["cap_usd"] == llm.CAP_USD


@pytest.mark.parametrize("mode", ["send", "draft"])
def test_limit_reached_sends_nothing_saves_nothing_and_fails(fake, data, monkeypatch, tmp_path, capsys, mode):
    fake(tokens_out=100_000)                 # the first call costs $2.00
    sent = []
    monkeypatch.setitem(__import__("sys").modules, "topic_mail", type("M", (), {
        "send": staticmethod(lambda *a, mode, **k: sent.append(mode) or {"action": mode, "status": "sent"})}))
    monkeypatch.setattr(run.posts, "write_post", lambda *a, **k: sent.append("post"))
    monkeypatch.setattr(run.data, "freshness", lambda c, d, **k: {"ok": True, "problems": []})
    monkeypatch.chdir(tmp_path)
    out = tmp_path / "out"
    args = ["--issue", "jones_act", "--week", str(MON), "--as-of", AS_OF.isoformat(), "--out", str(out),
            "--mode", mode, "--cap", "1.0"]
    assert run.main(args) == run.CAP_EXIT == 4
    assert sent == []                                    # no email, no draft, no post
    assert not out.exists() or not any(out.iterdir())   # no email body or JSON written either
    assert not (tmp_path / "posts").exists()
    err = capsys.readouterr().err
    assert "::error::SPEND CAP REACHED, nothing sent" in err


def test_prices_and_limit():
    # Opus 5.5 list price; the limit's evidence is in prompts.yaml beside cap_usd_per_run
    assert llm.PRICES["claude-opus-5-5"] == (4.0, 20.0)
    assert llm.PRICE == llm.PRICES[llm.MODEL]
    assert llm.CAP_USD == 3.0
    # the biggest single call's worst case fits well inside the limit, so a normal run is never refused up front
    assert llm.estimate("x" * 200_000, "", 8_000) < llm.CAP_USD / 3


def test_subject_line_price_is_pinned():
    # the subject line's Haiku 5.5 call is priced by congress_common (subject.yaml), and run.py adds that to the ledger:
    # $0.10 / $0.50 per million tokens up to 100K prompt tokens (claude-api pricing table, 2026-11-03). Until
    # congress-common acc8011 it was priced at the long-prompt $0.50 / $2.50.
    assert S.CONFIG["model"] == "claude-haiku-5-5" and list(S.CONFIG["price_per_mtok"]) == [0.10, 0.50]


def test_a_new_bill_subject_costs_nothing(fake, data, monkeypatch):
    """The fixture's opening leads with a bill introduced that week: fixed words, no subject call (2026-12-01)."""
    fake(tokens_in=1_000, tokens_out=500)    # $0.014 a call
    monkeypatch.setattr(S, "ask", lambda *a, **k: pytest.fail("no subject call for a new bill"))
    e = run.build("jones_act", MON, AS_OF, use_llm=True)
    assert e["subject"] == "Jones Act: Rep. Cloud introduces H.R. 10971, with a Jones Act exemption"
    sp = e["meta"]["spend"]
    assert sp["calls"] == 2 and sp["usd"] == pytest.approx(2 * 0.014)
