"""Make fake Open States responses for testing update.py offline:  python tests/make_mock.py /tmp/mock
Then:  OS_MOCK_DIR=/tmp/mock PEOPLE_DIR=/tmp/mock/people REQ_BUDGET=1000 python update.py
Names, bills and votes are invented."""
import csv, json, os, random, sys, uuid
from datetime import date, timedelta

random.seed(7)
out = sys.argv[1] if len(sys.argv) > 1 else "/tmp/mock"
os.makedirs(out, exist_ok=True)
FIRST = "Ana Ben Cara Dan Eli Fay Gus Hal Ida Jon Kay Lou Max Ned Ora Pat Quinn Ray Sue Tom Uma Val Wes Xena Yul Zoe".split()
LAST = ("Adler Baker Carver Dorsey Ellis Fuentes Garza Hale Ibarra Jensen Kowalski Lund Moreno Novak Ortiz Price Quigley Ruiz "
        "Stone Tran Underwood Vance Walsh Young Zielinski Brandt Castillo Dunn Engel Ford Gibbs Holt Irwin Joyce Kemp Lane Mason "
        "Nash Olsen Park Reed Shaw Tate Vogel Webb York Ames Bell Cole Dale Ewing Frost Gray Hunt Ivey Judd Knox Lowe").split()
people, rows = [], []
used = set()
def name():
    while True:
        f, l = random.choice(FIRST), random.choice(LAST)
        if (f, l) not in used:
            used.add((f, l)); return f, l
for ch, seats, dem in (("lower", 118, 78), ("upper", 59, 40)):
    for d in range(1, seats + 1):
        f, l = name()
        pid = "ocd-person/" + str(uuid.UUID(int=random.getrandbits(128)))
        party = "Democratic" if random.random() < dem / seats else "Republican"
        people.append(dict(id=pid, name=f + " " + l, given_name=f, family_name=l, current_party=party, current_district=str(d),
                           current_chamber=ch, email=l.lower() + "@ilga.gov", image="", links="https://www.ilga.gov/",
                           capitol_address="Stratton Office Building, Springfield, IL 62706", capitol_voice="(217) 782-0000",
                           district_address="", district_voice="", twitter="", facebook="", instagram="", youtube=""))
# one former member: House district 7 was someone else before the current member
f, l = name()
former = dict(id="ocd-person/" + str(uuid.uuid4()), name=f + " " + l, party="Democratic")
import yaml
for sub in ("legislature", "retired"):
    os.makedirs(os.path.join(out, "people", sub), exist_ok=True)
for p in people + [dict(former, given_name=former["name"].split()[0], family_name=former["name"].split()[1], current_party="Democratic",
                        current_chamber="lower", current_district="7", end="2025-03-01")]:
    y = {"id": p["id"], "name": p["name"], "given_name": p["given_name"], "family_name": p["family_name"], "email": p.get("email", ""),
         "party": [{"name": p["current_party"]}],
         "roles": [{"start_date": "2025-01-08", "type": p["current_chamber"], "district": p["current_district"]}],
         "offices": [{"classification": "capitol", "address": "Stratton Office Building, Springfield, IL 62706", "voice": "217-782-0000"}],
         "other_names": [{"name": p["family_name"] + ", " + p["given_name"]}]}
    if p.get("end"):
        y["roles"][0]["end_date"] = p["end"]
    sub = "retired" if p.get("end") else "legislature"
    with open(os.path.join(out, "people", sub, p["name"].replace(" ", "-") + "-" + p["id"].split("/")[1] + ".yml"), "w") as fh:
        yaml.safe_dump(y, fh)
json.dump({"legislative_sessions": [{"identifier": "103rd"}, {"identifier": "104th"}]}, open(os.path.join(out, "jurisdiction.json"), "w"))

def compact(p):
    return {"id": p["id"], "name": p["name"], "party": p["current_party"],
            "current_role": {"org_classification": p["current_chamber"], "district": p["current_district"]}}
