#!/usr/bin/env python3
"""Collect Illinois General Assembly data and build the site's data files.

Sources
  * ilga.gov (ilga.py) - each bill's status file (title, actions, sponsors, synopses) and the roll call PDF of
    every House and Senate floor vote. Reading the PDFs needs pdftotext (poppler-utils).
  * Open States API v3 (https://v3.openstates.org) - the site's first source for bills and votes. It keeps running
    for a General Assembly only until ilga.gov's roll calls are complete and agree with it (ilga.crosscheck), then
    stops. Needs a free API key in the OPENSTATES_API_KEY environment variable.
  * openstates/people on GitHub - every legislator, with districts, dates served, contact details and the other
    spellings of their name used in roll calls. Needs PyYAML (pip install pyyaml). No key needed.

Everything is written under data/. Run it as often as you like: each run reads only what changed since the last
run, stops at its request budgets, and then rebuilds every derived file from what is stored, so a run that stops
early never leaves the site half-built.

Environment
  OPENSTATES_API_KEY  required for bill and vote requests
  GAS                 General Assemblies to update, comma separated (default: the latest in ASSEMBLIES)
  REQ_BUDGET          max Open States API requests this run (default 60; the free tier allows 250 a day)
  REQ_PAUSE           seconds between API requests (default 6.5; the free tier allows 10 a minute)
  FULL_REFRESH        "1" re-reads every bill from the start (uses many requests; spread over several runs)
  RUN_LIMIT_MIN       stop starting new requests after this many minutes (default 50)
  PEOPLE_DIR          optional local copy of openstates/people/data/il (instead of downloading from GitHub)
  ILGA_BUDGET         max ilga.gov requests for bill status files and roll call PDFs this run (default 2500; 0 skips)
  ILGA_MINUTES        minutes of the run for ilga.gov (default 60% of RUN_LIMIT_MIN)
  ILGA_PAUSE          seconds between ilga.gov requests (default 0.2)
  VOTE_SOURCE         "ilga" or "openstates" to choose the site's vote source by hand (default: automatic)
  HEAR_BUDGET         max ilga.gov page requests for committee hearings and witness slips this run (default 1500; 0 skips)
  OS_MOCK_DIR         testing only: read API responses from JSON files in this folder instead of the web
"""
import csv, io, json, os, re, ssl, subprocess, sys, tempfile, time, unicodedata, urllib.error, urllib.parse, urllib.request
from datetime import datetime, timezone

# General Assemblies this site knows about. Add an entry to collect another one (see README).
# session = Open States' session identifier; start = inauguration day; years = label shown on the site.
ASSEMBLIES = {
    104: {"session": "104th", "start": "2025-01-08", "end": "2027-01-13", "years": "2025–2027",
          # ilga.gov's ids for this General Assembly, and who presides ("Mr. Speaker", "Mr. President" in roll calls)
          "gaid": "18", "sessionid": "114", "presiding": {"house": "Welch", "senate": "Harmon"}},
}
SEATS = {"house": 118, "senate": 59}
JURISDICTION = "ocd-jurisdiction/country:us/state:il/government"
API = "https://v3.openstates.org"
OUT = "data"
PER_PAGE = 20
CHUNK = 1000          # bills per file (data/ga/<ga>/bills/<TYPE>-<k>.json)

T0 = time.time()
KEY = os.environ.get("OPENSTATES_API_KEY", "").strip()
# Open States' free tier allows 10 requests a minute and 250 a day (api-v3 auth.py, "default" tier)
BUDGET = int(os.environ.get("REQ_BUDGET") or 60)
PAUSE = float(os.environ.get("REQ_PAUSE") or 6.5)
RUN_LIMIT = float(os.environ.get("RUN_LIMIT_MIN") or 50) * 60
FULL = os.environ.get("FULL_REFRESH", "") in ("1", "true", "yes")
MOCK = os.environ.get("OS_MOCK_DIR", "")
used = 0
log_lines = []


def log(*a):
    s = " ".join(str(x) for x in a)
    print(s, flush=True)
    log_lines.append(s)


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------- files
def load(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)


# ---------------------------------------------------------------- web
class OutOfBudget(Exception):
    pass


# Some servers (ilga.gov among them) send their certificate without the intermediate certificate that links it to
# a trusted root. Browsers download the missing one from the address in the certificate ("CA Issuers"); Python does
# not, and fails with CERTIFICATE_VERIFY_FAILED. This does what browsers do, and the connection is still verified.
SSL_CTX = {}


def _certs_pem(raw):
    """Certificates in any of the forms CAs publish (DER, PEM, or a PKCS#7 bundle such as .p7c) -> PEM text."""
    for args in (["x509", "-inform", "DER"], ["x509", "-inform", "PEM"], ["pkcs7", "-inform", "DER", "-print_certs"], ["pkcs7", "-inform", "PEM", "-print_certs"]):
        try:
            out = subprocess.run(["openssl"] + args, input=raw, capture_output=True, timeout=20)
        except Exception:
            break                            # no openssl program; fall back below
        if out.returncode == 0 and b"-----BEGIN CERTIFICATE-----" in out.stdout:
            return "".join(re.findall(r"-----BEGIN CERTIFICATE-----.+?-----END CERTIFICATE-----\n?", out.stdout.decode("ascii", "replace"), re.S))
    if raw.lstrip().startswith(b"-----BEGIN CERTIFICATE"):
        return raw.decode("ascii", "replace")
    try:
        pem = ssl.DER_cert_to_PEM_cert(raw)
        ssl.create_default_context().load_verify_locations(cadata=pem)   # checks that it really is one certificate
        return pem
    except Exception:
        return ""


def _issuers(pem):
    with tempfile.NamedTemporaryFile("w", suffix=".pem", delete=False) as f:
        f.write(pem)
    try:
        return list(ssl._ssl._test_decode_cert(f.name).get("caIssuers") or [])
    except Exception:
        return []
    finally:
        os.unlink(f.name)


def ssl_context_for(host):
    """A verifying SSL context that also trusts the intermediate certificates the server forgot to send."""
    if host in SSL_CTX:
        return SSL_CTX[host]
    SSL_CTX[host] = None
    try:
        pem = ssl.get_server_certificate((host, 443), timeout=20)
    except TypeError:                       # Python < 3.10 has no timeout argument
        pem = ssl.get_server_certificate((host, 443))
    except Exception as e:
        log("  could not read the certificate of", host, repr(e)[:120])
        return None
    chain, todo = "", _issuers(pem)
    for _ in range(3):                      # at most three missing levels
        if not todo:
            break
        url = todo.pop(0)
        try:
            with urllib.request.urlopen(url, timeout=20) as r:
                raw, ctype = r.read(), r.headers.get("Content-Type", "")
        except Exception as e:
            log("  could not download intermediate certificate", url, repr(e)[:120])
            break
        cert = _certs_pem(raw)
        if not cert:
            log("  could not read the certificate at %s (%s, %d bytes, starts %r)" % (url, ctype, len(raw), raw[:16]))
            break
        log("  %s: intermediate certificate from %s" % (host, url))
        chain += cert
        first = re.search(r"-----BEGIN CERTIFICATE-----.+?-----END CERTIFICATE-----", cert, re.S).group(0)
        todo = _issuers(first + "\n")
    if not chain:
        return None
    ctx = ssl.create_default_context()
    try:
        ctx.load_verify_locations(cadata=chain)
    except ssl.SSLError as e:
        log("  could not use the intermediate certificate for", host, repr(e)[:120])
        return None
    SSL_CTX[host] = ctx
    log("  %s: added the intermediate certificate it does not send" % host)
    return ctx


