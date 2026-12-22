# Bellhaven CRM sync

Scrapes the Bellhaven website, compares it with the CRM, and queues proposed fixes for a person to approve or reject.

Read-only demo on test data: https://adam-elharouchi.github.io/bellhaven-crm-sync/

## Set up

```
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env        # skip if .env is already there, then put the API token in it
```

## Run

```
.venv/bin/python pipeline.py    # scrape, match, queue proposals (never writes to the CRM)
.venv/bin/python app.py         # review app at http://127.0.0.1:5050
.venv/bin/python -m pytest -q   # tests, run against a local copy of the CRM
./practice.sh                   # rehearse at http://127.0.0.1:5052 on a local copy
```

In the review app, J and K move between proposals, A jumps to Approve and R to the reject reason.

## Files

| File | Job |
|---|---|
| `scraper.py` | Website to a list of locations. Stops if the page layout or the location count looks wrong |
| `matching.py` | Matching rules, SOP check and proposals. No network, no writes |
| `store.py` | SQLite state: proposals, decisions, run history |
| `pipeline.py` | The daily job |
| `app.py`, `templates/`, `static/` | Review app |
| `apply.py` | The only code that writes to the CRM, called by the Approve button |
| `config.py` | Parent name, care type mapping, thresholds |
| `schedule/crontab.txt` | Daily cron entry |
| `.github/workflows/demo.yml`, `tests/build_demo.py` | Runs the tests on every push, then publishes the read-only demo |

The design and the judgment calls are in `WRITEUP.md`.
