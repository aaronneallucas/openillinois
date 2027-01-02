#!/usr/bin/env python3
"""Collect Illinois General Assembly data and build the site's data files.

Sources
  * ilga.gov (ilga.py) - each bill's status file (title, actions, sponsors, synopses) and the roll call PDF of
    every House and Senate floor vote. Reading the PDFs needs pdftotext (poppler-utils).
  * ilga.gov (hearings.py) - committee hearings and witness slips.
  * data.illinois.gov (lobbying.py) - lobbying registrations.
  * openstates/people on GitHub - every legislator, with districts, dates served, contact details and the other
    spellings of their name used in roll calls. Needs PyYAML (pip install pyyaml). No key needed.

General Assemblies are worked out from the calendar: a new one starts on the second Wednesday of January of every
odd year. Around a changeover the old, current and next ones are all collected (see active_gas). Everything about
one General Assembly is kept under data/ga/<number>/, because bill numbers, districts, committees and even a
member's party or chamber can differ from one to the next. When nothing more can happen in an old one, it is closed:
its files are built one last time and never touched again.

Each run reads only what changed since the last run, stops at its budgets, and then rebuilds the files the site
loads, so a run that stops early never leaves the site half-built.

Environment
  GAS                 General Assemblies to collect, comma separated (default: see active_gas)
  REBUILD             "1" rebuilds the files of closed General Assemblies too
  RUN_LIMIT_MIN       stop starting new requests after this many minutes (default 50)
  PEOPLE_DIR          optional local copy of openstates/people/data/il (instead of downloading from GitHub)
  ILGA_BUDGET         max ilga.gov requests for bill status files and roll call PDFs this run (default 2500; 0 skips)
  ILGA_MINUTES        minutes of the run for ilga.gov (default 60% of RUN_LIMIT_MIN)
  ILGA_PAUSE          seconds between ilga.gov requests (default 0.2)
  HEAR_BUDGET         max ilga.gov page requests for committee hearings and witness slips this run (default 1500; 0 skips)
  TODAY               testing only: pretend it is this day (YYYY-MM-DD)
"""
import json, os, re, ssl, subprocess, sys, tempfile, time, unicodedata, urllib.error, urllib.parse, urllib.request
from datetime import date as Date, datetime, timedelta, timezone

FIRST_GA = 104                 # the oldest General Assembly on the site
SEATS = {"house": 118, "senate": 59}
OUT = "data"
CHUNK = 50                     # bills per file (data/ga/<ga>/bills/<TYPE>-<k>.json), so a bill page loads little else
LAYOUT = 2                     # raise when the files build() writes change, so closed General Assemblies are rebuilt once

T0 = time.time()
RUN_LIMIT = float(os.environ.get("RUN_LIMIT_MIN") or 50) * 60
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
    """Write a JSON file, unless it already says exactly that (so commits hold only real changes)."""
    text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    try:
        with open(path, encoding="utf-8") as f:
            if f.read() == text:
                return
    except (OSError, ValueError):
        pass
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def save_dir(d, files):
    """Write {name: object} as the .json files of a folder and remove any other .json file in it."""
    for name, obj in files.items():
        save(os.path.join(d, name + ".json"), obj)
    for f in os.listdir(d) if os.path.isdir(d) else []:
        if f.endswith(".json") and f[:-5] not in files:
            os.remove(os.path.join(d, f))


# ---------------------------------------------------------------- General Assemblies
def today():
    """Today's date in Illinois (near enough)."""
    return os.environ.get("TODAY") or (datetime.now(timezone.utc) - timedelta(hours=6)).strftime("%Y-%m-%d")


def days_from(day, n):
    return (datetime.strptime(day, "%Y-%m-%d") + timedelta(days=n)).strftime("%Y-%m-%d")


def ga_start(ga):
    """Second Wednesday of January: the 104th started on January 8, 2025, the 105th on January 13, 2027."""
    y = 2025 + 2 * (ga - 104)
    first = Date(y, 1, 1)
    return Date(y, 1, 1 + (2 - first.weekday()) % 7 + 7).isoformat()


