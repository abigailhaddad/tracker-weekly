"""The methods pages the hub shows (methods/<slug>.md): one sentence, then one linked bullet per step, and
nothing that drifts from the code (a model id, a dollar amount, a number, a pattern or prompt line)."""
import re
from pathlib import Path

import yaml
from topic_mail import checks

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "src" / "tracker_weekly"
PAGES = sorted((ROOT / "methods").glob("*.md"))


def _rule_literals() -> set[str]:
    out = set()
    for f in ["select.py", "data.py", "opening.py"]:
        for m in re.findall(r'r?"([^"\n]{8,})"', (PKG / f).read_text(encoding="utf-8")):
            out |= {m} | {part.strip("^$()?: ") for part in m.split("|")}
    cfg = yaml.safe_load((PKG / "prompts.yaml").read_text(encoding="utf-8"))
    out |= {line.strip() for p in cfg["prompts"].values() for line in p.splitlines()}
    return {x for x in out if len(x) >= 10 and re.search(r"[\s\\(\[|?*+]", x)}


def test_every_topic_has_a_page():
    assert {p.stem for p in PAGES} == {"jones-act", "pra", "privacy"}


def test_pages_hard_code_nothing_that_drifts():
    literals = _rule_literals()
    for p in PAGES:
        md = p.read_text(encoding="utf-8")
        prose = re.sub(r"\]\([^)]*\)", "]", md)
        assert not checks.methods_problems(p), p.name   # no model id, dollar amount or number outside links
        hits = [x for x in literals if x.lower() in prose.lower()]
        assert not hits, f"{p.name}: copied from the rules: {hits}"


def test_page_shape_one_sentence_then_linked_bullets():
    for p in PAGES:
        first, rest = p.read_text(encoding="utf-8").split("\n\n", 1)
        assert "\n" not in first
        for b in rest.strip().splitlines():
            assert b.startswith("- ") and "](https://" in b, (p.name, b)


def test_linked_files_exist():
    import congress_common
    shared = Path(congress_common.__file__).parent              # the pinned congress-common, as installed
    for p in PAGES:
        for repo, f in re.findall(r"github\.com/abigailhaddad/([\w-]+)/blob/main/(\S+?)\)", p.read_text(encoding="utf-8")):
            if repo == "congress-common":
                assert (shared / Path(f).name).exists() and f.startswith("src/congress_common/"), f
            else:
                assert repo == "tracker-weekly" and (ROOT / f).exists(), f


def test_each_step_says_what_it_is_in_words_not_just_a_file_name():
    # "- Selection: [select.py](...)" said nothing a reader could use (Nov 30, 2026)
    for p in PAGES:
        for b in p.read_text(encoding="utf-8").split("\n\n", 1)[1].strip().splitlines():
            label, _, rest = b[2:].partition(": ")
            words = re.sub(r"\[[\w.]+\.py\]\([^)]*\)", "", rest)
            assert len(re.findall(r"[A-Za-z]{3,}", words)) >= 3, (p.name, b)
