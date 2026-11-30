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
    wk = {"new_bills": [], "actions": [], "late_actions": [], "floor": [], "amendments": [e]}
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
    s = {"core": {"bills": []}, "actions": {}}
    wk = sel.week(s, None, MON, amendment_candidates=[dict(secs[0], bills=["119-hr-2347"])])
    assert wk["floor"] == [] and [x["granule_id"] for x in wk["amendment_candidates"]] == ["CREC-2026-11-18-pt1-PgS5576-3"]
    assert wk["quiet"] is True                                   # naming a tracked bill doesn't make it news
    assert "Text of amendments".lower() not in render.body("pra", "PRA", MON, wk, "g", sel.eastern_date).lower()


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
    s["text"] = EXEMPT                                     # floor.py keeps each section's text; amendments.py reads it
    core = {"issue": {"text_patterns": ["chapter 35 of title 44"]}, "bills": [], "record_sections": [s]}
    snap = {"core": core, "actions": {}, "commit": "c", "commit_date": "2026-11-24T00:00:00Z", "generated_at": "g"}
    monkeypatch.setattr(run.data, "snapshot", lambda slug, as_of, cache=None: snap)
    e = run.build("pra", MON, dt.datetime(2026, 11, 24, 15, tzinfo=dt.timezone.utc), use_llm=False)
    assert e["meta"]["quiet"] is False and "[Senate Amendment 6881]" in e["body"]
    assert [q["key"] for q in e["meta"]["amendment_text"]["qualifying"]] == ["S. Amdt. 6881"]


def test_an_amendment_dated_before_the_week_goes_with_the_late_items_under_its_date():
    # the Nov 16 PRA example listed "Nov 10, Senate: Senate Amendment 6881 to S. 3923" in the week's own floor section
    s = section("CREC-2026-11-10-pt1-PgS5432-3", "2026-11-10", "Text of Senate Amendment 6881", EXEMPT)
    e = amendments.classify([s], PRA, read)["qualifying"][0]
    mon = dt.date(2026, 11, 16)
    late_floor = {"granule_id": "CREC-2026-11-10-pt1-PgS5525-5", "date": "2026-11-10", "chamber": "SENATE",
                  "title": "WEATHER RESEARCH AND FORECASTING INNOVATION REAUTHORIZATION ACT OF 2026"}
    wk = {"new_bills": [], "actions": [], "late_actions": [], "floor": [late_floor], "amendments": [e]}
    body = render.body("pra", "Paperwork Reduction Act", mon, wk, "g", sel.eastern_date)
    assert "## On the floor" not in body
    late = body.split("## Found this week, dated earlier")[1]
    assert "- Nov 10, Senate: [Senate Amendment 6881]" in late
    assert "[Weather Research and Forecasting Innovation Reauthorization Act of 2026]" in late