def ga_info(ga):
    y = 2025 + 2 * (ga - 104)
    return {"start": ga_start(ga), "end": ga_start(ga + 1), "years": "%d–%d" % (y, y + 2), "gaid": "", "sessionid": ""}


def current_ga():
    ga = FIRST_GA
    while ga_start(ga + 1) <= today():
        ga += 1
    return ga


def active_gas():
    """The current General Assembly; the next one from 60 days before it starts (bills are filed early); and the
    previous one for 240 days after it ends (its last bills are still being signed and its records corrected)."""
    c = current_ga()
    out = [c]
    if days_from(ga_start(c + 1), -60) <= today():
        out.append(c + 1)
    if c > FIRST_GA and today() <= days_from(ga_start(c), 240):
        out.append(c - 1)
    return out


ASSEMBLIES = {}                # {number: ga_info}, filled by set_assemblies


def set_assemblies(status, extra=()):
    have = [int(d) for d in (os.listdir(os.path.join(OUT, "ga")) if os.path.isdir(os.path.join(OUT, "ga")) else []) if d.isdigit()]
    for ga in sorted(set(have) | set(active_gas()) | set(extra)):
        ASSEMBLIES[ga] = ga_info(ga)
        ASSEMBLIES[ga].update((status.get("ilga_ids") or {}).get(str(ga)) or ({"gaid": "18", "sessionid": "114"} if ga == 104 else {}))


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
        m["cur"] = pid in current or bool(m.get("prov"))
        last = (m.get("roles") or [None])[-1]
        if last:
            m["ch"], m["d"] = last[0], last[1]
    log("Legislators: %d files read, %d members kept, %d current" % (read, len(members), len(current & set(members))))


