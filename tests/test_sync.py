import copy
import json
import re
import sys
import threading
from pathlib import Path

import pytest
from markupsafe import escape
from werkzeug.serving import make_server

HERE = Path(__file__).parent
sys.path[:0] = [str(HERE.parent), str(HERE)]
import apply, config, fake_crm, matching, pipeline, scraper, store  # noqa: E402

LOCS = json.loads((HERE / "fixtures/locations.json").read_text())
ACCS = json.loads((HERE / "fixtures/accounts.json").read_text())
CONT = json.loads((HERE / "fixtures/contacts.json").read_text())
BELL = "0015QAPLGS3FVYEEEM"


@pytest.fixture
def env(tmp_path, monkeypatch):
    fake = fake_crm.make_app()
    server = make_server("127.0.0.1", 0, fake)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(config, "CRM_BASE", f"http://127.0.0.1:{server.port}")
    monkeypatch.setattr(config, "CRM_TOKEN", "test")
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "t.db"))
    monkeypatch.setattr(scraper, "scrape", lambda: (copy.deepcopy(LOCS), []))
    yield fake, store.connect()
    server.shutdown()


def pending(db):
    return [json.loads(r["payload"]) for r in db.execute("SELECT payload FROM proposals WHERE status='pending'")]


def by_title(db, text):
    return next(p for p in pending(db) if text in p["title"])


def test_running_never_writes(env):
    fake, db = env
    pipeline.run()
    assert len(pending(db)) == 35 and fake.writes == []


def test_second_run_adds_nothing(env):
    _, db = env
    pipeline.run()
    c = pipeline.run()["counts"]
    assert c["new"] == 0 and c["still_pending"] == 35


def test_rejected_stays_rejected(env):
    fake, db = env
    pipeline.run()
    apply.reject(db, by_title(db, "PO box")["key"], "billing address")
    c = pipeline.run()["counts"]
    assert c["new"] == 0 and c["already_decided"] == 1 and len(pending(db)) == 34 and fake.writes == []


def test_approve_all_gives_a_clean_crm_and_nothing_new(env):
    fake, db = env
    before, people = copy.deepcopy(fake.acc), copy.deepcopy(fake.contacts)
    pipeline.run()
    todo = pending(db)
    for p in todo:
        ok, msg = apply.approve(db, p["key"])
        assert ok, (p["title"], msg)
    s = pipeline.run()
    assert s["counts"]["new"] == 0 and not pending(db) and s["warnings"] == []
    assert all(r["outcome"] == "Match, no change" for r in s["results"])

    # Exactly one open Bellhaven account per website location
    open_ = [a for a in fake.acc.values() if a["parent_id"] == BELL and a["status"] == "Active"
             and not matching.is_closed_out(a)]
    assert sorted(a["name"] for a in open_) == sorted(l["name"] for l in LOCS)
    # SOP: accounts with revenue and AR keep their parent, and only the CHOW link changes on them
    for i, old in before.items():
        new = fake.acc[i]
        if matching.must_preserve(old):
            assert {k for k in old if old[k] != new[k]} <= {"chow_current_account"}
    assert sum(bool(a["chow_current_account"]) for a in fake.acc.values()) == 3
    # Nothing outside this operator was touched
    touched = {i for i in before if before[i] != fake.acc[i]}
    assert touched <= {p["account_id"] for p in todo}
    assert len(fake.acc) - len(before) == 6
    # Contacts: four people added, four switched off, nothing else about anyone changed
    assert len(fake.contacts) - len(people) == 4
    changed = [i for i in people if people[i] != fake.contacts[i]]
    assert len(changed) == 4
    assert all(fake.contacts[i] == people[i] | {"is_active": False} and people[i]["title"] == "Administrator" for i in changed)


def test_double_approve_writes_once(env):
    fake, db = env
    pipeline.run()
    k = by_title(db, "Create Bellhaven of Batavia")["key"]
    assert apply.approve(db, k)[0] and not apply.approve(db, k)[0]
    assert len(fake.writes) == 1


def test_sop_is_rechecked_at_approval(env):
    fake, db = env
    pipeline.run()
    p = by_title(db, "Move Bellhaven Crossings of Lima")
    fake.acc[p["account_id"]]["outstanding_ar"] = 500
    ok, msg = apply.approve(db, p["key"])
    assert not ok and "SOP" in msg and fake.writes == []


def test_stale_proposal_is_refused(env):
    fake, db = env
    pipeline.run()
    p = by_title(db, "Rename Sunny Acres")
    fake.acc[p["account_id"]]["name"] = "Edited by a rep"
    assert not apply.approve(db, p["key"])[0] and fake.writes == []


def test_half_finished_chow_can_be_retried(env, monkeypatch):
    fake, db = env
    pipeline.run()
    k = by_title(db, "New account for Bellhaven of Tiffin")["key"]
    real = apply.CRM.update
    monkeypatch.setattr(apply.CRM, "update", lambda *a: (_ for _ in ()).throw(RuntimeError("network")))
    assert not apply.approve(db, k)[0]
    monkeypatch.setattr(apply.CRM, "update", real)
    assert apply.approve(db, k)[0]
    assert [w[0] for w in fake.writes] == ["POST", "PATCH"]


