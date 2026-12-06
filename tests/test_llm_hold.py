"""Any Claude call that still fails after its retries holds the send (owner's rule, 2026-12-05; topic_mail.LLMCheck),
and so does a missing ANTHROPIC_API_KEY, a Record source that can't be read, and more than half the items failing one
by one. One item that breaks (an amendment text, a bill's titles, a section or bill the model gave no answer for) does
not hold. A paragraph or sentence the checks turn down is not a failure. No network: Claude and Buttondown are faked."""
import datetime as dt
import json

import pytest
import topic_mail
import topic_mail.core

from tracker_weekly import does, floor, llm, opening, run

from test_does import JONES
from test_floor import sec
from test_opening import ONE_ITEM


def boom(*a, **k):
    raise RuntimeError("529 overloaded")


def fake_e(quiet=False):
    meta = {"quiet": quiet, "topic": "Jones Act", "commit": "abc", "commit_date": "2026-11-20T00:00:00Z",
            "counts": {}, "record": {"hold": []}}
    return {"meta": meta, "subject": None if quiet else "Jones Act: Senate panel approves S. 69",
            "body": None if quiet else "Body.", "opening": None, "coming": {"changes": []}, "rebuild": lambda: "Body."}


@pytest.fixture
def env(monkeypatch, tmp_path):
    """run.main with build faked, fresh data, and topic-mail's real send(): its held draft is intercepted."""
    drafts, posts = [], []
    real = topic_mail.core.send

    def draft_only(topic, subject, body, edition, *, mode="draft", **k):
        if mode != "draft":
            return real(topic, subject, body, edition, mode=mode, **k)
        drafts.append(edition)
        return {"action": "created draft", "id": "d1", "status": "draft"}
    monkeypatch.setattr(topic_mail.core, "send", draft_only)
    monkeypatch.setattr(topic_mail, "send", draft_only)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.delenv("BUTTONDOWN_API_KEY", raising=False)     # a real send could never reach Buttondown
    monkeypatch.setattr(run.coming, "recheck", lambda cu: None)
    monkeypatch.setattr(run.data, "freshness", lambda c, d, **k: {"ok": True, "problems": []})
    monkeypatch.setattr(run.posts, "write_post", lambda *a, **k: posts.append(a) or tmp_path / "post.md")
    args = ["--issue", "jones_act", "--week", "2026-11-16", "--as-of", "2026-11-23T15:00:00Z", "--out", str(tmp_path)]
    return {"drafts": drafts, "posts": posts, "args": args, "tmp": tmp_path}


def build_failing(what, quiet=False):
    def build(*a, llmcheck=None, **k):
        llmcheck.failed(what, RuntimeError("529 overloaded"))
        return fake_e(quiet)
    return build


def test_failed_call_in_a_send_saves_the_draft_and_exits_3(env, monkeypatch, capsys):
    monkeypatch.setattr(run, "build", build_failing("opening"))
    assert run.main(env["args"] + ["--mode", "send"]) == topic_mail.HELD_EXIT == 3
    assert env["drafts"] == ["2026-11-16"] and env["posts"] == []     # draft saved, nothing sent, no post
    assert "HELD" in capsys.readouterr().err
    meta = json.loads((env["tmp"] / "2026-11-16_jones_act.json").read_text())
    assert meta["llm_check"]["failures"] == ["opening: RuntimeError: 529 overloaded"]


def test_failed_call_in_a_quiet_looking_week_holds(env, monkeypatch):
    monkeypatch.setattr(run, "build", build_failing("Record check, 2 section(s)", quiet=True))
    assert run.main(env["args"] + ["--mode", "send"]) == 3
    assert env["drafts"] == [] and env["posts"] == []
    assert run.main(env["args"] + ["--mode", "dry-run"]) == 3       # quiet_exit holds in every mode


