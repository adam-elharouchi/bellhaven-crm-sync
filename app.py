"""Local review app. Approve is the only path to a CRM write."""
import json
from urllib.parse import urlparse

from flask import Flask, abort, flash, redirect, render_template, request, url_for

import apply
import config
import pipeline
import store

app = Flask(__name__)
app.secret_key = "local-only"  # only signs one-time messages on 127.0.0.1

KINDS = [  # key, heading, what approving does
    ("chow_create", "Changed owner", "Creates a new account and links the old one to it."),
    ("chow_link", "Sold by Bellhaven", "Sets chow_current_account only."),
    ("reparent", "Wrong parent", "Moves the existing account under Bellhaven."),
    ("create", "No CRM account yet", "Creates an account under Bellhaven."),
    ("duplicate", "Duplicates", "Marks the extra copy Inactive and points it at the one that stays."),
    ("needs_review", "No longer on the website", "Sets status to Needs Review and adds a note."),
    ("administrator", "New administrator", "Adds the new administrator, then sets the old one to inactive."),
    ("address", "Address fixes", "Updates the address."),
    ("rename", "Outdated names", "Updates the name and notes the old one."),
]
LABELS = {"parent_id": "Parent", "name": "Name", "status": "Status", "billing_street": "Street", "billing_city": "City",
          "billing_state": "State", "billing_zip": "Zip", "duplicate_of_account": "Duplicate of",
          "chow_current_account": "CHOW current account", "care_type": "Care type", "phone": "Phone"}


def change_rows(p):
    """What approving does, as rows of CRM now and after approval."""
    names = {r["account"]["account_id"]: r["account"]["name"] for r in p["compare"]}
    rows = []

    # `more` rows are written or left alone too, but sit behind "See the evidence" so the page leads with the change.
    def add(label, before, after, empty="Empty", **extra):
        before, after = (str(v or "").replace(" (Parent Account)", "") for v in (before, after))
        rows.append(dict(label=label, before=before, after=after, empty=empty, **extra))
    for field, (before, after) in p["changes"].items():
        if field == "parent_id":
            add("Parent", p["compare"][0]["account"]["parent_name"], config.PARENT_NAME, "No parent")
        elif field in ("duplicate_of_account", "chow_current_account"):
            add(LABELS[field], before, names.get(after, ""), id=after)
        else:
            add(LABELS[field], before, after)
    if new := p["create"]:
        add("New account", "", new["name"], "None")
        add("Its parent", "", config.PARENT_NAME, more=True)
        add("Its address", "", f"{new['billing_street']}, {new['billing_city']}, {new['billing_state']} {new['billing_zip']}", more=True)
        add("Its care type", "", new["care_type"], more=True)
        add("Its phone", "", new["phone"], more=True)
    if p["kind"] == "chow_create":
        add("Old account, CHOW link", "", "The new account's id")
        add("Old account, the rest", "Parent, name, billing and status", "", kept=True, more=True)
    if admin := p.get("administrator"):
        for o in admin["old"]:
            add("Old administrator", f"{o['name']}, active", f"{o['name']}, inactive")
        if admin["existing_id"]:
            add("New administrator", f"{admin['name']}, already a contact", "", kept=True)
        else:
            add("New administrator", "", f"{admin['name']}, active", "None")
            add("Their email and phone", "", "Left blank", more=True)
        if admin["others"]:
            add("Other contacts", ", ".join(admin["others"]), "", kept=True, more=True)
    if p["note"]:
        add("Note", "", p["note"], "Added to any existing note", more=True)
    return rows


def evidence_rows(p):
    """The website beside each CRM account, one field a row. `same` marks a value that matches the website."""
    loc = p["location"] or {}
    care = {config.CARE_TYPES.get(c, c) for c in loc.get("care", [])}
    rows = [("Name", loc.get("name"), lambda a, s, r: (a["name"], a["name"] == loc.get("name"))),
            ("Street", loc.get("street"), lambda a, s, r: (a["billing_street"], s.get("street"))),
            ("City", loc and f"{loc['city']}, {loc['state']}", lambda a, s, r: (f"{a['billing_city']}, {a['billing_state']}", s.get("city"))),
            ("Zip", loc.get("zip"), lambda a, s, r: (a["billing_zip"], s.get("zip"))),
            ("Phone", loc.get("phone"), lambda a, s, r: (a["phone"], s.get("phone"))),
            ("People", loc.get("administrator") and f"{loc['administrator']} (Administrator)",
             lambda a, s, r: (", ".join(r["contacts"]) or "None", s.get("administrator"))),
            ("Parent", loc and "Bellhaven", lambda a, s, r: (a["parent_name"] or "No parent", loc and a["parent_name"] == config.PARENT_NAME)),
            ("Care type", ", ".join(loc.get("care", [])), lambda a, s, r: (a["care_type"], a["care_type"] in care)),
            ("Status", "", lambda a, s, r: (a["status"], False)),
            ("Lifetime revenue", "", lambda a, s, r: (f"${a['lifetime_revenue'] or 0:,}", False)),
            ("Outstanding AR", "", lambda a, s, r: (f"${a['outstanding_ar'] or 0:,}", False))]
    return [dict(label=label, site=site, cells=[dict(zip(("value", "same"), cell(r["account"], r["signals"] or {}, r)))
                                                for r in p["compare"]]) for label, site, cell in rows]