house = [p for p in people if p["current_chamber"] == "lower"]
senate = [p for p in people if p["current_chamber"] == "upper"]
SUBJ = ["schools", "property taxes", "transit", "public safety", "health insurance", "child care", "broadband", "farm land",
        "pensions", "wages", "voting", "cannabis", "fire districts", "libraries", "water systems"]
bills = []
start = date(2025, 1, 13)
def vote(org, members, d, motion, yes_share, bill_title):
    vs, counts = [], {}
    for p in members:
        r = random.random()
        party = p["current_party"]
        lean = yes_share if party == "Democratic" else 1 - yes_share * 0.7
        opt = "not voting" if r < 0.03 else "excused" if r < 0.04 else "other" if r < 0.05 else ("yes" if random.random() < lean else "no")
        pv = {"id": str(uuid.uuid4()), "option": opt, "voter_name": p["name"], "voter": compact(p)}
        if random.random() < 0.04:   # Open States sometimes has only "Last, First"
            pv = {"id": pv["id"], "option": opt, "voter_name": p["family_name"] + ", " + p["given_name"], "voter": None}
        vs.append(pv); counts[opt] = counts.get(opt, 0) + 1
    res = "pass" if counts.get("yes", 0) > len(members) / 2 else "fail"
    return {"id": "ocd-vote/" + str(uuid.uuid4()), "motion_text": motion, "motion_classification": ["passage"], "start_date": d.isoformat(),
            "result": res, "identifier": "", "extras": {}, "organization": {"id": "x", "name": org, "classification": "lower" if org == "House" else "upper"},
            "votes": vs, "counts": [{"option": k, "value": v} for k, v in counts.items()], "sources": [{"url": "https://www.ilga.gov/votes/x.pdf"}]}
