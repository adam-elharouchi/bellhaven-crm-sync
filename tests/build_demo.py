"""Build a read-only copy of the review app as plain web pages, for GitHub Pages.

Uses the test data and the fake CRM only. It never contacts the real CRM and needs no token.
Usage: python tests/build_demo.py <output folder> [base path, such as /bellhaven-crm-sync]
"""
import json
import os
import re
import shutil
import sys
import tempfile
import threading
from pathlib import Path

from werkzeug.serving import make_server

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]
out, base = Path(sys.argv[1]), (sys.argv[2] if len(sys.argv) > 2 else "").rstrip("/")

import fake_crm  # noqa: E402

fake = fake_crm.make_app()
server = make_server("127.0.0.1", 0, fake)
threading.Thread(target=server.serve_forever, daemon=True).start()
# Set before config is imported, so a token in .env or the environment is never used here.
os.environ.update(CRM_BASE=f"http://127.0.0.1:{server.port}", CRM_TOKEN="demo", CRM_BROWSER="/crm", DEMO="1",
                  DB_PATH=str(Path(tempfile.mkdtemp()) / "demo.db"))

import app, apply, pipeline, scraper, store  # noqa: E402, E401

scraper.scrape = lambda: (json.loads((HERE / "fixtures/locations.json").read_text()), [])
pipeline.run()
db = store.connect()

# Two decisions, so the Decided tab has something to show
queue = app.queue(db)
wooster = next(p for p in queue if p["kind"] == "administrator" and p["location"]["name"] == "Bellhaven of Wooster")
po_box = next(p for p in queue if "PO box" in p["title"])
ok, message = apply.approve(db, wooster["key"])
assert ok, message
assert apply.reject(db, po_box["key"], "The PO box may be where invoices go. The website cannot confirm it.")

web, crm = app.app.test_client(), fake.test_client()


def save(path, response):
    assert response.status_code == 200, path
    html = re.sub(r'href="/\?p=(\w+)"', r'href="/p/\1/"', response.get_data(as_text=True))
    html = re.sub(r'href="(/(?:decided|locations|crm/\w+))"', r'href="\1/"', html)
    html = re.sub(r'(href|src|action)="/', rf'\1="{base}/', html)
    target = out / path / "index.html"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(html)


out.mkdir(parents=True, exist_ok=True)
shutil.copytree(HERE.parent / "static", out / "static", dirs_exist_ok=True)
save("", web.get("/"))
for tab in ("decided", "locations"):
    save(tab, web.get(f"/{tab}"))
for p in app.queue(db):
    save(f"p/{p['key']}", web.get(f"/?p={p['key']}"))
for i in fake.acc:
    save(f"crm/{i}", crm.get(f"/crm/{i}"))
print(f"{len(app.queue(db))} proposals written to {out}")
