"""Decide which CRM account each location is, and what (if anything) should change.

Pure functions: website rows + CRM rows in, proposals out. No network and no writes.
"""
import hashlib
import json
import re
from difflib import SequenceMatcher

import config

ABBR = {"street": "st", "avenue": "ave", "road": "rd", "drive": "dr", "lane": "ln", "boulevard": "blvd",
        "pike": "pk", "court": "ct", "place": "pl", "highway": "hwy", "parkway": "pkwy", "square": "sq",
        "north": "n", "south": "s", "east": "e", "west": "w", "northwest": "nw", "northeast": "ne",
        "southwest": "sw", "southeast": "se", "saint": "st"}


# ---------- normalising ----------
def words(text):
    return re.sub(r"[^a-z0-9 ]", " ", (text or "").lower().replace("&", " and ")).split()


def norm_street(text):
    return " ".join(ABBR.get(w, w) for w in words(text))


def norm_phone(text):
    return re.sub(r"\D", "", text or "")


def same_person(a, b):
    """Capitals, punctuation and spacing do not make a different person."""
    return words(a) == words(b)


def is_po_box(text):
    return norm_street(text).startswith(("po box", "p o box"))


def name_score(a, b):
    a, b = (" ".join(w for w in words(x) if w not in config.BRAND_WORDS) for x in (a, b))
    return SequenceMatcher(None, a, b).ratio() if a and b else 0.0


# ---------- comparing one location with one account ----------
def signals(loc, acc, contacts):
    admins = {c["name"].lower() for c in contacts.get(acc["account_id"], [])}
    return {
        "street": norm_street(loc["street"]) == norm_street(acc["billing_street"]),
        "city": loc["city"].lower() == (acc["billing_city"] or "").lower() and loc["state"] == acc["billing_state"],
        "zip": loc["zip"] == acc["billing_zip"],
        "phone": bool(norm_phone(loc["phone"])) and norm_phone(loc["phone"]) == norm_phone(acc["phone"]),
        "administrator": bool(loc["administrator"]) and loc["administrator"].lower() in admins,
        "name": round(name_score(loc["name"], acc["name"]), 2),
    }


def is_match(s, acc):
    """A name on its own is never enough. Same street, plus the same city or zip, is.
    Without the street we want the same city and two independent identifiers."""
    if s["street"] and (s["city"] or s["zip"]):
        return True
    same_name = s["name"] >= 0.9
    return s["city"] and is_po_box(acc["billing_street"]) and s["phone"] + s["administrator"] + same_name >= 2


def must_preserve(acc):
    """Billing SOP: revenue history AND outstanding AR means the parent must not change."""
    return (acc["lifetime_revenue"] or 0) > 0 and (acc["outstanding_ar"] or 0) > 0


def is_closed_out(acc):
    """Already resolved as a duplicate or handed over in a change of ownership."""
    return bool(acc["duplicate_of_account"] or acc["chow_current_account"])


# ---------- proposals ----------
def proposal(kind, title, why, *, account=None, loc=None, changes=None, create=None, note="",
             confidence="High", caution="", compare=(), identity=""):
    """`key` is what makes re-runs safe. It covers the decision itself (what, which record, target values)
    and leaves out dates, wording and evidence, so a decided item keeps its key."""
    target = {k: v[1] for k, v in (changes or {}).items()}
    basis = [kind, account["account_id"] if account else "", identity, sorted(target.items())]
    return dict(key=hashlib.sha256(json.dumps(basis).encode()).hexdigest()[:16], kind=kind, title=title, why=why,
                account_id=account["account_id"] if account else "", account_name=account["name"] if account else "",
                location=loc, changes=changes or {}, create=create, note=note, confidence=confidence,
                caution=caution, compare=list(compare))


def compare_row(loc, acc, contacts, role):
    return dict(role=role, account=acc, signals=signals(loc, acc, contacts) if loc else None,
                contacts=[f"{c['name']} ({c['title']})" for c in contacts.get(acc["account_id"], [])])


def new_account(loc, parent):
    return dict(name=loc["name"], parent_id=parent["account_id"], billing_street=loc["street"],
                billing_city=loc["city"], billing_state=loc["state"], billing_zip=loc["zip"],
                care_type=config.CARE_TYPES.get(loc["care"][0], loc["care"][0]), status="Active", phone=loc["phone"])


def place(loc):
    return norm_street(loc["street"]) + "|" + loc["zip"]


