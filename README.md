# Open Illinois

Open Illinois shows votes, members and bills of the Illinois General Assembly, built like Open Congress.
Each floor roll call gets its own page with a color-coded box for every House or Senate district. Hover a box to see the member, party and vote.
Member pages show missed votes (excused absences are counted separately), votes against party, the Maverick score, sponsored and cosponsored bills, and the members who vote most alike.
The site also has a Bills tab, Rep. You, Compare and Data pages.

Bills, actions, sponsors, synopses and floor roll calls come directly from [ilga.gov](https://www.ilga.gov): each bill's status file, and the official roll call PDF for every floor vote. The list of legislators comes from the [Open States legislator files](https://github.com/openstates/people). It is a static site for GitHub Pages. A GitHub Actions workflow refreshes the data every 4 hours.

The site was first built on the [Open States](https://openstates.org) API and moved to ilga.gov's own records in December 2026. No API key is needed any more; an `OPENSTATES_API_KEY` secret left in the repository can be deleted. Links to old vote pages still work through `data/ga/104/vote_idmap.json`.

## General Assemblies

Nothing has to be edited when a new General Assembly begins. `update.py` works them out from the calendar (second Wednesday of January, odd years) and reads ilga.gov's own ids for each one from its Legislation page.

| When | What is collected |
|---|---|
| From 60 days before the start | The next one's early-filed bills, as soon as ilga.gov opens its folder. It appears in the menus as "starts ..." |
| From the first day | The new one becomes the one the site opens on, with its members from ilga.gov's member list. People who aren't in the Open States files yet get a provisional id (`new-105-house-57`), and everything moves to their real id when they are added |
| Until 240 days after the old one ends | The old one too, for its last signatures, vetoes and corrections |
| After that | The old one is closed. Its files are built one last time and never change, so a later party switch or move to the Senate doesn't alter it. Run the workflow with `rebuild` ticked to rebuild them anyway |

Each General Assembly has its own folder, `data/ga/<number>/`, and every page takes `ga=<number>`. Bill numbers, districts, committees, parties and chambers can all differ between them. Member ids and hearing ids are the same everywhere; roll call ids start with the General Assembly's number.

To add an earlier one, run the workflow once with `gas` set to its number (for example `103`), `ilga_budget` to `20000` and `max_minutes` to `330`. Its folder has to exist on ilga.gov (`/ftp/legislation/103/BillStatus/XML/`). Roll calls also need ilga.gov's ids for it: add them to `ilga_ids` in `data/status.json`, from the address of any of its bill pages (`GAID`, `SessionID`). Its hearings are not available this way.

## What each page loads

Data is split so that a page loads only what it shows.

| Files in `data/ga/<number>/` | Loaded by |
|---|---|
| `home.json` | Front page |
| `house/index.json`, `senate/index.json` | Vote lists, member pages |
| `votes/<type>-<k>.json` | One vote page (100 bills to a file) |
| `bills/<type>-<k>.json`, `billx/<type>-<k>.json` | One bill page (50 bills to a file): the bill, and its status, roll calls, hearings and lobbying |
| `billlist/` | Bills tab, one type at a time |
| `directory.json`, `members/<id>.json` | Member lists, one member's page |
| `<chamber>/matrix.json` | Voting map, and "Similar members" when opened |
| `hearings/list.json`, `find.json` | Hearings tab; the second only when searching |
| `hearings/d/<k>.json`, `slips/<hearing>.json` | One hearing page; witness slips only when a bill is opened |
| `hearings/by/`, `lobby_summary.json` | Lobbyist pages and list |

`data/lobby/` and `data/people/` (contact details) are shared by all General Assemblies. `data/members.json`, `data/people_seen.json`, `data/lobby/lobby.json`, `hearings/index.json` and `ilga/state.json` are the collector's own records; the site doesn't load them. Each General Assembly takes about 3,000 files.

## Setup

1. Create a new GitHub repository (for example `OpenIllinois`) and upload these files. If you use a different name, change `Site.REPO` near the top of `site.js`.
2. Go to **Settings → Pages**. Set the source to **Deploy from a branch**, branch `main`, folder `/ (root)`.
3. Go to **Actions → Update data → Run workflow** once to confirm everything works.

**Bills and roll calls from ilga.gov.** Each run reads up to 6,000 files from ilga.gov: first the bill status files that changed since the last run (the folder listing gives each file's date), then the roll call PDFs for bills whose actions show a floor vote not yet read. A first pass through a whole General Assembly (about 13,000 bill files and 3,000 roll calls) takes about a day of scheduled runs. To do it all at once, run the workflow by hand with `ilga_budget` set to `20000` and `max_minutes` set to `330`. After that, each run reads only what changed. The workflow installs `poppler-utils` for `pdftotext`, which turns the PDFs into text.

**Hearings and witness slips** are read from ilga.gov's hearing pages, up to 1,500 pages per run (committee lists are re-read every run), so catching up on a long backlog takes several runs (or one long manual run with `hear_budget` set to `30000` and `max_minutes` set to `330`). After that, only upcoming and recent hearings are read again.

If the log shows `rate limited (429)`, lower `ILGA_BUDGET` in `.github/workflows/update.yml` or run the workflow less often.

## Files

| File | What it does |
|---|---|
| `update.py` | Runs each update: legislators from openstates/people, bills and votes from ilga.gov, lobbying and hearings, then rebuilds the files the site loads. Needs PyYAML (`pip install pyyaml`). |
| `ilga.py` | Reads bill status files and floor roll call PDFs from ilga.gov, and which General Assembly and members its pages are on. Needs `pdftotext` (poppler-utils). |
| `.github/workflows/update.yml` | Runs `update.py` every 4 hours (up to 2 hours per run, well under GitHub's 6-hour job limit) and commits the data. |
| `site.js`, `site.css` | Shared code and styles, including the navigation, tally bars, pager, rankings, charts and Rep. You. |
| `index.html` | Front page: the latest House and Senate votes, counts, and recent bill activity. |
| `votes.html`, `vote.html` | Vote lists and individual vote pages with the district map. |
| `members.html`, `member.html` | Member rankings and individual member pages. |
| `bills.html`, `bill.html` | Bill lists by type and status, and individual bill pages with sponsors, floor votes and actions. |
| `hearings.py`, `hearings.html`, `hearing.html` | Committee hearings and witness slips read from the hearing pages on ilga.gov, with witnesses matched to registered lobbyists. |
| `lobbying.py`, `lobbyists.html`, `lobby.html` | The Lobbyists tab: registrations from the Illinois Secretary of State on data.illinois.gov, refreshed once a day by `update.py`. The portal drops its oldest year each year; years already saved are kept. |
| `relationships.html` | Voting map and "compare two members", from the vote matrix (in the Members menu). |
| `you.html`, `compare.html`, `data.html` | The Rep. You, Compare and Data pages. |
| `tests/changeover.py` | Plays through the start of a new General Assembly with invented data, in a temporary folder. Run `python tests/changeover.py`. |

## Notes on the data

- Only floor votes of the full chamber are used. Committee votes are skipped.
- Roll call PDFs list each member's vote as Y, N, P (present), NV (not voting), E (excused) or A (absent). Missed votes count NV and A; excused absences are shown and counted separately. "Mr. Speaker" and "Mr. President" are matched to the one serving member the roll call doesn't name. Each roll call's counts are checked against the totals printed on it, and any difference is written to the update log.
- Synopses come from `https://www.ilga.gov/ftp/legislation/<GA>/BillStatus/XML/`. Fiscal, judicial and other notes in those files are skipped.
- The district maps arrange districts in number order. They are not drawn to geography.
- Roll calls list voters by name only ("Mussman", "Turner, D."). The script matches each name to a legislator who held a seat in that chamber on the day of the vote. It uses the name spellings listed in each person's openstates/people file. Any voter it can't match is listed on the vote page as "not matched". For the 104th, every voter and sponsor matched.
- When a legislator leaves and someone is appointed, each vote is shown under the person who held the seat that day. Someone who moved from the House to the Senate appears in both member lists.
