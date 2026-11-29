import datetime as dt
import re

from tracker_weekly import amendments, render, run
from tracker_weekly import select as sel

MON = dt.date(2026, 11, 16)
PRA = [re.compile(p, re.I) for p in ["paperwork reduction act", "chapter 35 of title 44",
                                     "subchapter i of chapter 35 of title 44"]]
EXEMPT = ("SA 6881. Mr. BARRASSO (for Mr. Cruz) proposed an amendment to the bill S. 3923, to improve weather research; "
          "as follows: (e) Support for Employees.--The Under Secretary shall provide training. (f) Exemption.--Subchapter I "
          "of chapter 35 of title 44, United States Code, shall not apply to the collection of information during a "
          "post-storm survey or assessment conducted under this section. SEC. 407. GOVERNMENT ACCOUNTABILITY OFFICE REPORT.")
DEFINITION = ("SA 6891. Mr. JOHNSON submitted an amendment intended to be proposed by him to the bill H.R. 2347, to amend the "
              "Internal Revenue Code; as follows: (4) Format of guidance documents.--Each guidance document shall be made "
              "available as an open Government data asset (as defined in section 3502 of title 44, United States Code) and, "
              "to the extent practicable, optimized for search engines.")
FISMA = ("SA 6883. Ms. ERNST submitted an amendment to the bill H.R. 2347; as follows: Section 3554 of subchapter II of "
         "chapter 35 of title 44, United States Code, is amended by adding at the end the following.")
RUN_ON = ("SA 6890. Mr. LEE proposed an amendment to the bill H.R. 2347; as follows: (V) meeting information security "
          "requirements specified in chapter 35 of title 44, United States Code.''; and (xi) by adding at the end the "
          "following: ``(B) Regional differences.--Notwithstanding subparagraph (A), the Administrator shall allow it.")


def section(gid, date, title, text):
    return {"granule_id": gid, "date": date, "title": title, "chamber": "SENATE", "mention_kind": "inserted_text",
            "url": f"https://www.govinfo.gov/app/details/{gid[:15]}/{gid}", "bills": [], "_text": text}


def read(s):
    return s["_text"]


def test_a_qualifying_amendment_gets_an_entry_naming_its_bill():
    s = section("CREC-2026-11-18-pt1-PgS5432-3", "2026-11-18", "Text of Senate Amendment 6881", EXEMPT)
    r = amendments.classify([s], PRA, read)
    assert [e["key"] for e in r["qualifying"]] == ["S. Amdt. 6881"]
    e = r["qualifying"][0]
    assert e["bill"] == "S. 3923" and e["bill_key"] == "119-s-3923"
    assert e["passage"].startswith("Subchapter I of chapter 35 of title 44, United States Code, shall not apply")
    wk = {"new_bills": [], "actions": [], "late_actions": [], "floor": [], "late_floor": [], "amendments": [e]}
    body = render.body("pra", "Paperwork Reduction Act", MON, wk, "g", sel.eastern_date,
                       does={"S. Amdt. 6881": "Exempts information collected in post-storm surveys from the Paperwork Reduction Act."})
    assert ("- Nov 18, Senate: [Senate Amendment 6881](https://www.govinfo.gov/app/details/CREC-2026-11-18/"
            "CREC-2026-11-18-pt1-PgS5432-3) to [S. 3923](https://www.congress.gov/bill/119th-congress/senate-bill/3923)") in body
    assert "  Exempts information collected in post-storm surveys from the Paperwork Reduction Act." in body
    b = amendments.as_bill(e)
    assert b["title"] == "Senate Amendment 6881 to S. 3923" and b["excerpt"] == e["passage"]


def test_generic_amendment_text_stays_out():
    secs = [section("CREC-2026-11-18-pt1-PgS5576-3", "2026-11-18", "TEXT OF AMENDMENTS", DEFINITION + " " + FISMA + " " + RUN_ON)]
    r = amendments.classify(secs, PRA, read)
    assert r["qualifying"] == [] and [e["number"] for e in r["generic"]] == [6883, 6890, 6891]
    s = {"core": {"bills": [], "speeches": [dict(secs[0], bills=["119-hr-2347"])]}, "actions": {}}
    wk = sel.week(s, None, MON)
    assert wk["floor"] == [] and [x["granule_id"] for x in wk["amendment_candidates"]] == ["CREC-2026-11-18-pt1-PgS5576-3"]
    assert wk["quiet"] is True                                   # naming a tracked bill doesn't make it news
    assert "Text of amendments".lower() not in render.body("pra", "PRA", MON, wk, "g", sel.eastern_date).lower()


