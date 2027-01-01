"""Bills and floor roll calls read directly from ilga.gov, the Illinois General Assembly's website.

Bills    /ftp/legislation/<GA>/BillStatus/XML/            one status file per bill (title, actions, sponsors,
                                                          synopses). The folder listing gives each file's last
                                                          change, so only changed bills are read.
Votes    /Legislation/BillStatus/VoteHistory?...           each bill's list of roll call PDFs
         /Documents/legislation/votehistory/<GA>/<house|senate>/<file>.pdf
                                                          one PDF per floor roll call, turned into text with
                                                          pdftotext (poppler-utils) and read

Floor votes go to the "votes_ilga" store. While Open States is still the site's source, every ilga.gov vote is
compared with the Open States copy of the same roll call; once ilga.gov's data is complete and agrees, the site
switches to it (see crosscheck()).

State is kept in data/ga/<GA>/ilga/state.json:
  mt    {status file: last change seen}          bills read
  leg   {bill: ilga.gov's LegId}                 needed for the Votes page
  vh    {bill: floor tally actions when the Votes page was last read}
  pdf   {bill: [vote ids read]}
  bad   {vote id: reason}                        PDFs that could not be read or did not add up
"""
import html as htmlmod, os, re, subprocess, tempfile, time
from datetime import datetime, timezone

BASE = "https://www.ilga.gov"
PAUSE = float(os.environ.get("ILGA_PAUSE") or 0.2)
VERSION = 3          # raise to make the next runs read every bill status file again
# the status files' names shorten some types; the site (and ilga.gov's own pages) use the long ones
FTP_TYPE = {"HJ": "HJR", "SJ": "SJR", "HC": "HJRCA", "SC": "SJRCA", "JS": "JSR"}
STORE = "votes_ilga"
CODES = {"Y", "N", "P", "NV", "E", "A"}
RESULT_WORDS = {"PASSED", "LOST", "FAILED", "CONCURRED", "NON-CONCURRED", "ADOPTED", "NOT ADOPTED", "RECEDED", "OVERRIDDEN",
                "ACCEPTED", "REJECTED", "PREVAILED", "TABLED"}
# a floor roll call: an action with a tally (113-000-000) that is not a committee's
TALLY = re.compile(r"\b(\d{1,3})-(\d{3})-(\d{3})\b")
COMMITTEE = re.compile(r"Do Pass|Recommend|Be Adopted|Adopted in |Approved for Consideration|Do Adopt|Reported (Out|Back)", re.I)