def test_broken_scrape_does_not_flag_removals(env, monkeypatch):
    _, db = env
    pipeline.run()
    monkeypatch.setattr(scraper, "scrape", lambda: (LOCS[:10], []))
    for _ in range(2):  # the bad run must not become the new baseline
        pipeline.run()
        assert not [p for p in pending(db) if p["kind"] in ("needs_review", "chow_link")]


@pytest.mark.parametrize("site,wrong", [("Amberly Manor", "0015D74ZLRY810RGY5"),
                                        ("Bellhaven at Union Square", "001GNU41AVXZRLLJ9P"),
                                        ("Bellhaven of Maplewood", "0019M1Z45PGV2DJ971")])
def test_lookalikes_are_not_matched(site, wrong):
    loc, acc = next(l for l in LOCS if l["name"] == site), next(a for a in ACCS if a["account_id"] == wrong)
    assert not matching.is_match(matching.signals(loc, acc, {}), acc)


# ---------- administrators ----------
def admins(db):
    return [p for p in pending(db) if p["kind"] == "administrator"]


def wooster(db):
    return next(p for p in admins(db) if p["location"]["name"] == "Bellhaven of Wooster")


def on(fake, p):
    return {c["name"]: c for c in fake.contacts.values() if c["account_id"] == p["account_id"]}


def test_administrators_are_exactly_the_four_expected(env):
    _, db = env
    pipeline.run()
    assert {(p["location"]["name"], p["administrator"]["old"][0]["name"], p["administrator"]["name"]) for p in admins(db)} == {
        ("Bellhaven of Wooster", "Ray Amato", "Lorna Sorensen"),
        ("Bellhaven of Saline", "Carla Castellano", "Dale Green"),
        ("Bellhaven at Sycamore Ridge", "Sofia Castellano", "Tom Bloom"),
        ("Bellhaven Crossings of Lima", "Nadia Sandoval", "Tricia Fitch")}


def test_administrator_approve_adds_one_and_switches_one_off(env):
    fake, db = env
    pipeline.run()
    p = wooster(db)
    before = copy.deepcopy(on(fake, p))
    ok, msg = apply.approve(db, p["key"])
    after = on(fake, p)
    assert ok, msg
    new = after["Lorna Sorensen"]
    assert (new["title"], new["email"], new["phone"], new["is_active"]) == ("Administrator", "", "", True)
    assert after["Ray Amato"] == before["Ray Amato"] | {"is_active": False}
    assert after["Marie Castellano"] == before["Marie Castellano"]
    assert [w[0] for w in fake.writes] == ["POST contact", "PATCH contact"]
    c = pipeline.run()["counts"]
    assert c["new"] == 0 and len(admins(db)) == 3


def test_administrator_reject_writes_nothing_and_stays_rejected(env):
    fake, db = env
    pipeline.run()
    apply.reject(db, wooster(db)["key"], "checking with the facility")
    c = pipeline.run()["counts"]
    assert c["new"] == 0 and len(admins(db)) == 3 and fake.writes == []


@pytest.mark.parametrize("edit", [
    lambda f, c: c.update(name="Someone Else"),
    lambda f, c: c.update(title="Executive Director"),
    lambda f, c: c.update(is_active=False),
    lambda f, c: c.update(account_id=BELL),
    lambda f, c: f.contacts.update(x=c | {"contact_id": "x", "name": "Third Person"}),
], ids=["renamed", "retitled", "already inactive", "moved", "second administrator"])
def test_administrator_changed_since_proposed_is_refused(env, edit):
    fake, db = env
    pipeline.run()
    p = wooster(db)
    edit(fake, on(fake, p)["Ray Amato"])
    assert not apply.approve(db, p["key"])[0] and fake.writes == []


@pytest.mark.parametrize("rerun_first", [False, True])
def test_half_finished_administrator_can_be_retried(env, monkeypatch, rerun_first):
    fake, db = env
    pipeline.run()
    p, real = wooster(db), apply.CRM.update_contact
    monkeypatch.setattr(apply.CRM, "update_contact", lambda *a: (_ for _ in ()).throw(RuntimeError("network")))
    assert not apply.approve(db, p["key"])[0]
    stored = db.execute("SELECT created_id FROM proposals WHERE key=?", (p["key"],)).fetchone()["created_id"]
    assert stored == on(fake, p)["Lorna Sorensen"]["contact_id"]  # kept before anything else could fail
    monkeypatch.setattr(apply.CRM, "update_contact", real)
    if rerun_first:  # the daily job runs between the failure and the retry
        assert pipeline.run()["counts"]["new"] == 0
    assert apply.approve(db, p["key"])[0]
    assert [w[0] for w in fake.writes] == ["POST contact", "PATCH contact"]
    assert not on(fake, p)["Ray Amato"]["is_active"] and on(fake, p)["Lorna Sorensen"]["is_active"]


