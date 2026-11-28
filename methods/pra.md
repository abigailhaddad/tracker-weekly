Bills, actions and Congressional Record sections touching the Paperwork Reduction Act, from Legislative Issue Tracker.

- Data: the tracker's Paperwork Reduction Act page, built from Congress.gov and GovInfo and [published on Hugging Face](https://huggingface.co/datasets/abigailhaddad/legislative-issue-tracker)
- Selection: [select.py](https://github.com/abigailhaddad/tracker-weekly/blob/main/src/tracker_weekly/select.py)
- Actions: Congress.gov's action lines in plain words, procedure dropped ([actions.py](https://github.com/abigailhaddad/congress-common/blob/main/src/congress_common/actions.py))
- Coming up: hearings and House floor bills that list a bill the tracker follows or match its search patterns, from [Congress.gov](https://api.congress.gov) and the [House floor schedule](https://docs.house.gov/floor/) ([coming.py](https://github.com/abigailhaddad/tracker-weekly/blob/main/src/tracker_weekly/coming.py), [upcoming.py](https://github.com/abigailhaddad/congress-common/blob/main/src/congress_common/upcoming.py))
- Freshness check: [data.py](https://github.com/abigailhaddad/tracker-weekly/blob/main/src/tracker_weekly/data.py)
- Claude: writes the lead and one sentence per bill on what it does ([prompts.yaml](https://github.com/abigailhaddad/tracker-weekly/blob/main/src/tracker_weekly/prompts.yaml))
- Checks on Claude's text: names, numbers, dates and quotes against the tracker's data and the bill's text ([opening.py](https://github.com/abigailhaddad/tracker-weekly/blob/main/src/tracker_weekly/opening.py), [does.py](https://github.com/abigailhaddad/tracker-weekly/blob/main/src/tracker_weekly/does.py))