# ---------------------------------------------------------------- bills
def chunk_path(ga, ty, n):
    return os.path.join(OUT, "ga", str(ga), "bills", "%s-%d.json" % (ty, (n - 1) // CHUNK))


DOTS = re.compile(r"(?:\s*\.){3,}\s*")   # dot leaders such as "Public Act . . . . . 104-0012"
PA_RE = re.compile(r"(?:Public Act|\bPA)[\s.]*(\d{2,3}-\d{3,4})", re.I)   # also "Governor Item/Reduction Veto PA 104-0464"


def short_id(ocd):
    return (ocd or "").split("/")[-1]


# ---- floor votes: data/ga/<ga>/votes/<bill type>-<hundred>.json ("HB-0" = HB 1 to HB 100). A vote's id is the name of
# its roll call PDF, which starts with the General Assembly (10400HB0022_04092025_023000T), so ids never collide.
VSTORE, VDIRTY = {}, set()


def vote_key(vid):
    m = re.search(r"^\d{3}00([A-Z]+?)0*(\d+)", vid)
    return "%s-%d" % (m.group(1), (int(m.group(2)) - 1) // 100) if m else "_"


def vote_path(ga, key):
    return os.path.join(OUT, "ga", str(ga), "votes", key + ".json")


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


def vote_put(ga, rec):
    key = vote_key(rec["id"])
    if (ga, key) not in VSTORE:
        VSTORE[(ga, key)] = load(vote_path(ga, key), {}) or {}
    VSTORE[(ga, key)][rec["id"]] = pack_vote(rec)
    VDIRTY.add((ga, key))


def vote_all(ga):
    d = os.path.join(OUT, "ga", str(ga), "votes")
    for f in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        if f.endswith(".json") and (ga, f[:-5]) not in VSTORE:
            VSTORE[(ga, f[:-5])] = load(os.path.join(d, f), {}) or {}
    return [unpack_vote(r) for (g, _), b in VSTORE.items() if g == ga for r in b.values()]


def vote_flush():
    for ga, key in sorted(VDIRTY):
        save(vote_path(ga, key), VSTORE[(ga, key)])
    VDIRTY.clear()


# ---- new legislators before Open States has them
def sync_roster(members, ga, roster):
    """ilga.gov's member list on the day a General Assembly starts has people that the Open States files get only days
    or weeks later. They are added under a provisional id (new-<ga>-<chamber>-<district>), so their votes count from
    the first roll call; merge_provisional() moves everything to the real id when it appears."""
    start = ASSEMBLIES[ga]["start"]
    idx = Matcher(members).idx
    added = moved = 0
    for ch, rows in roster.items():
        for name, d, party in rows:
            last = split_name(name)[0]
            holds = lambda m: any(r[0] == ch and r[1] == d and (not r[3] or r[3] > start) for r in m.get("roles") or [])
            hits = [p for p in idx.get(nkey(name), ()) if members[p].get("cur")]
            # already known in this seat, by full name or (when the files spell the first name differently) by surname
            if any(holds(members[p]) for p in hits) or any(holds(m) and nkey(last).split()[-1:] == nkey(m.get("l") or m.get("n", "")).split()[-1:] for m in members.values()):
                continue
            if len(hits) == 1:                # a sitting member who changed chamber or district
                m = members[hits[0]]
                m["roles"] = (m.get("roles") or []) + [[ch, d, start, ""]]
                m["ch"], m["d"] = ch, d
                moved += 1
                continue
            pid = "ocd-person/new-%d-%s-%s" % (ga, ch, d)
            first = re.sub(r"\s+", " ", name[:name.lower().rfind(last.split()[0])] if last else name).strip()
            members[pid] = {"n": name, "f": first, "l": name[len(first):].strip() or name, "p": party, "roles": [[ch, d, start, ""]], "cur": True,
                            "prov": ga, "ch": ch, "d": d, "al": []}
            added += 1
    if added or moved:
        log("Members of the %dth General Assembly from ilga.gov: %d new, %d in a new seat" % (ga, added, moved))


def merge_provisional(members):
    for pid in [p for p, m in members.items() if m.get("prov")]:
        m = members[pid]
        ch, d, start, _ = m["roles"][0]
        last = nkey(split_name(m["n"])[0])
        real = [p for p, x in members.items() if not x.get("prov") and nkey(x.get("l") or split_name(x.get("n", ""))[0]) == last
                and any(r[0] == ch and r[1] == d and (not r[3] or r[3] > start) for r in x.get("roles") or [])]
        if len(real) != 1:
            continue
        for sub in ("votes", "bills"):
            dd = os.path.join(OUT, "ga", str(m["prov"]), sub)
            for f in os.listdir(dd) if os.path.isdir(dd) else []:
                with open(os.path.join(dd, f), encoding="utf-8") as fh:
                    t = fh.read()
                if short_id(pid) + '"' in t:
                    save(os.path.join(dd, f), json.loads(t.replace(short_id(pid) + '"', short_id(real[0]) + '"')))
        log("  %s is now in the Open States files; merged" % m["n"])
        del members[pid]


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


def bill_url(ga, ty, n):
    a = ASSEMBLIES[ga]
    return "https://www.ilga.gov/Legislation/BillStatus?DocNum=%d&GAID=%s&DocTypeID=%s%s&GA=%d" % (
        n, a.get("gaid") or ga - 86, ty, "&SessionID=" + a["sessionid"] if a.get("sessionid") else "", ga)


def short_title(rec):
    t = (rec.get("t") or "").strip()
    return t[:160]


def build(ga, members):
    """Rebuild every file the site loads for one General Assembly; returns its totals."""
    g = os.path.join(OUT, "ga", str(ga))
    bills = all_bills(ga)
    # ---- votes
    votes = [v for v in vote_all(ga) if v.get("ch") in SEATS]
    match = Matcher(members)
    # each bill lists its roll calls; sponsors who weren't in the legislator files yet are looked up again
    byb = {}
    for v in sorted(votes, key=lambda v: (v.get("date") or "", v["id"])):
        byb.setdefault(v.get("b"), []).append(v["id"])
    a, chunks = ASSEMBLIES[ga], {}
    for ty, n, rec in bills:
        want = byb.get(ty + str(n), [])
        dirty = (rec.get("v") or []) != want
        rec["v"] = want
        for sp in rec.get("sp") or []:
            if not sp[0]:
                ch = ("house" if "House" in sp[3] else "senate" if "Senate" in sp[3] else rec.get("ch")) or "house"
                sp[0] = match(sp[1], ch, rec.get("fa", "")) or match(sp[1], ch, "") or ""
                dirty = dirty or bool(sp[0])
        if a.get("sessionid") and "SessionID=" not in (rec.get("src") or ""):
            rec["src"] = bill_url(ga, ty, n)    # filed before ilga.gov gave the session its id
            dirty = True
        if dirty:
            chunks.setdefault(chunk_path(ga, ty, n), {})[str(n)] = rec
    for path, recs in chunks.items():
        obj = load(path, {})
        obj.update(recs)
        save(path, obj)
    # resolve people that could only be matched by name after the roster grew
    import ilga
    for v in votes:
        if v.get("x"):
            ilga.seat_presider(v, members, serving, role_at)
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
        if dist != v.get("dist"):
            v["dist"], v["_dirty"] = dist, 1
    votes.sort(key=lambda v: (v.get("date") or "", v["id"]))
    # the next and previous roll call in the chamber, for the vote page's buttons
    for ch in SEATS:
        vs = [v for v in votes if v["ch"] == ch]
        for i, v in enumerate(vs):
            nb = [vs[i + 1]["id"] if i + 1 < len(vs) else "", vs[i - 1]["id"] if i else ""]
            if v.get("nb") != nb:
                v["nb"], v["_dirty"] = nb, 1
    for v in votes:
        if v.pop("_dirty", None):
            vote_put(ga, v)
    vote_flush()
    dirs, vecs, vsum, top = {}, {}, {}, {}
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
        top[ch] = idx[-1] if idx else None
        vsum.update({r["id"]: [r["id"], ch, r["date"], r["m"], r["r"], r["yes"], r["no"]] for r in idx})
        for pid, x in rows.items():
            vecs.setdefault(pid, {})[ch] = x     # one letter per roll call, oldest first (the index is newest first)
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
    intro, statuses = {"house": {}, "senate": {}}, {}
    laws = {}
    for ty, n, rec in bills:
        st = statuses[ty + str(n)] = status_of(ty, rec)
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
    lst = {}
    for ty, rows in lists.items():
        rows.sort(key=lambda r: r[0])
        lst[ty] = rows
    recent.sort(key=lambda r: (r[6] or "", r[0], r[1]), reverse=True)
    lst["_recent"] = recent[:600]
    lst["_types"] = {ty: len(r) for ty, r in sorted(lists.items(), key=lambda kv: -len(kv[1]))}
    save_dir(os.path.join(g, "billlist"), lst)
    # one small file per member: their votes, sponsored and cosponsored bills
    save_dir(os.path.join(g, "members"), {short_id(pid): dict(spons.get(pid) or {"sp": [], "co": []}, vec=vecs.get(pid) or {})
                                          for pid in set(spons) | set(vecs)})
    # what a bill page shows besides the bill itself: status, roll calls, hearings and lobbying (names included)
    hear = {"bills": {}, "count": 0}
    try:
        import hearings
        hear = hearings.derive(sys.modules[__name__], ga, {ty + str(n): short_title(rec) for ty, n, rec in bills})
    except Exception as e:
        log("Hearings: could not prepare the %dth's pages:" % ga, repr(e)[:300])
        raise
    extra = {}
    for ty, n, rec in bills:
        k = ty + str(n)
        e = {"st": statuses[k]}
        if rec.get("v"):
            e["vt"] = [vsum[i] for i in rec["v"] if i in vsum]
        e.update(hear["bills"].get(k) or {})
        extra.setdefault("%s-%d" % (ty, (n - 1) // CHUNK), {})[str(n)] = e
    save_dir(os.path.join(g, "billx"), extra)
    # ---- directory: everyone who voted or sponsored in this GA
    # one entry per member and chamber (someone appointed from the House to the Senate appears in both)
    ended = a["end"] <= today()
    keys = set(dirs)
    for pid in spons:
        if not any(k[0] == pid for k in keys):
            m = members.get(pid) or {}
            r = [x for x in m.get("roles") or [] if (not x[2] or x[2] <= a["end"]) and (not x[3] or x[3] >= a["start"])]
            keys.add((pid, (r[-1][0] if r else m.get("ch")) or "house"))
    if a["start"] <= today() < a["end"]:
        # the current General Assembly lists everyone on ilga.gov's member list, before they have voted or sponsored
        for ch, rows in (load(os.path.join(g, "roster.json"), {}) or {}).items():
            for name, d, _ in rows:
                pid = match(name, ch, today())
                if pid:
                    keys.add((pid, ch))
    out = []
    for pid, ch in keys:
        m = members.get(pid) or {}
        st = dirs.get((pid, ch))
        rs = [x for x in m.get("roles") or [] if x[0] == ch and (not x[2] or x[2] <= a["end"]) and (not x[3] or x[3] >= a["start"])]
        r = rs[-1] if rs else None
        # in a General Assembly that is over, "current" means serving when it ended
        cur = bool(r) and (not r[3] or r[3] >= days_from(a["end"], -7)) if ended else bool(m.get("cur")) and bool(r) and not r[3]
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
              "types": {ty: len(r) for ty, r in lists.items()}, "hearings": hear["count"]}
    save(os.path.join(g, "home.json"), {"totals": totals, "votes": top, "recent": recent[:12]})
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


CONTACT = ("img", "em", "ca", "cv", "da", "dv", "x", "w")


def finish(status, members, seen):
    """Rebuild the files the site loads and save the state."""
    active, rows, served = active_gas(), [], {}
    before = {a["ga"]: a for a in (load(os.path.join(OUT, "assemblies.json"), {}) or {}).get("assemblies") or []}
    cur = current_ga()
    for ga, a in sorted(ASSEMBLIES.items(), reverse=True):
        if not os.path.isdir(os.path.join(OUT, "ga", str(ga), "bills")):
            continue                            # nothing collected yet
        st = status.setdefault("ga", {}).setdefault(str(ga), {})
        if st.get("closed") == LAYOUT and ga not in active and ga in before and os.environ.get("REBUILD") != "1":
            totals = before[ga]["totals"]       # closed: its files stay as they were
        else:
            totals = build(ga, members)
            if ga not in active:
                st["closed"] = LAYOUT
                log("The %dth General Assembly is closed; its files will not change again" % ga)
        for m in (load(os.path.join(OUT, "ga", str(ga), "directory.json"), {}) or {}).get("members") or []:
            served.setdefault(short_id(m["id"]), {})[ga] = 1
        il = (status.get("ilga") or {}).get(str(ga)) or {}
        rows.append({"ga": ga, "years": a["years"], "start": a["start"], "end": a["end"],
                     "state": "next" if ga > cur else "current" if ga == cur else "past", "closed": bool(st.get("closed")),
                     "done": bool(il.get("bills_done") and il.get("votes_done")), "totals": totals})
    # contact details and the General Assemblies each member appears in: 16 small files
    shards = {}
    for u, gas in served.items():
        m = members.get("ocd-person/" + u) or {}
        e = {k: m[k] for k in CONTACT if m.get(k)}
        e.update({"n": m.get("n", ""), "cur": bool(m.get("cur")), "gas": sorted(gas, reverse=True)})
        shards.setdefault(u[:1], {})[u] = e
    save_dir(os.path.join(OUT, "people"), shards)
    save(os.path.join(OUT, "members.json"), {"members": members})
    save(os.path.join(OUT, "people_seen.json"), seen)
    # the site opens on the current General Assembly once it has anything to show
    shown = [r["ga"] for r in rows if r["state"] != "next"] or [r["ga"] for r in rows]
    save(os.path.join(OUT, "assemblies.json"), {"latest": max(shown) if shown else cur, "updated": now_iso(), "assemblies": rows})
    for k in ("vote_source", "api_day", "requests_last_run"):
        status.pop(k, None)
    status["updated"] = now_iso()
    status["log"] = log_lines[-40:]
    save(os.path.join(OUT, "status.json"), status)
    log("Done in %.0f s" % (time.time() - T0))


ILGA_BUDGET = int(os.environ.get("ILGA_BUDGET") or 2500)          # ilga.gov requests per run (bills, then roll calls)
ILGA_MINUTES = float(os.environ.get("ILGA_MINUTES") or RUN_LIMIT / 60 * 0.6)   # share of the run for ilga.gov, so hearings still get a turn


def main():
    os.makedirs(OUT, exist_ok=True)
    U = sys.modules[__name__]
    status, members, seen = load_state()
    gas = [int(x) for x in re.split(r"[,\s]+", os.environ.get("GAS", "")) if x.strip()] or active_gas()
    set_assemblies(status, gas)
    log("General Assemblies to update: %s" % ", ".join(str(g) for g in gas))
    update_people(members, seen)
    merge_provisional(members)
    import hearings, ilga, lobbying
    # which General Assembly ilga.gov's own pages are on, its ids there, and its members
    try:
        ilga.read_current(U, status, members, log)
    except Exception as e:
        log("ilga.gov: could not read the current General Assembly:", repr(e)[:200])
    set_assemblies(status, gas)
    # bill status files (titles, actions, sponsors, synopses), then floor roll call PDFs
    deadline = min(T0 + RUN_LIMIT, time.time() + ILGA_MINUTES * 60)
    left = ILGA_BUDGET
    for ga in gas:
        if left <= 0:
            break
        spath = os.path.join(OUT, "ga", str(ga), "ilga", "state.json")
        st = load(spath, {}) or {}
        try:
            # bills get at most 55% of the requests and time while roll calls are still waiting, so both move forward;
            # whatever bills leave unused goes to roll calls
            share = 0.55 if st.get("votes_done") is not True else 1.0
            bill_deadline = time.time() + (deadline - time.time()) * share
            left -= ilga.read_bills(U, ga, members, st, int(left * share), bill_deadline, log)
            left -= ilga.read_votes(U, ga, members, st, left, deadline, log)
        except Exception as e:
            log("ilga.gov: update failed:", repr(e)[:300])
        finally:
            vote_flush()
        if not st.get("mt"):
            continue                            # its folder is not open yet
        save(spath, st)
        # a short summary for status.json (the full state is in ilga/state.json)
        latest = {}
        for v in vote_all(ga):
            if (v.get("date") or "") > latest.get(v.get("ch"), ""):
                latest[v.get("ch")] = v.get("date") or ""
        status.setdefault("ilga", {})[str(ga)] = dict({k: st.get(k) for k in ("bills_left", "bills_done", "vote_bills_left", "votes_done")}, latest=latest)
    try:
        lobbying.update_lobbying(OUT, status, http_get, log, os.environ.get("LOBBY_MOCK_DIR", ""))
    except Exception as e:
        log("Lobbying: update failed:", repr(e)[:200])
    lob = load(os.path.join(OUT, "lobby", "lobby.json"), None)
    if lob:
        lobbying.site_files(OUT, lob, save, save_dir)
    budget = int(os.environ.get("HEAR_BUDGET") or 1500)
    for ga in gas:
        try:
            if budget > 0 and ASSEMBLIES[ga]["start"] <= today():
                budget -= hearings.collect(U, ga, status, budget)
        except Exception as e:
            log("Hearings: update failed:", repr(e)[:300])
    finish(status, members, seen)


if __name__ == "__main__":
    main()
