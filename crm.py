"""Thin CRM client. Writes are read back and checked, so a silently ignored field is an error."""
import requests

import config


class CRMError(RuntimeError):
    pass


class CRM:
    def __init__(self):
        if not config.CRM_TOKEN:
            raise CRMError("CRM_TOKEN is not set. Copy .env.example to .env and add it.")
        self.s = requests.Session()
        self.s.headers["Authorization"] = f"Bearer {config.CRM_TOKEN}"

    def _call(self, method, path, **kw):
        try:
            r = self.s.request(method, config.CRM_BASE + path, timeout=30, **kw)
        except requests.RequestException as e:
            raise CRMError(f"{method} {path}: {e}")
        if not r.ok:
            raise CRMError(f"{method} {path} returned {r.status_code}: {r.text[:300]}")
        return r.json()

    def _all(self, path, **filters):
        rows, page = [], 1
        while True:
            d = self._call("GET", path, params={"page": page, "page_size": 50, **filters})
            rows += d["data"]
            if len(rows) >= d["total"]:
                return rows
            if not d["data"]:
                raise CRMError(f"{path} stopped at {len(rows)} of {d['total']} rows")
            page += 1

    def accounts(self):
        return self._all("/accounts")

    def contacts(self, account_id=""):
        """Every contact, or one account's. Filtered here too, in case the API ignores the filter."""
        rows = self._all("/contacts", account_id=account_id) if account_id else self._all("/contacts")
        return [c for c in rows if not account_id or c["account_id"] == account_id]

    def get(self, account_id):
        d = self._call("GET", f"/accounts/{account_id}")
        return d.get("data", d)

    def _verify(self, account_id, sent):
        live = self.get(account_id)
        bad = {k: live.get(k) for k, v in sent.items() if (live.get(k) or "") != (v or "")}
        if bad:
            raise CRMError(f"{account_id} was written but reads back differently: {bad}")
        return live

    def update(self, account_id, fields):
        self._call("PATCH", f"/accounts/{account_id}", json=fields)
        return self._verify(account_id, fields)

    def create(self, fields):
        """Returns the new id. The caller stores it before anything else can fail."""
        d = self._call("POST", "/accounts", json=fields)
        d = d.get("data", d)
        if not d.get("account_id"):
            raise CRMError(f"Create returned no account_id: {d}")
        return d["account_id"]

    def get_contact(self, contact_id):
        d = self._call("GET", f"/contacts/{contact_id}")
        return d.get("data", d)

    def verify_contact(self, contact_id, sent):
        live = self.get_contact(contact_id)
        bad = {k: live.get(k) for k, v in sent.items() if (live.get(k) or "") != (v or "")}
        if bad:
            raise CRMError(f"Contact {contact_id} was written but reads back differently: {bad}")
        return live

    def update_contact(self, contact_id, fields):
        self._call("PATCH", f"/contacts/{contact_id}", json=fields)
        return self.verify_contact(contact_id, fields)

    def create_contact(self, fields):
        """Returns the new id. The caller stores it before anything else can fail."""
        d = self._call("POST", "/contacts", json=fields)
        d = d.get("data", d)
        if not d.get("contact_id"):
            raise CRMError(f"Create returned no contact_id: {d}")
        return d["contact_id"]
