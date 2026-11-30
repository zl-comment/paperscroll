"""Key figure + affiliations from arXiv's official HTML version, and a resized local image cache.
Papers without a usable figure (no HTML version, or only SVG) get the first page of their PDF as the picture."""
from __future__ import annotations

import asyncio
import io
import json
import logging
import re
import threading
from html.parser import HTMLParser
from urllib.parse import urljoin

import httpx

from . import config, db

log = logging.getLogger("paperscroll.fig")
UA = "paperscroll/0.1 (personal paper reader)"


class _Parser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack: list[tuple[str, str]] = []
        self.fig_depth = None
        self.fig_img = None
        self.first_img = None
        self.aff_depth = None
        self.affs: list[str] = []
        self._buf: list[str] = []
        self.done = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = a.get("class") or ""
        self.stack.append((tag, cls))
        depth = len(self.stack)
        if tag == "figure" and "ltx_figure" in cls and "ltx_table" not in cls and self.fig_img is None:
            self.fig_depth = depth
        if tag == "img" and a.get("src"):
            if self.fig_depth is not None and self.fig_img is None:
                self.fig_img = a["src"]
            if self.first_img is None and "ltx_graphics" in cls:
                self.first_img = a["src"]
        if self.aff_depth is None and ("ltx_role_affiliation" in cls or "ltx_role_address" in cls):
            self.aff_depth = depth
            self._buf = []
        if tag in ("br",) and self.aff_depth is not None:
            self._buf.append("\n")
        if tag == "img":
            self.stack.pop()   # void element

    def handle_endtag(self, tag):
        if not self.stack:
            return
        # pop to the matching tag (HTML may be sloppy)
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                depth = i + 1
                if self.aff_depth is not None and depth <= self.aff_depth:
                    txt = "".join(self._buf)
                    txt = re.sub(r"Affiliation:\s*", "\n", txt.replace("\xa0", " "))
                    txt = re.sub(r"[*†‡§¶∗]\s*(Equal|Corresponding|Project|Work done)[^\n]*", "", txt, flags=re.I)
                    for part in re.split(r"\n|;", txt):
                        part = re.sub(r"^[\s\d*†‡§¶,∗♠♣♡♢♮\[\]()]+", "", part).strip(" ,[]")
                        if 3 < len(part) < 160 and "@" not in part and not re.search(r"[{}\\]", part) and len(re.findall(r"[A-Za-z\u4e00-\u9fff]", part)) >= 4:
                            self.affs.append(part)
                    self.aff_depth = None
                if self.fig_depth is not None and depth <= self.fig_depth:
                    self.fig_depth = None
                del self.stack[i:]
                return

    def handle_data(self, data):
        if self.aff_depth is not None:
            self._buf.append(data)


def parse_html(html: str, base: str) -> tuple[str | None, list[str]]:
    p = _Parser()
    try:
        p.feed(html[:3_000_000])
    except Exception:
        pass
    src = p.fig_img or p.first_img
    url = urljoin(base, src) if src else None
    affs, seen = [], set()
    for a in p.affs:
        k = a.lower()
        if k not in seen:
            seen.add(k)
            affs.append(a)
    return url, affs[:6]


async def fetch_one(client: httpx.AsyncClient, pid: str) -> None:
    state, fig, affs = 3, None, []
    try:
        r = await client.get(f"https://arxiv.org/html/{pid}", timeout=12)
        if r.status_code == 200 and "ltx_document" in r.text[:200000]:
            fig, affs = parse_html(r.text, str(r.url))
            state = 1 if fig else 2
        elif r.status_code in (404, 200):
            state = 2
    except Exception as ex:
        log.info("html fetch failed %s: %r", pid, ex)
    with db.writer() as w:
        w.execute("UPDATE papers SET fig_state=?, fig_url=?, affiliations=? WHERE id=?",
                  (state, fig, json.dumps(affs, ensure_ascii=False) if affs else None, pid))


async def ensure(pids: list[str]) -> None:
    """Fetch figure/affiliations for papers not yet checked (or errored), in parallel."""
    if not pids:
        return
    con = db.connect()
    q = ",".join("?" * len(pids))
    todo = [r["id"] for r in con.execute(f"SELECT id FROM papers WHERE id IN ({q}) AND fig_state IN (0,3)", pids)
            if ":" not in r["id"]]   # arXiv HTML only; other sources: image_bytes() looks for a figure itself
    con.close()
    if not todo:
        return
    async with httpx.AsyncClient(headers={"User-Agent": UA}, follow_redirects=True) as client:
        await asyncio.gather(*(fetch_one(client, p) for p in todo))


def _safe(pid: str) -> str:
    return re.sub(r"[^0-9A-Za-z._-]", "_", pid)


PDF_MAX = 40_000_000


def _render_first_page(data: bytes) -> bytes | None:
    """Page 1 of a PDF as a JPEG (pypdfium2; CPU-bound, run in a thread)."""
    try:
        import pypdfium2 as pdfium
        pdf = pdfium.PdfDocument(data)
        page = pdf[0]
        im = page.render(scale=1400 / max(page.get_width(), 1)).to_pil().convert("RGB")
        page.close(); pdf.close()
        im.thumbnail((1280, 1700))
        out = io.BytesIO()
        im.save(out, "JPEG", quality=80, optimize=True)
        return out.getvalue()
    except Exception as ex:
        log.info("pdf render failed: %r", ex)
        return None


_POOL = None
_POOL_LOCK = threading.Lock()


