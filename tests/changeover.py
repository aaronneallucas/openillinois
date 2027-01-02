"""Plays through the start of the 105th General Assembly with invented data, in a temporary folder.

    python tests/changeover.py [folder to keep the result in]

Nothing is downloaded: http_get is replaced with a small pretend ilga.gov that changes with the day.
"""
import json, os, re, shutil, sys, tempfile, time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
keep = sys.argv[1] if len(sys.argv) > 1 else ""
W = os.path.abspath(keep) if keep else tempfile.mkdtemp()
os.makedirs(os.path.join(W, "data/ga/104/bills"), exist_ok=True)
D = os.path.join(REPO, "data")
# a small part of the real 104th
for f in ("members.json", "status.json", "assemblies.json", "ga/104/bills/HB-0.json", "ga/104/bills/SJR-0.json", "ga/104/votes/HB-0.json", "ga/104/ilga/state.json"):
    os.makedirs(os.path.dirname(os.path.join(W, "data", f)), exist_ok=True)
    shutil.copy(os.path.join(D, f), os.path.join(W, "data", f))
shutil.copytree(os.path.join(D, "lobby"), os.path.join(W, "data", "lobby"), dirs_exist_ok=True)
os.chdir(W)
os.environ["ILGA_PAUSE"] = "0"
import hearings, ilga, lobbying, update as U

U.time = type("T", (), {"time": staticmethod(time.time), "sleep": staticmethod(lambda s: None)})
hearings.time = ilga.time = U.time
DAY = lambda: os.environ["TODAY"]
PEOPLE = U.load("data/members.json")["members"]
sitting = {ch: [(m["n"], r[1], m["p"], p) for p, m in PEOPLE.items() for r in m["roles"] if r[0] == ch and not r[3] and m.get("cur")] for ch in U.SEATS}
# the 105th: House district 57 goes to someone new; the member from House district 1 moves to Senate district 1
gone = next(x for x in sitting["house"] if x[1] == "57")
mover = next(x for x in sitting["house"] if x[1] == "1")
NEW = ("Testa B. Newcomer", "57", "R")
roster = {"house": [x[:3] for x in sitting["house"] if x[1] not in ("57", "1")] + [NEW, ("Ada Placeholder", "1", "D")],
          "senate": [x[:3] for x in sitting["senate"] if x[1] != "1"] + [(mover[0], "1", mover[2])]}
speaker = next(x for x in roster["house"] if "Welch" in x[0])
VID = "10500HB0022_01202027_001000T"


def bill_xml(title, acts, sponsor):
    return ("<x><shortdesc>%s</shortdesc><sponsor><sponsorhead1>House Sponsors</sponsorhead1><sponsors>Rep. %s</sponsors></sponsor><actions>%s</actions></x>" % (
        title, sponsor, "".join("<statusdate>%s</statusdate><chamber>House</chamber><action>%s</action>" % a for a in acts))).encode()


def http(url, headers=None, tries=4, timeout=90, quiet=False):
    import urllib.error
    bad = lambda c: urllib.error.HTTPError(url, c, "x", {}, None)
    started = DAY() >= "2027-01-13"
    ga, span = (105, "2027-2028") if started else (104, "2025-2026")
    head = "<h2>%%s - %dth General Assembly (%s)</h2>" % (ga, span)
    path = url.replace("https://www.ilga.gov", "")
    if path == "/Legislation":
        return (head % "Bills and Resolutions" + '<a href="/Legislation/RegularSession/HB?num1=1&amp;num2=100&amp;DocTypeID=HB&amp;GaId=%d&amp;SessionId=%d">' % ((19, 116) if started else (18, 114))).encode()
    m = re.match(r"^/(House|Senate)/Members$", path)
    if m:
        rows = roster[m.group(1).lower()] if started else [x[:3] for x in sitting[m.group(1).lower()]]
        return (head % "Members" + "".join('<a class="n" href="/%s/Members/Details/1">%s</a></td> <td>%s</td> <td>%s</td>' % ((m.group(1),) + tuple(r)) for r in rows)).encode()
    if path == "/ftp/legislation/104/BillStatus/XML/":
        return b""
    if path == "/ftp/legislation/105/BillStatus/XML/":
        if DAY() < "2027-01-05":
            raise bad(401)
        return ('<br> 1/%d/2027 1:00 PM 10 <A HREF="/x/10500HB0022.xml">x</A>' % (20 if DAY() >= "2027-01-20" else 5)).encode()
    if path.endswith("/10500HB0022.xml"):
        acts = [("1/5/2027", "Prefiled with Clerk by Rep. " + NEW[0])]
        if DAY() >= "2027-01-20":
            acts.append(("1/20/2027", "Third Reading - Short Debate - Passed %03d-000-000" % (len(roster["house"]) - 1)))
        return bill_xml("A DIFFERENT HB 22", acts, NEW[0])
    if path.startswith("/Legislation/BillStatus?"):
        assert "SessionID=116" in path and "GAID=19" in path, path
        return b"LegId=777"
    if "VoteHistory" in path:
        return ('<a href="../../Documents/legislation/votehistory/105/house/%s.pdf">' % VID).encode()
    if path.endswith(VID + ".pdf"):
        return b"PDF"
    m = re.match(r"^/(House|Senate)/Committees$", path)
    if m:
        return (head % "Committees" + '<a href="/%s/Committees/Members/%d">Test Committee</a></td> <td>HTST</td>' % (m.group(1), 9001 if started else 8001)).encode()
    if "/Committees/Hearings/" in path:
        return b""
    raise AssertionError("unexpected request: " + url)


