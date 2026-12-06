"""Illinois lobbying registrations from the state data portal (data.illinois.gov, Illinois Secretary of State).

Four datasets, each covering the past five registration years:
  xsv4-s6my  Active Lobbying Entities                       (entity, address)
  6nxu-giap  Active Lobbying Entities and Their Exclusive Lobbyists   (in-house lobbyists)
  66ef-btra  Active Lobbying Entities and Their Contractual Lobbyists (outside lobbyists hired)
  2hsr-n93j  Active Lobbying Entities and Their Clients

They are read through the portal's public API (no key needed) once a day and saved as data/lobby/lobby.json:
  ent  {entity id: [name, address, city, state, zip, phone]}
  lob  {lobbyist id: name}
  con  {contractual id: name}
  cli  {client id: name}
  ex   [[year, entity id, lobbyist id], ...]      in-house lobbyists
  ct   [[year, entity id, contractual id], ...]   outside lobbyists
  cl   [[year, entity id, client id], ...]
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
    ex, ct, cl = set(), set(), set()
    years = set()
    for r in sorted(raw["ent"], key=lambda r: s(r, "ent_reg_year")):
        i = s(r, "ent_id", "entity_id")
        if not i:
            continue
        years.add(s(r, "ent_reg_year"))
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
            "ex": sorted(list(x) for x in ex), "ct": sorted(list(x) for x in ct), "cl": sorted(list(x) for x in cl)}
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)
    st.update({"checked": today, "updated": data["updated"], "entities": len(ent), "lobbyists": len(lob), "contractual": len(con),
               "clients": len(cli), "rows": {k: len(v) for k, v in raw.items()}})
    log("Lobbying: %d entities, %d lobbyists, %d outside lobbyists, %d clients (%s)" % (len(ent), len(lob), len(con), len(cli), ", ".join(data["years"])))
