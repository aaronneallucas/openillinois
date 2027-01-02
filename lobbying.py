"""Illinois lobbying registrations from the state data portal (data.illinois.gov, Illinois Secretary of State).

The portal publishes only the past five registration years and drops the oldest each year. Years already saved here
are kept when they leave the portal, so the site's history grows.

Four datasets:
  xsv4-s6my  Active Lobbying Entities                       (entity, address)
  6nxu-giap  Active Lobbying Entities and Their Exclusive Lobbyists   (in-house lobbyists)
  66ef-btra  Active Lobbying Entities and Their Contractual Lobbyists (outside lobbyists hired)
  2hsr-n93j  Active Lobbying Entities and Their Clients

The site loads smaller files made from lobby.json (see site_files): list-<kind>.json for the Lobbyists page and
d/<kind><k>.json for the page of one entity (e), lobbyist (l), client (c) or outside lobbyist (o).

They are read through the portal's public API (no key needed) once a day and saved as data/lobby/lobby.json:
  ent  {entity id: [name, address, city, state, zip, phone]}
  lob  {lobbyist id: name}
  con  {contractual id: name}
  cli  {client id: name}
  ex   [[year, entity id, lobbyist id], ...]      in-house lobbyists
  ct   [[year, entity id, contractual id], ...]   outside lobbyists
  cl   [[year, entity id, client id], ...]
  er   [[year, entity id], ...]                   every year an entity registered, with or without lobbyists listed
"""
import json, os, time, urllib.parse
from datetime import datetime, timezone

PORTAL = "https://data.illinois.gov/resource/%s.json"
DATASETS = {"ent": "xsv4-s6my", "ex": "6nxu-giap", "ct": "66ef-btra", "cl": "2hsr-n93j"}
PAGE = 50000


def fetch_rows(http_get, ds, mock_dir=""):
    if mock_dir:
        with open(os.path.join(mock_dir, ds + ".json"), encoding="utf-8") as f:
            return json.load(f)
    rows, offset = [], 0
    while True:
        q = urllib.parse.urlencode({"$limit": PAGE, "$offset": offset, "$order": ":id"})
        page = json.loads(http_get(PORTAL % ds + "?" + q, {"Accept": "application/json"}, tries=3, timeout=120))
        rows += page
        if len(page) < PAGE:
            return rows
        offset += PAGE
        time.sleep(1)


def s(r, *keys):
    for k in keys:
        v = r.get(k)
        if v not in (None, ""):
            return str(v).strip()
    return ""


def keep_old_years(data, old):
    """Add back the years that are saved but no longer published (older than the oldest year on the portal)."""
    if not old or not data["years"]:
        return []
    first = min(data["years"])
    gone = sorted(y for y in old.get("years") or [] if y and y < first)
    if not gone:
        return []
    for k, names in (("ex", "lob"), ("ct", "con"), ("cl", "cli"), ("er", None)):
        rows = [r for r in old.get(k) or [] if r[0] < first]
        data[k] = sorted(rows + data[k])
        for r in rows:
            if r[1] in (old.get("ent") or {}):
                data["ent"].setdefault(r[1], old["ent"][r[1]])
            if names and r[2] in (old.get(names) or {}):
                data[names].setdefault(r[2], old[names][r[2]])
    data["years"] = sorted(set(data["years"]) | set(gone), reverse=True)
    return gone


FILES = 32


def site_files(out, d, save, save_dir):
    """Files for the Lobbyists page and for each entity, lobbyist, client and outside lobbyist."""
    years, every = d["years"], ["all"] + d["years"]
    E, L, C, H = {i: {} for i in d["ent"]}, {}, {}, {}
    for y, e in d.get("er") or []:
        E.setdefault(e, {}).setdefault(y, {"ex": [], "ct": [], "cl": []})
    for kind, back in (("ex", L), ("ct", H), ("cl", C)):
        for y, e, x in d[kind]:
            E.setdefault(e, {}).setdefault(y, {"ex": [], "ct": [], "cl": []})[kind].append(x)
            back.setdefault(x, {}).setdefault(y, []).append(e)
    counts = {y: [sum(1 for v in m.values() if y == "all" or y in v) for m in (E, L, C)] for y in every}
    u = lambda i, k, y: len({x for yy, v in E[i].items() if y in ("all", yy) for x in v[k]})
    hb = lambda i, y: len({e for yy, v in (H.get(i) or {}).items() if y in ("all", yy) for e in v})
    head = {"years": years, "counts": counts}
    p = lambda f: os.path.join(out, "lobby", f)
    # rows: [id, name, city, {year or "all": [in-house, outside, clients, hired by]}]
    save(p("list-e.json"), dict(head, rows=[[i, d["ent"][i][0], d["ent"][i][2], {y: [u(i, "ex", y), u(i, "ct", y), u(i, "cl", y), hb(i, y)]
                                            for y in every if y == "all" or y in E[i]}] for i in sorted(d["ent"], key=int)]))
    for k, M, names in (("l", L, d["lob"]), ("c", C, d["cli"])):
        used = sorted({e for v in M.values() for es in v.values() for e in es}, key=int)
        # rows: [id, name, {year: [entity ids]}]; ent = the entities' names
        save(p("list-%s.json" % k), dict(head, ent={e: (d["ent"].get(e) or [""])[0] for e in used},
                                         rows=[[i, names.get(i, ""), M[i]] for i in sorted(M, key=int)]))
    shards = {}

    def put(k, i, rec, refs):
        sh = shards.setdefault(k + str(int(i) % FILES), {"_n": {}})
        sh[i] = rec
        for r in sorted(refs):
            n = (d["ent"].get(r[1:]) or [None])[0] if r[0] == "e" else d[{"l": "lob", "c": "cli", "o": "con"}[r[0]]].get(r[1:])
            if n:
                sh["_n"][r] = n

    for i, a in d["ent"].items():
        ys, h = E[i], H.get(i) or {}
        refs = {"l" + x for v in ys.values() for x in v["ex"]} | {"c" + x for v in ys.values() for x in v["cl"]} | {"e" + e for es in h.values() for e in es}
        for v in ys.values():
            for x in v["ct"]:       # an outside lobbyist's id may be a registered entity's, an in-house lobbyist's, or neither
                refs |= {"o" + x, "e" + x} | ({"l" + x} if d["lob"].get(x) and d["lob"][x] == d["con"].get(x) else set())
        put("e", i, {"a": a, "y": ys, "h": h}, refs)
    for k, M, names in (("l", L, d["lob"]), ("c", C, d["cli"]), ("o", H, d["con"])):
        for i, v in M.items():
            h = (H.get(i) or {}) if k == "l" else {}
            put(k, i, {"n": names.get(i, ""), "y": v, "h": h}, {"e" + e for es in list(v.values()) + list(h.values()) for e in es})
    save_dir(p("d"), shards)


