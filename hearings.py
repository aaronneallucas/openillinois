"""Committee hearings and witness slips from ilga.gov, with witnesses matched to registered lobbyists.

ilga.gov publishes no data file for hearings, so this reads its pages:
  /House/Committees, /Senate/Committees                     committee list (id, name, code)
  /<Chamber>/Committees/Hearings/<committee>                 every hearing of a committee (date, place, canceled)
  /<Chamber>/hearings/details/<committee>/<hearing>          hearing details and the bills posted, with committee votes
  /<Chamber>/hearings/Results?...&View=Bill                  witness slips for one bill or amendment at that hearing;
                                                              the page carries them as JSON (witness-proponent-data, ...)

Saved under data/ga/<ga>/hearings/ (the site loads every file here except index.json):
  index.json        what has been collected: committees and hearings, each with its bills, committee vote and slip counts
  slips/<hearing>.json  the witness slips of one hearing, {"<document>": {"p": [...], "o": [...], "n": [...], "f": flags}};
                    each slip is [name, firm/business/agency, representing, testimony]. Very large hearings continue in
                    <hearing>-1.json, <hearing>-2.json ... "f" marks the slips that match the lobbying registrations
  list.json         one short row per hearing, for the Hearings page; find.json has the bill numbers to search
  d/<k>.json        hearing pages, 20 to a file: details, bills, and the lobbying groups on each bill
  by/<kind><k>.json slips that matched each lobbyist (l), lobbying entity (e) and client (c)
  lobby_summary.json  for each of them: [hearings, bills supported, opposed, no position, name-only matches]

A hearing is read again while it is upcoming or recent (slips can be filed until the hearing ends) and once more
after it has passed; older hearings are not read again.
"""
import html as htmlmod, json, os, re, time, unicodedata
import ilga
from datetime import datetime, timedelta, timezone

BASE = "https://www.ilga.gov"
CHAMBERS = {"house": "House", "senate": "Senate"}
PART = 1500            # witness slips per file before a hearing continues in another file
PER_FILE = 20          # hearings per d/<k>.json
BY_FILES = 32          # by/<kind><k>.json files for each kind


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


# ---- witness slip files
def slips_read(U, out, hid):
    """Every document's slips of one hearing, from all of its files."""
    docs, i = {}, 0
    while True:
        part = U.load(os.path.join(out, "slips", hid + ("-%d" % i if i else "") + ".json"), None)
        if part is None:
            return docs
        docs.update({k: v for k, v in part.items() if k != "_n"})
        i += 1


def slips_parts(docs):
    """Split a hearing's documents into files of about PART slips."""
    parts, cur, n = [], {}, 0
    for doc in sorted(docs, key=lambda d: (len(d), d)):
        k = sum(len(docs[doc].get(p) or []) for p in "pon")
        if cur and n + k > PART:
            parts.append(cur)
            cur, n = {}, 0
        cur[doc] = docs[doc]
        n += k
    if cur:
        parts.append(cur)
    return parts


def slips_write(U, out, hid, docs, names=None):
    """Write a hearing's slip files; returns {document: file number}."""
    where = {}
    for i, part in enumerate(slips_parts(docs)):
        where.update({doc: i for doc in part})
        obj = dict(part)
        if names is not None:
            used = {k for sl in part.values() for pos in (sl.get("f") or {}).values() for f in pos.values()
                    for k in ("l" + f[0] if f[0] else "", "" if not f[2] else f[2] if f[2][0] == "c" else "e" + f[2]) if k}
            if used:
                obj["_n"] = {k: names.get(k, "") for k in sorted(used)}
        U.save(os.path.join(out, "slips", hid + ("-%d" % i if i else "") + ".json"), obj)
    i = len(set(where.values()))
    while i and os.path.exists(os.path.join(out, "slips", "%s-%d.json" % (hid, i))):
        os.remove(os.path.join(out, "slips", "%s-%d.json" % (hid, i)))
        i += 1
    return where


