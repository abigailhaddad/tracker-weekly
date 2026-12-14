"""The Congressional Record from GovInfo (floor.py): which sections match an issue, who speaks, which days are read,
gaps in the Record, and the content check that keeps passing mentions out."""
import datetime as dt

import pytest

from tracker_weekly import floor, run

MON = dt.date(2026, 11, 16)
AS_OF = dt.datetime(2026, 12, 1, 21, tzinfo=dt.timezone.utc)
PRA_CORE = {"issue": {"slug": "pra", "text_patterns": ["paperwork reduction act", "chapter 35 of title 44",
                                                         "sections? 35(?:0\\d|1\\d|2[01])(?:\\([a-z0-9]+\\))* of title 44"]},
            "bills": [{"key": "119-hr-7934", "match_type": "exempts", "title": "Settlement Agreement Information Database Act of 2026",
                       "excerpt": "the Paperwork Reduction Act shall not apply to the database"},
                      {"key": "119-hr-9237", "match_type": "references", "title": "Take Care of America's Veterans Act",
                       "excerpt": "consistent with applicable Federal privacy laws, including the Paperwork Reduction Act"},
                      {"key": "119-s-69", "match_type": "related", "title": "A neighbour's bill"},
                      {"key": "118-hr-7934", "match_type": "amends", "title": "Same number, earlier Congress"}]}
MEMBERS = [{"bioguide": "C001108", "party": "R", "state": "KY", "chamber": "H", "role": "SPEAKING",
            "parsed": "Mr. COMER", "name": "James Comer"}]


def granule(gid, text, title="T", members=None, cls="HOUSE", date="2026-11-18"):
    return {"granule_id": gid, "date": date, "title": title, "members": members or [], "granule_class": cls,
            "cite": "", "text": text, "url": f"https://www.govinfo.gov/app/details/x/{gid}"}


def no_fill(m):
    return m


def test_statute_words_match_across_line_breaks():
    g = granule("a", "  Mr. COMER. Madam Speaker, this follows the Paperwork\nReduction Act closely.", members=MEMBERS)
    s = floor.match(g, floor.statute_patterns(PRA_CORE), floor.bill_patterns(PRA_CORE, 119), no_fill)
    assert s["statute_matches"] == ["paperwork reduction act"] and s["bills"] == []
    assert s["mention_kind"] == "speech" and s["speakers"][0]["name"] == "James Comer" and s["speakers"][0]["state"] == "KY"
    assert "Paperwork Reduction Act" in s["excerpt"] and "\n" not in s["text"]


def test_a_bill_that_amends_or_exempts_matches_by_number_but_not_one_that_only_cites_the_statute():
    pats, bills = floor.statute_patterns(PRA_CORE), floor.bill_patterns(PRA_CORE, 119)
    assert set(bills) == {"119-hr-7934"}         # not `references` (H.R. 9237), `related` (S. 69) or another Congress
    s = floor.match(granule("a", "The bill (H.R. 7934) to establish a database was passed."), pats, bills, no_fill)
    assert s["bills"] == ["119-hr-7934"] and s["mention_kind"] == "inserted_text" and s["speakers"] == []
    assert floor.match(granule("b", "H. R. 7934 was read twice."), pats, bills, no_fill)["bills"] == ["119-hr-7934"]
    assert floor.match(granule("b", "Calendar No. 685, H.R. \n7934."), pats, bills, no_fill)["bills"] == ["119-hr-7934"]
    for text in ["H.R. 79345 was introduced.", "S. 69 was referred.", "H.R. 7934-2 is a page", "U.S. 7934 is not a bill",
                 "the House passed H.R. 9237, the veterans bill"]:
        assert floor.match(granule("c", text), pats, bills, no_fill) is None, text


def test_printed_text_inside_a_speech_is_printed_text():
    text = "  Mr. COMER. I ask that the letter be printed.\n       Dear Chairman, the Paperwork Reduction Act requires it.\n"
    s = floor.match(granule("a", text, members=MEMBERS), floor.statute_patterns(PRA_CORE), {}, no_fill)
    assert s["mention_kind"] == "inserted_text" and s["speakers"] == []


