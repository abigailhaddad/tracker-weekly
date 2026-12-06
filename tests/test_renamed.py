"""A listed bill renamed since the text the tracker stored its passage from (renamed.py): shown by its current title
with no "what it does" sentence, sponsor or part in the opening; a bill whose stored text is current keeps all of it,
under that text's own title.

Real data: the PRA tracker's rows for S. 1383 and H.R. 3838 and their actions (fixtures/pra-renamed-2026-12-01.json,
from the published dataset on Dec 1, 2026), and Congress.gov's titles and text versions for both (GovInfo's BILLSTATUS
files of Dec 1, 2026, fixtures/renamed-bills-2026-12-01.json). S. 1383 is the Senate's Veterans Accessibility
Advisory Committee Act; the House sent it back (EAH, Feb 11, 2026) as the SAVE America Act, whose text has the
Paperwork Reduction Act exemption the tracker found. Congress.gov's display title, which the tracker stores, is still
the Senate bill's. The renamed case plays the tracker holding the Senate's text (ES) while Congress.gov lists the
House's titles: its govinfo_url and text versions are cut back to ES."""
import datetime as dt
import json
from pathlib import Path

import pytest

from congress_common import congress

from tracker_weekly import does, opening, render, renamed, run

FX = Path(__file__).parent / "fixtures"
CG = json.loads((FX / "renamed-bills-2026-12-01.json").read_text(encoding="utf-8"))
PRA = json.loads((FX / "pra-renamed-2026-12-01.json").read_text(encoding="utf-8"))
S1383_ES = (FX / "BILLS-119s1383es-head.txt").read_text(encoding="utf-8")
WEEK = dt.date(2026, 3, 23)


def rows(key):
    return [{"title": x["title"], "type": x.get("titleType") or "", "version": x.get("billTextVersionCode") or None}
            for x in CG[key]["titles"]["titles"]]


def versions(key, upto=None):
    vs = congress.text_versions(CG[key]["text"])
    return {c: d for c, d in vs.items() if d and d <= vs[upto]} if upto else vs


@pytest.fixture
def titles(monkeypatch):
    def use(upto=None):
        monkeypatch.setattr(renamed, "titles", rows)
        monkeypatch.setattr(renamed, "versions", lambda k: versions(k, (upto or {}).get(k)))
    return use


def week_of(*keys, govinfo=None):
    items = []
    for k in keys:
        b = dict(PRA["bills"][k])
        if govinfo and k in govinfo:
            b["govinfo_url"] = govinfo[k]
        items.append({"bill": b, "actions": PRA["actions"][k]})
    return {"new_bills": [], "actions": items, "late_actions": [], "floor": [], "amendments": []}


def test_s_1383_with_its_house_text_is_shown_under_that_texts_title(titles):
    titles()
    wk = week_of("119-s-1383")
    r = renamed.mark(wk, lambda b: pytest.fail("the text is read only when the titles say renamed"))
    b = wk["actions"][0]["bill"]
    assert r == {"checked": 1, "renamed": [], "retitled": [{"bill": "119-s-1383", "title": "SAVE America Act",
                                                            "display_title": "Veterans Accessibility Advisory Committee Act of 2025"}],
                 "hold": []}
    assert b["title"] == "SAVE America Act" and not b.get("renamed")
    assert "Paperwork Reduction Act" in b["excerpt"] and b["sponsor_name"] == "Sen. Scott, Rick [R-FL]"
    # the published row itself is untouched (Coming up and the Record check read it)
    assert PRA["bills"]["119-s-1383"]["title"] == "Veterans Accessibility Advisory Committee Act of 2025"
    line = render.bill_block("pra", wk["actions"][0], 2026, {"119-s-1383": "Exempts voter registration forms from the PRA."})
    assert line[0].startswith("- **[S. 1383](https://www.congress.gov/bill/119th-congress/senate-bill/1383)**, "
                              "SAVE America Act, from Sen. Rick Scott (R-FL)")
    assert line[1] == "  Exempts voter registration forms from the PRA."
    assert [f["title"] for f in opening.facts("Paperwork Reduction Act", WEEK, wk, {})["actions_this_week"]] == ["SAVE America Act"]


def test_s_1383_held_at_its_senate_text_is_renamed_and_not_described(titles):
    titles(upto={"119-s-1383": "ES"})
    wk = week_of("119-s-1383", govinfo={"119-s-1383": "https://www.govinfo.gov/app/details/BILLS-119s1383es"})
    read = []
    r = renamed.mark(wk, lambda b: read.append(b["govinfo_url"]) or S1383_ES)
    b = wk["actions"][0]["bill"]
    assert read == ["https://www.govinfo.gov/app/details/BILLS-119s1383es"]   # checked against the text's opening
    assert r["renamed"] == [{"bill": "119-s-1383", "title": "SAVE America Act",
                             "stale_title": "Veterans Accessibility Advisory Committee Act of 2025",
                             "stale_text": "https://www.govinfo.gov/app/details/BILLS-119s1383es"}]
    assert b["renamed"] and b["title"] == "SAVE America Act"
    assert not any(k in b for k in ("excerpt", "passage", "note", "match_type", "sponsor_name", "cosponsor_count"))
    # no sentence asked for, no part in the opening's facts, no sponsor in the line
    bills_sent = []
    import tracker_weekly.run as runmod
    orig = runmod.does.write
    runmod.does.write = lambda name, bills, llmcheck=None: bills_sent.extend(bills) or {"lines": {}, "problems": {}}
    try:
        run.make_does("pra", "Paperwork Reduction Act", wk, use_llm=True)
    finally:
        runmod.does.write = orig
    assert bills_sent == []
    assert opening.facts("Paperwork Reduction Act", WEEK, wk, {})["actions_this_week"] == []
    line = render.bill_block("pra", wk["actions"][0], 2026, {})
    assert line[0] == "- **[S. 1383](https://www.congress.gov/bill/119th-congress/senate-bill/1383)**, SAVE America Act"
    assert all("Veterans" not in l and "Scott" not in l for l in line)


def test_hr_3838_is_unchanged(titles):
    # passed the House Sep 10, 2025 under its own title with four added for parts of it (EH, the tracker's text)
    titles()
    wk = week_of("119-hr-3838")
    before = dict(wk["actions"][0]["bill"])
    r = renamed.mark(wk, lambda b: pytest.fail("not read"))
    assert r == {"checked": 1, "renamed": [], "retitled": [], "hold": []}
    assert wk["actions"][0]["bill"] == before


def test_titles_that_cannot_be_read_hold_the_send(monkeypatch):
    def boom(k):
        raise RuntimeError("HTTP 500")
    monkeypatch.setattr(renamed, "titles", boom)
    wk = week_of("119-hr-3838")
    r = renamed.mark(wk, lambda b: "")
    assert r["checked"] == 0 and r["hold"] == ["titles of 119-hr-3838 could not be read (RuntimeError: HTTP 500), so a "
                                               "rename since its stored text could not be ruled out"]


def test_a_new_bill_is_not_checked(monkeypatch):
    monkeypatch.setattr(renamed, "titles", lambda k: pytest.fail("a new bill has one version"))
    wk = week_of()
    wk["new_bills"] = [{"bill": dict(PRA["bills"]["119-hr-3838"]), "actions": []}]
    assert renamed.mark(wk, lambda b: "")["checked"] == 0
