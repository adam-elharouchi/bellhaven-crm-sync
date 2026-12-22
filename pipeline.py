"""Daily job: scrape, read the CRM, match, queue proposals. Never writes to the CRM."""
import sys

import config
import matching
import scraper
import store
from crm import CRM


def run():
    db = store.connect()
    try:
        locations, warnings = scraper.scrape()
        crm = CRM()
        accounts, contacts = crm.accounts(), crm.contacts()
        last = store.last_run(db, ok_only=True)
        hold = bool(last) and len(locations) < last["summary"]["locations"] * (1 - config.MAX_DROP)
        proposals, results, notes = matching.analyse(locations, accounts, contacts, hold)
        if hold:
            warnings.append(f"Only {len(locations)} locations, last good run had {last['summary']['locations']}")
        counts, drift = store.sync(db, proposals)
        summary = dict(locations=len(locations), accounts=len(accounts), counts=counts, warnings=warnings + drift,
                       notes=notes, results=[dict(name=r["location"]["name"], city=r["location"]["city"],
                                                  state=r["location"]["state"], outcome=r["outcome"],
                                                  account_id=(r["account"] or {}).get("account_id", ""),
                                                  account_name=(r["account"] or {}).get("name", ""))
                                             for r in results])
        # A held run is not a baseline, otherwise a broken site would become the new normal tomorrow.
        store.log_run(db, not hold, summary)
        return summary
    except Exception as e:
        store.log_run(db, False, {"error": f"{type(e).__name__}: {e}"})
        raise
    finally:
        db.close()


if __name__ == "__main__":
    try:
        s = run()
    except Exception as e:
        sys.exit(f"{store.now()} FAILED {type(e).__name__}: {e}")
    print(store.now(), f"{s['locations']} locations, {s['accounts']} accounts", s["counts"])
    for w in s["warnings"]:
        print("  warning:", w)
