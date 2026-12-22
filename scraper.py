"""Pull every location from the operator's website."""
import re
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

import config


class ScrapeError(RuntimeError):
    """The site did not look the way we expect. Stop instead of guessing."""


def _page(session, path):
    r = session.get(urljoin(config.SITE, path), timeout=30)
    r.raise_for_status()
    return BeautifulSoup(r.text, "html.parser")


def _links(soup):
    return [a["href"] for a in soup.select('a[href^="/communities/"]')]


def parse_location(soup, path):
    fields = {dt.get_text(strip=True): dt.find_next_sibling("dd") for dt in soup.select("dl.detail dt")}
    try:
        name = soup.h1.get_text(" ", strip=True)
        lines = list(fields["Address"].stripped_strings)
        city, state, zip_ = re.fullmatch(r"(.+), ([A-Z]{2}) (\d{5})", lines[-1]).groups()
        street = " ".join(lines[:-1])
        care = [b.get_text(strip=True) for b in fields["Care Offerings"].select(".badge")]
        if not (street and care):
            raise ValueError("empty street or care offerings")
    except (AttributeError, KeyError, IndexError, ValueError) as e:
        raise ScrapeError(f"Could not read {path}: {e}")
    text = lambda k: fields[k].get_text(strip=True) if k in fields else ""
    return dict(slug=path.rsplit("/", 1)[-1], name=name, street=street, city=city, state=state, zip=zip_,
                care=care, administrator=text("Administrator"), phone=text("Phone"),
                url=urljoin(config.SITE, path))


def scrape():
    """Return (locations, warnings)."""
    s = requests.Session()
    warnings, paths, page = [], [], 1
    while True:
        soup = _page(s, f"/communities?page={page}")
        head = re.search(r"Page (\d+) of (\d+)\D+(\d+) communities", soup.get_text(" ", strip=True))
        if not head:
            raise ScrapeError("Directory header not found, the page layout may have changed")
        paths += _links(soup)
        if page >= int(head[2]):
            break
        page += 1
    paths = list(dict.fromkeys(paths))
    if len(paths) != int(head[3]):
        raise ScrapeError(f"Directory says {head[3]} communities, collected {len(paths)}")

    # New communities can be announced on the home page before they reach the directory.
    home = _page(s, "/")
    for p in dict.fromkeys(_links(home)):
        if p not in paths:
            paths.append(p)
            warnings.append(f"{p} is linked from the home page but missing from the directory")
    claimed = re.search(r"serve (\d+) communities", home.get_text(" ", strip=True))
    if claimed and int(claimed[1]) != len(paths):
        warnings.append(f"Home page says {claimed[1]} communities, found {len(paths)}")

    return [parse_location(_page(s, p), p) for p in paths], warnings


if __name__ == "__main__":
    locs, warns = scrape()
    for l in locs:
        print(f"{l['name']} | {l['street']}, {l['city']}, {l['state']} {l['zip']} | {', '.join(l['care'])}")
    print(len(locs), "locations", *warns, sep="\n")
