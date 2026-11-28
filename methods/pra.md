Bills, actions and Congressional Record sections touching the Paperwork Reduction Act, from Legislative Issue Tracker.

- Data: the tracker's Paperwork Reduction Act page, built from Congress.gov and GovInfo and [published on Hugging Face](https://huggingface.co/datasets/abigailhaddad/legislative-issue-tracker)
- Selection: [select.py](https://github.com/abigailhaddad/tracker-weekly/blob/main/src/tracker_weekly/select.py)
- Freshness check: [data.py](https://github.com/abigailhaddad/tracker-weekly/blob/main/src/tracker_weekly/data.py)
- Claude: writes the opening paragraph ([prompts.yaml](https://github.com/abigailhaddad/tracker-weekly/blob/main/src/tracker_weekly/prompts.yaml))
- Checks on Claude's text: every number, date, bill, name and quote against the tracker's data ([opening.py](https://github.com/abigailhaddad/tracker-weekly/blob/main/src/tracker_weekly/opening.py))