def test_gaps_only_where_a_day_of_the_week_could_be_missing():
    def iss(day, n):
        return {"date": dt.date(2026, 11, day), "issue": n}
    assert floor.gaps([iss(13, 172), iss(16, 173), iss(18, 175), iss(24, 178)], MON, MON + dt.timedelta(6)) == [174, 176, 177]
    assert floor.gaps([iss(2, 160), iss(5, 162), iss(16, 173), iss(17, 174)], MON, MON + dt.timedelta(6)) == []  # before the week
    assert floor.gaps([iss(13, 172), iss(17, 174)], MON, MON + dt.timedelta(6)) == [173]   # could be Nov 16
    assert floor.gaps([iss(16, 173), iss(17, 174)], MON, MON + dt.timedelta(6)) == []


@pytest.mark.real_collect
def test_collect_reads_only_the_weeks_days_and_counts_boilerplate():
    listed = [{"date": dt.date(2026, 11, d), "issue": n} for d, n in [(13, 172), (16, 173), (22, 174), (23, 175)]]
    read = []
    def read_day(d):
        read.append(d.day)
        return [granule(f"CREC-{d}-pt1-PgH1", "Paperwork Reduction Act", date=str(d)),
                granule(f"CREC-{d}-pt1-PgH2", "H.R. 7934 and the Paperwork Reduction Act", title="ADDITIONAL COSPONSORS",
                        date=str(d)),
                granule(f"CREC-{d}-pt1-PgH3", "Nothing here.", date=str(d))]
    r = floor.collect(PRA_CORE, MON, AS_OF, read_day=read_day, list_issues=lambda a, b: listed, fill=no_fill)
    assert read == [16, 22] and r["days"] == ["2026-11-16", "2026-11-22"]
    assert [s["granule_id"] for s in r["sections"]] == ["CREC-2026-11-16-pt1-PgH1", "CREC-2026-11-22-pt1-PgH1"]
    assert r["skipped"] == {"additional cosponsors": 2} and r["granules"] == 6 and r["gaps"] == []


@pytest.mark.real_collect
def test_a_failed_listing_is_an_error_not_an_empty_week():
    def down(a, b):
        raise OSError("down")
    r = floor.collect(PRA_CORE, MON, AS_OF, list_issues=down)
    assert r["sections"] == [] and r["errors"] and "down" in r["errors"][0]


def sec(gid, text="the Paperwork Reduction Act requires agencies to ask OMB first"):
    return floor.match(granule(gid, text), floor.statute_patterns(PRA_CORE), floor.bill_patterns(PRA_CORE, 119), no_fill)


def test_check_keeps_and_drops_and_records_the_reason():
    a, b = sec("a"), sec("b", "transmitting a report pursuant to the Paperwork Reduction Act; to the Committee")
    def ask(system, user):
        assert "Paperwork Reduction Act" in system and "subchapter II" in system      # the issue's name and false hits
        assert '"id": "a"' in user and "passages" in user
        return floor.Verdicts(sections=[
            floor.Verdict(id="a", keep=True, reason="about the statute", quote="Paperwork Reduction Act requires agencies"),
            floor.Verdict(id="b", keep=False, reason="passing mention of the statute", quote="not in the text at all")])
    r = floor.check("pra", "Paperwork Reduction Act", PRA_CORE, [a, b], ask)
    assert a["check"] == {"status": "kept", "reason": "about the statute",
                          "quote": "Paperwork Reduction Act requires agencies", "quote_found": True}
    assert b["check"]["status"] == "dropped" and b["check"]["quote_found"] is False
    assert any("quote not in the passages" in p for p in r["problems"])


def test_a_failed_or_missing_verdict_leaves_the_section_unchecked():
    a, b = sec("a"), sec("b")
    def ask(system, user):
        return floor.Verdicts(sections=[floor.Verdict(id="a", keep=True, reason="about the statute", quote="x")])
    floor.check("pra", "Paperwork Reduction Act", PRA_CORE, [a, b], ask)
    assert b["check"]["status"] == "unchecked"
    def fail(system, user):
        raise RuntimeError("overloaded")
    r = floor.check("pra", "Paperwork Reduction Act", PRA_CORE, [a], fail)
    assert a["check"]["status"] == "unchecked" and "overloaded" in r["problems"][0]


