"""All of the email's words are in prompts.yaml: each issue's name and Buttondown tag under `issues`, everything
else the code writes under `text`. None is typed into the code too, and every entry is used."""
import ast
from pathlib import Path

from topic_mail import checks

from tracker_weekly import llm, run

SRC = Path(__file__).resolve().parents[1] / "src" / "tracker_weekly"
CODE = sorted(SRC.rglob("*.py"))


def code_strings(text: str) -> list[str]:
    """Every string written in the code, except docstrings (they describe the output), regular expressions given to
    re (they match the tracker's text, not the email's) and KEEP_CAPS (statute names kept capitalised in titles)."""
    tree = ast.parse(text)
    skip = {id(n.body[0].value) for n in ast.walk(tree)
            if isinstance(n, (ast.Module, ast.FunctionDef, ast.ClassDef)) and n.body
            and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and getattr(n.func.value, "id", None) == "re":
            skip |= {id(c) for a in n.args[:1] for c in ast.walk(a)}
        if isinstance(n, ast.Assign) and any(getattr(t, "id", None) == "KEEP_CAPS" for t in n.targets):
            skip |= {id(c) for c in ast.walk(n.value)}
    return [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in skip]


STRINGS = {p.name: code_strings(p.read_text(encoding="utf-8")) for p in CODE}


def test_issue_names_and_tags_come_from_the_yaml():
    assert run.ISSUES == {slug: (v["tag"], v["name"]) for slug, v in llm.CONFIG["issues"].items()}
    for v in llm.CONFIG["issues"].values():
        assert set(v) == {"name", "tag", "record_false_hits"}
        for word in (v["name"], v["tag"]):
            for p, ss in STRINGS.items():
                assert not any(word in s for s in ss), f"{p} names the issue {word!r}; it belongs only in prompts.yaml"


def test_every_text_key_is_used():
    # chambers: looked up by the tracker's chamber code; by_label and short (subject_new_bill): by the bill's tracker
    # label and the issue's slug
    assert not checks.unused_text_keys(llm.CONFIG["text"], CODE, skip=("chambers", "by_label", "short"))


def test_no_text_typed_into_code():
    assert not checks.text_in_code_problems(llm.CONFIG["text"], CODE)
