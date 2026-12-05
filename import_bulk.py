#!/usr/bin/env python3
"""Load an Open States bulk session file (the JSON ZIP from https://open.pluralpolicy.com/data/session-json/) into data/.

    python import_bulk.py IL_104th_json_XXXX.zip            (General Assembly worked out from the file)
    python import_bulk.py IL_104th_json_XXXX.zip --ga 104

The ZIP holds one large JSON list of bills with their actions, sponsors and votes, plus the full text of each bill.
The text is skipped: only what the site shows is kept. After the import, the scheduled update reads from the
Open States API only the bills that changed after the file was made.

Needs PyYAML for the legislator files (pip install pyyaml). Memory use stays small: the file is read one bill at a time.
"""
import json, os, re, sys, zipfile
from datetime import datetime, timedelta, timezone

import update as U

ORG = {"House": "lower", "Senate": "upper"}


def stream_list(fh, chunk=1 << 20):
    """Yield the objects of a top-level JSON list one at a time without loading the whole file."""
    dec = json.JSONDecoder()
    buf, pos, started = "", 0, False
    while True:
        data = fh.read(chunk)
        if data:
            buf = buf[pos:] + data.decode("utf-8") if isinstance(data, bytes) else buf[pos:] + data
            pos = 0
        while True:
            while pos < len(buf) and buf[pos] in " \r\n\t,":
                pos += 1
            if not started:
                if pos < len(buf) and buf[pos] == "[":
                    started, pos = True, pos + 1
                    continue
                if pos >= len(buf):
                    break
            if pos < len(buf) and buf[pos] == "]":
                return
            try:
                obj, end = dec.raw_decode(buf, pos)
            except ValueError:
                break      # need more data
            yield obj
            pos = end
        if not data:
            if buf[pos:].strip(" \r\n\t,]"):
                raise ValueError("JSON file ended unexpectedly")
            return


class Utf8Reader:
    """Reads a binary stream and returns text, never splitting a multi-byte character."""
    def __init__(self, raw):
        self.raw, self.rest = raw, b""

    def read(self, n):
        b = self.rest + self.raw.read(n)
        if not b:
            return ""
        cut = len(b)
        while cut > 0 and cut > len(b) - 4 and (b[cut - 1] & 0xC0) == 0x80:
            cut -= 1
        if cut > 0 and b[cut - 1] >= 0xC0:
            cut -= 1
        if cut == 0:
            cut = len(b)
        self.rest = b[cut:]
        return b[:cut].decode("utf-8")


def convert(r, updated):
    """A bulk-file bill -> the shape the Open States API returns (only the parts update.py uses)."""
    acts = []
    for a in r.get("actions") or []:
        acts.append({"organization": {"classification": ORG.get(a.get("organization__name"), "")}, "description": a.get("description") or "",
                     "date": a.get("date") or "", "classification": a.get("classification") or [], "order": a.get("order") or 0})
    acts.sort(key=lambda a: (a["date"], a["order"]))
    votes = []
    for v in r.get("votes") or []:
        votes.append({"id": v.get("id"), "motion_text": v.get("motion_text"), "motion_classification": v.get("motion_classification") or [],
                      "start_date": v.get("start_date"), "result": v.get("result"),
                      "organization": {"classification": v.get("organization__classification")},
                      "votes": [{"option": x.get("option"), "voter_name": x.get("voter_name")} for x in v.get("votes") or []],
                      "counts": v.get("counts") or [], "sources": v.get("sources") or []})
    ident = r.get("identifier") or ""
    return {"id": r.get("id"), "identifier": ident, "title": r.get("title"), "classification": r.get("classification") or [],
            "subject": r.get("subject") or [], "from_organization": {"classification": r.get("chamber")},
            "first_action_date": acts[0]["date"] if acts else "", "latest_action_date": acts[-1]["date"] if acts else "",
            "latest_action_description": acts[-1]["description"] if acts else "",
            "sponsorships": [{"name": s.get("name"), "primary": s.get("primary"), "classification": s.get("classification")} for s in r.get("sponsors") or []],
            "actions": acts, "votes": votes, "abstracts": r.get("abstracts") or [], "sources": r.get("sources") or [],
            "openstates_url": "https://open.pluralpolicy.com/il/bills/%s/%s/" % (r.get("legislative_session"), ident.replace(" ", "")),
            "updated_at": updated}


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    path = sys.argv[1]
    ga = int(sys.argv[sys.argv.index("--ga") + 1]) if "--ga" in sys.argv else None
    z = zipfile.ZipFile(path)
    names = z.namelist()
    jname = next((n for n in names if n.endswith("_bills.json")), None) or next(n for n in names if n.endswith(".json"))
    readme = z.read("README").decode("utf-8", "replace") if "README" in names else ""
    gm = re.search(r"Generated At:\s*([\d\-]+ [\d:]+)", readme)
    gen = datetime.strptime(gm.group(1), "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc) if gm else datetime.now(timezone.utc)
    sm = re.search(r"Session:\s*(\S+)", readme)
    session = sm.group(1) if sm else ""
    if ga is None:
        m = re.match(r"(\d+)", session or os.path.basename(jname).split("_")[1])
        ga = int(m.group(1))
    if ga not in U.ASSEMBLIES:
        sys.exit("General Assembly %d is not in ASSEMBLIES in update.py; add it first." % ga)
    U.log("Importing %s (session %s, made %s) as the %dth General Assembly" % (jname, session, gen.isoformat(), ga))

    os.makedirs(U.OUT, exist_ok=True)
    status, members, seen = U.load_state()
    U.update_people(members, seen)
    match = U.Matcher(members)
    chunks, votes_written, n = {}, set(), 0
    with z.open(jname) as fh:
        for r in stream_list(Utf8Reader(fh)):
            U.process_bill(ga, convert(r, gen.strftime("%Y-%m-%dT%H:%M:%SZ")), members, match, chunks, votes_written)
            n += 1
            if n % 1000 == 0:
                U.log("  %d bills" % n)
    for p, obj in chunks.items():
        U.save(p, obj)
    U.vote_flush()
    st = status.setdefault("ga", {}).setdefault(str(ga), {})
    st.update({"session": session or U.ASSEMBLIES[ga]["session"], "page": 1, "backfill_done": True, "bulk_file": os.path.basename(path),
               "bulk_made": gen.strftime("%Y-%m-%dT%H:%M:%SZ"),
               # start API updates a day before the file was made, to catch anything changed while it was being written
               "cursor": (gen - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
               "last_run_bills": n, "last_run_votes": len(votes_written)})
    U.log("Imported %d bills and %d floor votes" % (n, len(votes_written)))
    U.finish(status, members, seen)


if __name__ == "__main__":
    main()