def rollcall(raw):
    last = lambda n: re.sub(r",? (Jr|Sr|II|III)\.?$", "", n).split()[-1]
    names = [("Mr. Speaker" if r == speaker else "%s,%s" % (last(r[0]), r[0].split()[0])) for r in roster["house"]]
    return "NO. 1\nHOUSE ROLL CALL\nHOUSE BILL 22\nHOUSE BILLS\nTHIRD READING\nPASSED\nJan 20, 2027\n\n%d YEAS 0 NAYS 0 PRESENT\n\n%s\n" % (
        len(names) - 1, "\n".join(("N" if False else "E" if r is NEW else "Y") + " " + n for r, n in zip(roster["house"], names)))


U.http_get, ilga.pdf_text = http, rollcall
U.update_people = lambda members, seen: None
lobbying.update_lobbying = lambda *a, **k: None


def run(day, **env):
    os.environ.update(TODAY=day, **env)
    U.T0 = time.time()
    U.VSTORE.clear(), U.ASSEMBLIES.clear(), ilga.CHAIR.clear()
    print("\n== " + day)
    U.main()
    A = U.load("data/assemblies.json")
    return A, {a["ga"]: a for a in A["assemblies"]}


ok = lambda what, cond: print(("  ok   " if cond else "  FAIL ") + what) or FAIL.append(what) if not cond else print("  ok   " + what)
FAIL = []
A, G = run("2027-01-02")
ok("before the folder opens, only the 104th is listed", list(G) == [104] and A["latest"] == 104)
A, G = run("2027-01-06")
ok("early-filed bills are listed while the 104th stays the one shown", A["latest"] == 104 and G[105]["state"] == "next" and G[105]["totals"]["bills"] == 1)
b = U.load("data/ga/105/bills/HB-0.json")["22"]
ok("a sponsor nobody knows yet is kept by name", b["sp"][0][0] == "" and b["sp"][0][1] == NEW[0])
A, G = run("2027-01-13")
ok("on the first day the site opens on the 105th", A["latest"] == 105 and G[105]["state"] == "current" and G[104]["state"] == "past")
M = U.load("data/members.json")["members"]
pid = "ocd-person/new-105-house-57"
ok("the new member has a provisional id", pid in M and M[pid]["l"] == "Newcomer")
ok("a member who changed chamber keeps one id", M[mover[3]]["ch"] == "senate")
dir5 = U.load("data/ga/105/directory.json")["members"]
ok("the 105th lists all %d members before any vote" % sum(map(len, roster.values())), len(dir5) == sum(map(len, roster.values())))
ok("the member who left is not in the 105th", gone[3] not in {m["id"] for m in dir5})
ok("the prefiled bill now leads to its sponsor", U.load("data/ga/105/bills/HB-0.json")["22"]["sp"][0][0] == pid)
ok("committees of the 105th are not filed under the 104th", "9001" not in U.load("data/ga/104/hearings/index.json")["committees"] and "9001" in U.load("data/ga/105/hearings/index.json")["committees"])
A, G = run("2027-01-20")
v = U.load("data/ga/105/votes/HB-0.json")[VID]
ok("every voter on the first roll call is matched, the Speaker included", not v["x"] and len(v["v"]) == len(roster["house"]) and U.short_id(speaker and next(x[3] for x in sitting["house"] if x[0] == speaker[0])) in v["v"])
ok("the new member's vote counts", v["v"]["new-105-house-57"] == ["E", "57"])
ok("HB 22 is a different bill in each", U.load("data/ga/104/bills/HB-0.json")["22"]["t"] != U.load("data/ga/105/bills/HB-0.json")["22"]["t"] and len(U.load("data/ga/104/bills/HB-0.json")["22"]["v"]) == 3)
# Open States adds the new member
S = U.load("data/members.json")
real = "ocd-person/11111111-2222-3333-4444-555555555555"
S["members"][real] = {"n": "Testa Newcomer", "f": "Testa", "l": "Newcomer", "p": "R", "roles": [["house", "57", "2027-01-13", ""]], "cur": True, "ch": "house", "d": "57", "al": []}
U.save("data/members.json", S)
A, G = run("2027-02-10")
ok("the provisional id is replaced everywhere", "new-105-house-57" not in json.dumps([U.load("data/members.json"), U.load("data/ga/105/votes/HB-0.json"), U.load("data/ga/105/bills/HB-0.json"), U.load("data/ga/105/directory.json")]))
before = open("data/ga/104/directory.json").read()
A, G = run("2027-10-01")
ok("the 104th is closed after 240 days", G[104]["closed"])
before = open("data/ga/104/directory.json").read()
S = U.load("data/members.json"); S["members"][speaker and next(x[3] for x in sitting["house"] if x[0] == speaker[0])]["p"] = "I"; U.save("data/members.json", S)
A, G = run("2027-10-02")
ok("a later party switch leaves the closed 104th as it was", open("data/ga/104/directory.json").read() == before and '"p":"I"' in open("data/ga/105/directory.json").read())
print("\n" + ("FAILED: " + "; ".join(FAIL) if FAIL else "All passed"))
if not keep:
    shutil.rmtree(W)
sys.exit(1 if FAIL else 0)
