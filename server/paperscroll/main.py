"""HTTP API + static web UI."""
from __future__ import annotations

import asyncio
import csv
import io
import json
import logging
import mimetypes
import re
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from urllib.parse import urlencode

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import __version__, auth, config, db, figures, jobs, rank
from .embed import INDEX

mimetypes.add_type("text/javascript", ".mjs")   # pdf.js modules; Windows' registry may not know the extension

log = logging.getLogger("paperscroll")


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init()
    auth.token()   # created on first start
    jobs.start()
    cfg = config.load()
    if cfg.get("host") in ("0.0.0.0", "::"):
        from . import discovery
        threading.Thread(target=discovery.start, args=(int(cfg.get("port", 8765)),), daemon=True).start()
    if cfg.get("auto_tailscale"):
        from . import connect
        threading.Thread(target=connect.auto_tailscale, daemon=True).start()
    yield
    jobs.stop()
    from . import discovery
    discovery.stop()


app = FastAPI(title="PaperScroll", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


# ------------------------------------------------------------------ status / config

_WV = {"at": 0.0, "v": "0"}


def web_version() -> str:
    """Changes whenever any UI file changes; the app compares it to offer a reload. (Walking the folder on every
    page load is slow on Windows, so the answer is reused for a few seconds.)"""
    now = time.time()
    if now - _WV["at"] > 5:
        m = max((p.stat().st_mtime for p in config.WEB.rglob("*") if p.is_file() and "download" not in p.parts), default=0)
        _WV.update(at=now, v=str(int(m)))
    return _WV["v"]


# The page names its scripts and stylesheets with ?v=<UI version>: the phone keeps them for good and asks again
# only after an update. Before, every start re-asked the computer about every file (one round trip each, slow
# over a Tailscale relay).
_ASSET = re.compile(r'((?:src|href)=")((?!https?:|/|data:|#)[^"?]+\.(?:js|css))"')
_INDEX = {"v": None, "html": ""}


def _index_html() -> str:
    v = web_version()
    if _INDEX["v"] != v:
        html = (config.WEB / "index.html").read_text("utf-8")
        html = _ASSET.sub(lambda m: f'{m.group(1)}{m.group(2)}?v={v}"', html).replace("__PS_V__", v)
        _INDEX.update(v=v, html=html)
    return _INDEX["html"]


class _TextGZip:
    """gzip for text (pages, scripts, styles, JSON): about a quarter of the bytes. Pictures, fonts, PDFs and the
    APK are already compressed and pass through untouched."""
    SKIP = ("/api/img/", "/api/ft/img/", "/api/ft/pdf/", "/fonts/", "/download/")

    def __init__(self, app):
        from starlette.middleware.gzip import GZipMiddleware
        self.app, self.gz = app, GZipMiddleware(app, minimum_size=1024, compresslevel=6)

    async def __call__(self, scope, receive, send):
        p = scope.get("path", "") if scope["type"] == "http" else ""
        if scope["type"] == "http" and not p.startswith(self.SKIP) and not p.endswith((".png", ".jpg", ".webp", ".woff2", ".pdf", ".apk", ".ico")):
            return await self.gz(scope, receive, send)
        return await self.app(scope, receive, send)


app.add_middleware(_TextGZip)


@app.middleware("http")
async def no_stale_ui(request, call_next):
    resp = await call_next(request)
    path = request.url.path
    if request.query_params.get("v") and path.endswith((".js", ".css", ".mjs")) and resp.status_code == 200:
        resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"   # versioned by the page
    elif path.startswith("/fonts/"):
        resp.headers["Cache-Control"] = "public, max-age=2592000"
    elif not path.startswith("/api/") and not path.startswith("/download/") and not path.startswith("/vendor/"):
        resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.middleware("http")
async def access(request, call_next):
    """Every request needs the pairing token (see auth.py), except pairing itself and a few public files."""
    path = request.url.path
    if not auth.enabled() or request.method == "OPTIONS" or auth.public(path):
        return await call_next(request)
    t = auth.from_request(request)
    if not auth.valid(t):
        if path.startswith("/api/"):
            return JSONResponse({"detail": "这台设备还没有和电脑配对", "unpaired": True}, status_code=401)
        return FileResponse(config.WEB / "locked.html", headers={"Cache-Control": "no-store"})
    if request.query_params.get("t") and request.method == "GET" and not path.startswith("/api/"):
        # opened from a pairing link: keep the token in a cookie and take it out of the address bar
        q = [(k, v) for k, v in request.query_params.multi_items() if k != "t"]
        resp = RedirectResponse(path + ("?" + urlencode(q) if q else ""), status_code=303)
    else:
        resp = await call_next(request)
    if request.cookies.get(auth.COOKIE) != t:
        resp.set_cookie(auth.COOKIE, t, max_age=10 * 365 * 86400, httponly=True, samesite="lax")
    return resp


# ------------------------------------------------------------------ pairing

@app.get("/api/ping")
def ping(request: Request):
    """Public: lets the phone app check that an address is a PaperScroll server, and whether it is paired."""
    from .connect import computer_name
    return {"app": "paperscroll", "name": computer_name(), "version": __version__,
            "paired": auth.valid(auth.from_request(request))}


class PairIn(BaseModel):
    code: str


@app.post("/api/pair")
def pair(p: PairIn):
    """Trade the 6-digit code shown on the computer for the access token."""
    if not auth.redeem(p.code):
        raise HTTPException(403, "配对码不对或已过期：看电脑上「手机连接」里显示的最新配对码")
    from . import connect
    c = connect.addresses()
    return {"token": auth.token(), "targets": c["targets"], "name": c["name"]}


@app.get("/api/session")
def session():
    """For a paired browser: the token, so an iPhone can keep it in the address it adds to the Home Screen."""
    return {"token": auth.token()}


@app.post("/api/connect/reset")
def connect_reset():
    """Unpair every device. This browser gets the new token straight away."""
    t = auth.reset_token()
    resp = JSONResponse({"ok": True})
    resp.set_cookie(auth.COOKIE, t, max_age=10 * 365 * 86400, httponly=True, samesite="lax")
    return resp


@app.get("/pair")
def pair_page():
    return FileResponse(config.WEB / "pair.html", headers={"Cache-Control": "no-store"})


@app.get("/manifest.webmanifest")
def manifest(request: Request):
    """Home-screen apps on iPhone keep their own cookies, so a paired device's start address carries the token."""
    m = json.loads((config.WEB / "manifest.webmanifest").read_text(encoding="utf-8"))
    t = auth.from_request(request)
    if auth.valid(t):
        m["start_url"] = "/?t=" + t
    return JSONResponse(m, media_type="application/manifest+json", headers={"Cache-Control": "no-store"})


@app.get("/api/status")
def status():
    con = db.connect()
    total = con.execute("SELECT COUNT(*) c FROM papers").fetchone()["c"]
    newest = con.execute("SELECT MAX(published) m FROM papers").fetchone()["m"]
    enriched = con.execute("SELECT COUNT(*) c FROM papers WHERE s2_at IS NOT NULL").fetchone()["c"]
    oa = con.execute("SELECT COUNT(*) c FROM papers WHERE oa_at IS NOT NULL").fetchone()["c"]
    con.close()
    cfg = config.load()
    from . import openreview
    return {"papers": total, "indexed": len(INDEX.ids), "s2_enriched": enriched, "newest": newest,
            "job": jobs.STATUS, "categories": cfg["categories"], "window_days": cfg["window_days"],
            "sync_times": cfg["sync_times"], "has_s2_key": bool(cfg.get("s2_api_key")),
            "has_openalex_key": bool(cfg.get("openalex_api_key")), "has_deepl_key": bool(cfg.get("deepl_api_key")),
            # only the last 4 characters, so you can see which key is saved (every request here is from a paired device)
            "keys": {k: _tail(cfg.get(f"{k}_api_key")) for k in ("openalex", "s2", "deepl", "llm")},
            "openalex_usage": _oa_usage(),
            "translate_lang": cfg.get("translate_lang", "ZH-HANS"), "oa_enriched": oa, "web_version": web_version(),
            "openreview": _openreview_status(cfg, openreview)}


def _openreview_status(cfg: dict, openreview) -> dict:
    """The OpenReview account (its email partly masked) and how many conferences are followed."""
    email = (cfg.get("openreview_email") or "").strip()
    at = email.find("@")
    masked = email[:2] + "•••" + (email[at:] if at > 0 else "") if email else ""
    followed = []
    for code in openreview.followed():
        try:
            name = openreview.venue(code)[1]
        except openreview.OpenReviewError:
            name = code
        followed.append({"code": code, "name": name})
    return {"login": openreview.configured(), "email": masked,
            "all": bool(cfg.get("openreview_all")), "venues": len(followed), "followed": followed,
            "presets": [{"code": k, "name": v[1]} for k, v in openreview.VENUES.items()]}


class ConfigIn(BaseModel):
    categories: list[str] | None = None
    window_days: int | None = None
    s2_api_key: str | None = None
    openalex_api_key: str | None = None
    deepl_api_key: str | None = None
    translate_lang: str | None = None
    openreview_email: str | None = None
    openreview_password: str | None = None     # only when typed: the field is left blank to keep the saved one
    openreview_all: bool | None = None         # also the public rejected / withdrawn submissions
    openreview_venues: dict | None = None      # conferences added by venue id: code -> {"id", "name"?}
    translate_provider: str | None = None      # auto | llm | deepl
    llm_base_url: str | None = None            # a chat model on an OpenAI-compatible API, for translation
    llm_api_key: str | None = None             # only when typed: the field is left blank to keep the saved one
    llm_model: str | None = None
    llm_max_tokens: int | None = None          # 0 = the service's default limit
    llm_workers: int | None = None             # requests sent at once; 0 = the default
    llm_extra: dict | None = None              # sent with every request to the chat model ({} = the service's choice)


CAT_RE = re.compile(r"^[a-z\-]+(\.[A-Za-z0-9\-]+)?$")   # arXiv codes, biorxiv.neuroscience, journal.S137773608, openreview.iclr-2026


def _tail(v: str | None) -> str | None:
    v = (v or "").strip()
    return ("••••" + v[-4:]) if len(v) >= 8 else ("••••" if v else None)


def _oa_usage() -> dict:
    from . import openalex
    return openalex.usage()


class KeyCheckIn(BaseModel):
    key: str | None = None


@app.post("/api/openalex/check")
def openalex_check(k: KeyCheckIn):
    from . import openalex
    return openalex.check_key(k.key)


@app.put("/api/config")
def put_config(c: ConfigIn):
    from . import openreview
    cfg = config.load()
    venues = dict(cfg.get("openreview_venues") or {})
    if c.openreview_venues:
        for code, v in c.openreview_venues.items():
            vid = str((v or {}).get("id") or "").strip()
            if not openreview.CODE_RE.match(code) or not openreview.VENUE_ID_RE.match(vid):
                raise HTTPException(400, f"invalid conference: {code}")
            venues[code] = {"id": vid, "name": (str(v.get("name") or "") or openreview.guess_name(vid)).strip()[:60]}
    if c.categories is not None:
        cats = [x.strip() for x in c.categories if x.strip()]
        known = set(openreview.VENUES) | set(venues)
        bad = [x for x in cats if not CAT_RE.match(x)
               or (x.startswith("openreview.") and x.count(".") == 1 and x.split(".", 1)[1] not in known)]
        if bad or not cats:
            raise HTTPException(400, f"invalid categories: {bad}")
        cfg["categories"] = list(dict.fromkeys(cats))
    if c.window_days is not None:
        cfg["window_days"] = max(7, min(730, c.window_days))
    if c.s2_api_key is not None:
        cfg["s2_api_key"] = c.s2_api_key.strip()
    if c.openalex_api_key is not None:
        cfg["openalex_api_key"] = c.openalex_api_key.strip()
    if c.deepl_api_key is not None:
        cfg["deepl_api_key"] = c.deepl_api_key.strip()
    if c.openreview_email is not None:
        cfg["openreview_email"] = c.openreview_email.strip()
    if c.openreview_password:
        cfg["openreview_password"] = c.openreview_password.strip()
    if c.openreview_email is not None or c.openreview_password:
        openreview.forget()   # another account: the token that was kept is for the old one
    if c.openreview_all is not None:
        cfg["openreview_all"] = bool(c.openreview_all)
    if c.openreview_venues:
        cfg["openreview_venues"] = venues
    if c.translate_lang is not None:
        from .translate import LANGS
        if c.translate_lang not in LANGS:
            raise HTTPException(400, "unsupported language")
        cfg["translate_lang"] = c.translate_lang
    if c.translate_provider is not None:
        if c.translate_provider not in ("auto", "llm", "deepl"):
            raise HTTPException(400, "unknown translation service")
        cfg["translate_provider"] = c.translate_provider
    for k in ("llm_base_url", "llm_model"):
        v = getattr(c, k)
        if v is not None:
            cfg[k] = v.strip()
    if c.llm_api_key:
        cfg["llm_api_key"] = c.llm_api_key.strip()
    if c.llm_max_tokens is not None:
        cfg["llm_max_tokens"] = max(0, min(65536, c.llm_max_tokens))
    if c.llm_workers is not None:
        cfg["llm_workers"] = max(0, min(16, c.llm_workers))
    if c.llm_extra is not None:
        cfg["llm_extra"] = c.llm_extra
    config.save(cfg)
    jobs.trigger()
    return status()


@app.post("/api/sync")
def sync():
    return {"started": jobs.trigger()}


# ------------------------------------------------------------------ profile + feed

class ProfileIn(BaseModel):
    topic: str = ""
    keywords: str = ""
    prefs: dict = {}


@app.get("/api/profile")
def get_profile():
    return rank.get_profile()


@app.put("/api/profile")
def put_profile(p: ProfileIn):
    out = rank.set_profile(p.topic, p.keywords, p.prefs)
    if p.topic.strip() and not db.kv_get("synced_cats"):   # first-run setup finished: start the first sync
        jobs.trigger()
    return out


class FeedIn(BaseModel):
    n: int = 6
    pin: str | None = None


@app.post("/api/feed")
async def feed(f: FeedIn):
    cfg = config.load()
    if not INDEX.ready.is_set():   # just started: the library is still loading in the background
        await asyncio.to_thread(INDEX.ready.wait, 90)
    ids, exp, why = rank.feed(max(1, min(20, f.n)), int(cfg["window_days"]), f.pin, cfg.get("recommender", "v2"))
    task = asyncio.ensure_future(figures.ensure(ids))
    try:   # wait briefly for figures/affiliations; the rest is fetched lazily by /api/img
        await asyncio.wait_for(asyncio.shield(task), 1.5)   # the card shows the picture whenever it arrives
    except asyncio.TimeoutError:
        pass
    cards = rank.cards_for(ids)
    for c in cards:
        c["explore"] = c["id"] in exp
        c["why"] = why.get(c["id"], {})
    return {"cards": cards, "indexed": len(INDEX.ids), "job": jobs.STATUS}


# ------------------------------------------------------------------ one conference at a time (OpenReview)

@app.get("/api/venues")
def venues():
    """The followed conferences for the 会议 sheet."""
    from . import openreview
    return {"venues": rank.venues(), "configured": openreview.configured(), "job": jobs.STATUS}


class VenueFeedIn(BaseModel):
    code: str
    n: int = 6
    order: str = "rel"      # rel: most similar to the topic first | rating: the reviewers' mean score | new: newest first


@app.post("/api/venue_feed")
async def venue_feed(f: VenueFeedIn):
    """The 会议 feed: the next papers of one conference that were not shown yet."""
    from . import openreview
    if not INDEX.ready.is_set():   # just started: the library is still loading in the background
        await asyncio.to_thread(INDEX.ready.wait, 90)
    try:
        ids, why = await asyncio.to_thread(rank.venue_feed, f.code, max(1, min(20, f.n)),
                                           f.order if f.order in ("rel", "rating", "new") else "rel")
    except openreview.OpenReviewError as ex:
        raise HTTPException(400, str(ex))
    task = asyncio.ensure_future(figures.ensure(ids))   # arXiv papers matched to the conference may lack their figure
    try:
        await asyncio.wait_for(asyncio.shield(task), 1.5)
    except asyncio.TimeoutError:
        pass
    cards = rank.cards_for(ids)
    for c in cards:
        c["explore"] = False
        c["why"] = why.get(c["id"], {})
    return {"cards": cards, "job": jobs.STATUS}


class VenueIn(BaseModel):
    code: str


@app.post("/api/venue/reset_seen")
def venue_reset_seen(v: VenueIn):
    """Start a conference over: forget that its papers were shown."""
    return {"ok": True, "papers": rank.reset_venue_seen(v.code)}


class OpenReviewCheckIn(BaseModel):
    venue_id: str | None = None    # a conference being added (otherwise the followed ones are checked)


@app.post("/api/openreview/check")
def openreview_check(c: OpenReviewCheckIn):
    """Log in with the saved account and look up the followed conferences (or the one being added)."""
    from . import openreview
    return openreview.check(c.venue_id)


@app.get("/api/recsys")
def recsys_state():
    """What the recommender has learned so far: interests, usual dwell time."""
    from . import recsys
    return {**recsys.explain(), "version": config.load().get("recommender", "v2")}


class TranslateIn(BaseModel):
    id: str | None = None             # translate this paper's title + abstract sentences
    texts: list[str] | None = None    # or arbitrary selected text
    lang: str | None = None
    xml: bool = False                 # texts are full-text paragraphs: English, <x i="n"/> marks formulas/citations to keep


@app.post("/api/translate")
def translate_(t: TranslateIn):
    """Translate on demand only (a tap on 译, or a text selection); results are cached per language."""
    from . import translate as tr
    lang = t.lang or config.load().get("translate_lang", tr.DEFAULT_LANG)
    try:
        if t.id:
            c = rank.cards_for([t.id])
            if not c:
                raise HTTPException(404, "unknown paper")
            c = c[0]
            sents = c["sents"] or [c["abstract"]]
            out = tr.translate([c["title"]] + sents, lang)
            return {"lang": lang, "title": out[0], "sents": out[1:]}
        if t.xml:
            texts = [x[:12000] for x in (t.texts or [])][:50]
            if not texts:
                raise HTTPException(400, "nothing to translate")
            return {"lang": lang, "texts": tr.translate(texts, lang, source="EN", xml=True)}
        texts = [x[:5000] for x in (t.texts or [])][:20]
        if not texts:
            raise HTTPException(400, "nothing to translate")
        return {"lang": lang, "texts": tr.translate(texts, lang, source=None)}
    except tr.TranslateError as e:
        raise HTTPException(400, str(e))


@app.get("/api/translate/info")
def translate_info():
    """What the 翻译 section shows: the languages, the service in use, the chat model's address and model, the services
    offered as a choice."""
    from . import translate as tr
    cfg = config.load()
    which = tr.provider()
    return {"langs": tr.LANGS, "lang": cfg.get("translate_lang", tr.DEFAULT_LANG),
            "provider": which, "want": cfg.get("translate_provider") or "auto",
            "has_key": bool(cfg.get("deepl_api_key")), "usage": tr.usage(),
            "llm": {"base_url": cfg.get("llm_base_url") or "", "model": cfg.get("llm_model") or "",
                    "key": _tail(cfg.get("llm_api_key")), "max_tokens": int(cfg.get("llm_max_tokens") or 0),
                    "workers": int(cfg.get("llm_workers") or 0), "extra": cfg.get("llm_extra") or {}},
            "providers": tr.PROVIDERS}


@app.get("/api/connect")
def connect_info():
    """Addresses a phone can use to reach this computer (Tailscale / LAN), for the 手机连接 section."""
    from . import connect
    return connect.addresses()


@app.post("/api/recsys/reset")
def recsys_reset():
    """Forget what the recommender learned from your reading (events and "not interested" marks). Likes, saves,
    notes and your topic stay; they are yours to change in 书房 / 设置."""
    with db.writer() as w:
        n = w.execute("DELETE FROM events").rowcount
        h = w.execute("UPDATE interactions SET hidden=0 WHERE hidden=1").rowcount
    return {"ok": True, "events": n, "unhidden": h}


@app.post("/api/reset_seen")
def reset_seen():
    with db.writer() as w:
        w.execute("DELETE FROM seen")
    return {"ok": True}


@app.get("/api/paper/{pid:path}")
async def paper(pid: str):
    await figures.ensure([pid])
    cards = rank.cards_for([pid])
    if not cards:
        raise HTTPException(404, "paper not in local database")
    return cards[0]


@app.get("/api/fulltext/{pid:path}")
async def fulltext_doc(pid: str):
    """Full text for the reader: arXiv's HTML version rewritten for the app, or {"source": "pdf"}."""
    from . import fulltext
    if not fulltext.ok_pid(pid):
        raise HTTPException(400, "not an arXiv id")
    try:
        d = await fulltext.get(pid)
    except Exception as ex:
        log.info("fulltext %s failed: %r", pid, ex)
        raise HTTPException(502, "arXiv 暂时连不上，稍后再试")
    return JSONResponse(fulltext.public(pid, d))


# images inside the full text; SVG must never run scripts in this origin
_IMG_HEADERS = {"Cache-Control": "public, max-age=2592000", "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'",
                "X-Content-Type-Options": "nosniff"}


@app.get("/api/ft/img/{pid:path}/{k}")
async def fulltext_img(pid: str, k: int):
    from . import fulltext
    if not fulltext.ok_pid(pid):
        raise HTTPException(400)
    try:
        r = await fulltext.image(pid, k)
    except Exception as ex:
        log.info("fulltext img %s/%s failed: %r", pid, k, ex)
        r = None
    if not r:
        raise HTTPException(404)
    return Response(r[0], media_type=r[1], headers=_IMG_HEADERS)


@app.get("/api/ft/pdf/{pid:path}")
async def fulltext_pdf(pid: str):
    from . import fulltext
    if not fulltext.ok_pid(pid):
        raise HTTPException(400)
    try:
        data = await fulltext.pdf(pid)
    except Exception as ex:
        log.info("fulltext pdf %s failed: %r", pid, ex)
        raise HTTPException(502, "arXiv 暂时连不上，稍后再试")
    if not data:
        raise HTTPException(404, "没有 PDF")
    return Response(data, media_type="application/pdf", headers={"Cache-Control": "private, max-age=2592000"})


@app.get("/api/img/{pid:path}")
async def img(pid: str):
    await figures.ensure([pid])          # no-op when the figure was already looked up
    data = await figures.image_bytes(pid)
    if not data:
        raise HTTPException(404)
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=604800"})


# ------------------------------------------------------------------ events / library

class EventIn(BaseModel):
    id: str
    kind: str            # view | skip | like | unlike | save | unsave | hide | unhide | comment | fig | read | link | share
    dwell: float | None = None
    text: str | None = None
    eid: str | None = None


FLAGS = {"like": ("liked", 1), "unlike": ("liked", 0), "save": ("saved", 1), "unsave": ("saved", 0),
         "hide": ("hidden", 1), "unhide": ("hidden", 0)}


@app.post("/api/event")
def event(e: EventIn):
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with db.writer() as w:
        cur = w.execute("INSERT OR IGNORE INTO events(ts,id,kind,dwell,text,eid) VALUES(?,?,?,?,?,?)",
                        (now, e.id, e.kind, e.dwell, e.text, (e.eid or None) and e.eid[:40]))
        if not cur.rowcount:   # duplicate of an event already stored
            return {"ok": True, "dup": True}
        if e.kind in FLAGS or e.kind == "comment":
            w.execute("INSERT OR IGNORE INTO interactions(id, updated) VALUES(?,?)", (e.id, now))
        if e.kind in FLAGS:
            col, val = FLAGS[e.kind]
            extra = {"liked": ", liked_at=?", "saved": ", saved_at=?"}.get(col, "")
            args = [val, now] + ([now] if extra else []) + [e.id]
            w.execute(f"UPDATE interactions SET {col}=?, updated=?{extra} WHERE id=?", args)
        elif e.kind == "comment":
            w.execute("UPDATE interactions SET comment=?, updated=? WHERE id=?", ((e.text or "").strip() or None, now, e.id))
    return {"ok": True}


def _library(kind: str) -> list[dict]:
    cond = {"like": "liked=1", "save": "saved=1", "note": "comment IS NOT NULL AND comment!=''",
            "hidden": "hidden=1"}.get(kind, "liked=1 OR saved=1 OR (comment IS NOT NULL AND comment!='')")
    con = db.connect()
    ids = [r["id"] for r in con.execute(f"SELECT id FROM interactions WHERE {cond} ORDER BY updated DESC")]
    con.close()
    return rank.cards_for(ids)


@app.get("/api/library")
def library(kind: str = "all"):
    return {"cards": _library(kind)}


def _bibtex(c: dict) -> str:
    if (c.get("or") or {}).get("bibtex"):   # OpenReview ships the camera-ready entry of an accepted paper
        return c["or"]["bibtex"].strip() + "\n"
    year = (c["published"] or "0000")[:4]
    last = (c["first_author"].split() or ["anon"])[-1]
    first_word = re.sub(r"[^A-Za-z]", "", (c["title"].split() or ["x"])[0]).lower()
    key = re.sub(r"[^A-Za-z0-9]", "", f"{last}{year}{first_word}")
    esc = lambda s: (s or "").replace("{", "\\{").replace("}", "\\}")
    common = [f"  title = {{{esc(c['title'])}}},", f"  author = {{{' and '.join(c['authors'])}}},", f"  year = {{{year}}},"]
    if c.get("source") == "openreview":   # a conference paper that is not on arXiv
        lines = [f"@inproceedings{{{key},", *common, f"  booktitle = {{{esc(c['venue'])}}},", f"  url = {{{c['page_url']}}},"]
    else:
        lines = [f"@misc{{{key},", *common, f"  eprint = {{{c['id']}}},", "  archivePrefix = {arXiv},",
                 f"  primaryClass = {{{c['primary']}}},", f"  url = {{{c['arxiv_url']}}},"]
    if c.get("doi"):
        lines.append(f"  doi = {{{c['doi']}}},")
    if c.get("venue") and c.get("source") != "openreview":
        lines.append(f"  note = {{{esc(c['venue'])}}},")
    return "\n".join(lines) + "\n}\n"


@app.get("/api/export")
def export(kind: str = "all", fmt: str = "bibtex"):
    cards = _library(kind)
    stamp = datetime.now().strftime("%Y%m%d")
    if fmt == "json":
        body, mt, ext = json.dumps(cards, ensure_ascii=False, indent=2), "application/json", "json"
    elif fmt == "csv":
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["arxiv_id", "title", "authors", "published", "venue", "citations", "liked", "saved", "note", "url"])
        for c in cards:
            w.writerow([c["id"], c["title"], "; ".join(c["authors"]), c["published"], c["venue"], c["citations"],
                        int(c["liked"]), int(c["saved"]), c["note"], c["arxiv_url"]])
        body, mt, ext = "﻿" + buf.getvalue(), "text/csv", "csv"
    elif fmt == "md":
        parts = [f"# PaperScroll 导出 {stamp}\n"]
        for c in cards:
            flags = " ".join(x for x, y in (("❤", c["liked"]), ("★", c["saved"])) if y)
            where = "OpenReview" if c.get("source") == "openreview" else "arXiv"
            parts.append(f"## {c['title']} {flags}\n\n- {where}: [{c['id']}]({c['arxiv_url']}) · {c['published']}"
                         + (f" · {c['venue']}" if c["venue"] else "")
                         + f"\n- Authors: {', '.join(c['authors'][:8])}{' et al.' if c['n_authors'] > 8 else ''}\n"
                         + (f"- 笔记: {c['note']}\n" if c["note"] else "")
                         + f"\n> {c['tldr']}\n\n{c['abstract']}\n")
        body, mt, ext = "\n".join(parts), "text/markdown", "md"
    else:
        body, mt, ext = "\n".join(_bibtex(c) for c in cards), "application/x-bibtex", "bib"
    return Response(body.encode("utf-8"), media_type=f"{mt}; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="paperscroll-{kind}-{stamp}.{ext}"'})


# ------------------------------------------------------------------ web UI

@app.get("/p/{pid:path}")
def share(pid: str):
    return RedirectResponse(f"/?p={pid}")


@app.get("/")
def index():
    from fastapi.responses import HTMLResponse
    return HTMLResponse(_index_html(), headers={"Cache-Control": "no-cache"})


app.mount("/", StaticFiles(directory=config.WEB), name="web")


@app.exception_handler(Exception)
async def err(_req, ex):
    log.exception("unhandled")
    return JSONResponse({"error": repr(ex)}, status_code=500)
