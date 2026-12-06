# Open Illinois

Open Illinois shows votes, members and bills of the Illinois General Assembly, built like Open Congress.
Each floor roll call gets its own page with a color-coded box for every House or Senate district. Hover a box to see the member, party and vote.
Member pages show missed votes, votes against party, the Maverick score, sponsored and cosponsored bills, and the members who vote most alike.
The site also has a Bills tab, Rep. You, Compare and Data pages.

Data comes from [Open States](https://openstates.org) (Plural Policy), which collects it from [ilga.gov](https://www.ilga.gov). It is a static site for GitHub Pages. A GitHub Actions workflow refreshes the data every 6 hours.

## Setup

The whole site is fewer than 100 files, so it fits in one GitHub web upload. In the repository, choose **Add file → Upload files** and drag in everything from this folder, including the `data`, `.github` and `tests` folders. On a Mac, `.github` is hidden in Finder; press Cmd+Shift+. to show it. If it doesn't upload, choose **Add file → Create new file**, type `.github/workflows/update.yml` as the name, and paste in the file's contents.


1. Create a new GitHub repository (for example `OpenIllinois`) and upload these files. If you use a different name, change `Site.REPO` near the top of `site.js`.
2. Get a free Open States API key: sign in at https://open.pluralpolicy.com/accounts/profile/ and copy the key.
3. In the repository, go to **Settings → Secrets and variables → Actions → New repository secret**. Name it `OPENSTATES_API_KEY` and paste the key.
4. Go to **Settings → Pages**. Set the source to **Deploy from a branch**, branch `main`, folder `/ (root)`.
5. Go to **Actions → Update data → Run workflow** once to confirm everything works.

**The 104th General Assembly is already loaded.** The `data/` folder in this package was built from the Open States bulk file for the 104th (made Dec. 5, 2026): 13,249 bills and resolutions, 3,100 floor roll calls, and every voter and sponsor matched to a legislator. Scheduled runs only ask the API for bills that changed since that file was made, which takes a few requests each time.

**Synopses** come from the bill status files on ilga.gov, one file per bill. Each run reads up to 3,000, so the first pass through the 104th's 13,249 bills takes about a day of scheduled runs. To do it all at once, run the workflow by hand with `syn_budget` set to `15000` and `max_minutes` set to `330`. After that, a bill's synopses are read again only when it has a new action. The Data page shows how many are left.

**Hearings and witness slips** are read from ilga.gov's hearing pages, up to 600 pages per run (committee lists are re-read every 6 hours), so the first pass through the 104th takes a few days of scheduled runs (or one long manual run with `hear_budget` set to `30000` and `max_minutes` set to `330`). After that, only upcoming and recent hearings are read again.

If the log shows `rate limited (429)`, lower `REQ_BUDGET` in `.github/workflows/update.yml` or run the workflow less often.

## Files

| File | What it does |
|---|---|
| `update.py` | Collects changes from the Open States API and legislators from openstates/people, then rebuilds every file under `data/`. Needs PyYAML (`pip install pyyaml`). |
| `import_bulk.py` | Loads an Open States bulk session ZIP for a General Assembly's first download. It skips the full bill text in the file. |
| `.github/workflows/update.yml` | Runs `update.py` every 6 hours and commits the data. |
| `site.js`, `site.css` | Shared code and styles, including the navigation, tally bars, pager, rankings, charts and Rep. You. |
| `index.html` | Front page: the latest House and Senate votes, counts, and recent bill activity. |
| `votes.html`, `vote.html` | Vote lists and individual vote pages with the district map. |
| `members.html`, `member.html` | Member rankings and individual member pages. |
| `bills.html`, `bill.html` | Bill lists by type and status, and individual bill pages with sponsors, floor votes and actions. |
| `hearings.py`, `hearings.html`, `hearing.html` | Committee hearings and witness slips read from the hearing pages on ilga.gov, with witnesses matched to registered lobbyists. |
| `lobbying.py`, `lobbyists.html`, `lobby.html` | The Lobbyists tab: registrations from the Illinois Secretary of State on data.illinois.gov, refreshed once a day by `update.py`. |
| `relationships.html` | Voting map and "compare two members", from the vote matrix (in the Members menu). |
| `you.html`, `compare.html`, `data.html` | The Rep. You, Compare and Data pages. |
| `tests/make_mock.py` | Makes fake Open States data so you can test without an API key. |

## Adding an earlier General Assembly

1. Add an entry to `ASSEMBLIES` at the top of `update.py`, for example:

   ```python
   103: {"session": "103rd", "start": "2023-01-11", "end": "2025-01-08", "years": "2023\u20132025"},
   ```
2. Download that session's JSON ZIP from https://open.pluralpolicy.com/data/session-json/.
3. On your computer, in the repository folder, run `pip install pyyaml` and then `python import_bulk.py IL_103rd_json_XXXX.zip`. It takes under a minute.
4. Commit the `data/` folder. Don't commit the ZIP.

The menus and the Compare charts pick up the new General Assembly on their own.

When the 105th begins in January 2027, add `105` the same way. You can import its bulk file once one exists, or let the scheduled runs download it through the API over a couple of days. Run the workflow with `gas` set to `104` once or twice more to catch the 104th's final actions.

## Testing without an API key

```
python tests/make_mock.py /tmp/mock
OS_MOCK_DIR=/tmp/mock PEOPLE_DIR=/tmp/mock/people REQ_BUDGET=1000 python update.py
python -m http.server
```

Open http://localhost:8000. Delete the `data/` folder before you commit, because the test data is invented.

## Notes on the data

- Only floor votes of the full chamber are used. Committee votes are skipped.
- Synopses come from `https://www.ilga.gov/ftp/legislation/<GA>/BillStatus/XML/`. Fiscal, judicial and other notes in those files are skipped.
- The district maps arrange districts in number order. They are not drawn to geography.
- The bulk file lists voters by name only ("Mussman", "Turner, D."). The script matches each name to a legislator who held a seat in that chamber on the day of the vote. It uses the name spellings listed in each person's openstates/people file. Any voter it can't match is listed on the vote page as "not matched". For the 104th, every voter and sponsor matched.
- When a legislator leaves and someone is appointed, each vote is shown under the person who held the seat that day. Someone who moved from the House to the Senate appears in both member lists.