def choose_survivor(loc, accs, parent, contacts):
    """Which copy stays: already under the right parent, then free to move under the SOP, then history,
    then strongest evidence, then CRM id so the answer is the same every day."""
    def rank(a):
        s = signals(loc, a, contacts)
        return (a["parent_id"] == parent["account_id"], a["status"] == "Active", not must_preserve(a),
                a["lifetime_revenue"] or 0, s["phone"], s["administrator"],
                len(contacts.get(a["account_id"], [])), s["zip"],
                a["billing_street"].lower() == loc["street"].lower(), s["name"], a["account_id"])
    return max(accs, key=rank)


def analyse(locations, accounts, contact_rows, hold_removals=False):
    """Return (proposals, results, observations)."""
    contacts = {}
    for c in contact_rows:
        if c.get("is_active", True):
            contacts.setdefault(c["account_id"], []).append(c)
    parent = next((a for a in accounts if a["name"] == config.PARENT_NAME), None)
    if not parent:
        raise ValueError(f"{config.PARENT_NAME} not found in the CRM")
    pid = parent["account_id"]
    facilities = [a for a in accounts if "(Parent Account)" not in a["name"]]
    live = [a for a in facilities if not is_closed_out(a)]

    out, results, notes, used = [], [], [], set()
    for loc in locations:
        matched = [a for a in live if is_match(signals(loc, a, contacts), a)]
        n_before = len(out)
        if not matched:
            out.append(_missing(loc, facilities, parent, contacts))
            results.append(dict(location=loc, account=None, outcome="No CRM account"))
            continue
        used |= {a["account_id"] for a in matched}
        keep = choose_survivor(loc, matched, parent, contacts)
        rows = [compare_row(loc, keep, contacts, "Keep" if len(matched) > 1 else "Match")]
        rows += [compare_row(loc, a, contacts, "Other copy") for a in matched if a is not keep]

        for a in matched:
            if a is not keep:
                out.append(_duplicate(loc, a, keep, pid, rows, contacts))
        if keep["parent_id"] != pid and must_preserve(keep):
            out.append(proposal(
                "chow_create", f"New account for {loc['name']}, old one kept for billing",
                [f"The website lists this facility under Bellhaven. The CRM has it under {keep['parent_name'] or 'no parent'}.",
                 f"It has ${keep['lifetime_revenue']:,} lifetime revenue and ${keep['outstanding_ar']:,} outstanding AR, "
                 "so the billing SOP says its parent must not change.",
                 "Creates a new account under Bellhaven and sets chow_current_account on the old one. Nothing else on the old account is touched."],
                account=keep, loc=loc, create=new_account(loc, parent), compare=rows, identity=place(loc)))
        else:
            out += _fixes(loc, keep, parent, rows, contested=len(matched) > 1
                          and not any(a["parent_id"] == pid for a in matched))
        admin = _administrator(loc, keep, pid, rows, contacts)
        out += [admin] if admin else []
        results.append(dict(location=loc, account=keep,
                            outcome="Match, no change" if len(out) == n_before else "Match, changes proposed"))
        notes += _observe(loc, keep, contacts, admin_queued=bool(admin))

    gone = [a for a in live if a["parent_id"] == pid and a["account_id"] not in used and a["status"] == "Active"]
    if hold_removals and gone:
        notes.append(f"Held back {len(gone)} 'no longer on the website' findings because the scrape looks incomplete")
    else:
        out += [_gone(a, live, contacts) for a in gone]
    return out, results, notes


def _missing(loc, facilities, parent, contacts):
    """No match. Show the closest accounts so the reviewer can see why they were not used."""
    near = []
    for a in facilities:
        s = signals(loc, a, contacts)
        if s["name"] >= 0.75 or (s["city"] and s["name"] >= 0.5):
            near.append((s["city"], s["name"], a))
    near = [a for *_, a in sorted(near, key=lambda t: (t[0], t[1]), reverse=True)[:3]]
    same_city = [a for a in near if signals(loc, a, contacts)["city"]]
    why = ["On the Bellhaven website, and no CRM account shares its street address or two other identifiers."]
    if near:
        why.append("Similar names were checked and ruled out: " + ", ".join(
            f"{a['name']} ({a['billing_street']}, {a['billing_city']} {a['billing_state']})" for a in near) + ".")
    return proposal("create", f"Create {loc['name']}", why, loc=loc, create=new_account(loc, parent),
                    confidence="Medium" if same_city else "High",
                    caution=f"{same_city[0]['name']} is in the same city with a similar name, but its "
                            f"{_differs(loc, same_city[0], contacts)} do not match. Check it is not a move." if same_city else "",
                    compare=[compare_row(loc, a, contacts, "Ruled out") for a in near], identity=place(loc))


def _differs(loc, a, contacts):
    s = signals(loc, a, contacts)
    return ", ".join(k for k in ("street", "zip", "phone", "administrator") if not s[k])