def http_get(url, headers=None, tries=4, timeout=90, quiet=False):
    h = {"User-Agent": "OpenIllinois data collector (GitHub Actions)"}
    h.update(headers or {})
    last = None
    host = urllib.parse.urlsplit(url).hostname or ""
    for i in range(tries + 1):
        if i == tries and not (isinstance(last, urllib.error.URLError) and isinstance(getattr(last, "reason", None), ssl.SSLCertVerificationError)):
            break
        try:
            ctx = SSL_CTX.get(host)
            with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=timeout, context=ctx) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            last = e
            if e.code == 429:
                wait = int(e.headers.get("Retry-After") or 0) or 60 * (i + 1)
                log("  rate limited (429); waiting", wait, "s")
                if i == tries - 1:
                    raise OutOfBudget("rate limited")
                time.sleep(wait)
            elif e.code >= 500 and i < tries - 1:
                time.sleep(10 * (i + 1))
            elif e.code >= 500:
                raise
            else:
                if quiet:
                    raise
                try:
                    detail = e.read().decode("utf-8", "replace")[:300]
                except Exception:
                    detail = ""
                log("  HTTP %s from %s: %s" % (e.code, url.split("?")[0], detail))
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            last = e
            if isinstance(getattr(e, "reason", None), ssl.SSLCertVerificationError) and host not in SSL_CTX:
                if ssl_context_for(host):
                    continue                # try again at once with the completed chain
            elif i < tries - 1:
                time.sleep(10 * (i + 1))
    raise last


def api(path, params):
    """One Open States API request (counts against the budget). params may hold lists (repeated keys)."""
    global used
    if used >= BUDGET:
        raise OutOfBudget("request budget used")
    if time.time() - T0 > RUN_LIMIT:
        raise OutOfBudget("run time limit")
    used += 1
    if MOCK:
        return mock_api(path, params)
    if not KEY:
        raise SystemExit("OPENSTATES_API_KEY is not set")
    q = urllib.parse.urlencode(params, doseq=True)
    if used > 1:
        time.sleep(PAUSE)
    return json.loads(http_get(API + path + "?" + q, {"X-API-KEY": KEY, "Accept": "application/json"}))


