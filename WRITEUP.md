# Writeup

## Result

The website has 35 locations and the CRM had 121 accounts. 10 locations already matched with nothing to fix. The first run queued 35 proposals. 34 were approved and 1 was rejected, the Ashtabula PO box.

The changes are in the CRM copy. I compared every account and contact before and after.

- The 35 website locations match 35 active Bellhaven accounts by name.
- The three accounts covered by the billing SOP kept their parent. Only `chow_current_account` changed on them.
- 6 accounts were created, 24 were updated and none were lost.
- 4 administrators were added and 4 were set to inactive. No other contact changed.
- Running the pipeline again found 0 new proposals.

| Finding | Count | What approving does |
|---|---|---|
| Changed owner, has revenue and open AR | 2 | New account under Bellhaven, `chow_current_account` set on the old one (Tiffin, Marietta) |
| Sold by Bellhaven, new owner's account exists | 1 | `chow_current_account` set on the Bellhaven account (Sandusky to Millstone) |
| Wrong or missing parent, free to move | 4 | Existing account moved under Bellhaven (Lima, Zanesville, Findlay, Kettering) |
| No CRM account | 4 | New account (Batavia, Union Square, Carlisle, Amberly Manor in Hudson) |
| Duplicate accounts | 7 | Marked Inactive with `duplicate_of_account` set |
| No longer on the website, new owner unknown | 2 | Status set to Needs Review (Alliance, Coldwater) |
| New administrator on the website | 4 | New contact added, old one set to inactive (Wooster, Saline, Sycamore Ridge, Lima) |
| Address | 2 | Portsmouth zip, Ashtabula PO box |
| Outdated name | 9 | Renamed to match the website, old name kept in the note |

## How matching works

A name alone is never enough for a match. An account matches when the street is the same after normalizing abbreviations (Northwest and NW, Pike and Pk) and the city or zip also agrees. If the CRM only has a PO box, it needs the same city plus two of phone, administrator and name.

This is why Riverbend Manor matches Bellhaven of Chagrin Falls with a completely different name, and why Amberly Manor in Colorado Springs does not match Amberly Manor in Hudson, Ohio. I used rules and no LLM because each match can then be explained in one line to the reviewer.

## Judgment calls

- **Findlay** is on the home page but missing from the directory. The scraper reads both. That makes 35, the number the home page claims.
- **Sandusky** has $130,000 revenue and $5,200 open AR, and Millstone already has an active account at the same address. A new account would be a duplicate, so the old one is linked to the existing Millstone account and nothing else on it changes.
- **Alliance and Coldwater** are off the website with no sign of who owns them now. Being absent from a website does not prove a sale, so they are flagged for a person and keep their parent.
- **Kettering** has three accounts, none under Bellhaven, with no revenue, contacts or matching phone on any of them. Keeping the Harborview copy is a tie-break on exact street text, and the app shows it as medium confidence.
- **Other duplicates** keep the copy already under Bellhaven. For the two Owosso accounts, the one kept has the phone and administrator shown on the website.
- **Union Square** has a similar name in the same city under Juniper Point. The street, phone and administrator are all different, so it is treated as a separate facility.
- **Ashtabula** has a PO box as its billing street. It may be where invoices are meant to go and the website cannot confirm that, so I leave it as it is.
- **Administrators** are only updated where the CRM already has an active contact titled Administrator with a different name. The old contact is set to inactive and never deleted or renamed. The new contact has no email or phone, because the website only gives the facility's number.
- **Phone and care type differences** are listed in the app and not written. 17 facilities have a different phone and I cannot tell which number is right.

## Safety

- The daily job only reads the CRM. The Approve button is the only path to a write.
- At approval the app reads the account again. If the value changed since the proposal, or if revenue and AR now trigger the SOP, it refuses.
- Every write is read back and compared.
- A create stores the new id right away, so a retry after a failed step does not create a second account or contact.
- For an administrator, the app reads the contacts again and refuses if the old one was renamed, moved or switched off, or if another administrator was added. The new contact is created before the old one is switched off, so a failure in between never leaves a facility with nobody.
- If the scrape returns over 20% fewer locations than the last good run, nothing is flagged as removed.

## Review app

The queue is on the left and one decision is on the right. Each one leads with the one thing that changes, the main reason and the two buttons. The full evidence opens on request and puts the website beside every CRM account involved. Risky items carry a short warning above the buttons. Deciding one opens the next.

## Re-runs

Each proposal has a key made from the action, the account and the target values. A decided key is never queued again. If someone undoes an approved change in the CRM, the next run shows a warning and does not ask again. A pending proposal that no longer applies is retired.

Cron runs it daily at 6:17 AM (`schedule/crontab.txt`). I chose cron over GitHub Actions because the decision history is a local SQLite file, and an Actions runner starts empty each day.

GitHub Actions does run the tests on every push and publish a read-only demo on test data. The real app is not hosted, because a public Approve button would let anyone write to the CRM.

## Limits

- The website says who operates a facility, not who legally owns it.
- Contacts on duplicate accounts stay there. This affects one person, Tricia Lindqvist at Owosso.
- The cron job only runs while the machine is on. In production I would put the database and the job on a server.

## What I would build next

- A phone number check. 17 facilities differ, and a person needs to confirm which number is right.
- Ownership alerts, so a sales rep hears when the parent of one of their accounts changes.
- More operators. The parent name and care types are already in `config.py`. Each new website needs its own scraper.
- A shared database and sign-in, so several reviewers can work and each decision records who made it.

## How I used AI

I built this with Claude. I set the rules, the limits and the expected results, and it wrote the code. It was not allowed to write to the real CRM while building. I had the first review screen simplified because it was too crowded.

Claude also entered the 35 decisions in the review app on my instruction. It approved Wooster first and read it back from the CRM before doing the rest.

The 47 tests run the full approve, reject and re-run cycle on a local copy of the CRM, including the SOP cases. To check the administrator tests, I had Claude remove nine of its rules and safeguards one at a time. The tests missed two, so I had tests added, and now all nine are caught.

The scraper tests run the real scraper on a copy of the website, including pages that are missing or have changed layout. I had 13 parts of the scraper broken the same way. One was missed, so a test was added, and now all 13 are caught.
