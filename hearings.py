"""Committee hearings and witness slips from ilga.gov, with witnesses matched to registered lobbyists.

ilga.gov publishes no data file for hearings, so this reads its pages:
  /House/Committees, /Senate/Committees                     committee list (id, name, code)
  /<Chamber>/Committees/Hearings/<committee>                 every hearing of a committee (date, place, canceled)
  /<Chamber>/hearings/details/<committee>/<hearing>          hearing details and the bills posted, with committee votes
  /<Chamber>/hearings/Results?...&View=Bill                  witness slips for one bill or amendment at that hearing;
                                                              the page carries them as JSON (witness-proponent-data, ...)

Saved under data/ga/<ga>/hearings/:
  index.json        committees and hearings, each with its bills, committee vote and witness slip counts
  slips-<k>.json    witness slips, 32 files keyed by hearing id; {"<hearing>-<document>": {"p": [...], "o": [...], "n": [...]}}
                    each slip is [name, firm/business/agency, representing, testimony]
  flags.json        which slips match a registered lobbyist or lobbying entity (rebuilt every run)
  by_lobby.json     for each lobbyist and lobbying entity, the slips that matched them
  by_bill.json      for each bill, the slips that matched a lobbyist, lobbying entity or client
  people.json       distinct registered lobbyists and people from lobbying groups per hearing ("<id>") and item ("<id>-<doc>")
  lobby_summary.json  for each lobbyist / entity / client: [hearings, bills supported, opposed, no position, name-only matches]

A hearing is read again while it is upcoming or recent (slips can be filed until the hearing ends) and once more
after it has passed; older hearings are not read again.
"""
import html as htmlmod, json, os, re, time, unicodedata
from datetime import datetime, timedelta, timezone

BASE = "https://www.ilga.gov"
CHAMBERS = {"house": "House", "senate": "Senate"}
SLIP_FILES = 32


def _t(s):
    s = re.sub(r"<[^>]+>", " ", s or "")
    return re.sub(r"\s+", " ", htmlmod.unescape(s)).strip()


def _dt(s):
    """'5/28/2025 2:00 PM' -> '2025-05-28T14:00'"""
    s = (s or "").strip()
    for f in ("%m/%d/%Y %I:%M %p", "%m/%d/%Y"):
        try:
            return datetime.strptime(s, f).strftime("%Y-%m-%dT%H:%M")
        except ValueError:
            pass
    return ""


def parse_committees(page, ch):
    out = {}
    for cid, name, rest in re.findall(r'href="/%s/Committees/Members/(\d+)">\s*([^<]+?)\s*</a>\s*</td>\s*<td>([^<]*)</td>' % CHAMBERS[ch], page, re.I):
        out[cid] = [ch, htmlmod.unescape(name).strip(), rest.strip()]
    return out


def parse_hearing_list(page, cid):
    out = []
    cell = r"((?:(?!<tr|</td>).)*)"          # one cell, never reaching into another row
    for m in re.finditer(r"<tr>\s*<td>" + cell + r"</td>\s*<td>" + cell + r"</td>\s*<td>\s*<a href=\"[^\"]*/hearings/details/%s/(\d+)\"" % cid, page, re.S | re.I):
        when, place, hid = m.group(1), m.group(2), m.group(3)
        st = "canceled" if re.search(r"Cancel", when, re.I) else "changed" if re.search(r"Changed", when, re.I) else ""
        out.append({"id": hid, "d": _dt(_t(re.sub(r"<span.*?</span>", "", when, flags=re.S))), "loc": _t(place), "st": st})
    return out