def mock_api(path, params):
    """Testing: data/mock files named like bills-<page>.json, read in order of updated_at."""
    if path.startswith("/jurisdictions"):
        return load(os.path.join(MOCK, "jurisdiction.json"))
    allb = load(os.path.join(MOCK, "bills.json"), [])
    since = params.get("updated_since") or ""
    allb = sorted([b for b in allb if b["updated_at"] >= since], key=lambda b: b["updated_at"])
    page, per = int(params.get("page", 1)), int(params.get("per_page", 10))
    chunk = allb[(page - 1) * per: page * per]
    return {"results": chunk, "pagination": {"page": page, "per_page": per, "max_page": max(1, -(-len(allb) // per)), "total_items": len(allb)}}


# ---------------------------------------------------------------- names and people
# Legislators come from the openstates/people repository on GitHub (one YAML file per person). Each file lists
# the person's roles with dates and districts, and the other spellings of their name that appear in roll calls
# ("Ortiz, Aaron", "Turner, D."), which the Open States bulk files use instead of IDs.
PARTY = {"democratic": "D", "democrat": "D", "republican": "R"}
PEOPLE_REPO = "openstates/people"
PEOPLE_DIR = os.environ.get("PEOPLE_DIR", "")   # optional local copy of openstates/people/data/il


def party_code(p):
    p = (p or "").strip().lower()
    return PARTY.get(p, "I" if p else "")


def fold(s):
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    s = re.sub(r'"[^"]*"|\([^)]*\)', " ", s)          # nicknames in quotes or parentheses
    s = re.sub(r"[^a-z, ]", " ", s.replace("-", " ").replace(".", " "))
    s = re.sub(r"\s*,\s*", ", ", s)
    return re.sub(r"\s+", " ", s).strip(" ,")


SUFFIX = {"jr", "sr", "ii", "iii", "iv"}


def split_name(name):
    """'Didech, Daniel' / 'Daniel Didech' / 'Gonzalez Jr., Edgar' -> (last, first)"""
    s = fold(name)
    if "," in s:
        last, first = s.split(",", 1)
    else:
        parts = [w for w in s.split() if w not in SUFFIX]
        if not parts:
            return "", ""
        last, first = parts[-1], " ".join(parts[:-1])
    last = " ".join(w for w in last.split() if w not in SUFFIX)
    return last.strip(), first.strip()


def nkey(name):
    return " ".join(w for w in fold(name).replace(",", " , ").split() if w not in SUFFIX).replace(" ,", ",")


def d10(x):
    return str(x or "")[:10]


def serving(m, ch, date):
    """True if the member held a seat in chamber ch on date (YYYY-MM-DD)."""
    date = d10(date)
    for r in m.get("roles") or []:
        if (not ch or r[0] == ch) and (not date or ((not r[2] or r[2] <= date) and (not r[3] or r[3] >= date))):
            return True
    return False


def role_at(m, ch, date):
    date = d10(date)
    best = None
    for r in m.get("roles") or []:
        if r[0] == ch and (not date or ((not r[2] or r[2] <= date) and (not r[3] or r[3] >= date))):
            best = r
    if not best:
        rs = [r for r in m.get("roles") or [] if r[0] == ch]
        best = rs[-1] if rs else None
    return best


class Matcher:
    """Finds the member behind a name as written in a roll call or sponsor list, for a chamber and date."""
    def __init__(self, members):
        self.members = members
        self.idx = {}
        for pid, m in members.items():
            names = {m.get("n", ""), m.get("f", "") + " " + m.get("l", ""), m.get("l", "") + ", " + m.get("f", "")}
            names.update(m.get("al") or [])
            names.update({split_name(x)[0] for x in list(names) if x})   # bare last names ("Simmons" for "Simmons, Mike")
            for nm in names:
                k = nkey(nm)
                if k:
                    self.idx.setdefault(k, set()).add(pid)
        self.cache = {}

    def __call__(self, name, ch, date=""):
        ck = (name, ch, d10(date))
        if ck in self.cache:
            return self.cache[ck]
        pid = self._match(name, ch, date)
        self.cache[ck] = pid
        return pid

    def _match(self, name, ch, date):
        ms = self.members
        pool = [p for p, m in ms.items() if serving(m, ch, date)]
        if not pool:
            pool = [p for p, m in ms.items() if serving(m, ch, "")]
        c = [p for p in self.idx.get(nkey(name), ()) if p in pool]
        if len(c) == 1:
            return c[0]
        last, first = split_name(name)
        whole = fold(name).replace(",", "")
        c = [p for p in pool if nkey(ms[p].get("l", "")) in (last, whole)]
        if len(c) > 1 and first:
            c2 = [p for p in c if fold(ms[p].get("f", "")).startswith(first[:1])]
            c = c2 or c
            if len(c) > 1:
                c2 = [p for p in c if fold(ms[p].get("f", "")).startswith(first.split()[0])]
                c = c2 or c
        if len(c) == 1:
            return c[0]
        c = [p for p in pool if nkey(ms[p].get("l", "")).split()[-1:] == last.split()[-1:]] if last else []
        if len(c) == 1 and (not first or fold(ms[c[0]].get("f", "")).startswith(first[:1])):
            return c[0]
        return None


def person_from_yaml(y):
    roles = []
    for r in y.get("roles") or []:
        t = {"lower": "house", "upper": "senate"}.get(r.get("type"))
        if t:
            roles.append([t, str(r.get("district") or ""), d10(r.get("start_date")), d10(r.get("end_date"))])
    roles.sort(key=lambda r: r[2])
    party = (y.get("party") or [{}])[-1].get("name", "")
    off = {o.get("classification"): o for o in y.get("offices") or []}
    links = [l.get("url", "") for l in y.get("links") or []]
    home = next((l.get("url") for l in y.get("links") or [] if l.get("note") == "homepage" and "ilga.gov" not in l.get("url", "")), "") or \
        next((u for u in links if u and "ilga.gov" not in u), "") or (links[-1] if links else "")
    ids = y.get("ids") or {}
    return {"n": y.get("name", ""), "f": y.get("given_name", "") or "", "l": y.get("family_name", "") or "", "p": party_code(party),
            "img": y.get("image", "") or "", "em": y.get("email", "") or "", "roles": roles,
            "ca": (off.get("capitol") or {}).get("address", ""), "cv": (off.get("capitol") or {}).get("voice", ""),
            "da": (off.get("district") or {}).get("address", ""), "dv": (off.get("district") or {}).get("voice", ""),
            "x": {k: ids[k] for k in ("twitter", "facebook", "instagram", "youtube") if ids.get(k)}, "w": home,
            "al": sorted({o.get("name", "") for o in y.get("other_names") or [] if o.get("name")})}


def in_any_ga(roles):
    for r in roles:
        for a in ASSEMBLIES.values():
            if (not r[2] or r[2] <= a["end"]) and (not r[3] or r[3] >= a["start"]):
                return True
    return False


def update_people(members, seen):
    """Read changed legislator files from openstates/people. seen = {path: sha} of files already read."""
    try:
        import yaml
    except ImportError:
        log("PyYAML is not installed (pip install pyyaml); keeping the saved member list")
        return
    files = []   # (path, sha, loader)
    if PEOPLE_DIR:
        for sub in ("legislature", "retired"):
            d = os.path.join(PEOPLE_DIR, sub)
            for f in sorted(os.listdir(d)) if os.path.isdir(d) else []:
                p = os.path.join(d, f)
                files.append((sub + "/" + f, str(os.path.getmtime(p)), lambda p=p: open(p, encoding="utf-8").read()))
    else:
        hdr = {"Accept": "application/vnd.github+json"}
        if os.environ.get("GITHUB_TOKEN"):
            hdr["Authorization"] = "Bearer " + os.environ["GITHUB_TOKEN"]
        for sub in ("legislature", "retired"):
            try:
                listing = json.loads(http_get("https://api.github.com/repos/%s/contents/data/il/%s" % (PEOPLE_REPO, sub), hdr))
            except Exception as e:
                log("Could not list legislators on GitHub (%s): %s" % (sub, e))
                return
            for it in listing:
                if it.get("name", "").endswith(".yml"):
                    files.append((sub + "/" + it["name"], it.get("sha", ""), lambda u=it.get("download_url"): http_get(u).decode("utf-8")))
    current, read = set(), 0
    for path, sha, get in files:
        m = re.search(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.yml$", path)
        if not m:
            continue
        pid = "ocd-person/" + m.group(1)
        if path.startswith("legislature/"):
            current.add(pid)
        if seen.get(path) == sha and (pid in members or path.startswith("retired/")):
            continue
        try:
            y = yaml.safe_load(get())
        except Exception as e:
            log("  could not read", path, e)
            continue
        read += 1
        seen[path] = sha
        p = person_from_yaml(y)
        if in_any_ga(p["roles"]) or pid in members:
            members.setdefault(pid, {}).update(p)
    for pid, m in members.items():
        m["cur"] = pid in current
        last = (m.get("roles") or [None])[-1]
        if last:
            m["ch"], m["d"] = last[0], last[1]
    log("Legislators: %d files read, %d members kept, %d current" % (read, len(members), len(current & set(members))))


# ---------------------------------------------------------------- bills
BILL_RE = re.compile(r"^\s*([A-Z]+)\s*0*(\d+)\s*$")


def bill_key(identifier):
    m = BILL_RE.match((identifier or "").upper().replace(" ", " "))
    return (m.group(1), int(m.group(2))) if m else (None, None)


def chunk_path(ga, ty, n):
    return os.path.join(OUT, "ga", str(ga), "bills", "%s-%d.json" % (ty, (n - 1) // CHUNK))


VOTE_CODE = {"yes": "Y", "no": "N", "other": "P", "present": "P", "not voting": "NV", "excused": "E", "absent": "A", "abstain": "P"}
ORG_CH = {"lower": "house", "upper": "senate"}
ACT_CH = {"lower": "H", "upper": "S", "executive": "G"}
DOTS = re.compile(r"(?:\s*\.){3,}\s*")   # dot leaders such as "Public Act . . . . . 104-0012"
PA_RE = re.compile(r"(?:Public Act|\bPA)[\s.]*(\d{2,3}-\d{3,4})", re.I)   # also "Governor Item/Reduction Veto PA 104-0464"


def short_id(ocd):
    return (ocd or "").split("/")[-1]


# ---- floor votes are kept in small files under data/ga/<ga>/<store>/
#   votes       Open States roll calls, by the first character of the vote id (16 files)
#   votes_ilga  ilga.gov roll calls, by bill type and hundred ("HB-0" = HB 1 to HB 100)
# The site reads the store named in assemblies.json ("vdir"); build() uses VOTES_FROM.
VSTORE, VDIRTY = {}, set()
VOTES_FROM = "votes"


def vote_key(vid, store="votes"):
    if store == "votes":
        return (vid[:1] or "_").lower()
    m = re.search(r"^\d{3}00([A-Z]+?)0*(\d+)", vid)
    return "%s-%d" % (m.group(1), (int(m.group(2)) - 1) // 100) if m else "_"


def vote_path(ga, key, store="votes"):
    return os.path.join(OUT, "ga", str(ga), store, key + ".json")


def vote_bucket(ga, vid, store="votes"):
    key = vote_key(vid, store)
    if (ga, store, key) not in VSTORE:
        VSTORE[(ga, store, key)] = load(vote_path(ga, key, store), {}) or {}
    return key, VSTORE[(ga, store, key)]


def pack_vote(rec):
    """Internal form {pid: code} + dist {pid: district} -> stored form {uuid: [code, district]}."""
    out = {k: v for k, v in rec.items() if k not in ("v", "dist", "_dirty", "warn")}
    dist = rec.get("dist") or {}
    out["v"] = {short_id(p): [c, dist.get(p, "")] for p, c in rec["v"].items()}
    if rec.get("warn"):
        out["w"] = rec["warn"]
    return out


def unpack_vote(rec):
    out = dict(rec)
    out["v"] = {"ocd-person/" + u: x[0] for u, x in rec.get("v", {}).items()}
    out["dist"] = {"ocd-person/" + u: x[1] for u, x in rec.get("v", {}).items() if x[1]}
    return out


def vote_put(ga, rec, store="votes"):
    key, b = vote_bucket(ga, rec["id"], store)
    b[rec["id"]] = pack_vote(rec)
    VDIRTY.add((ga, store, key))


def vote_has(ga, vid, store="votes"):
    return vid in vote_bucket(ga, vid, store)[1]


def vote_all(ga, store="votes"):
    d = os.path.join(OUT, "ga", str(ga), store)
    for f in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        if f.endswith(".json") and (ga, store, f[:-5]) not in VSTORE:
            VSTORE[(ga, store, f[:-5])] = load(os.path.join(d, f), {}) or {}
    return [unpack_vote(r) for (g, st, _), b in VSTORE.items() if g == ga and st == store for r in b.values()]


def vote_flush():
    for ga, store, key in sorted(VDIRTY):
        save(vote_path(ga, key, store), VSTORE[(ga, store, key)])
    VDIRTY.clear()


def process_bill(ga, b, members, match, chunks, votes_written):
    ty, n = bill_key(b.get("identifier"))
    if not ty:
        return
    path = chunk_path(ga, ty, n)
    if path not in chunks:
        chunks[path] = load(path, {})
    ch = ORG_CH.get(((b.get("from_organization") or {}).get("classification")), "house" if ty.startswith("H") else "senate")
    sp = []
    for s in b.get("sponsorships") or []:
        per = s.get("person") or {}
        pid = per.get("id") or ""
        if pid:
            remember_person(members, per, s.get("name"))
        else:
            # sponsors can be added after filing, so try the filing date first and then the whole General Assembly
            pid = match(s.get("name") or "", "", b.get("first_action_date") or "") or match(s.get("name") or "", "", "") or ""
        sp.append([pid, s.get("name") or per.get("name") or "", 1 if s.get("primary") else 0, s.get("classification") or ""])
    acts = []
    pa = ""
    for a in sorted(b.get("actions") or [], key=lambda a: (a.get("date") or "", a.get("order") or 0)):
        desc = DOTS.sub(" ", a.get("description") or "").strip()
        m = PA_RE.search(desc)
        if m:
            pa = m.group(1)
        who = "G" if re.match(r"(Governor|Gov\.)\b", desc) else ACT_CH.get((a.get("organization") or {}).get("classification"), "")
        acts.append([(a.get("date") or "")[:10], who, desc, a.get("classification") or []])
    vids = []
    for v in b.get("votes") or []:
        rec = floor_vote(ga, v, ty + str(n), b.get("title") or "", members, match)
        if rec:
            vote_put(ga, rec)
            votes_written.add(rec["id"])
            vids.append(rec["id"])
    old = chunks[path].get(str(n)) or {}
    for vid in old.get("v") or []:          # keep votes saved earlier that this response no longer lists
        if vid not in vids and vote_has(ga, vid):
            vids.append(vid)
    ab = ""
    for x in b.get("abstracts") or []:
        if x.get("abstract"):
            ab = x["abstract"].strip()
            break
    src = ""
    for x in b.get("sources") or []:
        if x.get("url"):
            src = x["url"]
            break
    if old.get("il"):
        # ilga.gov's status file owns this record; Open States only adds its ids, subjects and votes
        old.update({"id": short_id(b.get("id")), "ab": ab, "subj": b.get("subject") or [], "os": b.get("openstates_url") or "", "v": vids})
        chunks[path][str(n)] = old
        return
    chunks[path][str(n)] = {
        "id": short_id(b.get("id")), "t": b.get("title") or "", "ab": ab, "cl": (b.get("classification") or [""])[0],
        "ch": ch, "sp": sp, "fa": (b.get("first_action_date") or "")[:10], "la": (b.get("latest_action_date") or "")[:10],
        "lt": DOTS.sub(" ", b.get("latest_action_description") or "").strip(), "ac": acts, "v": vids, "pa": pa, "src": src or old.get("src", ""),
        "subj": b.get("subject") or [], "os": b.get("openstates_url") or "", "u": b.get("updated_at") or "",
        "sy": old.get("sy"), "syd": old.get("syd")}


def remember_person(members, per, fallback_name=""):
    pid = per.get("id")
    if not pid:
        return
    if pid in members:
        return
    m = members.setdefault(pid, {"cur": False, "n": per.get("name") or fallback_name or "", "p": party_code(per.get("party"))})
    role = per.get("current_role") or {}
    if role.get("org_classification") in ORG_CH:
        m["ch"], m["d"] = ORG_CH[role["org_classification"]], str(role.get("district") or "")
        m["roles"] = [[m["ch"], m["d"], "", ""]]


def floor_vote(ga, v, bkey, btitle, members, match):
    org = v.get("organization") or {}
    ch = ORG_CH.get(org.get("classification"))
    people = v.get("votes") or []
    if not ch:
        # committee or unknown body; floor votes list (nearly) the whole chamber
        return None
    if len(people) < SEATS[ch] * 0.5:
        return None
    rec = {"id": short_id(v.get("id")), "ga": ga, "ch": ch, "date": v.get("start_date") or "", "b": bkey,
           "bt": btitle[:300], "m": v.get("motion_text") or "", "mc": v.get("motion_classification") or [],
           "r": (v.get("result") or "").lower(), "v": {}, "x": [], "src": ""}
    for s in v.get("sources") or []:
        if s.get("url"):
            rec["src"] = s["url"]
            break
    rec["c"] = {(c.get("option") or "").lower(): c.get("value") for c in v.get("counts") or []}
    for pv in people:
        code = VOTE_CODE.get((pv.get("option") or "").lower(), "P")
        per = pv.get("voter") or {}
        pid = per.get("id")
        if pid:
            remember_person(members, per, pv.get("voter_name"))
        else:
            pid = match(pv.get("voter_name") or "", ch, rec["date"])
        if pid:
            rec["v"][pid] = code
        else:
            rec["x"].append([pv.get("voter_name") or "", code])
    return rec


DAILY_CAP = int(os.environ.get("REQ_DAILY") or 240)     # Open States free tier: 250 requests a day


def daily_budget(status):
    """Requests left today (UTC), so frequent runs never pass the free tier's daily limit."""
    global BUDGET
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    d = status.setdefault("api_day", {})
    if d.get("date") != day:
        d.clear()
        d.update({"date": day, "used": 0})
    BUDGET = max(0, min(BUDGET, DAILY_CAP - d["used"]))
    return d


def collect(ga, members, status):
    """Read bills changed since the saved cursor, newest changes last, until the budget runs out."""
    st = status.setdefault("ga", {}).setdefault(str(ga), {})
    a = ASSEMBLIES[ga]
    if not st.get("session"):
        st["session"] = a["session"]
        try:
            j = api("/jurisdictions/" + JURISDICTION, {"include": "legislative_sessions"})
            ids = [s.get("identifier") for s in j.get("legislative_sessions") or []]
            if a["session"] not in ids:
                guess = [i for i in ids if i and i.startswith(str(ga))]
                log("Session %r not found at Open States; sessions: %s" % (a["session"], ids))
                if guess:
                    st["session"] = guess[0]
            st["sessions_seen"] = ids
        except OutOfBudget:
            raise
        except Exception as e:
            log("Could not check session names:", e)
    if FULL:
        st["cursor"], st["page"] = "", 1
        st["backfill_done"] = False
    cursor, page = st.get("cursor") or "", int(st.get("page") or 1)
    match = Matcher(members)
    chunks, votes_written, n_bills = {}, set(), 0
    try:
        while True:
            params = {"jurisdiction": JURISDICTION, "session": st["session"], "sort": "updated_asc", "per_page": PER_PAGE, "page": page,
                      "include": ["sponsorships", "actions", "votes", "abstracts", "sources"]}
            if cursor:
                # the API reads this with Python's fromisoformat, which (on its Python 3.9) rejects "Z" and time zones
                params["updated_since"] = re.sub(r"[Zz]|[+-]\d\d:?\d\d$", "", cursor)[:19]
            j = api("/bills", params)
            res = j.get("results") or []
            pg = j.get("pagination") or {}
            for b in res:
                process_bill(ga, b, members, match, chunks, votes_written)
                n_bills += 1
            last_u = max([b.get("updated_at") or "" for b in res] or [""])
            if not res or page >= int(pg.get("max_page") or 1):
                st["cursor"], st["page"] = (last_u or cursor), 1
                st["backfill_done"] = True
                break
            # move the cursor forward when the page made progress; otherwise step to the next page
            if last_u and last_u > cursor:
                cursor, page = last_u, 1
            else:
                page += 1
            st["cursor"], st["page"] = cursor, page
    except OutOfBudget as e:
        log("Stopped reading bills: %s" % e)
    except Exception as e:
        log("Error while reading bills:", repr(e))
    finally:
        for path, obj in chunks.items():
            save(path, obj)
        vote_flush()
    st["last_run_bills"] = n_bills
    st["last_run_votes"] = len(votes_written)
    log("GA %d: %d bills read, %d floor votes saved, cursor %s" % (ga, n_bills, len(votes_written), st.get("cursor")))


# ---------------------------------------------------------------- synopses from ilga.gov
# Each bill's status file on the General Assembly's FTP site has the Legislative Reference Bureau synopsis as
# introduced and a synopsis of every amendment ("House Floor Amendment No. 1", "Conference Committee Report No. 1").
# Fiscal and other notes in the same file are skipped.
ILGA_XML = ["https://www.ilga.gov/ftp/legislation/{ga}/BillStatus/XML/{ga}00{ty}{n:04d}.xml",
            "https://my.ilga.gov/ftp/legislation/{ga}/BillStatus/XML/{ga}00{ty}{n:04d}.xml"]   # same files; second is a fallback
SYN_BUDGET = int(os.environ.get("SYN_BUDGET") or 3000)
SYN_PAUSE = float(os.environ.get("SYN_PAUSE") or 0.25)
TAG_RE = re.compile(r"<(synopsistitle|SynopsisText)>(.*?)</\1>", re.S | re.I)


def parse_synopsis(xml):
    m = re.search(r"<synopsis>(.*)</synopsis>", xml, re.S | re.I)
    body = m.group(1) if m else xml
    out, title = [], None
    for tag, val in TAG_RE.findall(body):
        val = re.sub(r"<[^>]+>", " ", val)
        val = val.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"').replace("&apos;", "'")
        if tag.lower() == "synopsistitle":
            title = re.sub(r"\s+", " ", val).strip()
            continue
        text = "\n".join(re.sub(r"[ \t]+", " ", p).strip() for p in re.split(r"\n\s*\n", val.strip()))
        text = re.sub(r"\n{2,}", "\n", text).strip()
        t = title or ""
        if re.search(r"\bNote\b", t):
            continue                     # fiscal, judicial, home rule ... notes
        if text and not any(x[0] == t for x in out):
            out.append([t, text])
    return out


def fetch_synopses(ga, status):
    """Read synopses for bills that have none yet or have had new actions since they were read."""
    st = status.setdefault("ga", {}).setdefault(str(ga), {})
    base = os.path.join(OUT, "ga", str(ga), "bills")
    if not os.path.isdir(base) or SYN_BUDGET <= 0:
        return
    todo = []
    for f in sorted(os.listdir(base)):
        mm = re.match(r"^([A-Z]+)-\d+\.json$", f)
        if not mm:
            continue
        for n, rec in (load(os.path.join(base, f), {}) or {}).items():
            if rec.get("syd") and rec.get("la", "") <= rec["syd"]:
                continue
            # bills with floor votes first, then the most recent activity
            todo.append((0 if rec.get("v") else 1, "" if rec.get("syd") else "0", rec.get("la", ""), mm.group(1), int(n)))
    rank = {"HB": 0, "SB": 0, "HJR": 1, "SJR": 1, "HJRCA": 1, "SJRCA": 1, "HR": 2, "SR": 2}
    todo.sort(key=lambda t: (rank.get(t[3], 3), t[0], -int(t[2].replace("-", "") or 0)))   # bills first, voted ones first
    chunks, done, fails, tried, miss, found, today = {}, 0, 0, 0, 0, False, datetime.now(timezone.utc).strftime("%Y-%m-%d")
    log("Synopses: %d bills to read from ilga.gov (up to %d this run)" % (len(todo), SYN_BUDGET))
    for _, _, _, ty, n in todo:
        if done >= SYN_BUDGET or time.time() - T0 > RUN_LIMIT:
            break
        raw, got404, err = None, 0, ""
        for tpl in ILGA_XML:
            url = tpl.format(ga=ga, ty=ty, n=n)
            try:
                raw = http_get(url, tries=1, timeout=20, quiet=True)
                break
            except urllib.error.HTTPError as e:
                got404 += e.code == 404
                err = "HTTP %s" % e.code
            except Exception as e:
                err = repr(e)[:150]
        tried += 1
        if raw is None and got404 == len(ILGA_XML):
            if not found:
                # no file yet this run: maybe the address is wrong, so don't mark the bill as having no synopsis
                miss += 1
                if miss >= 30:
                    log("Synopses: the first %d bills all returned 404; ilga.gov may have moved the files (%s)" % (miss, url))
                    break
                continue
            raw = b""                    # no status file for this item (some resolutions and appointments)
        if raw is None:
            fails += 1
            if fails == 1 or fails % 5 == 0:
                log("  synopsis for %s%d failed: %s" % (ty, n, err))
            if fails >= 6:
                log("Synopses: stopping after %d failures in a row; ilga.gov may be down or refusing GitHub's servers" % fails)
                break
            continue
        fails = 0
        if raw and not found:
            log("  first synopsis read: %s%d (%.1f s since start)" % (ty, n, time.time() - T0))
        if raw:
            found = True
        xml = raw.decode("utf-8") if b"UTF-8" in raw[:80].upper() else raw.decode("latin-1")
        path = chunk_path(ga, ty, n)
        if path not in chunks:
            chunks[path] = load(path, {})
        rec = chunks[path].get(str(n))
        if rec is None:
            continue
        rec["sy"] = parse_synopsis(xml) if xml else (rec.get("sy") or [])
        rec["syd"] = today
        done += 1
        if done % 100 == 0:
            log("  %d synopses read (%.0f min)" % (done, (time.time() - T0) / 60))
            for p, obj in chunks.items():      # save as we go, so a cancelled run keeps its work
                save(p, obj)
        time.sleep(SYN_PAUSE)
    for p, obj in chunks.items():
        save(p, obj)
    left = max(0, len(todo) - done)
    st["synopses_left"] = left
    log("Synopses: %d bills read from ilga.gov, %d still to read" % (done, left))


# ---------------------------------------------------------------- derived files
def all_bills(ga):
    base = os.path.join(OUT, "ga", str(ga), "bills")
    out = []
    if not os.path.isdir(base):
        return out
    for f in sorted(os.listdir(base)):
        m = re.match(r"^([A-Z]+)-\d+\.json$", f)
        if not m:
            continue
        for n, rec in (load(os.path.join(base, f), {}) or {}).items():
            out.append((m.group(1), int(n), rec))
    return out


def status_of(ty, rec):
    acts = rec.get("ac") or []
    cls = [set(a[3]) for a in acts]
    if rec.get("pa") or any("became-law" in c for c in cls):
        return "law"
    vetoed = any("executive-veto" in c or "executive-veto-line-item" in c for c in cls)
    over = any("veto-override-passage" in c for c in cls)
    passed = {a[1] for a, c in zip(acts, cls) if "passage" in c and a[1] in ("H", "S")}
    if ty in ("HR", "SR"):
        return "adopted" if passed else "introduced"
    if vetoed and not over:
        return "vetoed"
    if len(passed) >= 2 or any("executive-receipt" in c for c in cls):
        return "passed"
    if passed:
        return "passed1"
    return "introduced"


def short_title(rec):
    t = (rec.get("t") or "").strip()
    return t[:160]


def build(ga, members):
    g = os.path.join(OUT, "ga", str(ga))
    bills = all_bills(ga)
    # ---- votes
    votes = [v for v in vote_all(ga, VOTES_FROM) if v.get("ch") in SEATS]
    # each bill lists the roll calls in the store the site uses
    byb = {}
    for v in sorted(votes, key=lambda v: (v.get("date") or "", v["id"])):
        byb.setdefault(v.get("b"), []).append(v["id"])
    changed = {}
    for ty, n, rec in bills:
        want = byb.get(ty + str(n), [])
        if (rec.get("v") or []) != want:
            rec["v"] = want
            changed.setdefault(chunk_path(ga, ty, n), {})[str(n)] = want
    for path, fix in changed.items():
        obj = load(path, {})
        for k, want in fix.items():
            if k in obj:
                obj[k]["v"] = want
        save(path, obj)
    # resolve people that could only be matched by name after the roster grew
    match = Matcher(members)
    for v in votes:
        if v.get("x"):
            keep = []
            for name, code in v["x"]:
                pid = match(name, v["ch"], v.get("date"))
                if pid and pid not in v["v"]:
                    v["v"][pid] = code
                else:
                    keep.append([name, code])
            if len(keep) != len(v["x"]):
                v["x"] = keep
                v["_dirty"] = 1
    infer_districts(votes, members)
    # each voter's district on the day of the vote (the vote page draws its map from this)
    for v in votes:
        dist = {}
        for pid in v["v"]:
            r = role_at(members.get(pid) or {}, v["ch"], v.get("date"))
            if r and r[1]:
                dist[pid] = r[1]
        if dist != v.get("dist") or v.pop("_dirty", None):
            v["dist"] = dist
            vote_put(ga, v, VOTES_FROM)
    vote_flush()
    votes.sort(key=lambda v: (v.get("date") or "", v["id"]))
    dirs = {}
    for ch in SEATS:
        vs = [v for v in votes if v["ch"] == ch]
        idx, cols = [], []
        pids = set()
        for v in vs:
            c = {"dY": 0, "dN": 0, "rY": 0, "rN": 0, "iY": 0, "iN": 0, "P": 0, "NV": 0, "E": 0}
            maj = {}
            for pid, code in v["v"].items():
                p = (members.get(pid, {}).get("p") or "I").lower()
                if code in ("Y", "N"):
                    c[p + code] = c.get(p + code, 0) + 1
                elif code == "P":
                    c["P"] += 1
                elif code == "E":
                    c["E"] += 1
                else:
                    c["NV"] += 1
            for p in "dri":
                y, n = c[p + "Y"], c[p + "N"]
                maj[p] = "Y" if y > n else "N" if n > y else ""
            for _, code in v.get("x") or []:      # voters Open States could not match to anyone
                if code == "P":
                    c["P"] += 1
                elif code == "E":
                    c["E"] += 1
                elif code not in ("Y", "N"):
                    c["NV"] += 1
            yes = c["dY"] + c["rY"] + c["iY"] + sum(1 for _, k in v.get("x") or [] if k == "Y")
            no = c["dN"] + c["rN"] + c["iN"] + sum(1 for _, k in v.get("x") or [] if k == "N")
            idx.append({"id": v["id"], "date": v.get("date"), "b": v.get("b"), "t": (v.get("bt") or "")[:160], "m": v.get("m"),
                        "r": v.get("r"), "yes": yes, "no": no, "p": c["P"], "nv": c["NV"], "ex": c["E"],
                        "dY": c["dY"], "dN": c["dN"], "rY": c["rY"], "rN": c["rN"], "iY": c["iY"], "iN": c["iN"]})
            cols.append((v, maj, c))
            pids.update(v["v"].keys())
        # matrix: one character per vote for every member who appears in this chamber
        rows = {}
        for pid in sorted(pids):
            p = (members.get(pid, {}).get("p") or "I").lower()
            s = []
            for v, maj, c in cols:
                code = v["v"].get(pid)
                if code is None:
                    s.append("-")
                elif code in ("Y", "N"):
                    s.append(code if maj.get(p) and maj[p] != code else code.lower())
                elif code == "P":
                    s.append("p")
                elif code == "E":
                    s.append("e")
                else:
                    s.append("m")
            rows[pid] = "".join(s)
        save(os.path.join(g, ch, "index.json"), list(reversed(idx)))
        save(os.path.join(g, ch, "matrix.json"), {"votes": [v["id"] for v, _, _ in cols], "members": rows})
        # stats per member
        for pid, s in rows.items():
            p = (members.get(pid, {}).get("p") or "I").lower()
            mav = 0
            for (v, maj, c), ch_ in zip(cols, s):
                if ch_ in "YN":
                    mav += abs(c[p + "Y"] - c[p + "N"])
            dirs[(pid, ch)] = {"ch": ch, "eligible": sum(1 for x in s if x != "-"), "missed": s.count("m"), "excused": s.count("e"), "present": s.count("p"),
                         "against": sum(1 for x in s if x in "YN"), "partyVotes": sum(1 for x in s if x in "yYnN"), "maverick": mav,
                         "yes": sum(1 for x in s if x in "yY"), "no": sum(1 for x in s if x in "nN")}
    # ---- bills: lists, sponsorships, stats
    lists, spons, recent = {}, {}, []
    intro = {"house": {}, "senate": {}}
    laws = {}
    for ty, n, rec in bills:
        st = status_of(ty, rec)
        chief = next((s for s in rec.get("sp") or [] if s[2]), (rec.get("sp") or [None])[0])
        row = [n, short_title(rec), chief[1] if chief else "", chief[0] if chief else "", rec.get("fa", ""), rec.get("la", ""),
               (rec.get("lt") or "")[:140], st, rec.get("pa", ""), len(rec.get("v") or [])]
        lists.setdefault(ty, []).append(row)
        recent.append([ty] + row)
        if rec.get("fa"):
            d = intro[rec.get("ch") or "house"]
            d[rec["fa"]] = d.get(rec["fa"], 0) + 1
        if rec.get("pa"):
            ld = next((a[0] for a in rec.get("ac") or [] if PA_RE.search(a[2])), rec.get("la", ""))
            if ld:
                laws[ld] = laws.get(ld, 0) + 1
        for s in rec.get("sp") or []:
            if not s[0]:
                continue
            e = spons.setdefault(s[0], {"sp": [], "co": []})
            e["sp" if s[2] else "co"].append([ty + str(n), short_title(rec), rec.get("fa", ""), st, rec.get("la", "")])
    bdir = os.path.join(g, "billlist")
    os.makedirs(bdir, exist_ok=True)
    for f in os.listdir(bdir):
        os.remove(os.path.join(bdir, f))
    for ty, rows in lists.items():
        rows.sort(key=lambda r: r[0])
        save(os.path.join(bdir, ty + ".json"), rows)
    recent.sort(key=lambda r: (r[6] or "", r[0], r[1]), reverse=True)
    save(os.path.join(bdir, "_recent.json"), recent[:600])
    save(os.path.join(bdir, "_types.json"), {ty: len(r) for ty, r in sorted(lists.items(), key=lambda kv: -len(kv[1]))})
    # sponsored / cosponsored bills, 16 files keyed by the first character of the member id
    mdir = os.path.join(g, "members")
    os.makedirs(mdir, exist_ok=True)
    for f in os.listdir(mdir):
        os.remove(os.path.join(mdir, f))
    buckets = {}
    for pid, e in spons.items():
        u = short_id(pid)
        buckets.setdefault(u[:1], {})[u] = e
    for k, b in buckets.items():
        save(os.path.join(mdir, k + ".json"), b)
    # ---- directory: everyone who voted or sponsored in this GA
    # one entry per member and chamber (someone appointed from the House to the Senate appears in both)
    a = ASSEMBLIES[ga]
    keys = set(dirs)
    for pid in spons:
        if not any(k[0] == pid for k in keys):
            m = members.get(pid) or {}
            r = [x for x in m.get("roles") or [] if (not x[2] or x[2] <= a["end"]) and (not x[3] or x[3] >= a["start"])]
            keys.add((pid, (r[-1][0] if r else m.get("ch")) or "house"))
    out = []
    for pid, ch in keys:
        m = members.get(pid) or {}
        st = dirs.get((pid, ch))
        rs = [x for x in m.get("roles") or [] if x[0] == ch and (not x[2] or x[2] <= a["end"]) and (not x[3] or x[3] >= a["start"])]
        r = rs[-1] if rs else None
        cur = bool(m.get("cur")) and bool(r) and not r[3]
        out.append({"id": pid, "n": m.get("n", ""), "l": m.get("l") or split_name(m.get("n", ""))[0].title(), "p": m.get("p", ""),
                    "ch": ch, "d": (r[1] if r else m.get("d", "")), "cur": cur, "img": m.get("img", ""),
                    "from": r[2] if r else "", "to": r[3] if r else "",
                    "s": st, "sp": len((spons.get(pid) or {}).get("sp", [])), "co": len((spons.get(pid) or {}).get("co", []))})
    out.sort(key=lambda r: (r["ch"], r["l"].lower(), r["id"]))
    save(os.path.join(g, "directory.json"), {"members": out})
    vday = {"house": {}, "senate": {}}
    for v in votes:
        d = (v.get("date") or "")[:10]
        if d:
            vday[v["ch"]][d] = vday[v["ch"]].get(d, 0) + 1
    totals = {"bills": len(bills), "votes": {c: sum(vday[c].values()) for c in SEATS}, "laws": sum(laws.values()),
              "types": {ty: len(r) for ty, r in lists.items()}}
    save(os.path.join(g, "stats.json"), {"introduced": intro, "laws": laws, "votes": vday, "totals": totals})
    return totals


def infer_districts(votes, members):
    """A member whose district is unknown takes the one district that is empty on every vote they cast."""
    for ch in SEATS:
        unknown = {pid for v in votes if v["ch"] == ch for pid in v["v"] if not role_at(members.get(pid) or {}, ch, v.get("date"))}
        for pid in unknown:
            cands = None
            for v in votes:
                if v["ch"] != ch or pid not in v["v"]:
                    continue
                taken = {(role_at(members.get(q) or {}, ch, v.get("date")) or [0, None])[1] for q in v["v"] if q != pid}
                empty = {str(i) for i in range(1, SEATS[ch] + 1)} - taken
                cands = empty if cands is None else cands & empty
            if cands and len(cands) == 1:
                d = next(iter(cands))
                m = members.setdefault(pid, {})
                m["roles"] = (m.get("roles") or []) + [[ch, d, "", ""]]
                m["ch"], m["d"], m["dguess"] = ch, d, 1
                log("  district inferred for", members[pid].get("n"), "->", ch, d)


# ---------------------------------------------------------------- main
def load_state():
    status = load(os.path.join(OUT, "status.json"), {}) or {}
    members = (load(os.path.join(OUT, "members.json"), {}) or {}).get("members") or {}
    seen = load(os.path.join(OUT, "people_seen.json"), {}) or {}
    return status, members, seen


def finish(status, members, seen):
    """Rebuild every derived file and save the state."""
    global VOTES_FROM
    totals, vdir = {}, {}
    src = status.get("vote_source") or {}
    for ga in sorted(ASSEMBLIES):
        VOTES_FROM = vdir[ga] = "votes_ilga" if src.get(str(ga)) == "ilga" else "votes"
        if os.path.isdir(os.path.join(OUT, "ga", str(ga))):
            totals[ga] = build(ga, members)
    save(os.path.join(OUT, "members.json"), {"updated": now_iso(), "members": members})
    save(os.path.join(OUT, "people_seen.json"), seen)
    save(os.path.join(OUT, "assemblies.json"), {"latest": max(ASSEMBLIES), "assemblies": [
        dict(ga=ga, years=a["years"], start=a["start"], end=a["end"], session=a["session"], vdir=vdir.get(ga, "votes"),
             done=bool(status.get("ga", {}).get(str(ga), {}).get("backfill_done")), totals=totals.get(ga, {}))
        for ga, a in sorted(ASSEMBLIES.items(), reverse=True)]})
    status["updated"] = now_iso()
    status["requests_last_run"] = used
    status["log"] = log_lines[-40:]
    save(os.path.join(OUT, "status.json"), status)
    log("Done: %d API requests in %.0f s" % (used, time.time() - T0))


ILGA_BUDGET = int(os.environ.get("ILGA_BUDGET") or 2500)          # ilga.gov requests per run (bills, then roll calls)
ILGA_MINUTES = float(os.environ.get("ILGA_MINUTES") or RUN_LIMIT / 60 * 0.6)   # share of the run for ilga.gov, so hearings still get a turn


def main():
    global VOTES_FROM
    os.makedirs(OUT, exist_ok=True)
    status, members, seen = load_state()
    gas = [int(x) for x in re.split(r"[,\s]+", os.environ.get("GAS", "")) if x.strip()] or [max(ASSEMBLIES)]
    update_people(members, seen)
    import ilga
    src = status.setdefault("vote_source", {})
    force = os.environ.get("VOTE_SOURCE", "").lower()
    if force in ("ilga", "openstates"):          # set by hand from the workflow's "vote_source" choice
        for ga in gas:
            src[str(ga)] = force
    # 1. Open States: only until a General Assembly has switched to ilga.gov
    day = daily_budget(status)
    os_gas = [ga for ga in gas if src.get(str(ga)) != "ilga"]
    if os_gas:
        log("Open States: %d requests allowed this run (%d used today)" % (BUDGET, day["used"]))
    for ga in os_gas:
        if ga not in ASSEMBLIES:
            log("Unknown General Assembly %s; add it to ASSEMBLIES first" % ga)
            continue
        if not KEY and not MOCK:
            log("OPENSTATES_API_KEY is not set; skipping Open States")
            break
        try:
            collect(ga, members, status)
        except OutOfBudget as e:
            log("Stopped:", e)
    # 2. ilga.gov: bill status files (titles, actions, sponsors, synopses), then floor roll call PDFs
    deadline = min(T0 + RUN_LIMIT, time.time() + ILGA_MINUTES * 60)
    for ga in gas:
        if ga not in ASSEMBLIES or ILGA_BUDGET <= 0:
            continue
        spath = os.path.join(OUT, "ga", str(ga), "ilga", "state.json")
        st = load(spath, {}) or {}
        try:
            # bills get at most 55% of the requests and time while roll calls are still waiting, so both move forward;
            # whatever bills leave unused goes to roll calls
            share = 0.55 if st.get("votes_done") is not True else 1.0
            bill_deadline = time.time() + (deadline - time.time()) * share
            n = ilga.read_bills(sys.modules[__name__], ga, members, st, int(ILGA_BUDGET * share), bill_deadline, log)
            ilga.read_votes(sys.modules[__name__], ga, members, st, ILGA_BUDGET - n, deadline, log)
        except Exception as e:
            log("ilga.gov: update failed:", repr(e)[:300])
        finally:
            vote_flush()
        if src.get(str(ga)) != "ilga":
            try:
                if ilga.crosscheck(sys.modules[__name__], ga, st, log):
                    src[str(ga)] = "ilga"
                    log("GA %d: switching the site's votes to ilga.gov" % ga)
            except Exception as e:
                log("ilga.gov check failed:", repr(e)[:300])
        save(spath, st)
        # a short summary for status.json (the full state is in ilga/state.json)
        status.setdefault("ilga", {})[str(ga)] = {k: st.get(k) for k in ("bills_left", "bills_done", "vote_bills_left", "votes_done", "check")}
        latest = {}
        for v in vote_all(ga, ilga.STORE):
            if (v.get("date") or "") > latest.get(v.get("ch"), ""):
                latest[v.get("ch")] = v.get("date") or ""
        status["ilga"][str(ga)]["latest"] = latest
    try:
        import lobbying
        lobbying.update_lobbying(OUT, status, http_get, log, os.environ.get("LOBBY_MOCK_DIR", ""))
    except Exception as e:
        log("Lobbying: update failed:", repr(e)[:200])
    try:
        import hearings
        budget = int(os.environ.get("HEAR_BUDGET") or 1500)
        for ga in gas:
            if ga == max(ASSEMBLIES) and budget > 0:        # ilga.gov lists hearings for the current General Assembly
                hearings.collect(sys.modules[__name__], ga, status, budget)
        for ga in sorted(ASSEMBLIES):
            hearings.flag(sys.modules[__name__], ga)
    except Exception as e:
        log("Hearings: update failed:", repr(e)[:300])
    day["used"] += used
    finish(status, members, seen)


if __name__ == "__main__":
    main()