n_by = {"HB": 0, "SB": 0, "HR": 0, "SR": 0, "HJR": 0, "SJR": 0, "HJRCA": 0}
for i in range(520):
    ty = random.choices(list(n_by), weights=[50, 35, 6, 5, 2, 1, 1])[0]
    n_by[ty] += random.randint(1, 9)
    n = n_by[ty]
    origin = "lower" if ty.startswith("H") else "upper"
    d0 = start + timedelta(days=random.randint(0, 560))
    subj = random.choice(SUBJ)
    title = "Amends the %s Act regarding %s." % (random.choice(["Illinois Vehicle Code", "School Code", "Property Tax Code", "Election Code", "Public Utilities"]), subj)
    if ty in ("HR", "SR"):
        title = "Recognizes %s Awareness Month." % subj.title()
    chamber, other = (house, senate) if origin == "lower" else (senate, house)
    chief = random.choice(chamber)
    sp = [{"id": str(uuid.uuid4()), "name": chief["name"], "entity_type": "person", "person": compact(chief), "primary": True, "classification": "primary"}]
    for p in random.sample(chamber, random.randint(0, 6)):
        if p is not chief:
            sp.append({"id": str(uuid.uuid4()), "name": p["name"], "entity_type": "person", "person": compact(p), "primary": False, "classification": "cosponsor"})
    acts = [{"organization": {"classification": origin}, "description": "Filed with the Clerk by Rep. " + chief["name"] if origin == "lower" else "Filed with Secretary by Sen. " + chief["name"],
             "date": d0.isoformat(), "classification": ["introduction"], "order": 1}]
    votes = []
    d = d0
    stage = random.random()
    if stage > 0.45:
        d = d + timedelta(days=random.randint(10, 60))
        acts.append({"organization": {"classification": origin}, "description": "Do Pass / Short Debate Committee; 010-005-000", "date": d.isoformat(), "classification": ["committee-passage"], "order": 2})
        # a committee vote (should be skipped)
        cv = vote("House" if origin == "lower" else "Senate", random.sample(chamber, 12), d, "Do Pass", 0.8, title)
        votes.append(cv)
        d = d + timedelta(days=random.randint(1, 30))
        fv = vote("House" if origin == "lower" else "Senate", chamber, d, "Third Reading - Short Debate - Passed" if origin == "lower" else "Third Reading - Passed", 0.9, title)
        votes.append(fv)
        acts.append({"organization": {"classification": origin}, "description": "Third Reading - Passed; %d-%d-0" % (sum(1 for x in fv["votes"] if x["option"] == "yes"), sum(1 for x in fv["votes"] if x["option"] == "no")),
                     "date": d.isoformat(), "classification": ["passage"] if fv["result"] == "pass" else ["failure"], "order": 3})
        if fv["result"] == "pass" and ty not in ("HR", "SR") and stage > 0.65:
            d = d + timedelta(days=random.randint(5, 50))
            sv = vote("Senate" if origin == "lower" else "House", other, d, "Third Reading - Passed", 0.92, title)
            votes.append(sv)
            acts.append({"organization": {"classification": "upper" if origin == "lower" else "lower"}, "description": "Third Reading - Passed", "date": d.isoformat(), "classification": ["passage"], "order": 4})
            if sv["result"] == "pass" and stage > 0.75:
                d = d + timedelta(days=random.randint(20, 60))
                acts.append({"organization": {"classification": "executive"}, "description": "Sent to the Governor", "date": d.isoformat(), "classification": ["executive-receipt"], "order": 5})
                d = d + timedelta(days=random.randint(10, 60))
                if stage > 0.97:
                    acts.append({"organization": {"classification": "executive"}, "description": "Vetoed by the Governor", "date": d.isoformat(), "classification": ["executive-veto"], "order": 6})
                else:
                    acts.append({"organization": {"classification": "executive"}, "description": "Governor Approved", "date": d.isoformat(), "classification": ["executive-signature"], "order": 6})
                    acts.append({"organization": {"classification": "executive"}, "description": "Public Act . . . . . . . . . 104-%04d" % (i + 1), "date": d.isoformat(), "classification": ["became-law"], "order": 7})
    b = {"id": "ocd-bill/" + str(uuid.uuid4()), "session": "104th", "identifier": "%s %d" % (ty, n), "title": title,
         "classification": ["resolution" if "R" in ty[1:] else "bill"], "subject": [subj], "from_organization": {"classification": origin},
         "first_action_date": d0.isoformat(), "latest_action_date": d.isoformat(), "latest_action_description": acts[-1]["description"],
         "updated_at": (d + timedelta(hours=random.randint(1, 900))).isoformat() + "T00:00:00Z" if False else "%sT%02d:%02d:00.%06dZ" % (d.isoformat(), random.randint(0, 23), random.randint(0, 59), random.randint(0, 999999)),
         "openstates_url": "https://openstates.org/il/bills/104th/%s%d/" % (ty, n), "sponsorships": sp, "actions": acts, "votes": votes,
         "abstracts": [{"abstract": "Synopsis: " + title + " Makes conforming changes. Effective immediately.", "note": ""}],
         "sources": [{"url": "https://www.ilga.gov/Legislation/BillStatus?DocNum=%d&DocTypeID=%s&GA=104" % (n, ty)}]}
    bills.append(b)
# a few early House votes cast by the former member (district 7) before the current one
cur7 = next(p for p in house if p["current_district"] == "7")
early = sorted([b for b in bills if any(v["organization"]["classification"] == "lower" and len(v["votes"]) > 100 for v in b["votes"])], key=lambda b: b["first_action_date"])[:6]
for b in early:
    for v in b["votes"]:
        for pv in v["votes"]:
            if pv["voter"] and pv["voter"]["id"] == cur7["id"]:
                pv["voter"] = {"id": former["id"], "name": former["name"], "party": "Democratic", "current_role": None}
                pv["voter_name"] = former["name"]
json.dump(bills, open(os.path.join(out, "bills.json"), "w"))
print("wrote", len(bills), "bills;", sum(len(b["votes"]) for b in bills), "votes to", out)
