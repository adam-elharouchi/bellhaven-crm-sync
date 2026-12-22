"""Write one approved proposal to the CRM. Called only from the review app's Approve button."""
import json
from datetime import date

import matching
import store
from crm import CRM, CRMError


class Stale(RuntimeError):
    """The CRM moved since the proposal was made."""


def _check_unchanged(live, changes):
    for field, (before, after) in changes.items():
        if (live.get(field) or "") not in ((before or ""), (after or "")):
            raise Stale(f"{field} is now '{live.get(field)}', the proposal expected '{before}'. Re-run the pipeline.")


def _with_note(live, note):
    old = live.get("note") or ""
    if not note or note in old:
        return {}
    return {"note": f"{old} | {date.today()}: {note}".removeprefix(" | ")}


def _create_once(crm, db, p, exclude=""):
    """Create the account unless it already exists, so a retry after a half finished approval is safe."""
    row = db.execute("SELECT created_id FROM proposals WHERE key=?", (p["key"],)).fetchone()
    new_id = row["created_id"]
    if not new_id:
        want = p["create"]
        for a in crm.accounts():
            if (a["account_id"] != exclude and not matching.is_closed_out(a)
                    and matching.norm_street(a["billing_street"]) == matching.norm_street(want["billing_street"])
                    and a["billing_zip"] == want["billing_zip"]):
                raise Stale(f"{a['name']} ({a['account_id']}) is already at this address. Re-run the pipeline.")
        new_id = crm.create(want)
        db.execute("UPDATE proposals SET created_id=? WHERE key=?", (new_id, p["key"]))
        db.commit()
    crm._verify(new_id, p["create"])
    return new_id


def _write_administrator(crm, db, p):
    """Add the website's administrator, then switch the old one off. In that order, so a failure in between
    leaves two administrators for a person to see and never none."""
    account_id, want = p["account_id"], p["administrator"]
    account = crm.get(account_id)
    if matching.is_closed_out(account):
        raise Stale("This account has been closed out as a duplicate or a change of ownership. Re-run the pipeline.")
    if account["parent_id"] != want["parent_id"] and matching.must_preserve(account):
        raise Stale("This account now has revenue and open AR, so the SOP leaves it as it is. Re-run the pipeline.")

    # Everything is checked before anything is written.
    people = {c["contact_id"]: c for c in crm.contacts(account_id)}
    active = [c for c in people.values() if c["is_active"]]
    new_id = db.execute("SELECT created_id FROM proposals WHERE key=?", (p["key"],)).fetchone()["created_id"]
    there = [c["contact_id"] for c in active if matching.same_person(c["name"], want["name"])]
    if new_id and new_id not in there:
        raise Stale(f"The contact created earlier ({new_id}) is no longer active as {want['name']}. Check the account in the CRM.")
    if want["existing_id"] and want["existing_id"] not in there:
        raise Stale(f"{want['name']} is no longer an active contact on this account. Re-run the pipeline.")
    if there and not new_id and not want["existing_id"] and not any(
            people[i]["title"] == "Administrator" for i in there):
        raise Stale(f"{want['name']} was added with another title since this was proposed. Re-run the pipeline.")
    old_ids = {o["contact_id"] for o in want["old"]}
    for o in want["old"]:
        c = people.get(o["contact_id"])
        if not c or c["name"] != o["name"] or c["title"] != "Administrator":
            raise Stale(f"{o['name']} was changed or moved in the CRM since this was proposed. Re-run the pipeline.")
        if not c["is_active"] and not there:
            raise Stale(f"{o['name']} is already inactive in the CRM. Re-run the pipeline.")
    extra = [c["name"] for c in matching.administrators(active) if c["contact_id"] not in old_ids | set(there)]
    if extra:
        raise Stale(f"{', '.join(extra)} was added as an administrator since this was proposed. Re-run the pipeline.")

    if there:
        done = f"Kept {want['name']}"
    else:
        fields = {"account_id": account_id, "name": want["name"], "title": "Administrator", "email": "", "phone": ""}
        new_id = crm.create_contact(fields)
        db.execute("UPDATE proposals SET created_id=? WHERE key=?", (new_id, p["key"]))
        db.commit()
        crm.verify_contact(new_id, fields | {"is_active": True})
    if new_id:
        done = f"Added {want['name']} ({new_id})"
    for o in want["old"]:
        if people[o["contact_id"]]["is_active"]:
            after = crm.update_contact(o["contact_id"], {"is_active": False})
            if after["name"] != o["name"]:
                raise CRMError(f"{o['name']} reads back as {after['name']}")
    return account_id, f"{done} and set {' and '.join(o['name'] for o in want['old'])} to inactive"


def _write(crm, db, p):
    kind = p["kind"]
    if kind == "administrator":
        return _write_administrator(crm, db, p)
    if kind == "create":
        new_id = _create_once(crm, db, p)
        return new_id, f"Created {new_id}"

    live = crm.get(p["account_id"])
    if kind == "chow_create":
        if not matching.must_preserve(live):
            raise Stale("This account no longer has both revenue and open AR, so the SOP path changed. Re-run the pipeline.")
        new_id = _create_once(crm, db, p, exclude=p["account_id"])
        if live["chow_current_account"] not in ("", None, new_id):
            raise Stale(f"chow_current_account is already {live['chow_current_account']}")
        after = crm.update(p["account_id"], {"chow_current_account": new_id})
        moved = [k for k in live if k not in ("chow_current_account", "updated_at") and live[k] != after[k]]
        if moved:
            raise CRMError(f"Old account changed in other fields: {moved}")
        return p["account_id"], f"Created {new_id} and linked it from {p['account_id']}"

    _check_unchanged(live, p["changes"])
    if "parent_id" in p["changes"] and matching.must_preserve(live):
        raise Stale("This account now has revenue and open AR, so the SOP blocks the parent change. Re-run the pipeline.")
    for field in ("duplicate_of_account", "chow_current_account"):
        if field in p["changes"]:
            other = crm.get(p["changes"][field][1])
            if matching.is_closed_out(other) or other["status"] != "Active":
                raise Stale(f"{other['name']} is not an active account any more. Re-run the pipeline.")
    crm.update(p["account_id"], {k: v[1] for k, v in p["changes"].items()} | _with_note(live, p["note"]))
    return p["account_id"], f"Updated {p['account_id']}"


def approve(db, key):
    # Claim the row first, so a double click cannot write twice.
    if not db.execute("UPDATE proposals SET status='applying' WHERE key=? AND status IN ('pending','failed')", (key,)).rowcount:
        db.rollback()
        return False, "This proposal was already decided."
    db.commit()
    p = json.loads(db.execute("SELECT payload FROM proposals WHERE key=?", (key,)).fetchone()["payload"])
    try:
        account_id, message = _write(CRM(), db, p)
        ok, status, result = True, "approved", {"account_id": account_id, "message": message}
    except Exception as e:
        ok, status, message = False, "failed", str(e)
        result = {"message": message}
    db.execute("UPDATE proposals SET status=?, decided_at=?, result=? WHERE key=?", (status, store.now(), json.dumps(result), key))
    db.commit()
    return ok, message


def reject(db, key, reason):
    n = db.execute("UPDATE proposals SET status='rejected', decided_at=?, reason=? WHERE key=? AND status IN ('pending','failed')",
                   (store.now(), reason.strip(), key)).rowcount
    db.commit()
    return bool(n)