def _duplicate(loc, a, keep, pid, rows, contacts):
    why = [f"Both accounts are at {loc['street']}, {loc['city']}, which the website lists once, as {loc['name']}.",
           f"Keeping {keep['name']} ({keep['account_id']}): " + _why_keep(loc, keep, pid, contacts)]
    if must_preserve(a):
        return proposal("chow_link", f"Link {a['name']} to the current account",
                        why + ["This copy has revenue and open AR, so it is linked and left as it is for billing."],
                        account=a, loc=loc, changes={"chow_current_account": ["", keep["account_id"]]}, compare=rows)
    moved = [c["name"] for c in contacts.get(a["account_id"], [])]
    title = (f"Second account for {a['name']} is a duplicate" if a["name"] == keep["name"]
             else f"{a['name']} is a duplicate of {keep['name']}")
    return proposal("duplicate", title, why, account=a, loc=loc,
                    changes={"duplicate_of_account": [a["duplicate_of_account"], keep["account_id"]],
                             "status": [a["status"], "Inactive"]},
                    note=f"Duplicate of {keep['name']} ({keep['account_id']}), same facility at {loc['street']}, {loc['city']}.",
                    caution=f"Contacts stay on this inactive copy: {', '.join(moved)}." if moved else "", compare=rows)


def _why_keep(loc, keep, pid, contacts):
    s = signals(loc, keep, contacts)
    if keep["parent_id"] == pid:
        extra = [t for k, t in (("phone", "its phone matches the website"),
                                ("administrator", "its administrator matches the website")) if s[k]]
        return " and ".join(["it is already under Bellhaven"] + extra) + "."
    return ("no copy is under Bellhaven and none has revenue, contacts or a matching phone, "
            "so this is a tie-break on exact street text, then name.")


def _fixes(loc, a, parent, rows, contested):
    out, pid = [], parent["account_id"]
    base = dict(account=a, loc=loc, compare=rows)
    if a["parent_id"] != pid:
        old = a["parent_name"] or "no parent"
        why = [f"The website lists this facility under Bellhaven. The CRM has it under {old}.",
               f"SOP check: ${a['lifetime_revenue'] or 0:,} lifetime revenue and ${a['outstanding_ar'] or 0:,} outstanding AR, "
               "so the existing account can be moved."]
        out.append(proposal("reparent", f"Move {a['name']} under Bellhaven", why,
                            changes={"parent_id": [a["parent_id"], pid]},
                            note=f"Parent changed from {old} to {parent['name']}, facility is on the Bellhaven website.",
                            confidence="Medium" if contested else "High",
                            caution="Several copies of this facility exist and none is an obvious keeper. "
                                    "Any one of them works as long as only one is kept." if contested else "", **base))
    if a["name"] != loc["name"]:
        cosmetic = name_score(a["name"], loc["name"]) >= 0.75 and "bellhaven" in a["name"].lower()
        out.append(proposal("rename", f"Rename {a['name']} to {loc['name']}",
                            ["Same facility by street address. " + ("Small wording difference, aligned to the website."
                             if cosmetic else "The CRM still has the name from before the rebrand.")],
                            changes={"name": [a["name"], loc["name"]]}, note=f"Formerly named {a['name']}.", **base))
    if is_po_box(a["billing_street"]):
        out.append(proposal("address", f"Replace the PO box on {a['name']} with its street address",
                            ["Matched on city plus phone, administrator or name (see the comparison). The CRM street is a PO box."],
                            changes={"billing_street": [a["billing_street"], loc["street"]]}, confidence="Low",
                            caution="This is a billing field and the PO box may be where invoices are meant to go. "
                                    "The website cannot tell us that.", **base))
    fixes = {}
    if not is_po_box(a["billing_street"]) and norm_street(a["billing_street"]) != norm_street(loc["street"]):
        fixes["billing_street"] = [a["billing_street"], loc["street"]]
    if (a["billing_city"] or "").lower() != loc["city"].lower():
        fixes["billing_city"] = [a["billing_city"], loc["city"]]
    if a["billing_zip"] != loc["zip"]:
        fixes["billing_zip"] = [a["billing_zip"], loc["zip"]]
    if fixes:
        out.append(proposal("address", f"Correct the address on {a['name']}",
                            ["Same facility, but " + " and ".join(
                                f"{k.removeprefix('billing_')} is {v[0]} in the CRM and {v[1]} on the website"
                                for k, v in fixes.items()) + "."], changes=fixes, **base))
    return out


