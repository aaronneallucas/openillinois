"""One-time probe: save sample ilga.gov bill, vote and FTP pages to probe/ so their layout can be studied."""
import os, re, sys, urllib.parse
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import update as U

OUT = "probe"
os.makedirs(OUT, exist_ok=True)
seen = set()


def get(url, name, limit=400000):
    if url in seen or len(seen) >= 45:
        return ""
    seen.add(url)
    try:
        raw = U.http_get(url, tries=2, timeout=40, quiet=True)
        if raw[:4] == b"%PDF":
            open(os.path.join(OUT, name.rsplit(".", 1)[0] + ".pdf"), "wb").write(raw)
            print(len(raw), "PDF", url)
            return ""
        txt = raw.decode("utf-8", "replace")
    except Exception as e:
        txt = "ERROR %r" % e
    with open(os.path.join(OUT, name), "w", encoding="utf-8") as f:
        f.write("<!-- %s -->\n" % url + txt[:limit])
    print(len(txt), url)
    return txt


def links(html, base):
    out = []
    for h in re.findall(r'href="([^"]+)"', html):
        h = urllib.parse.urljoin(base, h.replace("&amp;", "&"))
        if h not in out:
            out.append(h)
    return out


pages = {
    "vh_HB22.html": "https://www.ilga.gov/Legislation/BillStatus/VoteHistory?GAID=18&DocNum=22&DocTypeID=HB&LegId=0&SessionID=114",
    "vh_SB25.html": "https://www.ilga.gov/Legislation/BillStatus/VoteHistory?GAID=18&DocNum=25&DocTypeID=SB&LegId=0&SessionID=114",
    "bill_HB22.html": "https://www.ilga.gov/Legislation/BillStatus?DocNum=22&GAID=18&DocTypeID=HB&SessionID=114&GA=104",
    "ftp_html_dir.html": "https://www.ilga.gov/ftp/legislation/104/BillStatus/HTML/",
    "ftp_HB_dir.html": "https://www.ilga.gov/ftp/legislation/104/HB/",
}
html = {n: get(u, n) for n, u in pages.items()}
leg = re.search(r"LegId=(\d{3,})", html.get("bill_HB22.html", ""))
if leg:
    html["vh2_HB22.html"] = get("https://www.ilga.gov/Legislation/BillStatus/VoteHistory?GAID=18&DocNum=22&DocTypeID=HB&LegId=%s&SessionID=114" % leg.group(1), "vh2_HB22.html")
    pages["vh2_HB22.html"] = "https://www.ilga.gov/"
i = 0
for name in list(html):
    for u in [x for x in links(html.get(name, ""), pages.get(name, "https://www.ilga.gov/")) if re.search(r"[Vv]ote|roll|\.pdf|votehistory", x) and "FOIA" not in x and "Testimony" not in x and "Media" not in x][:8]:
        i += 1
        get(u, "link%02d_%s" % (i, re.sub(r"[^A-Za-z0-9]+", "_", u.split("ilga.gov")[-1])[:80] + ".html"))
with open(os.path.join(OUT, "links.txt"), "w") as f:
    for name, h in html.items():
        f.write("== %s\n" % name)
        for u in links(h, pages.get(name, "https://www.ilga.gov/")):
            f.write(u + "\n")
