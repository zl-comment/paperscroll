"""bioRxiv / medRxiv / journal ingest, cards and full text, against a throw-away data directory.
Network: api.biorxiv.org, api.openalex.org (a few requests, no key), Europe PMC.
Run: .venv\\Scripts\\python.exe dev\\sources_test.py"""
import asyncio
import json
import os
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ["PAPERSCROLL_DATA"] = tempfile.mkdtemp(prefix="ps-sources-")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from paperscroll import db, fulltext, rank, sources, texclean  # noqa: E402

ok = True


def check(name, cond, detail=""):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail else ""), flush=True)


db.init()
now = datetime.now(timezone.utc)

# categories and codes
s = sources.split(["cs.RO", "biorxiv.neuroscience", "medrxiv", "journal.S137773608"])
check("split categories", s == {"arxiv": ["cs.RO"], "biorxiv": ["neuroscience"], "medrxiv": ["*"], "journal": ["S137773608"], "openreview": []}, s)
check("labels", sources.code_label("journal.S137773608") == "Nature" and sources.code_label("biorxiv.neuroscience") == "神经科学")
check("TeX in titles", texclean.clean_tex("P(Yes): 15$\\times$ Gains on $\\mathbb{R}^d$") == "P(Yes): 15× Gains on ℝᵈ")

t = time.time()
n = sources.ingest_rxiv("biorxiv", ["neuroscience"], now - timedelta(days=3), now)
check("bioRxiv neuroscience, last 3 days", n > 5, f"{n} papers in {time.time() - t:.1f}s")
t = time.time()
n2 = sources.ingest_rxiv("medrxiv", ["epidemiology"], now - timedelta(days=3), now)
check("medRxiv epidemiology, last 3 days", n2 > 0, f"{n2} papers in {time.time() - t:.1f}s")
t = time.time()
n3 = sources.ingest_journals(["S137773608", "S64187185", "S1336409049"], now - timedelta(days=10), now)
check("journals (Nature, Nature Communications, eLife), last 10 days", n3 > 10, f"{n3} papers in {time.time() - t:.1f}s")

con = db.connect()
rows = {src: con.execute("SELECT * FROM papers WHERE source=? LIMIT 3", (src,)).fetchall() for src in ("biorxiv", "medrxiv", "journal")}
stats = {r["source"]: r["n"] for r in con.execute("SELECT source, count(*) n FROM papers GROUP BY source")}
with_pmc = con.execute("SELECT count(*) FROM papers WHERE pmcid IS NOT NULL").fetchone()[0]
with_pdf = con.execute("SELECT count(*) FROM papers WHERE source='journal' AND pdf_link IS NOT NULL").fetchone()[0]
con.close()
print("stored:", stats, "journal papers with PMC id:", with_pmc, "with open PDF:", with_pdf)
for src, rs in rows.items():
    for r in rs[:1]:
        c = rank.card(r)
        print(f"  card {src}: {c['title'][:70]!r} | primary={c['primary']!r} venue={c['venue']!r} page={c['page_url'][:60]} pdf={bool(c['pdf_url'])}")
        check(f"card fields for {src}", c["title"] and c["abstract"] and c["page_url"] and c["authors"])

# full text: a journal paper in PMC, and a bioRxiv preprint
async def ft():
    con = db.connect()
    pmc = con.execute("SELECT id FROM papers WHERE pmcid IS NOT NULL LIMIT 1").fetchone()
    bx = con.execute("SELECT id FROM papers WHERE source='biorxiv' LIMIT 1").fetchone()
    con.close()
    if pmc:
        t = time.time()
        d = await fulltext.get(pmc["id"])
        print(f"  {pmc['id']}: source={d['source']} in {time.time() - t:.1f}s", {k: (len(v) if isinstance(v, (list, str)) else v) for k, v in d.items() if k in ("html", "toc", "imgs", "ft")})
        check("journal paper with PMC id opens as full text", d["source"] == "epmc" and d["html"].count("<p") > 10)
        if d.get("imgs"):
            t = time.time()
            img = await fulltext.image(pmc["id"], 0)
            check("first figure from the Europe PMC image package", img and len(img[0]) > 2000, f"{img and (len(img[0]), img[1])} in {time.time() - t:.1f}s")
    else:
        print("  (no journal paper with a PMC id in this sample)")
    if bx:
        d = await fulltext.get(bx["id"])
        check("bioRxiv preprint: full text from Europe PMC or the bioRxiv page", d["source"] in ("epmc", "external"), d["source"])
asyncio.run(ft())
print("ALL PASS" if ok else "SOME FAILED")