def _gone(a, live, contacts):
    here = [b for b in live if b is not a and b["parent_id"] != a["parent_id"] and b["status"] == "Active"
            and norm_street(b["billing_street"]) == norm_street(a["billing_street"])
            and b["billing_zip"] == a["billing_zip"]]
    rows = [compare_row(None, a, contacts, "Under Bellhaven")] + [compare_row(None, b, contacts, "Same address") for b in here]
    if len(here) == 1:
        b = here[0]
        why = ["No longer on the Bellhaven website.",
               f"{b['name']} is active at the same address under {b['parent_name'] or 'no parent'}, "
               "so the facility appears to have changed hands."]
        if must_preserve(a):
            return proposal("chow_link", f"{a['name']} was sold, link it to {b['name']}",
                            why + [f"It has ${a['lifetime_revenue']:,} lifetime revenue and ${a['outstanding_ar']:,} outstanding AR, "
                                   "so the SOP keeps this account and its parent as they are.",
                                   "The account under the new owner already exists, so only chow_current_account is set and nothing is created."],
                            account=a, changes={"chow_current_account": ["", b["account_id"]]}, compare=rows)
        return proposal("duplicate", f"{a['name']} was replaced by {b['name']}", why, account=a,
                        changes={"duplicate_of_account": ["", b["account_id"]], "status": [a["status"], "Inactive"]},
                        note=f"No longer a Bellhaven facility. Current account is {b['name']} ({b['account_id']}).", compare=rows)
    return proposal("needs_review", f"{a['name']} is no longer on the website",
                    ["Under Bellhaven in the CRM, not on the Bellhaven website, and no single account at the same address under another parent explains it.",
                     "It may have been sold, closed or renamed. The website does not say which, so this flags it for a person "
                     "and leaves the parent in place."],
                    account=a, changes={"status": [a["status"], "Needs Review"]}, confidence="Medium",
                    note="Not on the Bellhaven website. Confirm whether it was sold or closed, and who owns it now.",
                    compare=rows)


def administrators(rows):
    """The active contacts on one account whose title is Administrator."""
    return [c for c in rows if c["title"] == "Administrator" and c.get("is_active", True)]


def _administrator(loc, a, pid, rows, contacts):
    """The website names a different administrator. None when there is nothing to fix.

    `old` holds every active Administrator with another name, so a half finished approval (new contact made,
    old one still active) is still proposed, under the same key, and can be retried."""
    people = contacts.get(a["account_id"], [])
    name = " ".join((loc["administrator"] or "").split())
    old = [c for c in administrators(people) if not same_person(c["name"], name)]
    if not name or not old:
        return None
    if a["parent_id"] != pid and must_preserve(a):
        return None  # the billing SOP leaves this account exactly as it is
    there = next((c for c in people if same_person(c["name"], name)), None)
    names = " and ".join(c["name"] for c in old)
    caution = ""
    if there and there["title"] != "Administrator":
        caution = (f"{there['name']} is already on this account as {there['title'] or 'a contact with no title'}. "
                   "Their title is not changed, so no active Administrator will be left. Update the title in the CRM.")
    p = proposal(
        "administrator", f"{name} replaces {names} at {loc['name']}",
        [f"The website lists {name} as administrator of this facility. The CRM has {names}.",
         f"{there['name']} is already an active contact here, so no new contact is created." if there else
         "The new contact gets a name and title only. The phone on the website is the facility's, not this person's.",
         f"{names} stays on the account as an inactive contact. Nobody is deleted or renamed."],
        account=a, loc=loc, compare=rows, caution=caution, identity=" ".join(words(name)))
    p["administrator"] = dict(name=name, parent_id=pid, existing_id=there["contact_id"] if there else "",
                              old=[dict(contact_id=c["contact_id"], name=c["name"]) for c in old],
                              others=[f"{c['name']} ({c['title']})" for c in people if c not in old and c is not there])
    return p


def _observe(loc, a, contacts, admin_queued=False):
    """Differences worth a look that this pipeline does not write."""
    out = []
    care = {config.CARE_TYPES.get(c, c) for c in loc["care"]}
    if a["care_type"] not in care:
        out.append(f"{loc['name']}: care type is {a['care_type']} in the CRM and {', '.join(sorted(care))} on the website")
    if norm_phone(a["phone"]) != norm_phone(loc["phone"]):
        out.append(f"{loc['name']}: phone is {a['phone']} in the CRM and {loc['phone']} on the website")
    admins = [c["name"] for c in contacts.get(a["account_id"], []) if c["title"] == "Administrator"]
    if admins and not admin_queued and not any(same_person(n, loc["administrator"]) for n in admins):
        out.append(f"{loc['name']}: administrator is {', '.join(admins)} in the CRM and {loc['administrator']} on the website")
    if a["status"] != "Active":
        out.append(f"{loc['name']}: on the website, but the CRM status is {a['status']}")
    return out
