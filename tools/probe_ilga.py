"""One-time probe: download sample ilga.gov roll call PDFs and save their extracted text to probe/."""
import os, subprocess, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import update as U

OUT = "probe"
os.makedirs(OUT, exist_ok=True)
base = "https://www.ilga.gov/Documents/legislation/votehistory/104/"
for name in ("house/10400HB0022sam001_05312025_010000C.pdf", "senate/10400HB0022_05292025_001000T.pdf",
             "house/10400HB0022_04092025_023000T.pdf", "senate/committeevotes/10400HB0022_44602.pdf"):
    t = time.time()
    try:
        raw = U.http_get(base + name, tries=2, timeout=40, quiet=True)
    except Exception as e:
        open(os.path.join(OUT, name.replace("/", "_") + ".err"), "w").write(repr(e))
        continue
    dt = time.time() - t
    p = os.path.join(OUT, name.replace("/", "_"))
    open(p, "wb").write(raw)
    t = time.time()
    txt = subprocess.run(["pdftotext", "-layout", p, "-"], capture_output=True).stdout.decode("utf-8", "replace")
    open(p + ".txt", "w").write("download %.2fs, %d bytes, pdftotext %.3fs\n" % (dt, len(raw), time.time() - t) + txt)
    print(name, len(raw), "bytes", "%.2fs" % dt)