def test_a_late_qualifying_amendment_still_shows():
    late = section("CREC-2026-11-10-pt1-PgS5432-3", "2026-11-10", "Text of Senate Amendment 6881", EXEMPT)
    now = {"core": {"bills": [], "speeches": [late]}, "actions": {}}
    prev = {"core": {"bills": [], "speeches": []}, "actions": {}}
    wk = sel.week(now, prev, MON)
    assert wk["late_arriving"]["floor"] == [late] and wk["amendment_candidates"] == [late]
    r = amendments.classify(wk["amendment_candidates"], PRA, read)
    assert [e["date"] for e in r["qualifying"]] == ["2026-11-10"]


def test_one_amendment_over_two_sections_is_one_entry_and_unreadable_is_recorded():
    a = section("CREC-2026-11-10-pt1-PgS5417", "2026-11-10", "TEXT OF AMENDMENTS", "SA 6880. Mr. X proposed. " + EXEMPT)
    b = section("CREC-2026-11-10-pt1-PgS5432-3", "2026-11-10", "Text of Senate Amendment 6881", EXEMPT)
    r = amendments.classify([a, b], PRA, read)
    assert [e["key"] for e in r["qualifying"]] == ["S. Amdt. 6881"]
    assert r["qualifying"][0]["granule_id"] == "CREC-2026-11-10-pt1-PgS5432-3"     # its own section
    assert r["qualifying"][0]["passage"].count("shall not apply") == 1
    r = amendments.classify([a], PRA, lambda s: (_ for _ in ()).throw(OSError("down")))
    assert r["qualifying"] == [] and r["unreadable"][0]["granule_id"] == "CREC-2026-11-10-pt1-PgS5417"


def test_build_lists_a_qualifying_amendment_in_an_otherwise_quiet_week(monkeypatch):
    s = section("CREC-2026-11-18-pt1-PgS5432-3", "2026-11-18", "Text of Senate Amendment 6881", EXEMPT)
    core = {"issue": {"text_patterns": ["chapter 35 of title 44"]}, "bills": [], "speeches": [s]}
    snap = {"core": core, "actions": {}, "commit": "c", "commit_date": "2026-11-24T00:00:00Z", "generated_at": "g"}
    monkeypatch.setattr(run.data, "snapshot", lambda slug, as_of, cache=None: snap)
    monkeypatch.setattr(amendments, "fetch", read)
    e = run.build("pra", MON, dt.datetime(2026, 11, 24, 15, tzinfo=dt.timezone.utc), use_llm=False)
    assert e["meta"]["quiet"] is False and "[Senate Amendment 6881]" in e["body"]
    assert [q["key"] for q in e["meta"]["amendment_text"]["qualifying"]] == ["S. Amdt. 6881"]


# --- repeats: an amendment that only repeats a bill's exemption this issue already emailed ------------------------

# S. 3923's passage as the tracker published it (abigailhaddad/legislative-issue-tracker, site/pra.json, commit
# 0485b88f); the Nov 9 edition listed S. 3923 (passed the Senate Nov 10). SA 6881 repeats its exemption.
S3923 = ("and professional counseling to support the mental health of employees conducting post-storm surveys and "
         "assessments under this section. (f) Exemption Subchapter I of chapter 35 of title 44, United States Code, shall "
         "not apply to the collection of information during a post-storm survey or assessment conducted under this "
         "section. 407. Government")
NOV9 = {"119-s-3923": [{"week": "2026-11-09", "sent_at": "2026-11-16T23:40:00Z", "post": "posts/pra/2026-11-09.md"}]}


