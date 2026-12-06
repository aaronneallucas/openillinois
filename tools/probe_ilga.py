"""One-time probe: save sample ilga.gov hearing and witness slip pages to probe/ so their layout can be studied."""
import os, re, sys, urllib.parse
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import update as U

OUT = "probe"
os.makedirs(OUT, exist_ok=True)
seen = set()


def get(url, name):
    if url in seen or len(seen) >= 40:
        return ""
    seen.add(url)
    try:
        raw = U.http_get(url, tries=2, timeout=40, quiet=True)
        txt = raw.decode("utf-8", "replace")
    except Exception as e:
        txt = "ERROR %r" % e
    with open(os.path.join(OUT, name), "w", encoding="utf-8") as f:
        f.write("<!-- %s -->\n" % url + txt)
    print(len(txt), url)
    return txt


def links(html, base, pat):
    out = []
    for h in re.findall(r'href="([^"]+)"', html):
        h = urllib.parse.urljoin(base, h.replace("&amp;", "&"))
        if re.search(pat, h, re.I) and h not in out:
            out.append(h)
    return out


pages = {
    "house_committees.html": "https://www.ilga.gov/House/Committees",
    "senate_committees.html": "https://www.ilga.gov/Senate/Committees",
    "house_schedules.html": "https://www.ilga.gov/House/Schedules",
    "senate_schedules.html": "https://www.ilga.gov/Senate/Schedules",
    "house_comm_hearings_3133.html": "https://www.ilga.gov/house/Committees/Hearings/3133",
    "house_hearing_3133_21480.html": "https://ilga.gov/House/hearings/details/3133/21480",
    "senate_hearing_3072_22224.html": "https://ilga.gov/Senate/hearings/details/3072/22224",
    "house_hearing_3051_22126.html": "https://ilga.gov/House/hearings/details/3051/22126",
    "bill_HB1046.html": "https://www.ilga.gov/Legislation/BillStatus?DocNum=1046&GAID=18&DocTypeID=HB&SessionID=114&GA=104",
}
html = {}
for name, url in pages.items():
    html[name] = get(url, name)
i = 0
for name in ("house_hearing_3133_21480.html", "senate_hearing_3072_22224.html", "house_hearing_3051_22126.html", "bill_HB1046.html"):
    for u in links(html.get(name, ""), pages[name], r"witness|slip|vote|hearing|export|csv|xml|json|api")[:12]:
        i += 1
        get(u, "link%02d_%s" % (i, re.sub(r"[^A-Za-z0-9]+", "_", u.split("ilga.gov")[-1])[:80] + ".html"))
with open(os.path.join(OUT, "links.txt"), "w") as f:
    for name, h in html.items():
        f.write("== %s\n" % name)
        for u in links(h, pages[name], r"."):
            f.write(u + "\n")
