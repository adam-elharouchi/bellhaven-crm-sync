#!/bin/sh
# Rehearse the review on a local copy of the CRM. Starts fresh every time and cannot touch the real one.
cd "$(dirname "$0")" || exit 1
rm -f practice.db
PY=python3; [ -x .venv/bin/python ] && PY=.venv/bin/python
"$PY" tests/fake_crm.py 5051 & FAKE=$!
trap 'kill $FAKE' EXIT INT TERM
CRM_BASE=http://127.0.0.1:5051 CRM_BROWSER=http://127.0.0.1:5051/crm CRM_TOKEN=practice DB_PATH=practice.db PORT=5052 "$PY" app.py