def _t(s):
    return re.sub(r"\s+", " ", htmlmod.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()


def _date(s):
    """'4/9/2025' -> '2025-04-09'"""
    m = re.match(r"\s*(\d{1,2})/(\d{1,2})/(\d{4})", s or "")
    return "%s-%02d-%02d" % (m.group(3), int(m.group(1)), int(m.group(2))) if m else ""


def _days_ago(n):
    return datetime.fromtimestamp(time.time() - n * 86400, timezone.utc).strftime("%Y-%m-%d")


def floor_tallies(acts):
    return [a for a in acts if a[1] in ("H", "S") and TALLY.search(a[2]) and not COMMITTEE.search(a[2])]


# ---------------------------------------------------------------- bill status files
CLASS = {"HB": "bill", "SB": "bill", "HR": "resolution", "SR": "resolution", "HJR": "joint resolution", "SJR": "joint resolution",
         "HJRCA": "constitutional amendment", "SJRCA": "constitutional amendment", "AM": "appointment"}


def parse_listing(page):
    """FTP folder listing -> {file name: 'M/D/YYYY h:mm AM size'}"""
    out = {}
    for stamp, href in re.findall(r"<br>\s*([^<]*?)\s*<A HREF=\"([^\"]+)\"", page, re.I):
        name = href.rsplit("/", 1)[-1]
        if name.lower().endswith(".xml"):
            out[name] = re.sub(r"\s+", " ", stamp)
    return out


ACT_CLASS = [
    (re.compile(r"^(Prefiled|Filed) with (the )?(Clerk|Secretary)", re.I), "introduction"),
    (re.compile(r"Third Reading.*\b(Passed|Adopted)\b|^Resolution Adopted|Adopted Both Houses|^(House|Senate) Concurs\b|Passed Both Houses", re.I), "passage"),
    (re.compile(r"Third Reading.*\b(Lost|Failed)\b|Resolution Lost", re.I), "failure"),
    (re.compile(r"^Sent to the Governor", re.I), "executive-receipt"),
    (re.compile(r"^Governor Approved|^Governor Certifies", re.I), "executive-signature"),
    (re.compile(r"^Governor (Vetoed|Total Veto|Amendatory Veto)", re.I), "executive-veto"),
    (re.compile(r"^Governor (Item|Reduction|Item/Reduction) Veto", re.I), "executive-veto-line-item"),
    (re.compile(r"Override.*(Passed|Total Veto).*\d|Bill Becomes Law Notwithstanding|Total Veto Overridden", re.I), "veto-override-passage"),
    (re.compile(r"^Public Act", re.I), "became-law"),
]


def act_classes(desc):
    out = [c for r, c in ACT_CLASS if r.search(desc)]
    if "passage" in out and re.search(r"Amendment No\.", desc, re.I) and not re.search(r"Concurs", desc):
        out.remove("passage")
    return out


SPON = re.compile(r"^(?P<what>(?:Prefiled|Filed) with (?:the )?(?:Clerk|Secretary) by|Chief (?:House|Senate) Sponsor|"
                  r"(?:Alternate )?Chief Sponsor Changed to|(?:Added|Removed)(?: as)?(?: Alternate)?(?: Chief)? Co-Sponsor)\s+"
                  r"(?P<who>(?:Rep|Sen)\.\s+.+)$", re.I)


def sponsors_from_actions(acts, origin):
    """Sponsors in order: chief sponsor, other chamber's chief sponsor, chief co-sponsors, co-sponsors."""
    chief, alt, cco, co = None, None, [], []
    for a in acts:
        d = a[2]
        if re.match(r"^(House|Senate) (Floor|Committee) Amendment", d) or re.search(r"Amendment No\.", d[:40]):
            continue
        m = SPON.match(d)
        if not m:
            continue
        what, who = m.group("what").lower(), m.group("who").strip()
        ch = "house" if who.startswith("Rep") else "senate"
        name = re.sub(r"^(Rep|Sen)\.\s+", "", who).strip()
        if what.startswith(("prefiled", "filed")):
            if chief is None:
                chief = (name, ch)
        elif what.startswith("chief") and "changed" not in what:
            alt = (name, ch)
        elif "changed" in what:
            if "alternate" in what or ch != origin:
                alt = (name, ch)
            else:
                chief = (name, ch)
        else:
            lst = cco if "chief" in what else co
            if what.startswith("added"):
                if (name, ch) not in lst:
                    lst.append((name, ch))
            elif (name, ch) in lst:
                # "Removed Co-Sponsor" often follows "Added Chief Co-Sponsor": it ends only the plain co-sponsorship
                lst.remove((name, ch))
    out = []
    if chief:
        out.append((chief[0], chief[1], 1, "Chief Sponsor"))
    if alt:
        out.append((alt[0], alt[1], 1, "Chief %s Sponsor" % ("Senate" if alt[1] == "senate" else "House")))
    out += [(n, c, 0, "Chief Co-Sponsor") for n, c in cco]
    out += [(n, c, 0, "cosponsor") for n, c in co if (n, c) not in cco]
    return out


SPLIT = re.compile(r"\s*,(?!\s*(?:Jr|Sr|II|III|IV)\b)\s*|\s+and\s+")


def split_sponsors(text, ch, known, match, nkey):
    """'Rep. Edgar González, Jr.-Lilian Jiménez, Dagmara Avelar and Anna Moeller' -> [(name, chief co-sponsor?)] in order.
    The chief sponsor is joined to the next name by a hyphen, which hyphenated surnames also use, so a hyphen
    splits only where the names on both sides are known members."""
    text = re.sub(r"^\(?\s*(Rep|Sen)s?\.\s*", "", text.strip()).rstrip(") ").strip()
    if not text:
        return []
    ok = lambda nm: nm in known or nkey(nm) in match.idx      # a whole name as written somewhere, not a guess
    out = []
    for i, piece in enumerate(p.strip() for p in SPLIT.split(text) if p and p.strip()):
        # names hyphenated to the chief sponsor are the chief co-sponsors
        out += [(nm, i == 0 and j > 0) for j, nm in enumerate(split_hyphens(piece, ok))]
    return out


def split_hyphens(piece, ok):
    """'Diane Blair-Sherlock-Jaime M. Andrade, Jr.-Maura Hirschauer' -> three names: cut at hyphens so that every
    part is a known name, using as few cuts as possible (so hyphenated surnames stay whole)."""
    if "-" not in piece or ok(piece):
        return [piece]
    cuts = [(m.start(), m.end()) for m in re.finditer(r"\s*-\s*", piece)]
    starts = [0] + [e for _, e in cuts]
    ends = [s for s, _ in cuts] + [len(piece)]
    # best[i] = fewest parts covering the text before starts[i]; parts run from starts[i] to some ends[j], j >= i
    best = {0: []}
    for i in range(len(starts)):
        if i not in best:
            continue
        for j in range(i, len(ends)):
            part = piece[starts[i]:ends[j]].strip()
            if part and ok(part):
                cand = best[i] + [part]
                if j + 1 not in best or len(cand) < len(best[j + 1]):
                    best[j + 1] = cand
    return best.get(len(starts)) or [piece]


def parse_bill_xml(xml, U):
    """Status file -> parts of the bill record (title, actions, sponsor lists, synopses)."""
    title = _t((re.search(r"<shortdesc>(.*?)</shortdesc>", xml, re.S) or [None, ""])[1])
    acts = []
    body = (re.search(r"<actions>(.*?)</actions>", xml, re.S) or [None, ""])[1]
    for d, ch, a in re.findall(r"<statusdate>(.*?)</statusdate>\s*<chamber>(.*?)</chamber>\s*<action>(.*?)</action>", body, re.S):
        desc = U.DOTS.sub(" ", _t(a)).strip()
        who = "G" if re.match(r"(Governor|Gov\.)\b", desc) else {"House": "H", "Senate": "S"}.get(_t(ch), "")
        acts.append([_date(d), who, desc, act_classes(desc)])
    # sponsor lists: <sponsors> for the chamber of origin, <altsponsors> "(Sen. A-B, C)" for the other chamber
    blocks, head = [], ""
    for tag, val in re.findall(r"<(sponsorhead\d*|sponsors|altsponsors)>(.*?)</\1>", xml, re.S):
        if tag.startswith("sponsorhead"):
            head = _t(val)
            continue
        text = _t(val)
        ch = "senate" if text.lstrip("( ").startswith("Sen") or (re.search(r"Senate", head) and not text.startswith("Rep")) else "house"
        if text:
            blocks.append((ch, text))
    return {"t": title, "ac": acts, "sy": U.parse_synopsis(xml), "blocks": blocks}


def bill_sponsors(p, origin, match, fa, nkey):
    """[[member id, name, primary, classification]]: names and order from the status file's sponsor lists (the
    current sponsors), roles from the actions (chief co-sponsors). Falls back to the actions alone."""
    acts = p["ac"]
    from_acts = sponsors_from_actions(acts, origin)
    cco = {(n, c) for n, c, _, cls in from_acts if cls == "Chief Co-Sponsor"}
    known = {n for n, _, _, _ in from_acts}
    rows = []
    blocks = sorted(p.get("blocks") or [], key=lambda b: b[0] != origin)
    for ch, text in blocks:
        for i, (name, chief_co) in enumerate(split_sponsors(text, ch, known, match, nkey)):
            if i == 0:
                rows.append((name, ch, 1, "Chief Sponsor" if ch == origin else "Chief %s Sponsor" % ("Senate" if ch == "senate" else "House")))
            else:
                rows.append((name, ch, 0, "Chief Co-Sponsor" if chief_co or (name, ch) in cco else "cosponsor"))
    # a chamber whose list is missing from the file: take that chamber's sponsors from the actions
    listed = {ch for ch, _ in blocks}
    rows += [r for r in from_acts if r[1] not in listed]
    # chief sponsors first, then chief co-sponsors, then co-sponsors
    order = {"Chief Co-Sponsor": 1, "cosponsor": 2}
    rows = sorted(rows, key=lambda r: order.get(r[3], 0))
    out, seen = [], set()
    for name, ch, prim, cls in rows:
        if (name, ch) in seen:
            continue
        seen.add((name, ch))
        first = next((x[0] for x in acts if name in x[2]), "") or fa
        out.append([match(name, ch, first) or match(name, ch, "") or "", name, prim, cls])
    return out


def read_bills(U, ga, members, st, budget, deadline, log):
    """Read status files that changed since the last run. Returns requests used."""
    a = U.ASSEMBLIES[ga]
    used = 0
    try:
        listing = parse_listing(U.http_get(BASE + "/ftp/legislation/%d/BillStatus/XML/" % ga, tries=2, timeout=120, quiet=True).decode("utf-8", "replace"))
        used += 1
    except Exception as e:
        log("ilga.gov: could not read the bill status folder: %s" % repr(e)[:150])
        return used
    if st.get("ver") == 2:
        # version 2 filed joint resolutions under the status files' short types (SJ66 instead of SJR66): drop those
        # records and read their files again under the site's types
        for f in [f for f in st.get("mt", {}) if re.match(r"^\d+00(%s)\d" % "|".join(FTP_TYPE), f)]:
            del st["mt"][f]
        for d in (st.get("leg", {}), st.get("vh", {}), st.get("pdf", {})):
            for k in [k for k in d if re.match(r"^(%s)\d" % "|".join(FTP_TYPE), k)]:
                del d[k]
        bdir = os.path.join(U.OUT, "ga", str(ga), "bills")
        for f in os.listdir(bdir) if os.path.isdir(bdir) else []:
            if re.match(r"^(%s)-\d+\.json$" % "|".join(FTP_TYPE), f):
                os.remove(os.path.join(bdir, f))
        st["ver"] = VERSION
    if st.get("ver") != VERSION:           # the way bill files are read changed: read them all again
        st["mt"], st["ver"] = {}, VERSION
    mt = st.setdefault("mt", {})
    todo = [f for f, stamp in listing.items() if mt.get(f) != stamp]
    # House and Senate bills first, then the rest
    rank = lambda f: (0 if re.search(r"\d00(HB|SB)\d", f) else 1, f)
    todo.sort(key=rank)
    st["bills_left"] = len(todo)
    if not todo:
        st["bills_done"] = True
        return used
    match = U.Matcher(members)
    chunks, n, fails = {}, 0, 0
    for f in todo:
        if used >= budget or time.time() > deadline:
            break
        m = re.match(r"^%d00([A-Z]+)(\d+)\.xml$" % ga, f, re.I)
        if not m:
            mt[f] = listing[f]
            continue
        ty, num = m.group(1).upper(), int(m.group(2))
        ty = FTP_TYPE.get(ty, ty)
        try:
            time.sleep(PAUSE)
            raw = U.http_get(BASE + "/ftp/legislation/%d/BillStatus/XML/%s" % (ga, f), tries=2, timeout=40, quiet=True)
            used += 1
            fails = 0
        except Exception as e:
            used += 1
            fails += 1
            if fails >= 6:
                log("ilga.gov: stopping bill reads after 6 failures in a row (%s)" % repr(e)[:150])
                break
            continue
        try:
            xml = raw.decode("utf-8")
        except UnicodeDecodeError:
            xml = raw.decode("latin-1")
        p = parse_bill_xml(xml, U)
        path = U.chunk_path(ga, ty, num)
        if path not in chunks:
            chunks[path] = U.load(path, {})
        old = chunks[path].get(str(num)) or {}
        origin = "house" if ty.startswith("H") else "senate"
        acts = p["ac"]
        dates = [x[0] for x in acts if x[0]]
        sp = bill_sponsors(p, origin, match, min(dates) if dates else "", U.nkey)
        pa = ""
        for x in acts:
            mm = U.PA_RE.search(x[2])
            if mm:
                pa = mm.group(1)
        chunks[path][str(num)] = {
            "id": old.get("id", ""), "t": p["t"] or old.get("t", ""), "ab": old.get("ab", ""), "cl": CLASS.get(ty, old.get("cl") or "bill"),
            "ch": origin, "sp": sp, "fa": min(dates) if dates else "", "la": max(dates) if dates else "",
            "lt": acts[-1][2] if acts else "", "ac": acts, "v": old.get("v") or [], "pa": pa,
            "src": "%s/Legislation/BillStatus?DocNum=%d&GAID=%s&DocTypeID=%s&SessionID=%s&GA=%d" % (BASE, num, a["gaid"], ty, a["sessionid"], ga),
            "subj": old.get("subj") or [], "os": old.get("os", ""), "u": listing[f],
            "sy": p["sy"], "syd": datetime.now(timezone.utc).strftime("%Y-%m-%d"), "il": 1}
        mt[f] = listing[f]
        n += 1
        if n % 500 == 0:
            log("  ilga.gov: %d bill status files read" % n)
            for path2, obj in chunks.items():
                U.save(path2, obj)
    for path, obj in chunks.items():
        U.save(path, obj)
    st["bills_left"] = sum(1 for f, s in listing.items() if mt.get(f) != s)
    st["bills_done"] = st["bills_left"] == 0
    log("ilga.gov: %d bill status files read, %d still to read" % (n, st["bills_left"]))
    return used


# ---------------------------------------------------------------- roll call PDFs
def pdf_text(raw):
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
        f.write(raw)
    try:
        out = subprocess.run(["pdftotext", "-layout", f.name, "-"], capture_output=True, timeout=60)
        return out.stdout.decode("utf-8", "replace")
    finally:
        os.unlink(f.name)


def parse_rollcall(txt):
    """Text of a floor roll call PDF -> {no, date, motion, result, totals, votes: [(code, name)]}"""
    lines = [l.rstrip() for l in txt.splitlines()]
    out = {"no": "", "date": "", "motion": "", "result": "", "totals": {}, "votes": [], "ch": ""}
    m = re.search(r"\bNO\.\s*(\d+)", txt)
    out["no"] = m.group(1) if m else ""
    out["ch"] = "house" if re.search(r"HOUSE ROLL CALL", txt, re.I) else "senate" if re.search(r"Senate Vote|SENATE ROLL CALL", txt, re.I) else ""
    di = next((i for i, l in enumerate(lines) if re.match(r"^\s*[A-Z][a-z]{2} \d{1,2}, \d{4}\s*$", l)), None)
    ti = next((i for i, l in enumerate(lines) if re.search(r"\d+\s+YEAS\s+\d+\s+NAYS", l, re.I)), None)
    if di is not None:
        try:
            out["date"] = datetime.strptime(lines[di].strip(), "%b %d, %Y").strftime("%Y-%m-%d")
        except ValueError:
            pass
    if ti is not None:
        for num, word in re.findall(r"(\d+)\s+(YEAS|NAYS|PRESENT|NOT VOTING|EXCUSED|ABSENT)", lines[ti], re.I):
            out["totals"][word.upper()] = int(num)
    head = [l.strip() for l in lines[:di if di is not None else (ti or 0)] if l.strip() and not set(l.strip()) <= set("_-")]
    bi = next((i for i, l in enumerate(head) if re.search(r"^(HOUSE|SENATE) (BILL|RESOLUTION|JOINT)|^(House|Senate) (Bill|Resolution|Joint).*No\.|^(HOUSE|SENATE) .*RESOLUTION|APPOINTMENT|^(HJR|SJR|HR|SR|HB|SB|AM)\b", l, re.I)), None)
    rest = head[bi + 1:] if bi is not None else []
    if out["ch"] == "house" and rest and not re.search(r"READING|CONCUR|AMENDMENT|ADOPT|MOTION|OVERRIDE|VETO|RECEDE|CONFERENCE", rest[0], re.I):
        rest = rest[1:]                         # the House roll call repeats the bill's short title
    rest = [l for l in rest if not re.match(r"^(HOUSE|SENATE) (BILLS|RESOLUTIONS|JOINT RESOLUTIONS.*)$|^RESOLUTIONS$|^APPOINTMENTS?$", l, re.I)]
    if rest and rest[-1].upper() in RESULT_WORDS:
        out["result"] = rest.pop().upper()
    out["motion"] = " ".join(rest)
    # votes: codes split the entries, since columns can be one space apart ("Y Glowiak Hilton NV Loughran Cappel")
    for l in lines[(ti + 1) if ti is not None else 0:]:
        toks, cur = l.split(), None
        for t in toks:
            if t in CODES:
                if cur and cur[1]:
                    out["votes"].append((cur[0], " ".join(cur[1])))
                cur = [t, []]
            elif cur is not None:
                cur[1].append(t)
        if cur and cur[1]:
            out["votes"].append((cur[0], " ".join(cur[1])))
    out["votes"] = [(c, n) for c, n in out["votes"] if re.match(r"^[A-Za-zÀ-ÿ]", n)]
    return out


def motion_title(s):
    small = {"of", "in", "to", "the", "and", "on", "a", "an", "for", "by"}
    w = s.lower().split()
    return " ".join(x if (i and x in small) else x.capitalize() for i, x in enumerate(w))


def result_for(rc, acts, ch):
    """The result: from the roll call when it says, else from the bill's action for that day and tally."""
    if rc["result"]:
        return "fail" if rc["result"] in ("LOST", "FAILED", "NON-CONCURRED", "NOT ADOPTED", "REJECTED") else "pass"
    y, n = rc["totals"].get("YEAS"), rc["totals"].get("NAYS")
    for a in acts:
        if a[0] != rc["date"] or a[1] != ("H" if ch == "house" else "S"):
            continue
        t = TALLY.search(a[2])
        if t and int(t.group(1)) == y and int(t.group(2)) == n:
            if re.search(r"\b(Lost|Failed|Non-Concur|Not Adopted)\b", a[2], re.I):
                return "fail"
            return "pass"
    return ""


def read_votes(U, ga, members, st, budget, deadline, log):
    """Read new floor roll call PDFs for bills whose actions show more floor roll calls than have been read."""
    a = U.ASSEMBLIES[ga]
    used = 0
    leg, vh, pdfs, bad = st.setdefault("leg", {}), st.setdefault("vh", {}), st.setdefault("pdf", {}), st.setdefault("bad", {})
    todo = []
    today, recent = _days_ago(0), _days_ago(3)
    swept = {k: d for k, d in st.get("swept", {}).items() if d >= _days_ago(7)}
    st["swept"] = swept
    for ty, n, rec in U.all_bills(ga):
        key = ty + str(n)
        k = len(floor_tallies(rec.get("ac") or []))
        last = max((x[0] for x in rec.get("ac") or []), default="")
        if k and vh.get(key, -1) < k:
            todo.append((last, key, ty, n, rec, k))
        elif last >= recent and swept.get(key) != today:
            # daily safety check: any bill with an action in the last 3 days has its vote page looked at once a day,
            # which catches a roll call whose action shows no tally or was posted before its PDF was
            todo.append((last, key, ty, n, rec, max(k, vh.get(key, 0))))
    vfail = st.setdefault("vfail", {})
    # most recent activity first; bills whose pages failed in earlier updates go last, so they cannot block the rest
    todo.sort(key=lambda t: (-vfail.get(t[1], 0), t[0]), reverse=True)
    st["vote_bills_left"] = sum(1 for t in todo if vh.get(t[1], -1) < len(floor_tallies(t[4].get("ac") or [])))
    if not todo:
        st["votes_done"] = True
        return used
    match = U.Matcher(members)
    n_read, fails = 0, 0
    for _, key, ty, n, rec, k in todo:
        if used >= budget or time.time() > deadline:
            break
        q = "GAID=%s&DocNum=%d&DocTypeID=%s&SessionID=%s" % (a["gaid"], n, ty, a["sessionid"])
        try:
            if key not in leg:
                page = U.http_get(BASE + "/Legislation/BillStatus?DocNum=%d&GAID=%s&DocTypeID=%s&SessionID=%s&GA=%d" % (n, a["gaid"], ty, a["sessionid"], ga), tries=2, timeout=40, quiet=True).decode("utf-8", "replace")
                used += 1
                lm = re.search(r"LegId=([1-9]\d*)", page, re.I)
                if not lm:
                    vh[key] = k
                    continue
                leg[key] = lm.group(1)
            time.sleep(PAUSE)
            page = U.http_get(BASE + "/Legislation/BillStatus/VoteHistory?%s&LegId=%s" % (q, leg[key]), tries=2, timeout=40, quiet=True).decode("utf-8", "replace")
            used += 1
            fails = 0
        except Exception as e:
            used += 1
            fails += 1
            vfail[key] = vfail.get(key, 0) + 1
            if fails >= 6:
                log("ilga.gov: stopping vote reads after 6 failures in a row (%s; last %s)" % (repr(e)[:150], key))
                break
            continue
        vfail.pop(key, None)
        swept[key] = today
        hrefs = [h for h in re.findall(r'href="([^"]*votehistory/[^"]+\.pdf)"', page, re.I) if "committeevotes" not in h.lower()]
        hrefs = list(dict.fromkeys(hrefs))
        have = set(pdfs.get(key) or [])
        complete = True
        for h in hrefs:
            vid = h.rsplit("/", 1)[-1][:-4]
            if vid in have or vid in bad:
                continue
            if used >= budget:
                complete = False
                break
            url = BASE + "/Documents/legislation/" + h.split("/legislation/", 1)[-1] if "/legislation/" in h else BASE + "/" + h.lstrip("./")
            try:
                time.sleep(PAUSE)
                raw = U.http_get(url, tries=2, timeout=60, quiet=True)
                used += 1
            except Exception as e:
                used += 1
                complete = False
                continue
            try:
                rc = parse_rollcall(pdf_text(raw))
            except Exception as e:
                bad[vid] = "could not read: %r" % e
                continue
            ch = rc["ch"] or ("house" if "/house/" in h.lower() else "senate")
            rec_v = build_vote(U, ga, vid, url, rc, ch, ty + str(n), rec, match)
            if rec_v.get("warn"):
                log("  ilga.gov: %s %s: %s" % (key, vid, rec_v["warn"]))
            U.vote_put(ga, rec_v, STORE)
            have.add(vid)
            n_read += 1
        pdfs[key] = sorted(have)
        # done with this bill until its actions show another roll call; a roll call can be posted a few days after
        # the action, so a bill with fewer PDFs than tallies is looked at again for two weeks
        last = max((x[0] for x in floor_tallies(rec.get("ac") or [])), default="")
        if complete and (len(hrefs) >= k or last < _days_ago(14)):
            vh[key] = k
    U.vote_flush()
    st["vote_bills_left"] = sum(1 for ty, n, rec in U.all_bills(ga) if len(floor_tallies(rec.get("ac") or [])) and vh.get(ty + str(n), -1) < len(floor_tallies(rec.get("ac") or [])))
    st["votes_done"] = st["vote_bills_left"] == 0
    log("ilga.gov: %d roll call PDFs read; %d bills still to check for votes" % (n_read, st["vote_bills_left"]))
    return used


def build_vote(U, ga, vid, url, rc, ch, bkey, bill, match):
    a = U.ASSEMBLIES[ga]
    date = rc["date"] or ""
    rec = {"id": vid, "ga": ga, "ch": ch, "date": date, "b": bkey, "bt": (bill.get("t") or "")[:300], "m": motion_title(rc["motion"]),
           "mc": [], "r": result_for(rc, bill.get("ac") or [], ch), "v": {}, "x": [], "src": url, "no": rc["no"], "c": {}}
    presiding = (a.get("presiding") or {}).get(ch, "")
    for code, name in rc["votes"]:
        nm = presiding if re.match(r"^Mr\.?\s*(Speaker|President)$|^Madam\s*(Speaker|President)$", name, re.I) and presiding else name
        pid = match(nm, ch, date)
        if pid and pid not in rec["v"]:
            rec["v"][pid] = code
        else:
            rec["x"].append([name, code])
    cnt = {"Y": 0, "N": 0, "P": 0}
    for code, _ in rc["votes"]:
        if code in cnt:
            cnt[code] += 1
    rec["c"] = {"yes": cnt["Y"], "no": cnt["N"], "other": cnt["P"]}
    t = rc["totals"]
    if t and (t.get("YEAS") != cnt["Y"] or t.get("NAYS") != cnt["N"] or t.get("PRESENT", cnt["P"]) != cnt["P"]):
        rec["warn"] = "votes read (%d-%d-%d) differ from the official totals (%s-%s-%s)" % (cnt["Y"], cnt["N"], cnt["P"], t.get("YEAS"), t.get("NAYS"), t.get("PRESENT"))
    if not rec["v"]:
        rec["warn"] = "no votes could be read"
    return rec


# ---------------------------------------------------------------- comparison with Open States and the switch
def crosscheck(U, ga, st, log):
    """Compare ilga.gov roll calls with Open States' copies; returns True when the site should use ilga.gov."""
    os_votes = U.vote_all(ga, "votes")
    il_votes = U.vote_all(ga, STORE)
    def key(v):
        y = sum(1 for c in v["v"].values() if c == "Y") + sum(1 for x in v.get("x") or [] if x[1] == "Y")
        n = sum(1 for c in v["v"].values() if c == "N") + sum(1 for x in v.get("x") or [] if x[1] == "N")
        return (v.get("b"), v.get("ch"), (v.get("date") or "")[:10], y, n)
    il = {}
    for v in il_votes:
        il.setdefault(key(v), []).append(v)
    matched, agree, total, idmap, missing, differ = 0, 0, 0, {}, [], []
    for v in os_votes:
        hits = il.get(key(v)) or []
        if not hits:
            missing.append(v["id"])
            continue
        w = hits.pop(0)
        matched += 1
        idmap[v["id"]] = w["id"]
        cls = lambda c: c if c in ("Y", "N", "P") else "M"
        for pid, c in v["v"].items():
            if pid in w["v"]:
                total += 1
                if cls(c) == cls(w["v"][pid]):
                    agree += 1
                elif len(differ) < 20:
                    differ.append([w["id"], pid, c, w["v"][pid]])
    cov = matched / len(os_votes) if os_votes else 1.0
    agr = agree / total if total else 0.0
    warn = sum(1 for v in il_votes if v.get("w"))
    st["check"] = {"os_votes": len(os_votes), "ilga_votes": len(il_votes), "matched": matched, "coverage": round(cov, 4),
                   "member_agreement": round(agr, 4), "warnings": warn, "missing_sample": missing[:10], "differ_sample": differ}
    U.save(os.path.join(U.OUT, "ga", str(ga), "vote_idmap.json"), idmap)
    log("ilga.gov check: %d of %d Open States roll calls found on ilga.gov (%.1f%%); members agree on %.2f%% of votes; %d ilga.gov roll calls with warnings"
        % (matched, len(os_votes), 100 * cov, 100 * agr, warn))
    for vid, pid, a, b in differ[:5]:
        log("  differs: %s %s: Open States %s, ilga.gov %s" % (vid, pid, a, b))
    for v in [v for v in il_votes if v.get("w")][:5]:
        log("  warning: %s: %s" % (v["id"], v["w"]))
    force = os.environ.get("VOTE_SOURCE", "").lower()
    if force in ("ilga", "openstates"):
        return force == "ilga"
    return bool(st.get("bills_done") and st.get("votes_done") and cov >= 0.97 and agr >= 0.99)
