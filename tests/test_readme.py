"""README.md stays short enough not to go out of date: no model ids, dollar amounts or numbers in its prose
(counts, dates, thresholds, schedules belong in the files it links to), and it links the data and the website."""
from pathlib import Path

from topic_mail import checks

README = Path(__file__).resolve().parents[1] / "README.md"
MUST_LINK = ["https://huggingface.co/datasets/abigailhaddad/legislative-issue-tracker", "https://data-stories.abigailhaddad.com/jones-act/", "https://data-stories.abigailhaddad.com/pra/", "https://data-stories.abigailhaddad.com/privacy/"]


def test_readme_house_rules():
    # no model id, dollar amount or number outside code and links; links the data and the website; relative links resolve
    assert not checks.readme_problems(README, must_link=MUST_LINK)