def load(db, statuses):
    q = ",".join("?" * len(statuses))
    rows = db.execute(f"SELECT * FROM proposals WHERE status IN ({q}) ORDER BY decided_at DESC, rowid", statuses).fetchall()
    return [dict(json.loads(r["payload"]), status=r["status"], decided_at=r["decided_at"], reason=r["reason"],
                 created_id=r["created_id"], result=json.loads(r["result"] or "{}")) for r in rows]


@app.before_request
def same_origin():
    """Stop another website open in the browser from posting an approval."""
    if request.method == "POST" and urlparse(request.headers.get("Origin", "")).netloc not in ("", request.host):
        abort(403)


@app.context_processor
def helpers():
    return dict(labels=LABELS, crm_url=lambda i: f"{config.CRM_BROWSER}/{i}", live=config.CRM_BASE.startswith("https"),
                demo=config.DEMO, change_rows=change_rows, evidence_rows=evidence_rows,
                short_name=short_name, lead=lead)


def short_name(p):
    """The facility, for the queue. The group heading already says what is proposed."""
    own = p["kind"] in ("duplicate", "needs_review", "chow_link")
    return p["account_name"] if own or not p["location"] else p["location"]["name"]


def lead(p):
    """The one reason that matters most. For a change of ownership that is the second line."""
    return p["why"][1 if p["kind"] in ("chow_create", "chow_link") else 0].replace(" (Parent Account)", "")


def queue(db):
    """Proposals to review, in the order the page shows them."""
    todo = load(db, ["pending", "failed"])
    return [p for k, *_ in KINDS for p in todo if p["kind"] == k]


def neighbours(keys, key):
    i = keys.index(key)
    return (keys[i - 1] if i else ""), (keys[i + 1] if i + 1 < len(keys) else "")


@app.get("/")
def index():
    db = store.connect()
    todo, decided = queue(db), load(db, ["approved", "rejected"])
    groups = [(k, h, d, [p for p in todo if p["kind"] == k]) for k, h, d in KINDS]
    view = dict(tab="review", groups=[g for g in groups if g[3]], todo=todo, decided=decided, run=store.last_run(db))
    if todo:
        item = next((p for p in todo if p["key"] == request.args.get("p")), todo[0])
        keys = [p["key"] for p in todo]
        prev, nxt = neighbours(keys, item["key"])
        slug = (item["location"] or {}).get("slug")
        view |= dict(item=item, position=keys.index(item["key"]) + 1, prev=prev, next=nxt,
                     effect=next(d for k, _, d in KINDS if k == item["kind"]),
                     related=[p for p in todo + decided if slug and p is not item and (p["location"] or {}).get("slug") == slug])
    return render_template("index.html", **view)


def then_next(db, key):
    """Where to go once this item is decided. Worked out before the decision, while it is still in the queue."""
    keys = [p["key"] for p in queue(db)]
    prev, nxt = neighbours(keys, key) if key in keys else ("", "")
    return url_for("index", p=nxt or prev or None)


@app.get("/<any(decided,locations):tab>")
def other(tab):
    db = store.connect()
    return render_template("index.html", tab=tab, groups=[], todo=load(db, ["pending", "failed"]),
                           decided=load(db, ["approved", "rejected"]), run=store.last_run(db))


@app.post("/approve/<key>")
def approve(key):
    db = store.connect()
    after = then_next(db, key)
    ok, message = apply.approve(db, key)
    if not ok:
        flash({"text": f"Not approved. {message}"}, "bad")
        return redirect(url_for("index", p=key))
    row = db.execute("SELECT result FROM proposals WHERE key=?", (key,)).fetchone()
    flash({"text": f"Approved. {message}.", "account_id": json.loads(row["result"])["account_id"]}, "ok")
    return redirect(after)


@app.post("/reject/<key>")
def reject(key):
    db = store.connect()
    after = then_next(db, key)
    done = apply.reject(db, key, request.form.get("reason", ""))
    flash({"text": "Rejected. The CRM was not changed." if done else "This proposal was already decided."}, "ok" if done else "bad")
    return redirect(after)


@app.post("/run")
def run():
    try:
        c = pipeline.run()["counts"]
        flash({"text": f"Pipeline finished. {c['new']} new, {c['still_pending']} still pending, "
                       f"{c['already_decided']} already decided and left alone."}, "ok")
    except Exception as e:
        flash({"text": f"Pipeline failed, nothing was changed. {e}"}, "bad")
    return redirect(url_for("index"))


if __name__ == "__main__":
    db = store.connect()
    db.execute("UPDATE proposals SET status='failed', result=? WHERE status='applying'",
               (json.dumps({"message": "The app stopped during this write. Check the CRM, then approve again."}),))
    db.commit()
    app.run(host="127.0.0.1", port=config.PORT)
