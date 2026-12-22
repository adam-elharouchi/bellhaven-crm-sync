"""Local state: every proposal, every decision, every run."""
import json
import sqlite3
from datetime import datetime, timezone

import config


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")


def connect():
    db = sqlite3.connect(config.DB_PATH, timeout=30)
    db.row_factory = sqlite3.Row
    db.executescript("""
    CREATE TABLE IF NOT EXISTS proposals(
      key TEXT PRIMARY KEY, kind TEXT, payload TEXT, status TEXT, first_seen TEXT, last_seen TEXT,
      decided_at TEXT, reason TEXT DEFAULT '', result TEXT DEFAULT '', created_id TEXT DEFAULT '');
    CREATE TABLE IF NOT EXISTS runs(id INTEGER PRIMARY KEY, at TEXT, ok INTEGER, summary TEXT);
    """)
    return db

# status: pending -> applying -> approved | failed,  pending -> rejected,  pending <-> superseded


def sync(db, proposals):
    """Merge today's findings. Decided items are never reopened."""
    ts, counts = now(), {"new": 0, "still_pending": 0, "already_decided": 0, "superseded": 0}
    seen, drift = set(), []
    for p in proposals:
        seen.add(p["key"])
        row = db.execute("SELECT status FROM proposals WHERE key=?", (p["key"],)).fetchone()
        body = json.dumps(p)
        if not row:
            db.execute("INSERT INTO proposals(key,kind,payload,status,first_seen,last_seen) VALUES(?,?,?,'pending',?,?)",
                       (p["key"], p["kind"], body, ts, ts))
            counts["new"] += 1
        elif row["status"] in ("approved", "rejected"):
            db.execute("UPDATE proposals SET last_seen=? WHERE key=?", (ts, p["key"]))
            counts["already_decided"] += 1
            if row["status"] == "approved":
                drift.append(f"Approved earlier but the CRM no longer shows it: {p['title']}")
        elif row["status"] != "applying":
            status = "pending" if row["status"] == "superseded" else row["status"]
            db.execute("UPDATE proposals SET payload=?, status=?, last_seen=? WHERE key=?", (body, status, ts, p["key"]))
            counts["still_pending"] += 1
    for row in db.execute("SELECT key FROM proposals WHERE status IN ('pending','failed')").fetchall():
        if row["key"] not in seen:
            db.execute("UPDATE proposals SET status='superseded' WHERE key=?", (row["key"],))
            counts["superseded"] += 1
    db.commit()
    return counts, drift


def log_run(db, ok, summary):
    db.execute("INSERT INTO runs(at,ok,summary) VALUES(?,?,?)", (now(), int(ok), json.dumps(summary)))
    db.commit()


def last_run(db, ok_only=False):
    r = db.execute(f"SELECT * FROM runs {'WHERE ok=1' if ok_only else ''} ORDER BY id DESC LIMIT 1").fetchone()
    return dict(r, summary=json.loads(r["summary"])) if r else None