def test_missing_key_holds_a_send(env, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    monkeypatch.setattr(run, "build", lambda *a, **k: fake_e())
    assert run.main(env["args"] + ["--mode", "send"]) == 3 and env["drafts"] == ["2026-11-16"] and env["posts"] == []
    monkeypatch.setattr(run, "build", lambda *a, **k: fake_e(quiet=True))
    assert run.main(env["args"] + ["--mode", "send"]) == 3
    # --no-llm (a test run) doesn't need the key: the quiet week passes
    assert run.main(env["args"] + ["--mode", "send", "--no-llm"]) == 0


def test_calls_that_worked_send(env, monkeypatch):
    sent = []
    monkeypatch.setattr(run, "build", lambda *a, **k: fake_e())
    monkeypatch.setattr(topic_mail, "send", lambda *a, mode, llm=None, **k: sent.append((mode, llm.problems))
                        or {"action": "sent", "status": "sent"})
    assert run.main(env["args"] + ["--mode", "send"]) == 0 and sent == [("send", [])] and len(env["posts"]) == 1


def test_opening_records_failed_calls_not_rejected_paragraphs(monkeypatch):
    c = topic_mail.LLMCheck(env=None)
    monkeypatch.setattr(opening, "_call", boom)
    r = opening.write("Jones Act", dt.date(2026, 11, 9), ONE_ITEM, {}, llmcheck=c)
    assert r["status"] == "error" and c.failures == ["opening: RuntimeError: 529 overloaded"]

    c = topic_mail.LLMCheck(env=None)
    bad = opening.Opening(paragraph="Amazing! " * 60, sources=[])
    monkeypatch.setattr(opening, "_call", lambda *a, **k: bad)
    r = opening.write("Jones Act", dt.date(2026, 11, 9), ONE_ITEM, {}, llmcheck=c)
    assert r["status"] == "dropped" and c.problems == []


def test_does_records_failed_calls_and_skipped_bills_not_rejected_sentences(monkeypatch):
    c = topic_mail.LLMCheck(env=None)
    monkeypatch.setattr(llm, "_parse", boom)
    r = does.write("Jones Act", [JONES], llmcheck=c)
    assert r["lines"] == {} and len(c.failures) == 1 and c.failures[0].startswith("what it does")

    c = topic_mail.LLMCheck(env=None)
    monkeypatch.setattr(llm, "_parse", lambda model_cls, *a, **k: model_cls(bills=[]))
    does.write("Jones Act", [JONES], llmcheck=c)
    assert c.failures == [] and c.item_failures == ["what it does 119-hr-10971: no sentence returned, after asking again"]
    c.items(4)                                 # run.build counts the week's bills; one of four is under the share
    assert c.problems == [] and c.notes

    c = topic_mail.LLMCheck(env=None)
    monkeypatch.setattr(llm, "_parse", lambda model_cls, *a, **k: model_cls(
        bills=[{"bill": "H.R. 10971", "does": "Repeals the Jones Act.", "quote": "nowhere in the passage"}]))
    r = does.write("Jones Act", [JONES], llmcheck=c)
    assert r["lines"] == {} and c.problems == [] and c.calls == 2


def test_record_check_records_a_failed_call_and_a_skipped_section(monkeypatch):
    from test_floor import PRA_CORE
    c = topic_mail.LLMCheck(env=None)
    floor.check("pra", "Paperwork Reduction Act", PRA_CORE, [sec("CREC-1")], ask=boom, llmcheck=c)
    assert len(c.failures) == 1 and c.failures[0].startswith("Record check")

    c = topic_mail.LLMCheck(env=None)
    floor.check("pra", "Paperwork Reduction Act", PRA_CORE, [sec("CREC-1")], ask=lambda s, u: floor.Verdicts(sections=[]),
                llmcheck=c)
    assert c.failures == [] and c.item_failures == ["Record check CREC-1: no verdict returned"]
    c.items(3)
    assert c.problems == [] and c.notes


def test_subject_call_failure_is_recorded(monkeypatch):
    c = topic_mail.LLMCheck(env=None)
    monkeypatch.setattr(run.subject_line, "ask", boom)
    subject, rec = run.make_subject("Jones Act", "jones_act", "The Senate Commerce Committee approved S. 69.", None,
                                    use_model=True, llmcheck=c)
    assert subject.startswith("Jones Act") and c.failures == ["subject: RuntimeError: 529 overloaded"]


def test_one_unreadable_item_goes_out_but_a_source_down_holds(env, monkeypatch, capsys):
    def build_with(fn):
        def build(*a, llmcheck=None, **k):
            fn(llmcheck)
            return fake_e()
        return build

    def one_item(c):
        c.items(10)
        c.item_failed("amendment text CREC-1", "HTTP 404")
        c.refused("Record check CREC-2", "no verdict returned")
    monkeypatch.setattr(run, "build", build_with(one_item))
    real_send = topic_mail.send
    monkeypatch.setattr(topic_mail, "send", lambda *a, **k: ({"action": "sent", "id": "e1", "status": "sent"}
                                                             if not k["llm"].problems else real_send(*a, **k)))
    assert run.main(env["args"] + ["--mode", "send"]) == 0 and env["drafts"] == []     # sent, nothing held
    meta = json.loads((env["tmp"] / "2026-11-16_jones_act.json").read_text())
    assert len(meta["llm_check"]["item_failures"]) == 2 and len(meta["llm_check"]["notes"]) == 2

    def most_items(c):
        c.items(3)
        c.item_failed("amendment text CREC-1", "HTTP 404")
        c.item_failed("amendment text CREC-2", "HTTP 404")
    monkeypatch.setattr(run, "build", build_with(most_items))
    assert run.main(env["args"] + ["--mode", "send"]) == 3

    monkeypatch.setattr(run, "build", build_with(lambda c: c.source_down("Congressional Record", "Record listing: HTTP 503")))
    assert run.main(env["args"] + ["--mode", "send"]) == 3

    monkeypatch.setattr(run, "build", build_failing("opening"))                         # an API failure still holds
    assert run.main(env["args"] + ["--mode", "send"]) == 3


def test_client_is_built_through_topic_mail_anthropic_client(monkeypatch):
    """The model client is topic_mail.anthropic_client (long retry schedule), not anthropic.Anthropic."""
    import topic_mail
    made = []
    monkeypatch.setattr(topic_mail, "anthropic_client", lambda **kw: made.append(kw) or "client")
    monkeypatch.setattr(llm, "_client", None)
    assert llm.client() == "client" and llm.client() == "client" and made == [{}]
