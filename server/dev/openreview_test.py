"""OpenReview conferences against a throw-away data directory and a local stand-in for api2.openreview.net (no network).
Covers: logging in (no account, wrong password, two-step verification, a token that expired), rate-limit back-off, paging,
merging with the arXiv papers already in the library, syncing again, pruning, cards, the 会议 feed, the PDF fetched with
the account, the HTTP API and exports.
Run: .venv\\Scripts\\python.exe dev\\openreview_test.py"""
import asyncio
import json
import os
import sys
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

os.environ.setdefault("PAPERSCROLL_DATA", tempfile.mkdtemp(prefix="ps-openreview-"))   # setdefault: the PDF helper process imports this file too
os.environ["PAPERSCROLL_AUTH"] = "0"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np  # noqa: E402
from paperscroll import config, db, embed, jobs, openreview, rank, sources  # noqa: E402

EMAIL, PASSWORD = "reader@example.com", "correct horse"
VID, STAGE = "ICLR.cc/2026/Conference", "ICLR.cc/2026/Conference/-/Submission"
QUIET_VID = "QUIET.cc/2027/Conference"   # exists on OpenReview, shows no paper there
MS = int(datetime(2026, 1, 22, tzinfo=timezone.utc).timestamp() * 1000)
STATE = {"tokens": {}, "token_uses": 1000, "logins": 0, "gets": [], "limit_once": 1}   # token_uses: a token is good for this many calls
PDF = (b"%PDF-1.4\n1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
       b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n"
       b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Contents 4 0 R "
       b"/Resources << /Font << /F1 5 0 R >> >> >> endobj\n"
       b"4 0 obj << /Length 44 >> stream\nBT /F1 24 Tf 20 100 Td (Hello PaperScroll) Tj ET\nendstream endobj\n"
       b"5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n"
       b"trailer << /Root 1 0 R >>\n%%EOF\n")


def note(nid, number, title, ratings, venueid=VID, venue="ICLR 2026 Poster", decision="Accept (Poster)", bibtex=""):
    replies = [{"id": f"{nid}-r{k}", "invitations": [f"{VID}/Submission{number}/Official_Review"],
                "content": {"rating": {"value": f"{r}: marginally below the acceptance threshold"}}} for k, r in enumerate(ratings)]
    if decision:
        replies.append({"id": f"{nid}-d", "invitations": [f"{VID}/Submission{number}/Decision"],
                        "content": {"decision": {"value": decision}}})
    return {"id": nid, "number": number, "forum": nid, "cdate": MS - 100 * 86400000, "pdate": MS + number * 3600000,
            "tmdate": MS + number, "invitations": [STAGE],
            "content": {"title": {"value": title},
                        "abstract": {"value": f"We study problem {number}. " + "We propose a method and evaluate it on robots. " * 12},
                        "authors": {"value": [f"Author {number} A", f"Author {number} B"]},
                        "pdf": {"value": f"/pdf/{nid}.pdf"}, "venue": {"value": venue}, "venueid": {"value": venueid},
                        "_bibtex": {"value": bibtex}},
            "details": {"replies": replies}}


ACCEPTED = [
    note("a1", 1, "Deep RL for robots: a survey!", [5, 4],
         bibtex="@inproceedings{lovelace2026deep,\n  title = {Deep RL for robots: a survey!},\n  booktitle = {ICLR},\n  year = {2026}\n}"),
    note("a2", 2, "Force feedback: learning dexterous manipulation.", [4, 4, 3]),
    note("a3", 3, "Vision-Language-Action Models for the Kitchen", [3, 3]),
    note("a4", 4, "A Diffusion Policy that Generalizes Across Embodiments", [5, 5, 5, 4]),
    note("a5", 5, "Self-Supervised Pretraining for Robot Control", [2, 3]),
    note("a6", 6, "Sim-to-Real Transfer with Neural Radiance Fields", [4]),
    note("a7", 7, "Legged Locomotion over Rough Terrain", [4, 5, 5]),
]
OTHERS = [
    note("r1", 11, "A Rejected Paper about Incremental Things", [2, 2], venueid=VID + "/Submission", venue="ICLR 2026 Conference Submission", decision="Reject"),
    note("r2", 12, "Another One the Reviewers Did Not Like", [1, 3, 2], venueid=VID + "/Submission", venue="ICLR 2026 Conference Submission", decision="Reject"),
    note("w1", 13, "Withdrawn Before the Decision", [], venueid=VID + "/Withdrawn_Submission", venue="ICLR 2026 Conference Withdrawn Submission", decision=""),
]
NOTES = ACCEPTED + OTHERS