def _watch_parent(parent: int) -> None:
    """In the helper process: exit when the app is gone (killed, crashed, or replaced by an update)."""
    import os
    import time

    def watch():
        while True:
            time.sleep(3)
            try:
                if os.getppid() != parent:
                    os._exit(0)
                if os.name == "nt":
                    import ctypes
                    h = ctypes.windll.kernel32.OpenProcess(0x1000 | 0x00100000, False, parent)   # QUERY_LIMITED | SYNCHRONIZE
                    if not h or ctypes.windll.kernel32.WaitForSingleObject(h, 0) == 0:          # gone / exited
                        os._exit(0)
                    ctypes.windll.kernel32.CloseHandle(h)
                else:
                    os.kill(parent, 0)
            except OSError:
                os._exit(0)
    threading.Thread(target=watch, daemon=True).start()


def _render_isolated(data: bytes) -> bytes | None:
    """Render in a separate process, one PDF at a time. PDFium is not thread-safe (two renders at once crashed the
    whole app), and a broken PDF can crash it too: then only the helper process dies and the picture is skipped."""
    global _POOL
    from concurrent.futures import ProcessPoolExecutor
    from concurrent.futures.process import BrokenProcessPool
    with _POOL_LOCK:
        try:
            if _POOL is None:
                import os
                _POOL = ProcessPoolExecutor(max_workers=1, initializer=_watch_parent, initargs=(os.getpid(),))
            return _POOL.submit(_render_first_page, data).result(timeout=90)
        except BrokenProcessPool:
            log.warning("PDF renderer crashed; picture skipped")
            _POOL = None
            return None
        except Exception as ex:
            log.info("pdf render skipped: %r", ex)
            return None


def _pdf_url(pid: str) -> str | None:
    if ":" not in pid:
        return f"https://arxiv.org/pdf/{pid}"
    con = db.connect()
    row = con.execute("SELECT pdf_link, source FROM papers WHERE id=?", (pid,)).fetchone()
    con.close()
    if not row or not row["pdf_link"] or row["source"] in ("biorxiv", "medrxiv"):   # bioRxiv blocks automated downloads
        return None
    return row["pdf_link"]


async def _pdf_cover(pid: str) -> bytes | None:
    """JPEG of the PDF's first page; b"" when there will never be one (no PDF, not a PDF, too large, unrenderable),
    None when it may work later (network)."""
    url = _pdf_url(pid)
    if not url:
        return b""
    data = None
    if pid.startswith("openreview:"):   # the API serves the PDF to the account; the web address is for browsers
        from . import openreview
        data, why = await openreview.fetch_pdf(pid, 45)
        if data is None:
            log.info("OpenReview PDF %s: %s; trying the public address", pid, why)
        elif not data.startswith(b"%PDF") or len(data) > PDF_MAX:
            return b""
    if data is None:
        async with httpx.AsyncClient(headers={"User-Agent": UA}, follow_redirects=True) as client:
            try:
                r = await client.get(url, timeout=45)
            except Exception as ex:
                log.info("pdf fetch failed %s: %r", pid, ex)
                return None
        if r.status_code in (403, 404, 410):
            return b""
        if r.status_code != 200:
            return None
        if not r.content.startswith(b"%PDF") or len(r.content) > PDF_MAX:
            return b""
        data = r.content
    return await asyncio.to_thread(_render_isolated, data) or b""


async def image_bytes(pid: str) -> bytes | None:
    """Return a phone-sized JPEG of the key figure (or of the PDF's first page), cached on disk."""
    config.FIG_DIR.mkdir(parents=True, exist_ok=True)
    path = config.FIG_DIR / f"{_safe(pid)}.jpg"
    none = path.with_suffix(".none")   # no picture could be made: do not download the PDF again on every view
    if path.exists():
        return path.read_bytes()
    if none.exists():
        return None
    data = await _figure(pid)
    if not data:
        data = await _pdf_cover(pid)
    if data:
        path.write_bytes(data)
        return data
    if data == b"":
        none.touch()
    return None


async def _figure(pid: str) -> bytes | None:
    con = db.connect()
    row = con.execute("SELECT fig_url, pmcid FROM papers WHERE id=?", (pid,)).fetchone()
    con.close()
    if row and row["pmcid"] and not row["fig_url"]:   # journal papers in PubMed Central: their first figure
        from . import fulltext
        data = await fulltext.pmc_first_figure(row["pmcid"])
        return _resize(data) if data else None
    if not row or not row["fig_url"]:
        return None
    async with httpx.AsyncClient(headers={"User-Agent": UA}, follow_redirects=True) as client:
        try:
            r = await client.get(row["fig_url"], timeout=20)
            r.raise_for_status()
        except Exception:
            return None
    return _resize(r.content)


def _resize(data: bytes) -> bytes | None:
    """Phone-sized JPEG on white; None for SVG or anything PIL cannot read."""
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(data))
        if im.mode in ("RGBA", "LA", "P"):
            im = im.convert("RGBA")
            bg = Image.new("RGB", im.size, (255, 255, 255))
            bg.paste(im, mask=im.split()[-1])
            im = bg
        else:
            im = im.convert("RGB")
        im.thumbnail((1280, 1280))
        out = io.BytesIO()
        im.save(out, "JPEG", quality=82, optimize=True)
        data = out.getvalue()
    except Exception:
        # SVG or unreadable: the caller falls back to the PDF's first page
        return None
    return data