def parse_hearing(page):
    """Hearing details from the desktop half of the page."""
    i = page.find('id="main-content"')
    body = page[i:] if i > -1 else page
    mob = body.find("<!-- mobile -->")
    top = body[:mob] if mob > -1 else body
    g = lambda label: _t((re.search(r'fw-bold">\s*%s:?\s*</span>(.*?)</td>' % label, top, re.S | re.I) or [None, ""])[1])
    h = {"d": _dt(g("Date")), "loc": g("Location"), "posted": _dt(g("Posting Date")),
         "chair": g("Chair(?:person)?"), "vice": g("Vice-Chair(?:person)?"), "spokes": g("(?:Republican|Minority) Spokesperson")}
    sm = re.search(r'Subject Matter:\s*</div>\s*<div[^>]*>(.*?)</div>', top, re.S | re.I)
    h["sub"] = _t(sm.group(1)) if sm else ""
    flag = re.search(r'<h2 class="h5 text-danger">\s*\*+\s*([A-Za-z]+)\s*\*+', top)
    h["st"] = flag.group(1).lower().replace("cancelled", "canceled") if flag else ""
    note = re.search(r'text-danger">.*?</h2>\s*</div>\s*(.*?)<hr', body, re.S)
    h["note"] = _t(note.group(1))[:600] if note else ""
    items, seen = [], set()
    k = body.find("Bills Assigned To Hearing")
    for r in re.finditer(r'<tr><td><a class="text-nowrap" href="[^"]*DocTypeID=([A-Z]+)&(?:amp;)?DocNum=(\d+)[^"]*">([^<]+)</a></td>'
                         r'<td>(.*?)</td><td>(.*?)</td><td>(.*?)</td><td>(.*?)</td><td[^>]*>(.*?)</td></tr>', body[k:] if k > -1 else body, re.S):
        ty, n, label, motion, vmotion, total, result, links = r.groups()
        res = re.search(r'Results\?CommitteeId=(\d+)&(?:amp;)?HearingId=(\d+)&(?:amp;)?CClerkVoteId=(\d+)&(?:amp;)?LegislationDocumentId=(\d+)&(?:amp;)?LegislationId=(\d+)', links)
        if not res:
            continue
        key = res.group(4) + "-" + res.group(3)
        if key in seen:
            continue
        seen.add(key)
        am = re.search(r"\(([^)]+)\)", label)
        items.append({"b": "%s%d" % (ty, int(n)), "a": am.group(1) if am else "", "m": _t(motion), "vm": _t(vmotion), "t": _t(total),
                      "r": _t(result), "doc": res.group(4), "vid": res.group(3), "leg": res.group(5)})
    h["items"] = items
    return h


def parse_slips(page):
    out = {}
    for key, part in (("p", "proponent"), ("o", "opponent"), ("n", "nopos")):
        m = re.search(r'<script[^>]*id="witness-%s-data"[^>]*>(.*?)</script>' % part, page, re.S)
        rows = []
        if m:
            try:
                for x in json.loads(m.group(1)):
                    rows.append([re.sub(r"\s+", " ", x.get(f) or "").strip() for f in ("name", "firm", "representation", "testimony")])
            except ValueError:
                pass
        out[key] = rows
    return out