def test_reasons_are_a_closed_list():
    with pytest.raises(Exception):
        floor.Verdict(id="a", keep=True, reason="it seemed relevant", quote="x")


# --- in the build and the send ----------------------------------------------------------------

def snap(core):
    return {"core": core | {"generated_at": "g"}, "actions": {}, "commit": "c", "commit_date": "2026-12-01T20:00:00Z",
            "generated_at": "g"}


def test_only_kept_sections_are_listed_and_unchecked_ones_hold(monkeypatch):
    kept, passing = sec("CREC-2026-11-18-pt1-PgH1"), sec("CREC-2026-11-18-pt1-PgH2")
    core = PRA_CORE | {"record_sections": [kept, passing]}
    monkeypatch.setattr(run.data, "snapshot", lambda slug, as_of, cache=None: snap(core))
    monkeypatch.setattr(run, "make_opening", lambda *a: {"status": "skipped", "text": None, "problems": []})
    monkeypatch.setattr(run, "make_does", lambda *a: None)
    monkeypatch.setattr(floor.llm, "_parse", lambda cls, system, user, **k: floor.Verdicts(sections=[
        floor.Verdict(id=kept["granule_id"], keep=True, reason="about the statute", quote="Paperwork Reduction Act requires"),
        floor.Verdict(id=passing["granule_id"], keep=False, reason="passing mention of the statute", quote="x")]))
    e = run.build("pra", MON, AS_OF, use_llm=True)
    assert [s["granule_id"] for s in e["week"]["floor"]] == [kept["granule_id"]]
    assert e["body"].count("govinfo.gov") == 1 and e["meta"]["record"]["hold"] == []
    assert [s["check"]["status"] for s in e["meta"]["record"]["sections"]] == ["kept", "dropped"]
    e = run.build("pra", MON, AS_OF, use_llm=False)              # no model: nothing listed, and a send would be held
    assert e["week"]["floor"] == [] and e["meta"]["quiet"] is True
    assert "could not be checked" in e["meta"]["record"]["hold"][0]


def test_a_record_gap_holds_the_send(monkeypatch, tmp_path, capsys):
    sent = []
    e = {"meta": {"quiet": False, "topic": "Paperwork Reduction Act", "commit": "abc", "commit_date": "2026-11-24T20:00:00Z",
                  "counts": {}, "record": {"hold": ["Record issue 176 is not on GovInfo yet (it may be a day of this week)"]}},
         "subject": "S", "body": "Body.", "opening": None, "coming": {"changes": []}, "rebuild": lambda: "Body."}
    monkeypatch.setattr(run, "build", lambda *a, **k: e)
    monkeypatch.setattr(run.coming, "recheck", lambda cu: None)
    monkeypatch.setattr(run.data, "freshness", lambda c, d, **k: {"ok": True, "problems": []})
    monkeypatch.setitem(__import__("sys").modules, "topic_mail", type("M", (), {
        "send": staticmethod(lambda *a, mode, **k: sent.append(mode) or {"action": mode, "status": "draft"})}))
    args = ["--issue", "pra", "--week", "2026-11-16", "--as-of", "2026-11-24T21:00:00Z", "--out", str(tmp_path)]
    assert run.main(args + ["--mode", "send"]) == 3 and sent == ["draft"]
    assert "issue 176" in capsys.readouterr().err
    e["meta"]["quiet"] = True                                   # looks quiet, but the Record isn't all there
    assert run.main(args + ["--mode", "send"]) == 3 and sent == ["draft"]
    assert run.main(args + ["--mode", "dry-run"]) == 3          # a quiet week that may be incomplete fails in every mode


def test_record_titles_get_their_bill_prefixes_in_the_usual_case():
    assert floor.record_title("Cost Estimate of H.r.  6502, College Financial Aid Clarity Act") == \
        "Cost Estimate of H.R. 6502, College Financial Aid Clarity Act"
    assert floor.record_title("H.j.res. 5 and S.con.res. 3 and S.res. 9") == "H.J.Res. 5 and S.Con.Res. 3 and S.Res. 9"
    assert floor.record_title("Measures: H.R. 12") == "Measures: H.R. 12"
