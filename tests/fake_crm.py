"""A local stand-in for the CRM API, loaded from a snapshot. Used by the tests and by practice mode."""
import json
import sys
from pathlib import Path

from flask import Flask, jsonify, render_template_string, request

FIX = Path(__file__).parent / "fixtures"
PAGE = (Path(__file__).parent / "crm_account.html").read_text()
WRITABLE = {"name", "parent_id", "billing_street", "billing_city", "billing_state", "billing_zip", "care_type", "status",
            "phone", "chow_current_account", "duplicate_of_account", "note"}
CONTACT_WRITABLE = {"account_id", "name", "title", "email", "phone", "is_active"}


def make_app():
    app = Flask("fake_crm")
    acc = {a["account_id"]: a for a in json.loads((FIX / "accounts.json").read_text())}
    contacts = {c["contact_id"]: c for c in json.loads((FIX / "contacts.json").read_text())}
    app.acc, app.contacts, app.writes = acc, contacts, []

    def view(a):
        return dict(a, parent_name=acc.get(a["parent_id"], {}).get("name", ""))

    def page(rows):
        n, size = int(request.args.get("page", 1)), int(request.args.get("page_size", 50))
        return jsonify(data=rows[(n - 1) * size:n * size], page=n, page_size=size, total=len(rows))

    def bad(body):
        if set(body) - WRITABLE or body.get("status", "Active") not in ("Active", "Inactive", "Needs Review"):
            return jsonify(detail="invalid field or status"), 422

    @app.get("/accounts")
    def accounts():
        return page([view(a) for a in acc.values()])

    @app.get("/contacts")
    def list_contacts():
        want = request.args.get("account_id", "")
        return page([c for c in contacts.values() if want in ("", c["account_id"])])

    @app.get("/contacts/<i>")
    def one_contact(i):
        return jsonify(contacts[i]) if i in contacts else (jsonify(detail="Contact not found"), 404)

    @app.patch("/contacts/<i>")
    def patch_contact(i):
        app.writes.append(("PATCH contact", i, request.json))
        if set(request.json) - CONTACT_WRITABLE:
            return jsonify(detail="invalid field"), 422
        contacts[i].update(request.json)
        return jsonify(contacts[i])

    @app.post("/contacts")
    def create_contact():
        app.writes.append(("POST contact", "", request.json))
        body = request.json
        if set(body) - CONTACT_WRITABLE or body.get("account_id") not in acc or not body.get("name"):
            return jsonify(detail="invalid contact"), 422
        i = f"003TEST{len(contacts):011d}"
        contacts[i] = dict(title="", email="", phone="", is_active=True) | body | dict(contact_id=i)
        return jsonify(contacts[i]), 201

    @app.get("/accounts/<i>")
    def one(i):
        return jsonify(view(acc[i])) if i in acc else (jsonify(detail="Account not found"), 404)

    @app.get("/crm/<i>")
    def browse(i):
        if i not in acc:
            return "Account not found", 404
        return render_template_string(PAGE, a=acc[i], names={k: a["name"] for k, a in acc.items()},
                                      people=[c for c in contacts.values() if c["account_id"] == i],
                                      facilities=[a for a in acc.values() if a["parent_id"] == i])

    @app.patch("/accounts/<i>")
    def patch(i):
        app.writes.append(("PATCH", i, request.json))
        if err := bad(request.json):
            return err
        acc[i].update(request.json)
        return jsonify(view(acc[i]))

    @app.post("/accounts")
    def create():
        app.writes.append(("POST", "", request.json))
        if err := bad(request.json):
            return err
        i = f"001TEST{len(acc):011d}"
        acc[i] = dict.fromkeys(WRITABLE, "") | dict(lifetime_revenue=0, outstanding_ar=0) | request.json | dict(account_id=i)
        return jsonify(view(acc[i])), 201

    return app


if __name__ == "__main__":
    make_app().run(port=int(sys.argv[1]) if len(sys.argv) > 1 else 5051)