def test_sa_6881_repeating_s_3923s_emailed_exemption_is_left_out_and_recorded():
    e = amendments.classify([section("CREC-2026-11-10-pt1-PgS5432-3", "2026-11-10", "Text of Senate Amendment 6881",
                                     EXEMPT)], PRA, read)["qualifying"][0]
    asked = []
    kept, out = amendments.drop_repeats([e], NOV9, lambda k, t: asked.append((k, t)) or S3923)
    assert kept == [] and [x["key"] for x in out] == ["S. Amdt. 6881"]
    assert asked == [("119-s-3923", "2026-11-16T23:40:00Z")]       # the bill's passage when that edition was sent
    assert out[0]["repeats_bill"] == "119-s-3923" and out[0]["emailed_week"] == "2026-11-09"


def test_an_amendment_stays_unless_every_part_repeats_an_emailed_bill():
    e = amendments.classify([section("CREC-2026-11-10-pt1-PgS5432-3", "2026-11-10", "Text of Senate Amendment 6881",
                                     EXEMPT)], PRA, read)["qualifying"][0]
    assert amendments.drop_repeats([e], {}, lambda k, t: S3923)[0] == [e]                # S. 3923 never emailed
    other = {"119-hr-1": NOV9["119-s-3923"]}
    assert amendments.drop_repeats([e], other, lambda k, t: S3923)[0] == [e]             # another bill emailed
    assert amendments.drop_repeats([e], NOV9, lambda k, t: None)[0] == [e]               # bill not in that data
    changed = S3923.replace("post-storm survey", "survey")
    assert amendments.drop_repeats([e], NOV9, lambda k, t: changed)[0] == [e]            # the bill said something else
    more = amendments.classify([section("CREC-2026-11-10-pt1-PgS5432-3", "2026-11-10", "Text of Senate Amendment 6881",
                                        EXEMPT.replace("SEC. 407.", "(g) Waiver.--Chapter 35 of title 44, United States "
                                                       "Code, is waived for rain gauges. SEC. 407."))], PRA, read)
    assert amendments.drop_repeats(more["qualifying"], NOV9, lambda k, t: S3923)[1] == []  # adds an exemption
    kept, out = amendments.drop_repeats([e], NOV9, lambda k, t: (_ for _ in ()).throw(RuntimeError("HF down")))
    assert out == [] and kept[0]["repeat_check_failed"].startswith("2026-11-09: RuntimeError")   # unchecked: stays


def test_build_leaves_the_repeat_out_of_the_email_but_records_it(monkeypatch, tmp_path):
    from tracker_weekly import posts
    posts.write_post(tmp_path, "Paperwork Reduction Act: Congress", "pra", "2026-11-09", "S", "b\n",
                     sent_at="2026-11-16T23:40:00Z", bills=["119-s-3923"])
    s = section("CREC-2026-11-18-pt1-PgS5432-3", "2026-11-18", "Text of Senate Amendment 6881", EXEMPT)
    core = {"issue": {"text_patterns": ["chapter 35 of title 44"]}, "bills": [], "speeches": [s]}
    snap = {"core": core, "actions": {}, "commit": "c", "commit_date": "2026-11-24T00:00:00Z", "generated_at": "g"}
    monkeypatch.setattr(run.data, "snapshot", lambda slug, as_of, cache=None: snap)
    monkeypatch.setattr(run.data, "commit_at", lambda when: {"id": "nov16", "date": "2026-11-16T22:00:00Z"})
    monkeypatch.setattr(run.data, "load", lambda rev, name, cache=None: {"bills": [{"key": "119-s-3923", "excerpt": S3923}]})
    monkeypatch.setattr(amendments, "fetch", read)
    when = dt.datetime(2026, 11, 24, 15, tzinfo=dt.timezone.utc)
    e = run.build("pra", MON, when, use_llm=False, root=tmp_path)
    assert e["meta"]["quiet"] is True and e["body"] is None              # it was the week's only item
    rec = e["meta"]["amendment_text"]
    assert [q["key"] for q in rec["qualifying"]] == ["S. Amdt. 6881"]
    assert [(r["key"], r["repeats_bill"], r["emailed_week"]) for r in rec["repeats"]] == [("S. Amdt. 6881", "119-s-3923", "2026-11-09")]
    e = run.build("pra", MON, when, use_llm=False, root=tmp_path / "none")   # no earlier editions: it is shown
    assert "[Senate Amendment 6881]" in e["body"] and e["meta"]["amendment_text"]["repeats"] == []