class Fake(BaseHTTPRequestHandler):
    """What api2.openreview.net answers: /login, /groups, /notes (paged, rate-limited once), /pdf."""
    def log_message(self, *a):
        pass

    def _send(self, code, body, extra=None):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/pdf" if isinstance(body, bytes) else "application/json")
        self.send_header("Content-Length", str(len(data)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _authed(self) -> bool:
        tok = (self.headers.get("Authorization") or "").removeprefix("Bearer ")
        if tok not in STATE["tokens"]:
            return False
        STATE["tokens"][tok] -= 1
        if STATE["tokens"][tok] < 0:   # every token is good for token_uses calls: the client must log in again
            del STATE["tokens"][tok]
            return False
        return True

    def do_POST(self):
        d = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        STATE["logins"] += 1
        if d.get("password") == "mfa-account":
            return self._send(200, {"mfaPending": True, "mfaPendingToken": "pending", "mfaMethods": ["totp"], "preferredMethod": "totp"})
        if d.get("id") == EMAIL and d.get("password") == PASSWORD:
            tok = f"tok{STATE['logins']}"
            STATE["tokens"][tok] = STATE["token_uses"]
            return self._send(200, {"token": tok, "user": {"profile": {"id": "~Reader1"}}})
        self._send(401, {"name": "UserError", "message": "Wrong password"})

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        STATE["gets"].append((u.path, q, bool(self.headers.get("Authorization"))))
        if u.path == "/notes" and STATE["limit_once"]:   # before the token check: a rate-limited call must not use it up
            STATE["limit_once"] -= 1
            return self._send(429, {"name": "RateLimitError"}, {"Retry-After": "1"})
        if not self._authed():
            return self._send(401, {"name": "NotAuthorizedError", "message": "Missing or invalid token"})
        if u.path == "/groups":
            if q.get("id") == VID:
                return self._send(200, {"groups": [{"id": VID, "content": {"submission_name": {"value": "Submission"}}}]})
            if q.get("id") == QUIET_VID:   # a conference that keeps its submissions private, the way AAAI does
                return self._send(200, {"groups": [{"id": QUIET_VID, "content": {
                    "submission_name": {"value": "Submission"}, "public_submissions": {"value": False}}}]})
            return self._send(400, {"name": "GroupNotFoundError", "message": "Group was not found"})
        if u.path == "/notes":
            if "content.venueid" in q:
                sel = [x for x in NOTES if x["content"]["venueid"]["value"] == q["content.venueid"]]
            else:
                sel = [x for x in NOTES if q.get("invitation") in x["invitations"]]
            off, lim = int(q.get("offset", 0)), int(q.get("limit", 1000))
            return self._send(200, {"notes": sel[off:off + lim], "count": len(sel)})
        if u.path == "/pdf":
            return self._send(200, PDF) if q.get("id") in {x["id"] for x in NOTES} else self._send(404, {"name": "NotFoundError"})
        self._send(404, {"name": "NotFoundError"})


ok = True


def check(name, cond, detail=""):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail else ""), flush=True)


def iso_days_ago(days):
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")


def add_arxiv(pid, title, days=10):
    stamp = iso_days_ago(days)
    with db.writer() as w:
        w.execute("INSERT INTO papers(id, version, title, abstract, authors, categories, primary_cat, published, updated, "
                  "comment, journal_ref, doi) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                  (pid, 1, title, "We propose a method for " + title + ". " + "Experiments on robots show large gains. " * 8,
                   json.dumps([{"name": "Ada Lovelace", "aff": []}]), "cs.LG", "cs.LG", stamp, stamp, "", "", None))