def collect(U, ga, status, budget, pause=0.3):
    """Read committee hearings and witness slips. U is the update module. Returns the number of requests used."""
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

    def slips_of(hid):
        if hid not in slipcache:
            slipcache[hid] = slips_read(U, out, hid)
        return slipcache[hid]

    dirty, fails = set(), 0
    try:
        # committees and their hearing lists (new, changed or canceled hearings): every 6 hours
        lists_due = not st.get("lists") or st["lists"] < (now - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M") or not comms
        for ch in (CHAMBERS if lists_due else ()):
            try:
                page = get("/%s/Committees" % CHAMBERS[ch])
                on = ilga.page_ga(page)
                if on != ga:
                    # the site's committee pages have moved on to another General Assembly (or not reached this one
                    # yet): its committees must not be filed here. Hearings already known are still finished below.
                    U.log("Hearings: ilga.gov's committee pages are on the %dth, not the %dth; not reading its lists" % (on, ga))
                    lists_due = False
                    break
                comms.update(parse_committees(page, ch))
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
            sf = slips_of(h["id"])
            past = (h.get("d") or "9") < (now - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M")
            complete = True
            for it in det["items"]:
                o = old.get((it["doc"], it["vid"])) or {}
                it["n"] = o.get("n")
                key = it["doc"]
                # a hearing that has passed keeps the slips already read (so a hearing with hundreds of bills is
                # read across several updates instead of starting over each time)
                if past and o.get("n") is not None and key in sf:
                    continue
                if True:
                    try:
                        sl = parse_slips(get("/%s/hearings/Results?CommitteeId=%s&HearingId=%s&CClerkVoteId=%s&LegislationDocumentId=%s&LegislationId=%s&View=Bill"
                                             % (ch, h["cid"], h["id"], it["vid"], it["doc"], it["leg"])))
                        sf[key] = sl
                        dirty.add(h["id"])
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
    for hid in dirty:
        slips_write(U, out, hid, slipcache[hid])
    hl = sorted(hears.values(), key=lambda h: (h.get("d") or "", h["id"]), reverse=True)
    U.save(ipath, {"committees": comms, "hearings": hl})
    left = sum(1 for h in hl if not h.get("f"))
    st.update({"checked": today, "requests": used[0], "hearings": len(hl), "unread": left})
    U.log("Hearings: %d committees, %d hearings (%d not read yet); %d requests" % (len(comms), len(hl), left, used[0]))
    return used[0]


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


def derive(U, ga, titles):
    """Match every witness slip against the lobbying registrations and write the files the site loads.
    titles = {bill: title}. Returns {"bills": {bill: {"hr": hearings, "lb": slips from lobbyists, "nm": names}}, "count": hearings}."""
    out = os.path.join(U.OUT, "ga", str(ga), "hearings")
    idx = U.load(os.path.join(out, "index.json"), None)
    if not idx:
        return {"bills": {}, "count": 0}
    lob = U.load(os.path.join(U.OUT, "lobby", "lobby.json"), None) or {}
    comms, hears = idx.get("committees") or {}, idx.get("hearings") or []
    # only registrations from this General Assembly's years, and the year before it (registrations are renewed in
    # January, so a hearing that month may come first): someone who last registered years ago is not a lobbyist here
    a = U.ASSEMBLIES[ga]
    years = {str(y) for y in range(int(a["start"][:4]) - 1, int(a["end"][:4]))}
    rows = {k: [r for r in lob.get(k) or [] if r[0] in years] for k in ("ex", "ct", "cl", "er")}
    ents_on = {r[1] for k in rows for r in rows[k]}
    lids_on, cons_on, clis_on = ({r[2] for r in rows[k]} for k in ("ex", "ct", "cl"))
    names = {"e" + k: v[0] for k, v in (lob.get("ent") or {}).items()}
    names.update({"l" + k: v for k, v in (lob.get("lob") or {}).items()})
    names.update({"c" + k: v for k, v in (lob.get("cli") or {}).items()})
    people, orgs, links = {}, {}, {}
    for lid, n in (lob.get("lob") or {}).items():
        k = person_key(n)
        if k and lid in lids_on:
            people.setdefault(k, set()).add(lid)
    for eid, e in (lob.get("ent") or {}).items():
        k = org_key(e[0])
        if k and eid in ents_on:
            orgs.setdefault(k, set()).add(eid)
    for cid, n in (lob.get("cli") or {}).items():
        k = org_key(n)
        if k and cid in clis_on:
            orgs.setdefault(k, set()).add("c" + cid)
    # the organizations each lobbyist works for: their own registrations, plus every entity that hired their firm
    hired = {}
    for y, e, c in rows["ct"]:
        hired.setdefault(c, set()).add(e)
    for y, e, l in rows["ex"]:
        links.setdefault(l, set()).add(e)
        links[l] |= hired.get(e, set())
    for c, es in hired.items():
        links.setdefault(c, set()).update(es)
    ent_words = {eid: set(org_key(e[0]).split()) - GENERIC for eid, e in (lob.get("ent") or {}).items()}

    def match(r):
        """One slip -> [lobbyist id, level, entity id] or None."""
        lids = people.get(person_key(r[0])) or set()
        k1, k2 = org_key(r[1]), org_key(r[2])
        ents = ((orgs.get(k1) or set()) if k1 else set()) | ((orgs.get(k2) or set()) if k2 else set())
        if not lids and not ents:
            return None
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
        return [lid, lvl, eid[0] if eid else ""]

    gkey = lambda e: e if e.startswith("c") else "e" + e
    by, bills, listing, find, detail, keep, matched = {}, {}, [], {}, {}, set(), 0
    for h in hears:
        hid, day = h["id"], (h.get("d") or "")[:10]
        docs = slips_read(U, out, hid)
        label = {}
        for it in h.get("items") or []:
            label.setdefault(it["doc"], it["b"] + ("(%s)" % it["a"] if it.get("a") else ""))
        who, cnt, groups = [set(), set()], {}, {}
        for doc, sl in docs.items():
            bill, fl, mine = label.get(doc, ""), {}, [set(), set()]
            for pos in "pon":
                for i, r in enumerate(sl.get(pos) or []):
                    f = match(r)
                    if not f:
                        continue
                    matched += 1
                    lid, lvl, eid = f
                    fl.setdefault(pos, {})[str(i)] = f
                    person = person_key(r[0]) or r[0].lower()
                    if lid and lvl == 2:
                        mine[0].add(person)
                    if eid:
                        mine[1].add(person)
                    # a group: the registered entity or client named on the slip, else the lobbyist
                    gk = gkey(eid) if eid else "l" + lid if lvl == 2 else ""
                    if gk:
                        g = groups.setdefault(doc, {})
                        g[(gk, pos)] = g.get((gk, pos), 0) + 1
                    org = r[2] or r[1]
                    # by rows: [hearing, bill, position, date, witness, organization, level, lobbyist id, entity id]
                    row = [hid, bill, pos, day, r[0], org, lvl, lid, eid]
                    if bill:
                        b = bills.setdefault(bill.split("(")[0], {})
                        b.setdefault("lb", []).append([hid, bill, pos, day, r[0], org, lid, lvl, eid])
                        for k in ("l" + lid if lid else "", gkey(eid) if eid else ""):
                            if k:
                                b.setdefault("nm", {})[k] = names.get(k, "")
                    if lid:
                        by.setdefault("l" + lid, []).append(row)
                    if eid:
                        by.setdefault(gkey(eid), []).append(row)
            if fl:
                sl["f"] = fl
            else:
                sl.pop("f", None)
            cnt[doc] = [len(mine[0]), len(mine[1])]
            who[0] |= mine[0]
            who[1] |= mine[1]
        where = slips_write(U, out, hid, docs, names) if docs else {}
        keep.update(hid + ("-%d" % i if i else "") for i in set(where.values()))
        cname = comms.get(h.get("cid")) or [h.get("ch"), "Committee", ""]
        items = []
        for it in h.get("items") or []:
            doc = it["doc"]
            items.append({"b": it["b"], "a": it.get("a", ""), "t": titles.get(it["b"], ""), "vm": it.get("vm", ""), "r": it.get("r", ""),
                          "tot": it.get("t", ""), "n": it.get("n"), "doc": doc, "s": where.get(doc, -1), "pc": cnt.get(doc, [0, 0]),
                          "g": [[k, p, n] for (k, p), n in sorted((groups.get(doc) or {}).items(), key=lambda x: (-x[1], x[0]))]})
            bills.setdefault(it["b"], {}).setdefault("hr", []).append(
                [hid, h.get("d", ""), h.get("ch", ""), cname[1], it.get("a", ""), h.get("st", ""), it.get("vm", ""), it.get("r", ""), it.get("t", ""),
                 it.get("n"), cnt.get(doc, [0, 0])[0]])
        rec = {k: h[k] for k in ("id", "cid", "ch", "d", "loc", "st", "posted", "chair", "vice", "spokes", "sub", "note", "f") if h.get(k)}
        rec.update({"cn": cname[1], "pc": [len(who[0]), len(who[1])], "items": items,
                    "nm": {k: names.get(k, "") for k in sorted({g[0] for it in items for g in it["g"]})}})
        detail.setdefault(str(int(hid) // PER_FILE), {})[hid] = rec
        slips = sum(sum(it["n"]) for it in h.get("items") or [] if it.get("n"))
        # list rows: [id, committee, date, place, status, bills, slips (-1 = not read yet), registered lobbyists, people from groups]
        listing.append([hid, h.get("cid", ""), h.get("d", ""), h.get("loc", ""), h.get("st", ""), len(items), slips if h.get("f") else -1,
                        len(who[0]), len(who[1])])
        text = " ".join(dict.fromkeys(it["b"] + ("(%s)" % it["a"] if it.get("a") else "") for it in h.get("items") or []))
        if text or h.get("sub"):
            find[hid] = [text, h.get("sub", "")]
    U.save(os.path.join(out, "list.json"), {"committees": {k: v[:2] for k, v in comms.items()}, "hearings": listing})
    U.save(os.path.join(out, "find.json"), find)
    U.save_dir(os.path.join(out, "d"), detail)
    sd = os.path.join(out, "slips")
    for f in os.listdir(sd) if os.path.isdir(sd) else []:
        if f[:-5] not in keep:
            os.remove(os.path.join(sd, f))
    # per lobbyist / entity / client: hearings attended and bills supported, opposed or neutral on.
    # For lobbyists only slips where name and organization both match count; name-only matches are counted apart.
    summary, shards = {}, {}
    for k, rs in by.items():
        rs.sort(key=lambda r: (r[3], r[0]), reverse=True)
        sure = [r for r in rs if not (k[0] == "l" and r[6] != 2)]
        n = {"p": set(), "o": set(), "n": set()}
        for r in sure:
            n[r[2]].add(r[1].split("(")[0])
        summary[k] = [len({r[0] for r in sure}), len(n["p"]), len(n["o"]), len(n["n"]), len(rs) - len(sure)]
        sh = shards.setdefault(k[0] + str(int(k[1:]) % BY_FILES), {"_t": {}, "_n": {}})
        sh[k] = rs
        for r in rs:
            b = r[1].split("(")[0]
            if b:
                sh["_t"][b] = titles.get(b, "")[:100]
            if r[7]:
                sh["_n"]["l" + r[7]] = names.get("l" + r[7], "")
    U.save_dir(os.path.join(out, "by"), shards)
    U.save(os.path.join(out, "lobby_summary.json"), summary)
    for b in bills.values():
        if "lb" in b:
            b["lb"].sort(key=lambda r: (r[3], r[0]))
        if "hr" in b:
            b["hr"].sort(key=lambda r: (r[1], r[0]), reverse=True)
    U.log("Hearings: %d witness slips of the %dth matched lobbyists or lobbying entities" % (matched, ga))
    return {"bills": bills, "count": len(hears)}
