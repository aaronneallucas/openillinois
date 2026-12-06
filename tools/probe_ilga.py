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


B = "https://www.ilga.gov/Legislation/BillStatus?DocNum=3762&GAID=18&DocTypeID=HB&SessionID=114&GA=104"
pages = {
    "bill_HB3762.html": B,
    "ftp_root.html": "https://www.ilga.gov/ftp/legislation/104/",
    "ftp_billstatus.html": "https://www.ilga.gov/ftp/legislation/104/BillStatus/",
    "ftp_xml_HB3762.xml": "https://www.ilga.gov/ftp/legislation/104/BillStatus/XML/10400HB3762.xml",
    "ftp_votehistory.html": "https://www.ilga.gov/ftp/legislation/104/votehistory/",
    "legis_votes.html": "https://www.ilga.gov/Legislation/Votes?DocNum=3762&GAID=18&DocTypeID=HB&SessionID=114&GA=104",
}
html = {n: get(u, n) for n, u in pages.items()}
i = 0
for name in ("bill_HB3762.html", "legis_votes.html", "ftp_root.html", "ftp_billstatus.html", "ftp_votehistory.html"):
    for u in [x for x in links(html.get(name, ""), pages[name]) if re.search(r"vote|Vote|roll|tally|\.pdf|xml|XML|json", x)][:10]:
        i += 1
        get(u, "link%02d_%s" % (i, re.sub(r"[^A-Za-z0-9]+", "_", u.split("ilga.gov")[-1])[:80] + ".html"))
with open(os.path.join(OUT, "links.txt"), "w") as f:
    for name, h in html.items():
        f.write("== %s\n" % name)
        for u in links(h, pages[name]):
            f.write(u + "\n")
