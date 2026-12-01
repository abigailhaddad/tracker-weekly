# tracker-weekly

Weekly emails on what Congress did about the Jones Act, the Paperwork Reduction Act and the Privacy Act, for the Federal Data Stories newsletter. Bills and actions come from Congress.gov data published on Hugging Face; the Congressional Record is read from GovInfo.

## Links

- Website, archive and sign-up: [Jones Act](https://data-stories.abigailhaddad.com/jones-act/), [Paperwork Reduction Act](https://data-stories.abigailhaddad.com/pra/) and [Privacy Act](https://data-stories.abigailhaddad.com/privacy/) on Federal Data Stories; "How this is made" is on each page (written from [`methods/`](methods/))
- Data: bills and actions [published on Hugging Face](https://huggingface.co/datasets/abigailhaddad/legislative-issue-tracker) (bills and actions); the [Congressional Record on GovInfo](https://www.govinfo.gov/app/collection/crec)

## How it works

- [`.github/workflows/weekly.yml`](.github/workflows/weekly.yml): the schedule, and when a run saves drafts or sends
- [`run.py`](src/tracker_weekly/run.py): builds one issue's email for one week
- [`data.py`](src/tracker_weekly/data.py): reads the tracker's published data and checks it is fresh
- [`select.py`](src/tracker_weekly/select.py): which bills and actions are listed
- [`renamed.py`](src/tracker_weekly/renamed.py): a listed bill renamed since the text the tracker stored its passage from is shown by its current title, not described
- [`floor.py`](src/tracker_weekly/floor.py): reads the week's Congressional Record from GovInfo (with congress-common's [`record.py`](https://github.com/abigailhaddad/congress-common/blob/main/src/congress_common/record.py)), finds the sections that name the statute or a bill the tracker follows, and has Claude leave out passing mentions; [`amendments.py`](src/tracker_weekly/amendments.py): amendment text in the Record
- [`actions.py`](https://github.com/abigailhaddad/congress-common/blob/main/src/congress_common/actions.py) (in congress-common, shared with congress-ai-weekly): Congress.gov's action lines in plain words
- [`prompts.yaml`](src/tracker_weekly/prompts.yaml): Claude's prompts and model, each issue's name and Buttondown tag, and every word the email's code writes; [`opening.py`](src/tracker_weekly/opening.py) and [`does.py`](src/tracker_weekly/does.py) check what Claude writes. Action lines and Coming up are worded in congress-common's [`text.yaml`](https://github.com/abigailhaddad/congress-common/blob/main/src/congress_common/text.yaml), the footer line in topic-mail's [`text.yaml`](https://github.com/abigailhaddad/topic-mail/blob/main/src/topic_mail/text.yaml)

## Running locally

```
pip install -e ".[test]"
tracker-weekly --issue pra --no-llm --mode dry-run --out out   # needs CONGRESS_API_KEY for the Record
pytest -q
```

## License

MIT (see [`LICENSE`](LICENSE)).