def update_lobbying(out, status, http_get, log, mock_dir=""):
    """Refresh data/lobby/lobby.json at most once a day."""
    st = status.setdefault("lobby", {})
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    path = os.path.join(out, "lobby", "lobby.json")
    if st.get("checked") == today and os.path.exists(path) and not mock_dir:
        return
    try:
        raw = {k: fetch_rows(http_get, ds, mock_dir) for k, ds in DATASETS.items()}
    except Exception as e:
        log("Lobbying: could not read the state data portal: %s" % repr(e)[:200])
        return
    if not raw["ent"]:
        log("Lobbying: the entity list came back empty; keeping the saved data")
        return
    ent, lob, con, cli = {}, {}, {}, {}
    ex, ct, cl, er = set(), set(), set(), set()
    years = set()
    for r in sorted(raw["ent"], key=lambda r: s(r, "ent_reg_year")):
        i = s(r, "ent_id", "entity_id")
        if not i:
            continue
        years.add(s(r, "ent_reg_year"))
        er.add((s(r, "ent_reg_year"), i))
        ent[i] = [s(r, "ent_name", "entity_name"), " ".join(x for x in (s(r, "ent_addr1"), s(r, "ent_addr2")) if x),
                  s(r, "ent_city"), s(r, "ent_st_abbr"), s(r, "ent_zip"), s(r, "ent_phone")]   # latest year wins
    def add_entity(i, name):
        if i and i not in ent:
            ent[i] = [name, "", "", "", "", ""]
    for r in raw["ex"]:
        y, e, l = s(r, "ent_reg_year"), s(r, "ent_id", "entity_id"), s(r, "lobbyist_id")
        if e and l:
            add_entity(e, s(r, "entity_name"))
            lob[l] = s(r, "lobbyist_name") or lob.get(l, "")
            ex.add((y, e, l)); years.add(y)
    for r in raw["ct"]:
        y, e, c = s(r, "ent_reg_year"), s(r, "entity_id", "ent_id"), s(r, "contractual_id")
        if e and c:
            add_entity(e, s(r, "entity_name"))
            con[c] = s(r, "contractual_name") or con.get(c, "")
            ct.add((y, e, c)); years.add(y)
    for r in raw["cl"]:
        y, e, c = s(r, "ent_reg_year"), s(r, "entity_id", "ent_id"), s(r, "client_id")
        if e and c:
            add_entity(e, s(r, "entity_name"))
            cli[c] = s(r, "client_name") or cli.get(c, "")
            cl.add((y, e, c)); years.add(y)
    years.discard("")
    data = {"updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "years": sorted(years, reverse=True),
            "ent": ent, "lob": lob, "con": con, "cli": cli,
            "ex": sorted(list(x) for x in ex), "ct": sorted(list(x) for x in ct), "cl": sorted(list(x) for x in cl),
            "er": sorted(list(x) for x in er)}
    try:
        with open(path, encoding="utf-8") as f:
            old = json.load(f)
    except FileNotFoundError:
        old = None                  # first run. Any other problem stops here, so saved years are never overwritten
    kept = keep_old_years(data, old)
    if kept:
        log("Lobbying: kept %s, no longer on the state data portal" % ", ".join(kept))
    ent, lob, con, cli = data["ent"], data["lob"], data["con"], data["cli"]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)
    st.update({"checked": today, "updated": data["updated"], "entities": len(ent), "lobbyists": len(lob), "contractual": len(con),
               "clients": len(cli), "rows": {k: len(v) for k, v in raw.items()}})
    log("Lobbying: %d entities, %d lobbyists, %d outside lobbyists, %d clients (%s)" % (len(ent), len(lob), len(con), len(cli), ", ".join(data["years"])))
