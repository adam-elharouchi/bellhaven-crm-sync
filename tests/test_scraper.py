"""The real scraper against a copy of the website built from saved data. No network."""
import json
import sys
from html import escape
from pathlib import Path
from urllib.parse import urlsplit

import pytest
import requests

HERE = Path(__file__).parent
sys.path[:0] = [str(HERE.parent)]
import config, pipeline, scraper, store  # noqa: E402, E401

SITE = "https://analyst-assessment-production.up.railway.app"
LOCS = json.loads((HERE / "fixtures/locations.json").read_text())
FINDLAY = "/communities/bellhaven-meadows-of-findlay"
WOOSTER = "/communities/bellhaven-of-wooster"
NAV = '<header><a href="/">Home</a><a href="/communities">Our Communities</a></header>'


def directory_page(locs, page, pages, total):
    cards = "".join(f'<div class="card"><h3><a href="/communities/{l["slug"]}">{escape(l["name"])}</a></h3></div>' for l in locs)
    return f"{NAV}<h1>Our Communities</h1><p>Page {page} of {pages} · {total} communities listed</p>{cards}"


def detail_page(l):
    care = "".join(f'<span class="badge">{escape(c)}</span>' for c in l["care"])
    return (f'{NAV}<h1>{escape(l["name"])}</h1><dl class="detail">'
            f'<dt>Address</dt><dd>{escape(l["street"])}<br>{l["city"]}, {l["state"]} {l["zip"]}</dd>'
            f'<dt>Care Offerings</dt><dd>{care}</dd>'
            f'<dt>Administrator</dt><dd>{escape(l["administrator"])}</dd><dt>Phone</dt><dd>{l["phone"]}</dd></dl>')


@pytest.fixture
def site(monkeypatch):
    """Path to HTML, laid out like the live site: 34 in a 3 page directory, Findlay only on the home page.
    A test edits the dict to break something."""
    listed = [l for l in LOCS if l["slug"] not in FINDLAY]
    pages = {f"/communities?page={n + 1}": directory_page(listed[n * 12:n * 12 + 12], n + 1, 3, 34) for n in range(3)}
    pages |= {f"/communities/{l['slug']}": detail_page(l) for l in LOCS}
    pages["/"] = f'{NAV}<p>Today we proudly serve 35 communities.</p><a href="{FINDLAY}">Bellhaven Meadows of Findlay</a>'

    def get(self, url, **kw):
        u = urlsplit(url)
        path = u.path + (f"?{u.query}" if u.query else "")
        r = requests.Response()
        r.status_code, r.encoding, r.url = (200 if path in pages else 404), "utf-8", url
        r._content = pages.get(path, "").encode()
        return r
    monkeypatch.setattr(config, "SITE", SITE)
    monkeypatch.setattr(requests.Session, "get", get)
    return pages


def test_reads_every_location_and_every_field(site):
    locations, warnings = scraper.scrape()
    assert len(locations) == 35
    assert sorted(locations, key=lambda l: l["slug"]) == sorted(LOCS, key=lambda l: l["slug"])
    assert warnings == [f"{FINDLAY} is linked from the home page but missing from the directory"]


def test_a_location_with_several_care_offerings_keeps_them_all(site):
    findlay = next(l for l in scraper.scrape()[0] if l["slug"] in FINDLAY)
    assert findlay["care"] == ["Assisted Living", "Memory Support"]


def test_a_two_line_street_is_joined(site):
    site[WOOSTER] = site[WOOSTER].replace("2301 Cleveland Road", "2301 Cleveland Road<br>Suite 4")
    wooster = next(l for l in scraper.scrape()[0] if l["slug"] in WOOSTER)
    assert (wooster["street"], wooster["city"], wooster["zip"]) == ("2301 Cleveland Road Suite 4", "Wooster", "44691")


def test_a_missing_administrator_or_phone_is_blank_not_an_error(site):
    site[WOOSTER] = site[WOOSTER].split("<dt>Administrator")[0] + "</dl>"
    wooster = next(l for l in scraper.scrape()[0] if l["slug"] in WOOSTER)
    assert wooster["administrator"] == wooster["phone"] == ""


def test_a_location_listed_twice_is_read_once(site):
    site["/"] += f'<a href="{WOOSTER}">Wooster</a><a href="{FINDLAY}">Findlay again</a>'
    assert len(scraper.scrape()[0]) == 35


def test_a_directory_card_with_two_links_is_counted_once(site):
    site["/communities?page=1"] += f'<a href="{WOOSTER}">View details</a>'
    assert len(scraper.scrape()[0]) == 35


def test_home_page_count_that_disagrees_is_a_warning(site):
    site["/"] = site["/"].replace("35 communities", "36 communities")
    assert "Home page says 36 communities, found 35" in scraper.scrape()[1]


@pytest.mark.parametrize("old,new", [
    ("<h1>Bellhaven of Wooster</h1>", ""),
    ("<dt>Address</dt>", "<dt>Location</dt>"),
    ("Wooster, OH 44691", "Wooster, Ohio"),
    ("2301 Cleveland Road<br>", ""),
    ("<dt>Care Offerings</dt>", "<dt>Services</dt>"),
    ('class="badge"', 'class="tag"'),
], ids=["no name", "no address", "no zip", "no street", "no care offerings", "care layout changed"])
def test_an_unreadable_location_stops_the_scrape_and_names_the_page(site, old, new):
    assert old in site[WOOSTER]
    site[WOOSTER] = site[WOOSTER].replace(old, new)
    with pytest.raises(scraper.ScrapeError, match=WOOSTER):
        scraper.scrape()


def test_a_changed_directory_layout_stops_the_scrape(site):
    site["/communities?page=1"] = "<h1>Find a home</h1>"
    with pytest.raises(scraper.ScrapeError, match="layout may have changed"):
        scraper.scrape()


def test_a_directory_that_lists_fewer_than_it_claims_stops_the_scrape(site):
    site["/communities?page=2"] = site["/communities?page=2"].replace('href="/communities/', 'href="/homes/')
    with pytest.raises(scraper.ScrapeError, match="says 34 communities, collected 22"):
        scraper.scrape()


def test_a_missing_page_stops_the_scrape(site):
    del site[WOOSTER]
    with pytest.raises(requests.HTTPError):
        scraper.scrape()


def test_a_failed_scrape_leaves_the_queue_alone(site, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "t.db"))
    db = store.connect()
    store.sync(db, [dict(key="k", kind="rename", title="Waiting for a decision")])
    site["/communities?page=1"] = "<h1>Find a home</h1>"
    with pytest.raises(scraper.ScrapeError):
        pipeline.run()
    assert [r["status"] for r in db.execute("SELECT status FROM proposals")] == ["pending"]
    assert "ScrapeError" in store.last_run(db)["summary"]["error"] and not store.last_run(db)["ok"]