def collect(U, ga, status, budget, pause=0.3):
    """Read committee hearings and witness slips. U is the update module (http_get, load, save, log)."""
    out = os.path.join(U.OUT, "ga", str(ga), "hearings")
    os.makedirs(out, exist_ok=True)
    ipath = os.path.join(out, "index.json")
    idx = U.load(ipath, {}) or {}
    comms, hears = idx.get("committees") or {}, {h["id"]: h for h in idx.get("hearings") or []}
    st = status.setdefault("ga", {}).setdefault(str(ga), {}).setdefault("hearings", {})
    now = datetime.now(timezone.utc) - timedelta(hours=6)          # Illinois time, near enough
    today = now.strftime("%Y-%m-%dT%H:%M")
    used = [0]
    slipcache = {}

    def get(path):
        if used[0] >= budget or time.time() - U.T0 > U.RUN_LIMIT:
            raise StopIteration
        used[0] += 1
        time.sleep(pause)
        return U.http_get(BASE + path, tries=2, timeout=40, quiet=True).decode("utf-8", "replace")

    def slips_file(hid):
        k = int(hid) % SLIP_FILES
        if k not in slipcache:
            slipcache[k] = U.load(os.path.join(out, "slips-%02d.json" % k), {}) or {}
        return k, slipcache[k]

    dirty, fails = set(), 0
    try:
        # committees and their hearing lists (new, changed or canceled hearings): every 6 hours
        lists_due = not st.get("lists") or st["lists"] < (now - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M") or not comms
        for ch in (CHAMBERS if lists_due else ()):
            try:
                comms.update(parse_committees(get("/%s/Committees" % CHAMBERS[ch]), ch))
            except StopIteration:
                raise
            except Exception as e:
                U.log("Hearings: could not read the %s committee list: %s" % (ch, repr(e)[:150]))
        if lists_due:
            U.log("Hearings: %d committees; reading each committee's list of hearings" % len(comms))
        for ci, (cid, (ch, name, code)) in enumerate(sorted(comms.items()) if lists_due else []):
            if ci and ci % 25 == 0:
                U.log("  %d of %d committee hearing lists read (%d hearings so far)" % (ci, len(comms), len(hears)))
            try:
                rows = parse_hearing_list(get("/%s/Committees/Hearings/%s" % (CHAMBERS[ch], cid)), cid)
            except StopIteration:
                raise
            except Exception as e:
                if getattr(e, "code", 0) and e.code < 500:
                    continue                    # page missing; not a sign that ilga.gov is down
                fails += 1
                if fails >= 8:
                    U.log("Hearings: stopping, ilga.gov is not answering (%s)" % repr(e)[:150])
                    raise StopIteration
                continue
            fails = 0
            for r in rows:
                h = hears.setdefault(r["id"], {"id": r["id"]})
                h.update({"cid": cid, "ch": ch, "d": r["d"] or h.get("d", ""), "loc": r["loc"] or h.get("loc", "")})
                if r["st"] or h.get("st") in ("canceled", "changed"):
                    h["st"] = r["st"]
        if lists_due:
            st["lists"] = today
        # hearing details and slips: new ones, upcoming or recent ones, and a last read after a hearing has passed
        def due(h):
            if h.get("st") == "canceled" and h.get("f"):
                return False
            if not h.get("f"):
                return True
            d = h.get("d") or ""
            if d >= (now - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M"):
                return h["f"] < (now - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M")      # recent or upcoming: every few hours
            return not h.get("fin")                                                           # passed: once more, then done
        due_list = [h for h in hears.values() if due(h)]
        todo = sorted([h for h in due_list if not h.get("f")], key=lambda h: h.get("d") or "", reverse=True) + \
            sorted([h for h in due_list if h.get("f")], key=lambda h: h.get("d") or "", reverse=True)     # unread first, newest first
        U.log("Hearings: %d hearings known; reading details and witness slips for %d" % (len(hears), len(todo)))
        n_h = n_s = 0
        for h in todo:
            ch = CHAMBERS[h["ch"]]
            try:
                det = parse_hearing(get("/%s/hearings/details/%s/%s" % (ch, h["cid"], h["id"])))
            except StopIteration:
                raise
            except Exception as e:
                if getattr(e, "code", 0) and e.code < 500:
                    continue                    # page missing; not a sign that ilga.gov is down
                fails += 1
                if fails >= 8:
                    U.log("Hearings: stopping, ilga.gov is not answering (%s)" % repr(e)[:150])
                    raise StopIteration
                continue
            fails = 0
            old = {(i["doc"], i["vid"]): i for i in h.get("items") or []}
            for k in ("d", "loc", "posted", "chair", "vice", "spokes", "sub", "note"):
                if det.get(k):
                    h[k] = det[k]
            if det.get("st"):
                h["st"] = det["st"]
            k, sf = slips_file(h["id"])
            past = (h.get("d") or "9") < (now - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M")
            complete = True
            for it in det["items"]:
                o = old.get((it["doc"], it["vid"])) or {}
                it["n"] = o.get("n")
                key = "%s-%s" % (h["id"], it["doc"])
                # a hearing that has passed keeps the slips already read (so a hearing with hundreds of bills is
                # read across several updates instead of starting over each time)
                if past and o.get("n") is not None and key in sf:
                    continue
                if True:
                    try:
                        sl = parse_slips(get("/%s/hearings/Results?CommitteeId=%s&HearingId=%s&CClerkVoteId=%s&LegislationDocumentId=%s&LegislationId=%s&View=Bill"
                                             % (ch, h["cid"], h["id"], it["vid"], it["doc"], it["leg"])))
                        sf[key] = sl
                        dirty.add(k)
                        it["n"] = [len(sl["p"]), len(sl["o"]), len(sl["n"])]
                        n_s += 1
                    except StopIteration:
                        complete = False
                        h["items"] = det["items"]
                        raise
                    except Exception:
                        complete = False
            h["items"] = det["items"]
            # a slip page that keeps failing does not hold the hearing open for good: done after three tries
            h["tries"] = 0 if complete else h.get("tries", 0) + 1
            if not complete and h["tries"] >= 3:
                complete = True
            if complete:
                h.pop("tries", None)
                h["f"] = today
                if (h.get("d") or "9") < (now - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M"):
                    h["fin"] = True
            n_h += 1
            if n_h % 10 == 0:
                U.log("  %d hearings read (%d witness slip pages)" % (n_h, n_s))
    except StopIteration:
        pass
    for k in dirty:
        U.save(os.path.join(out, "slips-%02d.json" % k), slipcache[k])
    hl = sorted(hears.values(), key=lambda h: (h.get("d") or "", h["id"]), reverse=True)
    U.save(ipath, {"committees": comms, "hearings": hl})
    left = sum(1 for h in hl if not h.get("f"))
    st.update({"checked": today, "requests": used[0], "hearings": len(hl), "unread": left})
    U.log("Hearings: %d committees, %d hearings (%d not read yet); %d requests" % (len(comms), len(hl), left, used[0]))


# ---------------------------------------------------------------- lobbyist matching
SUFFIX = {"jr", "sr", "ii", "iii", "iv", "esq", "phd", "md"}
TITLES = {"dr", "mr", "mrs", "ms", "rep", "sen", "hon", "rev", "prof"}
GENERIC = {"association", "council", "department", "group", "center", "centers", "foundation", "society", "network", "coalition",
           "alliance", "institute", "services", "service", "committee", "national", "state", "american", "chicago", "county",
           "city", "office", "public", "affairs", "government", "legislative", "community", "health", "care", "agency"}
ORGWORDS = {"the", "inc", "incorporated", "llc", "ltd", "lp", "llp", "pc", "co", "corp", "corporation", "company", "of", "and", "for", "il", "ill", "illinois"}


def _fold(s):
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c)).lower().replace("&", " and ")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z, ]", " ", s.replace("-", " ").replace(".", " ").replace("'", ""))).strip()


def person_key(name):
    """'SMITH, JOHN A.' / 'John A Smith' / 'John Smith Jr' -> 'john smith'"""
    s = " ".join(w for w in _fold(name).split() if w not in TITLES)
    if "," in s:
        last, first = [x.strip() for x in s.split(",", 1)]
    else:
        w = [x for x in s.split() if x not in SUFFIX]
        if len(w) < 2:
            return ""
        last, first = w[-1], " ".join(w[:-1])
    last = " ".join(x for x in last.split() if x not in SUFFIX)
    first = (first.split() or [""])[0]
    return (first + " " + last.split()[-1]).strip() if first and last else ""


def org_key(name):
    w = [x for x in _fold(name).replace(",", " ").split() if x not in ORGWORDS]
    w = ["association" if x in ("assn", "assoc", "asso") else "department" if x in ("dept", "dep") else x for x in w]
    return " ".join(w)


def flag(U, ga):
    """Match every witness slip against the lobbying registrations; write flags.json and by_lobby.json."""
    out = os.path.join(U.OUT, "ga", str(ga), "hearings")
    lob = U.load(os.path.join(U.OUT, "lobby", "lobby.json"), None)
    idx = U.load(os.path.join(out, "index.json"), None)
    if not lob or not idx:
        return
    people, orgs, links = {}, {}, {}
    for lid, n in lob.get("lob", {}).items():
        k = person_key(n)
        if k:
            people.setdefault(k, set()).add(lid)
    for eid, a in lob.get("ent", {}).items():
        k = org_key(a[0])
        if k:
            orgs.setdefault(k, set()).add(eid)
    for cid, n in lob.get("cli", {}).items():
        k = org_key(n)
        if k:
            orgs.setdefault(k, set()).add("c" + cid)
    # the organizations each lobbyist works for: their own registrations, plus every entity that hired their firm
    hired = {}
    for y, e, c in lob.get("ct", []):
        hired.setdefault(c, set()).add(e)
    for y, e, l in lob.get("ex", []):
        links.setdefault(l, set()).add(e)
        links[l] |= hired.get(e, set())
    for c, es in hired.items():
        links.setdefault(c, set()).update(es)
    ent_words = {eid: set(org_key(a[0]).split()) - GENERIC for eid, a in lob.get("ent", {}).items()}
    hinfo = {h["id"]: h for h in idx.get("hearings") or []}
    flags, by, bybill, hsum = {}, {}, {}, {}
    for k in range(SLIP_FILES):
        sf = U.load(os.path.join(out, "slips-%02d.json" % k), {}) or {}
        for key, sl in sf.items():
            hid, doc = key.split("-", 1)
            h = hinfo.get(hid) or {}
            bill = next((i["b"] + ("(%s)" % i["a"] if i.get("a") else "") for i in h.get("items") or [] if i["doc"] == doc), "")
            for pos, rows in sl.items():
                for i, r in enumerate(rows):
                    lids = people.get(person_key(r[0])) or set()
                    ents = (orgs.get(org_key(r[1])) or set()) | (orgs.get(org_key(r[2])) or set())
                    ents = {e for e in ents if org_key(r[1]) or org_key(r[2])}
                    if not lids and not ents:
                        continue
                    lid, lvl = "", 0
                    if lids:
                        strong = [l for l in lids if links.get(l, set()) & ents]
                        if not strong:
                            # same organization written differently ("AARP IL" / "AARP Illinois Legislative Office")
                            words = [set(org_key(x).split()) - GENERIC for x in (r[1], r[2]) if x]
                            strong = [l for l in lids if any(w and ent_words.get(e) and (w <= ent_words[e] or ent_words[e] <= w)
                                                             for w in words for e in links.get(l, ()))]
                        lid = sorted(strong or lids)[0]
                        lvl = 2 if strong else 1
                    eid = sorted(e for e in ents if not e.startswith("c"))[:1] or sorted(ents)[:1]
                    eid = eid[0] if eid else ""
                    flags.setdefault(key, {}).setdefault(pos, {})[str(i)] = [lid, lvl, eid]
                    who = person_key(r[0]) or r[0].lower()
                    for scope in (hid, key):
                        t = hsum.setdefault(scope, [set(), set()])
                        if lid and lvl == 2:
                            t[0].add(who)
                        if eid:
                            t[1].add(who)
                    row = [hid, doc, bill, pos, (h.get("d") or "")[:10], r[0], r[2] or r[1]]
                    # by_lobby rows: [hearing, document, bill, position, date, witness, organization, level, lobbyist id, entity id]
                    if bill:
                        bybill.setdefault(bill.split("(")[0], []).append([hid, bill, pos, (h.get("d") or "")[:10], r[0], r[2] or r[1], lid, lvl, eid])
                    if lid:
                        by.setdefault("l" + lid, []).append(row + [lvl, lid, eid])
                    if eid:
                        by.setdefault(("" if eid.startswith("c") else "e") + eid, []).append(row + [lvl, lid, eid])
    for v in by.values():
        v.sort(key=lambda r: (r[4], r[0]), reverse=True)
    # per lobbyist / entity / client: hearings attended and bills supported, opposed or neutral on.
    # For lobbyists only slips where name and organization both match count; name-only matches are counted apart.
    summary = {}
    for k, rows in by.items():
        sure = [r for r in rows if not (k.startswith("l") and r[7] != 2)]
        bills = {"p": set(), "o": set(), "n": set()}
        for r in sure:
            bills[r[3]].add(r[2].split("(")[0])
        summary[k] = [len({r[0] for r in sure}), len(bills["p"]), len(bills["o"]), len(bills["n"]), len(rows) - len(sure)]
    for v in bybill.values():
        v.sort(key=lambda r: (r[3], r[0]))
    U.save(os.path.join(out, "flags.json"), flags)
    U.save(os.path.join(out, "by_lobby.json"), by)
    U.save(os.path.join(out, "by_bill.json"), bybill)
    # distinct people per hearing and per hearing item: [registered lobbyists, people from lobbying groups]
    U.save(os.path.join(out, "people.json"), {k: [len(v[0]), len(v[1])] for k, v in sorted(hsum.items())})
    U.save(os.path.join(out, "lobby_summary.json"), summary)
    U.log("Hearings: %d witness slips matched lobbyists or lobbying entities" % sum(len(r) for f in flags.values() for r in f.values()))