def embed_as(pid, seed, q=None):
    """Give a paper a unit vector (as the embedding model does): a given one, or a random one."""
    rng = np.random.default_rng(seed)
    v = rng.normal(size=384).astype(np.float32) if q is None else np.asarray(q, dtype=np.float32)
    v = v / np.linalg.norm(v)
    with db.writer() as w:
        w.execute("UPDATE papers SET emb=? WHERE id=?", (v.astype(np.float32).tobytes(), pid))


def count(sql, *a):
    con = db.connect()
    n = con.execute(sql, a).fetchone()[0]
    con.close()
    return n


def one(sql, *a):
    con = db.connect()
    row = con.execute(sql, a).fetchone()
    con.close()
    return row


def err_of(fn):
    try:
        fn()
    except openreview.OpenReviewError as ex:
        return str(ex)
    return None


def accepted_of(pid):
    if pid not in embed.INDEX.pos:
        embed_as(pid, abs(hash(pid)) % 1000)
        embed.INDEX.reload()
    return float(embed.INDEX.accepted[embed.INDEX.pos[pid]])


def main():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    openreview.BASE = f"http://127.0.0.1:{srv.server_address[1]}"
    openreview.LIMIT, openreview.DELAY = 3, 0          # seven accepted papers: three pages
    rng = np.random.default_rng(7)
    topic = rng.normal(size=384).astype(np.float32)
    topic /= np.linalg.norm(topic)
    rank.topic_vector = lambda p: topic                # no model download: a fixed topic
    jobs.trigger = jobs.start = lambda *a, **k: True   # nothing syncs behind the API calls below
    notes = lambda: [g for g in STATE["gets"] if g[0] == "/notes"]

    db.init()
    cfg = config.load()
    cfg.update(categories=["cs.LG", "openreview.iclr-2026"], openreview_email="", openreview_password="")
    config.save(cfg)
    add_arxiv("2501.00001", "Deep RL for robots: a survey!")                                   # also on OpenReview (note a1)
    add_arxiv("2501.00002", "A Diffusion Policy That Generalizes across Embodiments")          # also on OpenReview (note a4)
    add_arxiv("2501.00003", "Unrelated Work on String Matching")

    # ---- account
    check("conferences are a source of their own", sources.split(["cs.LG", "openreview.iclr-2026", "openreview"])["openreview"] == ["iclr-2026"]
          and not sources.is_arxiv_cat("openreview.iclr-2026"))
    err = err_of(openreview.login)
    check("no account -> a message, not a traceback", err is not None and "账号" in err, err)
    cfg.update(openreview_email=EMAIL, openreview_password="nope")
    config.save(cfg)
    err = err_of(openreview.login)
    check("wrong password is recognised", err is not None and "密码" in err, err)
    cfg.update(openreview_password="mfa-account")
    config.save(cfg)
    err = err_of(openreview.login)
    check("two-step verification is explained", err is not None and "两步验证" in err, err)
    cfg.update(openreview_password=PASSWORD)
    config.save(cfg)
    check("login returns a token", openreview.login().startswith("tok"))
    check("unknown conference is None, not an error", openreview.venue_group("NOPE.cc/2026/Conference") is None)

    # ---- first sync
    status = {}
    n = sources.ingest_all(["cs.LG", "openreview.iclr-2026"], 90, False, status=status)
    check("seven accepted papers in three pages, after one rate-limited call", [g[1].get("offset") for g in notes()] == ["0", "0", "3", "6"],
          [g[1].get("offset") for g in notes()])
    check("every page was asked for with the token", all(g[2] for g in notes()))
    check("five papers that are not on arXiv were stored, two matched ones only updated", n == 7 and status.get("openreview") == "ICLR 2026：5 篇新论文，2 篇已在 arXiv"
          and count("SELECT COUNT(*) FROM papers WHERE source='openreview'") == 5, (n, status))
    check("the two arXiv papers were matched, not duplicated",
          count("SELECT COUNT(*) FROM papers WHERE id NOT LIKE '%:%' AND instr(categories, 'openreview.iclr-2026') > 0") == 2
          and count("SELECT COUNT(*) FROM papers WHERE id IN ('openreview:a1','openreview:a4')") == 0)
    row = one("SELECT * FROM papers WHERE id='2501.00001'")
    meta = json.loads(row["or_meta"])
    check("matched paper keeps its arXiv row and gains the conference",
          row["source"] is None and row["or_venue"] == "ICLR 2026" and row["or_url"].endswith("forum?id=a1")
          and meta["status"] == "accepted" and meta["rating"] == 4.5, meta)
    check("code marked as synced", "openreview.iclr-2026" in json.loads(db.kv_get("synced_src") or "[]"))
    STATE["gets"].clear()
    sources.ingest_all(["cs.LG", "openreview.iclr-2026"], 90, False)
    check("not asked again before the weekly re-check", not notes())
    with db.writer() as w:                              # a week later it is read again
        w.execute("INSERT INTO kv(k, v) VALUES('last_openreview', ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                  ((datetime.now(timezone.utc) - timedelta(days=8)).isoformat(timespec="seconds"),))
    logins = STATE["logins"]
    STATE["gets"].clear()
    sources.ingest_all(["cs.LG", "openreview.iclr-2026"], 90, False)
    check("asked again a week later (with the token still valid)", len(notes()) == 3 and STATE["logins"] == logins, (len(notes()), STATE["logins"] - logins))
    STATE["gets"].clear()
    STATE["tokens"].clear()                            # the token expired
    logins = STATE["logins"]
    sources.ingest_all(["cs.LG", "openreview.iclr-2026"], 90, True)
    check("a forced sync logs in again when the token expired", STATE["logins"] == logins + 1 and len(notes()) == 4, (STATE["logins"], len(notes())))
    check("syncing again changes nothing", count("SELECT COUNT(*) FROM papers WHERE source='openreview'") == 5
          and one("SELECT categories FROM papers WHERE id='2501.00001'")[0].split().count("openreview.iclr-2026") == 1)

    # ---- also the rejected and withdrawn submissions
    cfg["openreview_all"] = True
    config.save(cfg)
    done, _ = openreview.ingest(["iclr-2026"], True, full=True)
    check("all public submissions: rejected and withdrawn ones come too", done == {"iclr-2026"} and count("SELECT COUNT(*) FROM papers WHERE source='openreview'") == 8)
    rej = one("SELECT * FROM papers WHERE id='openreview:r1'")
    check("a rejected paper has no conference stamp and says so",
          rej["or_venue"] == "" and rej["venue"] is None and json.loads(rej["or_meta"])["status"] == "rejected")
    cfg["openreview_all"] = False
    config.save(cfg)

    # ---- cards
    from paperscroll import figures, fulltext
    c = rank.card(one("SELECT * FROM papers WHERE id='openreview:a7'"))
    check("card of an OpenReview paper", c["source"] == "openreview" and c["venue"] == "ICLR 2026" and c["accepted"]
          and c["tier"] == {"ccf": "A", "core": "A*"} and c["page_label"] == "OpenReview 页面"
          and c["page_url"].endswith("forum?id=a7") and c["pdf_url"].endswith("pdf?id=a7") and c["primary"] == "OpenReview · ICLR 2026"
          and c["fig_page"] and c["published"] == "2026-01-22",
          {k: c[k] for k in ("venue", "tier", "page_label", "pdf_url", "primary", "published")})
    check("card carries the reviews", c["or"]["rating"] == 4.67 and c["or"]["n"] == 3 and c["or"]["type"] == "Poster"
          and c["or"]["decision"] == "Accept (Poster)" and c["or"]["status_zh"] == "", c["or"])
    c2 = rank.card(row)
    check("card of the arXiv paper keeps arXiv links and shows the conference",
          c2["source"] == "arxiv" and c2["page_label"] == "arXiv 页面" and c2["venue"] == "ICLR 2026" and c2["accepted"]
          and c2["or"]["url"].endswith("forum?id=a1") and "ICLR 2026" in c2["tags"] and not c2["fig_page"], (c2["page_label"], c2["venue"], c2["tags"]))
    c3 = rank.card(rej)
    check("card of a rejected paper", not c3["accepted"] and not c3["venue"] and c3["or"]["status_zh"] == "被拒", (c3["venue"], c3["or"]))
    check("what the ranker takes for accepted", (accepted_of("openreview:a7"), accepted_of("openreview:r1"), accepted_of("2501.00001")) == (1.5, 0.0, 1.5),
          (accepted_of("openreview:a7"), accepted_of("openreview:r1"), accepted_of("2501.00001")))

    # ---- the 会议 feed
    for k, pid in enumerate(["openreview:a2", "openreview:a3", "openreview:a5", "openreview:a6", "openreview:a7", "openreview:r1", "openreview:r2", "openreview:w1"]):
        embed_as(pid, 100 + k)
    embed_as("openreview:a3", 0, q=topic)              # the one closest to the topic
    embed.INDEX.reload()
    vs = rank.venues()
    check("venues lists the conference with its papers", len(vs) == 1 and vs[0]["name"] == "ICLR 2026" and vs[0]["papers"] == 10 and vs[0]["unread"] == 10, vs)
    ex = rank._excluded()
    check("OpenReview-only papers stay out of the main feed", {"openreview:a7", "openreview:a3"} <= ex and "2501.00001" not in ex and "2501.00003" not in ex)
    rank.reset_venue_seen("iclr-2026")
    picked, why = rank.venue_feed("iclr-2026", 3, "rel")
    check("会议 feed: closest to the topic first", picked[0] == "openreview:a3" and len(picked) == 3 and why[picked[0]] == {"reason": "venue", "label": "ICLR 2026", "top": 0.1}, (picked, why[picked[0]]))
    check("served papers count as seen", rank.venues()[0]["unread"] == 7)
    rank.reset_venue_seen("iclr-2026")
    picked, _ = rank.venue_feed("iclr-2026", 2, "rating")
    check("by the reviewers' score (the second one is the arXiv paper it was matched to)", picked == ["2501.00002", "openreview:a7"], picked)
    rank.reset_venue_seen("iclr-2026")
    picked, _ = rank.venue_feed("iclr-2026", 2, "new")
    check("newest first (the arXiv versions were posted later than the conference)", set(picked) == {"2501.00001", "2501.00002"}, picked)
    # a token that expired on the server's side: the PDF fetch logs in again instead of giving up
    STATE["tokens"].clear()
    logins = STATE["logins"]
    data = asyncio.run(fulltext.pdf("openreview:a7"))
    check("the PDF fetch logs in again when the token expired", STATE["logins"] == logins + 1 and data[:4] == b"%PDF", (STATE["logins"] - logins,))
    while rank.venue_feed("iclr-2026", 20, "rel")[0]:
        pass
    check("runs out, then says so", rank.venue_feed("iclr-2026", 6, "rel")[0] == [] and rank.venues()[0]["unread"] == 0)
    check("and starts over on request", rank.reset_venue_seen("iclr-2026") == 10 and rank.venues()[0]["unread"] == 10)
    with db.writer() as w:
        w.execute("INSERT INTO interactions(id, hidden, updated) VALUES('openreview:a3', 1, '2026-01-01T00:00:00+00:00')")
    check("hidden papers are left out", rank.venues()[0]["unread"] == 9 and "openreview:a3" not in rank.venue_feed("iclr-2026", 20, "rel")[0])

    # ---- PDF with the account: the picture and the full text
    STATE["gets"].clear()
    img = asyncio.run(figures.image_bytes("openreview:a7"))
    pdf_gets = [g for g in STATE["gets"] if g[0] == "/pdf"]
    check("first page of the PDF becomes the picture, fetched with the token",
          bool(img) and img[:3] == b"\xff\xd8\xff" and [g[1].get("id") for g in pdf_gets][:1] == ["a7"] and pdf_gets[0][2], (len(img or b""), pdf_gets[:1]))
    check("reader accepts the id and gets the PDF", fulltext.ok_pid("openreview:a7") and not fulltext.ok_pid("openreview:../x")
          and asyncio.run(fulltext.pdf("openreview:a7"))[:4] == b"%PDF")

    # ---- pruning
    with db.writer() as w:
        w.execute("INSERT INTO papers(id, version, title, abstract, authors, categories, primary_cat, published, updated, source) "
                  "VALUES('openreview:old', 1, 'Old', 'Old abstract', '[]', 'openreview.iclr-2026', 'openreview.iclr-2026', ?1, ?1, 'openreview')",
                  (iso_days_ago(400),))
        w.execute("INSERT INTO interactions(id, liked, updated) VALUES('openreview:a2', 1, '2026-01-01T00:00:00+00:00')")
        w.execute("UPDATE papers SET published=? WHERE id='2501.00003'", (iso_days_ago(400),))
    jobs._prune(datetime.now(timezone.utc), 90, ["cs.LG", "openreview.iclr-2026"])
    check("an old arXiv paper is pruned as before, an old conference paper is not",
          count("SELECT COUNT(*) FROM papers WHERE id='2501.00003'") == 0 and count("SELECT COUNT(*) FROM papers WHERE id='openreview:old'") == 1)
    jobs._prune(datetime.now(timezone.utc), 90, ["cs.LG"])
    check("unfollowing the conference removes its papers, except the liked one",
          count("SELECT COUNT(*) FROM papers WHERE source='openreview'") == 1 and count("SELECT COUNT(*) FROM papers WHERE id='openreview:a2'") == 1)
    check("the matched arXiv papers stay", count("SELECT COUNT(*) FROM papers WHERE id='2501.00001'") == 1)

    # ---- the HTTP API
    from fastapi.testclient import TestClient
    from paperscroll.main import _bibtex, app
    cli = TestClient(app)                               # no lifespan: nothing syncs, no model is downloaded
    r = cli.get("/api/status").json()["openreview"]
    check("status describes the OpenReview account", r["login"] and r["email"] == "re•••@example.com" and r["venues"] == 1 and len(r["presets"]) == 9, r)
    r = cli.post("/api/openreview/check", json={}).json()
    r2 = cli.post("/api/openreview/check", json={"venue_id": "NOPE.cc/2026/Conference"}).json()
    check("check endpoint: how many papers each conference shows, and whether a typed id exists",
          r == {"ok": True, "venues": [{"code": "iclr-2026", "name": "ICLR 2026", "ok": True, "papers": 7, "private": False}], "custom": None}
          and r2["custom"] == {"name": "NOPE 2026", "ok": False, "papers": -1, "private": False, "id": "NOPE.cc/2026/Conference"} and r2["ok"] is False, (r, r2))
    r3 = cli.post("/api/openreview/check", json={"venue_id": QUIET_VID}).json()
    check("…and a conference that exists but keeps its submissions private is told apart from a missing one",
          r3["custom"] == {"name": "QUIET 2027", "ok": True, "papers": 0, "private": True, "id": QUIET_VID}, r3["custom"])
    r = cli.put("/api/config", json={"categories": ["cs.LG", "openreview.iclr-2026", "openreview.corl-2025"],
                                     "openreview_venues": {"corl-2025": {"id": "robot-learning.org/CoRL/2025/Conference"}}}).json()
    check("a conference can be added by its venue id", r["openreview"]["venues"] == 2
          and openreview.venue("corl-2025") == ("robot-learning.org/CoRL/2025/Conference", "CoRL 2025"), r["openreview"])
    check("an unknown conference code is refused", cli.put("/api/config", json={"categories": ["cs.LG", "openreview.nope-2099"]}).status_code == 400)
    check("a malformed venue id is refused", cli.put("/api/config", json={"openreview_venues": {"x": {"id": "https://evil"}}}).status_code == 400)
    cli.put("/api/config", json={"categories": ["cs.LG", "openreview.iclr-2026"], "openreview_password": ""})
    check("a blank password keeps the saved one", config.load()["openreview_password"] == PASSWORD)
    rank.reset_venue_seen("iclr-2026")
    r = cli.get("/api/venues").json()
    check("GET /api/venues (the arXiv papers it was matched to count as the conference's)", r["configured"] and r["venues"][0]["name"] == "ICLR 2026"
          and r["venues"][0]["papers"] == 3 and r["venues"][0]["unread"] == 3, r)
    r = cli.post("/api/venue_feed", json={"code": "iclr-2026", "n": 6}).json()
    check("POST /api/venue_feed", sorted(c["id"] for c in r["cards"]) == ["2501.00001", "2501.00002", "openreview:a2"]
          and all(c["why"]["reason"] == "venue" for c in r["cards"]) and r["cards"][0]["or"]["url"].startswith("https://openreview.net/forum?id="))
    check("and nothing is left once they were all shown", cli.post("/api/venue_feed", json={"code": "iclr-2026", "n": 6}).json()["cards"] == [])
    check("unknown code -> 400", cli.post("/api/venue_feed", json={"code": "nope"}).status_code == 400)
    rank.reset_venue_seen("iclr-2026")
    cards = rank.cards_for(["openreview:a2", "2501.00001"])
    check("BibTeX: the entry OpenReview ships", _bibtex(cards[1]).startswith("@inproceedings{lovelace2026deep"))
    check("BibTeX: a conference paper without one", _bibtex(cards[0]).startswith("@inproceedings{") and "booktitle = {ICLR 2026}" in _bibtex(cards[0]))
    # ---- a conference that shows nothing on OpenReview (AAAI & co. keep their submissions private), and a wrong id
    c = config.load()
    kept = list(c["categories"])
    c["categories"] = ["cs.LG", "openreview.iclr-2026", "openreview.quiet-2027", "openreview.nope-2027"]
    c["openreview_venues"] = {**(c.get("openreview_venues") or {}), "quiet-2027": {"id": QUIET_VID, "name": "QUIET 2027"},
                              "nope-2027": {"id": "NOPE.cc/2027/Conference", "name": "NOPE 2027"}}
    config.save(c)
    done, _ = openreview.ingest(["iclr-2026", "quiet-2027", "nope-2027"], False, full=True)
    notes_ = {k: db.kv_get(f"or_note_{k}") or "" for k in ("iclr-2026", "quiet-2027", "nope-2027")}
    check("a conference that keeps its submissions private: said so", done == {"iclr-2026", "quiet-2027", "nope-2027"}
          and "不公开投稿" in notes_["quiet-2027"] and "不公开投稿" not in notes_["iclr-2026"], notes_)
    check("a conference id that leads nowhere: said so", "找不到这个会议 ID" in notes_["nope-2027"], notes_["nope-2027"])
    check("the empty ones are remembered", json.loads(db.kv_get("openreview_empty")) == ["nope-2027", "quiet-2027"], db.kv_get("openreview_empty"))
    vs = {v["code"]: v for v in rank.venues()}
    check("the 会议 sheet gets the reason", vs["quiet-2027"]["papers"] == 0 and "不公开投稿" in vs["quiet-2027"]["note"]
          and vs["iclr-2026"]["note"] is None, {k: (v["papers"], v["note"]) for k, v in vs.items()})
    STATE["gets"].clear()
    sources.ingest_all(c["categories"], 365, False)
    asked = sorted(g[1].get("content.venueid") for g in STATE["gets"] if g[0] == "/notes")
    check("at the next sync the empty ones are looked at again, the one with its papers is not (weekly)",
          asked == sorted([QUIET_VID, "NOPE.cc/2027/Conference"]), asked)
    c["categories"], c["openreview_venues"] = kept, {k: v for k, v in c["openreview_venues"].items() if not k.endswith("-2027")}
    config.save(c)

    if figures._POOL is not None:                      # the PDF helper process: do not leave it to the interpreter's exit
        figures._POOL.shutdown(wait=True)
        figures._POOL = None
    srv.shutdown()
    print("ALL PASS" if ok else "SOME FAILED")
    sys.exit(0 if ok else 1)


def serve(port: int = 8798) -> None:
    """Keep the stand-in for api2.openreview.net running, to look at the 会议 feed in a browser:
    PAPERSCROLL_OPENREVIEW_URL=http://127.0.0.1:8798 with the account reader@example.com / correct horse."""
    print(f"stand-in for api2.openreview.net on http://127.0.0.1:{port} (account {EMAIL} / {PASSWORD})", flush=True)
    ThreadingHTTPServer(("127.0.0.1", port), Fake).serve_forever()


if __name__ == "__main__":
    if "--serve" in sys.argv:
        serve(int(sys.argv[-1]) if sys.argv[-1].isdigit() else 8798)
    else:
        main()