def test_create_that_landed_but_never_answered_is_not_repeated(env, monkeypatch):
    fake, db = env
    pipeline.run()
    p, real = wooster(db), apply.CRM.create_contact

    def lost(self, fields):
        real(self, fields)
        raise RuntimeError("timed out")
    monkeypatch.setattr(apply.CRM, "create_contact", lost)
    assert not apply.approve(db, p["key"])[0]
    monkeypatch.setattr(apply.CRM, "create_contact", real)
    assert apply.approve(db, p["key"])[0]
    assert [w[0] for w in fake.writes] == ["POST contact", "PATCH contact"]


def test_a_write_the_crm_ignores_is_reported(env, monkeypatch):
    fake, db = env
    pipeline.run()
    p = wooster(db)
    real = apply.CRM._call
    monkeypatch.setattr(apply.CRM, "_call", lambda self, m, path, **kw: {} if m == "PATCH" else real(self, m, path, **kw))
    ok, msg = apply.approve(db, p["key"])
    assert not ok and "reads back differently" in msg


def analyse_wooster(people, admin="Lorna Sorensen", **account):
    loc = next(l for l in LOCS if l["name"] == "Bellhaven of Wooster") | {"administrator": admin}
    accs = [a | account if a["name"] == "Bellhaven of Wooster" else a for a in copy.deepcopy(ACCS)]
    i = next(a["account_id"] for a in accs if a["name"] == "Bellhaven of Wooster")
    rows = [dict(contact_id=str(n), account_id=i, name=name, title=title, is_active=active)
            for n, (name, title, active) in enumerate(people)]
    return [p for p in matching.analyse([loc], accs, rows)[0] if p["kind"] == "administrator"]


def test_administrator_scope():
    ray = ("Ray Amato", "Administrator", True)
    assert analyse_wooster([ray])
    assert not analyse_wooster([])                                            # no administrator contact
    assert not analyse_wooster([("Ray Amato", "Administrator", False)])       # only an inactive one
    assert not analyse_wooster([("Ray Amato", "Director of Nursing", True)])  # only another title
    assert not analyse_wooster([("lorna  SORENSEN", "Administrator", True)])  # same person, typed differently
    assert not analyse_wooster([ray], admin="")                               # the website names nobody
    # The billing SOP leaves this account exactly as it is
    assert not analyse_wooster([ray], parent_id="other", lifetime_revenue=1, outstanding_ar=1)


def test_administrator_already_a_contact_is_not_created_again():
    p, = analyse_wooster([("Ray Amato", "Administrator", True), ("Lorna Sorensen", "Director of Nursing", True)])
    assert p["administrator"]["existing_id"] == "1" and "Director of Nursing" in p["caution"]


def test_administrator_key_ignores_who_is_being_replaced():
    a, = analyse_wooster([("Ray Amato", "Administrator", True)])
    b, = analyse_wooster([("Ray Amato", "Administrator", True), ("Lorna Sorensen", "Administrator", True)])
    c, = analyse_wooster([("Someone Else", "Administrator", True)])
    assert a["key"] == b["key"] == c["key"]


# ---------- review app ----------
def test_every_proposal_page_shows_old_new_and_evidence(env):
    import app
    fake, db = env
    pipeline.run()
    web = app.app.test_client()
    for p in pending(db):
        html = web.get(f"/?p={p['key']}").get_data(as_text=True)
        assert f'action="/approve/{p["key"]}"' in html and "What changes" in html and "Evidence" in html
    html = web.get(f"/?p={wooster(db)['key']}").get_data(as_text=True)
    assert "Ray Amato, inactive" in html and "Lorna Sorensen, active" in html and "bellhaven-of-wooster" in html
    assert fake.writes == []  # looking never writes


def test_approving_in_the_app_moves_to_the_next_item(env):
    import app
    fake, db = env
    pipeline.run()
    web, order = app.app.test_client(), [p["key"] for p in app.queue(db)]
    r = web.post(f"/approve/{order[0]}")
    assert r.location.endswith(f"p={order[1]}")
    fake.acc[next(p for p in pending(db) if p["key"] == order[3])["account_id"]]["parent_id"] = "moved"
    r = web.post(f"/approve/{order[3]}")  # a refused write stays on the same item and says why
    assert r.location.endswith(f"p={order[3]}")
    assert "The last attempt failed" in web.get(r.location).get_data(as_text=True)
    assert web.get("/decided").status_code == web.get("/locations").status_code == 200


def test_every_account_link_opens_a_readable_page():
    fake = fake_crm.make_app()
    web = fake.test_client()
    for i, account in fake.acc.items():
        r = web.get(f"/crm/{i}")
        assert r.status_code == 200 and f"<h1>{escape(account['name'])}</h1>" in r.text
        assert all(link in fake.acc for link in re.findall(r'href="/crm/([^"]+)"', r.text))
    assert web.get("/crm/nope").status_code == 404
