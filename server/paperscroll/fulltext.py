"""Full text for the reader (全文精读).

arXiv publishes most papers as HTML converted from their LaTeX source (LaTeXML, arxiv.org/html/<id>). We download
that page once, keep only the paper itself and rewrite it into a small, safe HTML subset that the app styles on
its own: sections and headings, paragraphs, formulas (LaTeX source for KaTeX plus the MathML as a fallback),
figures, tables, lists, theorems, code, footnotes and the reference list. Images are served through this computer
(/api/ft/img/...), so the phone needs no access to arXiv. Papers without an HTML version are read as PDF in the
app (/api/ft/pdf/...). Everything is cached under data/fulltext.

Other sources (PubMed Central / bioRxiv JATS XML, …) plug in as further converters producing the same subset."""
from __future__ import annotations

import asyncio
import hashlib
import io
import json
import logging
import os
import re
import time
from datetime import datetime
from html import escape
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx

from . import config

log = logging.getLogger("paperscroll.fulltext")
UA = "paperscroll/0.1 (personal paper reader)"
VERSION = 4                      # bump when the converter changes: cached documents are rebuilt
PID = re.compile(r"^(\d{4}\.\d{4,5}|[a-z\-]+(\.[A-Z]{2})?/\d{7})(v\d+)?$")
IMG_MAX = 40_000_000
SHRINK_OVER = 1_500_000
PDF_MAX = 60_000_000


def ok_pid(pid: str) -> bool:
    return bool(PID.match(pid)) or bool(
        re.match(r"^(doi:10\.\d{4,9}/\S{1,200}|openalex:W\d+|openreview:[A-Za-z0-9]{1,40})$", pid))


def _dir():
    d = config.DATA / "fulltext"
    (d / "img").mkdir(parents=True, exist_ok=True)
    (d / "pdf").mkdir(parents=True, exist_ok=True)
    return d


def _safe(pid: str) -> str:
    return re.sub(r"[^0-9A-Za-z._-]", "_", pid)


# ------------------------------------------------------------------ a small DOM from html.parser

VOID = {"img", "br", "hr", "meta", "link", "input", "col", "source", "wbr", "area", "base", "embed", "param", "track"}


class Node:
    __slots__ = ("tag", "attrs", "children", "parent")

    def __init__(self, tag, attrs=None, parent=None):
        self.tag, self.attrs, self.children, self.parent = tag, attrs or {}, [], parent

    @property
    def cls(self) -> set[str]:
        return set((self.attrs.get("class") or "").split())

    def has(self, c: str) -> bool:
        return c in self.cls

    def text(self) -> str:
        return "".join(c if isinstance(c, str) else c.text() for c in self.children)

    def find_all(self, pred):
        for c in self.children:
            if isinstance(c, Node):
                if pred(c):
                    yield c
                yield from c.find_all(pred)

    def find(self, pred):
        return next(self.find_all(pred), None)


class _Tree(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("#root")
        self.cur = self.root

    def handle_starttag(self, tag, attrs):
        n = Node(tag, {k: (v or "") for k, v in attrs}, self.cur)
        self.cur.children.append(n)
        if tag not in VOID:
            self.cur = n

    def handle_startendtag(self, tag, attrs):
        n = Node(tag, {k: (v or "") for k, v in attrs}, self.cur)
        self.cur.children.append(n)

    def handle_endtag(self, tag):
        n = self.cur
        while n is not self.root and n.tag != tag:   # tolerate unclosed tags
            n = n.parent
        if n is not self.root:
            self.cur = n.parent

    def handle_data(self, data):
        self.cur.children.append(data)


def parse(html: str) -> Node:
    t = _Tree()
    t.feed(html)
    return t.root


# ------------------------------------------------------------------ LaTeXML -> reader HTML

MATH_TAGS = {"math", "semantics", "mrow", "mi", "mn", "mo", "msub", "msup", "msubsup", "mfrac", "msqrt", "mroot",
             "mtext", "mspace", "mover", "munder", "munderover", "mtable", "mtr", "mtd", "mlabeledtr", "mstyle",
             "mpadded", "mphantom", "menclose", "mmultiscripts", "mprescripts", "none", "ms", "merror"}
MATH_ATTRS = {"mathvariant", "stretchy", "fence", "separator", "lspace", "rspace", "displaystyle", "scriptlevel",
              "columnalign", "rowspacing", "columnspacing", "width", "height", "depth", "accent", "accentunder",
              "linethickness", "movablelimits", "largeop", "symmetric", "display", "minsize", "maxsize", "notation"}
SKIP_CLS = {"ltx_page_navbar", "ltx_page_logo", "ltx_TOC", "ltx_toclist", "ltx_authors", "ltx_dates", "ltx_rdf",
            "ltx_page_footer", "ltx_bib_cited", "ltx_classification", "ltx_pagination", "ltx_ERROR", "ltx_rule"}
HEADS = {"ltx_section": 2, "ltx_appendix": 2, "ltx_bibliography": 2, "ltx_abstract": 2, "ltx_subsection": 3,
         "ltx_subsubsection": 4, "ltx_paragraph": 5, "ltx_subparagraph": 5}


class Converter:
    def __init__(self, base: str):
        self.base = base
        self.imgs: list[str] = []
        self.toc: list[dict] = []
        self.notes: list[str] = []

    # ---- helpers
    def img(self, n: Node) -> str:
        src = n.attrs.get("src") or (n.attrs.get("data") if n.tag == "object" else "") or ""   # SVG figures come as <object>
        if not src or src.startswith("data:"):
            return ""
        url = urljoin(self.base, src)
        if urlparse(url).hostname not in ("arxiv.org", "www.arxiv.org"):
            return ""
        self.imgs.append(url)
        k = len(self.imgs) - 1
        w, h = n.attrs.get("width", ""), n.attrs.get("height", "")
        size = f' width="{escape(w)}" height="{escape(h)}"' if w.isdigit() and h.isdigit() else ""
        return f'<img src="@IMG{k}@" alt="" loading="lazy"{size}>'

    def math(self, n: Node, display: bool | None = None) -> str:
        tex = n.attrs.get("alttext", "")
        disp = display if display is not None else n.attrs.get("display") == "block"
        ml = self.mathml(n)
        if disp:
            return f'<div class="eq" data-tex="{escape(tex)}">{ml}</div>'
        return f'<span class="m" data-tex="{escape(tex)}">{ml}</span>'

    def mathml(self, n: Node) -> str:
        if isinstance(n, str):
            return escape(n)
        if n.tag in ("annotation", "annotation-xml"):
            return ""
        if n.tag not in MATH_TAGS:
            return "".join(self.mathml(c) for c in n.children)
        attrs = "".join(f' {k}="{escape(v)}"' for k, v in n.attrs.items() if k in MATH_ATTRS)
        if n.tag == "math":
            attrs += ' display="block"' if n.attrs.get("display") == "block" else ""
        return f"<{n.tag}{attrs}>" + "".join(self.mathml(c) for c in n.children) + f"</{n.tag}>"

    def kids(self, n: Node) -> str:
        return "".join(self.conv(c) for c in n.children)

    def inline(self, n: Node) -> str:
        """Content of a paragraph-like element with block-level LaTeXML wrappers flattened."""
        return self.kids(n)

    # ---- the walk
    def conv(self, n) -> str:
        if isinstance(n, str):
            return escape(n)
        tag, cls = n.tag, n.cls
        if tag in ("script", "style", "nav", "header", "footer", "button", "svg", "noscript", "head"):
            return ""
        if cls & SKIP_CLS:
            return ""
        if tag == "math":
            return self.math(n)
        if "ltx_note" in cls and ("ltx_role_footnote" in cls or "ltx_role_endnote" in cls or n.find(lambda x: x.has("ltx_note_content"))):
            return self.footnote(n)
        if tag == "table" and ("ltx_equation" in cls or "ltx_equationgroup" in cls or "ltx_eqn_table" in cls):
            return self.equations(n)
        if tag == "figure" or "ltx_figure" in cls or "ltx_table" in cls and tag != "table":
            return self.figure(n)
        if tag == "table":
            return self.table(n)
        if tag in ("section",) or any(c in cls for c in HEADS):
            return self.section(n)
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            return ""   # headings are written by section()
        if "ltx_theorem" in cls or "ltx_proof" in cls:
            return self.theorem(n)
        if "ltx_listing" in cls or "ltx_verbatim" in cls or tag == "pre":
            return self.code(n)
        if tag == "p":
            body = self.kids(n).strip()
            return f'<p id="{escape(n.attrs.get("id", ""))}">{body}</p>' if body else ""
        if tag in ("ul", "ol"):
            return f"<{tag}>" + self.kids(n) + f"</{tag}>"
        if tag == "li":
            if "ltx_bibitem" in cls:
                return self.bibitem(n)
            return "<li>" + "".join(self.conv(c) for c in n.children if not (isinstance(c, Node) and c.has("ltx_tag"))) + "</li>"
        if tag == "dl":
            return "<ul class=\"dl\">" + self.kids(n) + "</ul>"
        if tag == "dt":
            return "<li><b>" + self.kids(n) + "</b> "
        if tag == "dd":
            return self.kids(n) + "</li>"
        if tag == "blockquote" or "ltx_quote" in cls:
            return "<blockquote>" + self.kids(n) + "</blockquote>"
        if tag == "img" or (tag == "object" and "image/" in n.attrs.get("type", "image/")):
            return self.img(n)
        if tag == "br":
            return "<br>"
        if tag == "a":
            return self.link(n)
        if tag == "cite":
            return self.kids(n)
        if tag in ("em", "i") or "ltx_emph" in cls or "ltx_font_italic" in cls:
            inner = self.kids(n)
            return f"<em>{inner}</em>" if inner.strip() else inner
        if tag in ("b", "strong") or "ltx_font_bold" in cls:
            inner = self.kids(n)
            return f"<b>{inner}</b>" if inner.strip() else inner
        if tag in ("sup", "sub"):
            return f"<{tag}>" + self.kids(n) + f"</{tag}>"
        if tag in ("code", "tt") or "ltx_font_typewriter" in cls:
            return "<code>" + self.kids(n) + "</code>"
        if "ltx_font_smallcaps" in cls:
            return '<span class="sc">' + self.kids(n) + "</span>"
        if tag == "div" and ("ltx_para" in cls or "ltx_logical-block" in cls or "ltx_block" in cls):
            return self.kids(n)
        if tag == "div":
            return self.kids(n)
        return self.kids(n)

    def link(self, n: Node) -> str:
        href = n.attrs.get("href", "")
        inner = self.kids(n)
        if href.startswith("#"):
            return f'<a class="ref" href="{escape(href)}">{inner}</a>'
        u = urljoin(self.base, href)
        if urlparse(u).scheme in ("http", "https"):
            return f'<a class="ext" href="{escape(u)}">{inner}</a>'
        return inner

    def footnote(self, n: Node) -> str:
        content = n.find(lambda x: x.has("ltx_note_content"))
        mark = n.find(lambda x: x.has("ltx_note_mark"))
        if content is None:
            return ""
        body = "".join(self.conv(c) for c in content.children if not (isinstance(c, Node) and c.has("ltx_note_mark")))
        self.notes.append(body.strip())
        k = len(self.notes) - 1
        label = escape(mark.text().strip()) if mark is not None else str(k + 1)
        return f'<a class="fn" href="#fn{k}" data-fn="{k}"><sup>{label or "*"}</sup></a>'

    def section(self, n: Node) -> str:
        cls = n.cls
        level = next((v for c, v in HEADS.items() if c in cls), 3)
        sid = n.attrs.get("id", "")
        head = next((c for c in n.children if isinstance(c, Node) and c.tag in ("h1", "h2", "h3", "h4", "h5", "h6")), None)
        if "ltx_abstract" in cls:
            sid, title_html, title = "abstract", "Abstract", "Abstract"
        else:
            title_html = self.kids(head).strip() if head is not None else ""
            title = re.sub(r"\s+", " ", head.text()).strip() if head is not None else ""
        if "ltx_bibliography" in cls:
            sid = sid or "bib"
        out = [f'<section id="{escape(sid)}" class="l{level}">']
        if title_html:
            out.append(f'<h{min(level, 5)} class="h">{title_html}</h{min(level, 5)}>')
            if level <= 3 and sid:
                self.toc.append({"id": sid, "level": level, "title": title})
        for c in n.children:
            if c is head:
                continue
            if isinstance(c, Node) and c.tag == "h6" and "ltx_abstract" in cls:
                continue
            out.append(self.conv(c))
        out.append("</section>")
        return "".join(out)

    def equations(self, n: Node) -> str:
        """One display formula per equation row, with its number (LaTeXML lays equations out as tables)."""
        out = []
        rows = [r for r in n.find_all(lambda x: x.tag == "tr")] or [n]
        for r in rows:
            maths = list(r.find_all(lambda x: x.tag == "math"))
            if not maths:
                continue
            tag = r.find(lambda x: x.has("ltx_tag_equation") or x.has("ltx_eqn_eqno"))
            label = re.sub(r"\s+", " ", tag.text()).strip() if tag is not None else ""
            tex = " ".join(m.attrs.get("alttext", "") for m in maths)
            ml = "".join(self.mathml(m) for m in maths)
            rid = r.attrs.get("id") or n.attrs.get("id", "")
            out.append(f'<div class="eq" id="{escape(rid)}" data-tex="{escape(tex)}" data-tag="{escape(label)}">{ml}</div>')
        return "".join(out)

    def figure(self, n: Node) -> str:
        cap_node = n.find(lambda x: x.tag == "figcaption")
        cap = self.kids(cap_node).strip() if cap_node is not None else ""
        tables = [t for t in n.find_all(lambda x: x.tag == "table" and "ltx_tabular" in x.cls and x.find(lambda y: y.tag == "tr"))]
        imgs = [self.img(i) for i in n.find_all(lambda x: x.tag in ("img", "object"))]
        imgs = [i for i in imgs if i]
        fid = escape(n.attrs.get("id", ""))
        if tables and not imgs:
            body = "".join(self.table(t) for t in tables)
            return f'<figure class="tbl" id="{fid}">{f"<figcaption>{cap}</figcaption>" if cap else ""}{body}</figure>'
        if imgs:
            return f'<figure class="fig" id="{fid}"><div class="imgs">{"".join(imgs)}</div>{f"<figcaption>{cap}</figcaption>" if cap else ""}</figure>'
        # algorithms, listings in a float: keep their content
        body = "".join(self.conv(c) for c in n.children if c is not cap_node)
        return f'<figure class="other" id="{fid}">{f"<figcaption>{cap}</figcaption>" if cap else ""}{body}</figure>'

    def table(self, n: Node) -> str:
        rows = []
        for r in n.find_all(lambda x: x.tag == "tr"):
            cells = []
            for c in r.children:
                if not isinstance(c, Node) or c.tag not in ("td", "th"):
                    continue
                cls = c.cls
                k = []
                if "ltx_align_left" in cls: k.append("al")
                if "ltx_align_right" in cls: k.append("ar")
                if cls & {"ltx_border_t", "ltx_border_tt"}: k.append("bt")
                if cls & {"ltx_border_b", "ltx_border_bb"}: k.append("bb")
                if "ltx_border_r" in cls: k.append("br")
                if "ltx_border_l" in cls: k.append("bl")
                span = "".join(f' {a}="{escape(c.attrs[a])}"' for a in ("colspan", "rowspan") if c.attrs.get(a, "").isdigit())
                kc = f' class="{" ".join(k)}"' if k else ""
                cells.append(f"<{c.tag}{kc}{span}>{self.kids(c).strip()}</{c.tag}>")
            if cells:
                rows.append("<tr>" + "".join(cells) + "</tr>")
        return f'<div class="tw"><table>{"".join(rows)}</table></div>' if rows else ""

    def theorem(self, n: Node) -> str:
        head = next((c for c in n.children if isinstance(c, Node) and c.tag in ("h6", "h5", "h4")), None)
        title = self.kids(head).strip() if head is not None else ""
        body = "".join(self.conv(c) for c in n.children if c is not head)
        kind = "proof" if "ltx_proof" in n.cls else "thm"
        return f'<div class="{kind}" id="{escape(n.attrs.get("id", ""))}">{f"<p class=th>{title}</p>" if title else ""}{body}</div>'

    def code(self, n: Node) -> str:
        lines = list(n.find_all(lambda x: x.has("ltx_listingline")))
        if lines and n.find(lambda x: x.has("ltx_tag_listingline") or x.tag == "math"):
            return self.algorithm(lines)
        text = "\n".join(l.text() for l in lines) if lines else n.text()
        return f"<pre>{escape(text.strip(chr(10)))}</pre>"

    def algorithm(self, lines: list[Node]) -> str:
        """Pseudocode (algorithmic): numbered lines with formulas; indentation only survives as the source
        whitespace before each line's first content, so it is measured relative to the least indented line."""
        rows = []
        for ln in lines:
            tag = next((c for c in ln.children if isinstance(c, Node) and c.has("ltx_tag")), None)
            rest = [c for c in ln.children if c is not tag]
            lead = ""
            for c in rest:
                if isinstance(c, str) and not c.strip():
                    lead += c
                    continue
                if isinstance(c, str):
                    lead += c[:len(c) - len(c.lstrip())]
                break
            indent = len(lead.split("\n")[-1].replace("\t", "    "))
            body = "".join(self.conv(c) for c in rest).strip()
            rows.append((indent, re.sub(r"\s+", " ", tag.text()).strip() if tag is not None else "", body))
        base = min((r[0] for r in rows if r[2]), default=0)
        out = []
        for indent, num, body in rows:
            lvl = max(0, min(8, (indent - base) // 2))
            out.append(f'<div class="al" style="margin-left:{lvl * 1.1:.1f}em"><span class="aln">{escape(num)}</span>{body}</div>')
        return '<div class="algo">' + "".join(out) + "</div>"

    def bibitem(self, n: Node) -> str:
        tag = n.find(lambda x: x.has("ltx_tag_bibitem") or x.has("ltx_tag"))
        blocks = [b for b in n.children if isinstance(b, Node) and b.has("ltx_bibblock") and not b.has("ltx_bib_cited")]
        body = " ".join(self.kids(b).strip() for b in blocks) if blocks else self.kids(n)
        label = escape(re.sub(r"\s+", " ", tag.text()).strip()) if tag is not None else ""
        return f'<li id="{escape(n.attrs.get("id", ""))}"><span class="rt">{label}</span> {body}</li>'


def convert(html: str, base: str) -> dict:
    root = parse(html)
    doc = root.find(lambda x: x.tag == "article" and x.has("ltx_document")) or root.find(lambda x: x.has("ltx_document"))
    if doc is None:
        raise ValueError("not a LaTeXML document")
    cv = Converter(base)
    parts = []
    for c in doc.children:
        if isinstance(c, Node) and (c.has("ltx_title_document") or c.tag == "h1"):
            continue
        parts.append(cv.conv(c))
    body = "".join(parts)
    body = re.sub(r"<p id=\"[^\"]*\">\s*</p>", "", body)
    return {"html": body, "toc": cv.toc, "notes": cv.notes, "imgs": cv.imgs}


# ------------------------------------------------------------------ fetching and caching

def _doc_path(pid: str):
    return _dir() / f"{_safe(pid)}.json"


async def get(pid: str) -> dict:
    """The reader document: {"source": "arxiv-html" | "epmc", "html", "toc", "notes"}, or {"source": "pdf"} when
    only a PDF can be shown, or {"source": "external", "url"} when the paper can only be read on its own site."""
    path = _doc_path(pid)
    if path.exists():
        try:
            d = json.loads(path.read_text("utf-8"))
            # "read it on its own site" is looked at again after three days: Europe PMC adds full texts weeks later
            fresh = d.get("source") != "external" or time.time() - d.get("ts", 0) < 3 * 86400
            if d.get("v") == VERSION and fresh:
                _touch(path)
                return d
        except Exception:
            pass
    d = await (_get_arxiv(pid) if ":" not in pid else _get_other(pid))
    if not d.get("retry"):   # Europe PMC did not answer: ask again next time
        path.write_text(json.dumps(d, ensure_ascii=False), "utf-8")
    return d


async def _get_arxiv(pid: str) -> dict:
    async with httpx.AsyncClient(headers={"User-Agent": UA}, follow_redirects=True, timeout=30) as client:
        r = await client.get(f"https://arxiv.org/html/{pid}")
    if r.status_code == 404 or (r.status_code == 200 and "ltx_document" not in r.text[:300000]):
        return {"v": VERSION, "source": "pdf", "ts": time.time()}
    if r.status_code != 200:
        raise RuntimeError(f"arXiv HTTP {r.status_code}")
    conv = convert(r.text, str(r.url))
    return {"v": VERSION, "source": "arxiv-html", "url": str(r.url), "ts": time.time(), **conv}


EPMC = "https://www.ebi.ac.uk/europepmc/webservices/rest"


def _row(pid: str):
    from . import db
    con = db.connect()
    row = con.execute("SELECT id, source, doi, pmcid, url, pdf_link, ft_at FROM papers WHERE id=?", (pid,)).fetchone()
    con.close()
    return row


async def _epmc_fulltext_id(client: httpx.AsyncClient, row) -> str | None:
    """The Europe PMC record with full text for this paper: its PMC id, or a preprint (PPR) id."""
    if row["pmcid"]:
        return row["pmcid"]
    if not row["doi"]:
        return None
    if row["ft_at"]:   # the sync already asked Europe PMC (sources.resolve_fulltext): nothing there yet
        try:
            if time.time() - datetime.fromisoformat(row["ft_at"]).timestamp() < 7 * 86400:
                return None
        except ValueError:
            pass
    dois = [row["doi"]]
    base = re.sub(r"\.\d{1,2}$", "", row["doi"])   # eLife-style versioned DOIs (…/elife.111156.3): PMC has the plain one
    if base != row["doi"]:
        dois.append(base)
    for doi in dois:
        r = await client.get(f"{EPMC}/search", params={"query": f'DOI:"{doi}"', "format": "json", "resultType": "lite"},
                             timeout=20)
        if r.status_code != 200:
            continue
        for it in (r.json().get("resultList") or {}).get("result") or []:
            if it.get("pmcid"):
                return it["pmcid"]
            if it.get("source") == "PPR" and it.get("inEPMC") == "Y":
                return it["id"]
    return None


async def _get_other(pid: str) -> dict:
    row = _row(pid)
    if row is None:
        raise RuntimeError("unknown paper")
    tried = True
    try:
        async with httpx.AsyncClient(headers={"User-Agent": UA}, follow_redirects=True, timeout=90) as client:
            ft = await _epmc_fulltext_id(client, row)
            if ft:
                r = await client.get(f"{EPMC}/{ft}/fullTextXML")
                if r.status_code == 200 and "<article" in r.text[:5000]:
                    conv = convert_jats(r.text, ft)
                    if conv["html"].count("<p") >= 3:
                        return {"v": VERSION, "source": "epmc", "ft": ft, "url": f"https://europepmc.org/article/{ft}",
                                "ts": time.time(), **conv}
    except Exception as ex:   # Europe PMC slow or down: show what we can now, look again next time
        log.info("Europe PMC for %s failed: %r", pid, ex)
        tried = False
    fallback = {"v": VERSION, "ts": time.time()}
    if row["pdf_link"] and row["source"] not in ("biorxiv", "medrxiv"):
        fallback["source"] = "pdf"
    else:
        fallback.update(source="external", url=row["url"])
    if not tried:
        fallback["retry"] = True
    return fallback


def public(pid: str, d: dict) -> dict:
    """What the app gets: image placeholders replaced by this computer's image URLs, no raw arXiv URLs."""
    out = {k: v for k, v in d.items() if k not in ("imgs", "v")}
    if "html" in out:
        out["html"] = re.sub(r"@IMG(\d+)@", lambda m: f"/api/ft/img/{pid}/{m.group(1)}", out["html"])
    return out


async def image(pid: str, k: int) -> tuple[bytes, str] | None:
    d = await get(pid)
    imgs = d.get("imgs") or []
    if not 0 <= k < len(imgs):
        return None
    url = imgs[k]
    h = hashlib.sha1(url.encode()).hexdigest()[:24]
    d_img = _dir() / "img"
    for p in d_img.glob(h + ".*"):
        _touch(p)
        return p.read_bytes(), _ctype(p.suffix)
    if url.startswith("epmc:"):   # a figure inside Europe PMC's image package for this article
        _, ft, href = url.split(":", 2)
        got = await asyncio.to_thread(_epmc_member, ft, href)
        if not got:
            return None
        data, ext = got
        ct = _ctype(ext)
    else:
        async with httpx.AsyncClient(headers={"User-Agent": UA}, follow_redirects=True, timeout=30) as client:
            r = await client.get(url)
        ct = r.headers.get("content-type", "").split(";")[0].strip()
        if r.status_code != 200 or not ct.startswith("image/") or len(r.content) > IMG_MAX:
            return None
        ext = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/svg+xml": ".svg", "image/webp": ".webp"}.get(ct)
        if not ext:
            return None
        data = r.content
    if ext in (".png", ".jpg", ".webp") and len(data) > SHRINK_OVER:
        small = await asyncio.to_thread(_shrink, data)
        if small:
            data, ext, ct = small
    (d_img / (h + ext)).write_bytes(data)
    return data, ct


def _shrink(data: bytes) -> tuple[bytes, str, str] | None:
    """A phone does not need a 17 MB plot: at most 2000 px wide, PNG kept for line art with transparency."""
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(data))
        im.thumbnail((2000, 4000))
        out = io.BytesIO()
        if im.mode in ("RGBA", "LA", "P"):
            im.save(out, "PNG", optimize=True)
            return out.getvalue(), ".png", "image/png"
        im.convert("RGB").save(out, "JPEG", quality=88)
        return out.getvalue(), ".jpg", "image/jpeg"
    except Exception as ex:
        log.info("image shrink failed: %r", ex)
        return None


def _ctype(ext: str) -> str:
    return {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".svg": "image/svg+xml", ".webp": "image/webp"}[ext]


async def pdf(pid: str) -> bytes | None:
    path = _dir() / "pdf" / f"{_safe(pid)}.pdf"
    if path.exists():
        _touch(path)
        return path.read_bytes()
    if ":" in pid:   # the open-access PDF OpenAlex found (publisher or repository)
        row = _row(pid)
        url = row["pdf_link"] if row and row["source"] not in ("biorxiv", "medrxiv") else None
        if not url or not _public_url(url):
            return None
    else:
        url = f"https://arxiv.org/pdf/{pid}"
    data = None
    if pid.startswith("openreview:"):   # the API serves the PDF to the account; the web address is for browsers
        from . import openreview
        data, why = await openreview.fetch_pdf(pid, 90)
        if data is None:
            log.info("OpenReview PDF %s: %s; trying the public address", pid, why)
    if data is None:
        async with httpx.AsyncClient(headers={"User-Agent": UA}, follow_redirects=True, timeout=90) as client:
            r = await client.get(url)
        if r.status_code != 200 or not r.content.startswith(b"%PDF") or len(r.content) > PDF_MAX:
            return None
        data = r.content
    path.write_bytes(data)
    return data


# ------------------------------------------------------------------ cache housekeeping

KEEP_DAYS = 60
CACHE_MAX = 1_500_000_000


def _touch(path) -> None:
    """Opening a paper counts as using its cache: housekeeping removes what was not opened for a while."""
    try:
        os.utime(path, None)
    except OSError:
        pass


def prune(keep_days: int = KEEP_DAYS, max_bytes: int = CACHE_MAX) -> dict:
    """Remove cached documents, images and PDFs not opened for keep_days (never those of liked, saved or noted
    papers), then the oldest ones until the cache is below max_bytes."""
    from . import db
    d = _dir()
    con = db.connect()
    keep = {_safe(r["id"]) for r in con.execute("SELECT id FROM interactions WHERE liked=1 OR saved=1 OR comment IS NOT NULL")}
    con.close()
    keep_imgs: set[str] = set()
    for pid in keep:
        p = d / f"{pid}.json"
        if p.exists():
            try:
                for u in json.loads(p.read_text("utf-8")).get("imgs") or []:
                    keep_imgs.add(hashlib.sha1(u.encode()).hexdigest()[:24])
            except Exception:
                pass
    now = time.time()
    files = []
    for f in list(d.glob("*.json")) + list((d / "pdf").glob("*.pdf")) + list((d / "img").glob("*.*")):
        st = f.stat()
        kept = f.stem in keep if f.parent in (d, d / "pdf") else f.stem in keep_imgs
        files.append([f, st.st_mtime, st.st_size, kept])
    removed = freed = 0
    for item in files:
        f, mtime, size, kept = item
        if not kept and now - mtime > keep_days * 86400:
            f.unlink(missing_ok=True); removed += 1; freed += size; item[2] = 0
    total = sum(x[2] for x in files)
    for f, mtime, size, kept in sorted(files, key=lambda x: x[1]):
        if total <= max_bytes:
            break
        if size and not kept:
            f.unlink(missing_ok=True); removed += 1; freed += size; total -= size
    if removed:
        log.info("full-text cache: removed %d files, %.1f MB", removed, freed / 1e6)
    return {"removed": removed, "freed": freed, "size": total}


# ------------------------------------------------------------------ JATS (Europe PMC / PubMed Central) -> reader HTML

def _public_url(url: str) -> bool:
    """Only plain web addresses on public hosts (metadata from OpenAlex must not make us fetch local addresses)."""
    import ipaddress
    u = urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        return False
    host = u.hostname.lower()
    if host in ("localhost",) or host.endswith(".local"):
        return False
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_global
    except ValueError:
        return True


class JatsConverter(Converter):
    """The JATS XML that journals deposit in PubMed Central, rewritten into the same small HTML subset."""

    def __init__(self, ft: str):
        super().__init__("https://europepmc.org/")
        self.ft = ft
        self.depth = 1

    def jimg(self, href: str) -> str:
        if not href:
            return ""
        self.imgs.append(f"epmc:{self.ft}:{href}")
        return f'<img src="@IMG{len(self.imgs) - 1}@" alt="" loading="lazy">'

    def caption(self, n: Node) -> str:
        label = next((c for c in n.children if isinstance(c, Node) and c.tag == "label"), None)
        cap = next((c for c in n.children if isinstance(c, Node) and c.tag == "caption"), None)
        head = (self.kids(label).strip() + ": ") if label is not None else ""
        body = ""
        if cap is not None:
            parts = []
            for c in cap.children:
                if isinstance(c, Node) and c.tag == "title":
                    parts.append(f"<b>{self.kids(c).strip()}</b>")
                elif isinstance(c, Node) and c.tag == "p":
                    parts.append(self.kids(c).strip())
                else:
                    parts.append(self.conv(c))
            body = " ".join(p for p in parts if p.strip())
        return (head + body).strip()

    def tex(self, n: Node) -> str:
        t = n.find(lambda x: x.tag == "tex-math")
        if t is None:
            return ""
        tex = t.text()
        m = re.search(r"\\begin\{document\}(.*)\\end\{document\}", tex, re.S)
        tex = (m.group(1) if m else tex).strip()
        tex = re.sub(r"^\$+|\$+$", "", tex).strip()
        return re.sub(r"^\\\[|\\\]$", "", tex).strip()

    def mml(self, n: Node) -> str:
        m = n.find(lambda x: x.tag in ("mml:math", "math"))
        return self.mathml(m) if m is not None else ""

    def mathml(self, n) -> str:
        if isinstance(n, Node) and n.tag.startswith("mml:"):
            n.tag = n.tag[4:]
            for c in n.find_all(lambda x: x.tag.startswith("mml:")):
                c.tag = c.tag[4:]
        return super().mathml(n)

    def conv(self, n) -> str:
        if isinstance(n, str):
            return escape(n)
        tag = n.tag
        if tag in ("object-id", "supplementary-material", "permissions", "alt-text", "funding-group", "kwd-group",
                   "article-categories", "contrib-group", "aff", "author-notes", "pub-date", "history", "self-uri",
                   "counts", "custom-meta-group", "processing-meta", "article-id", "title-group", "journal-meta"):
            return ""
        if tag == "sec":
            return self.jsec(n)
        if tag in ("title", "label"):
            return ""   # written by their parents
        if tag == "p":
            body = self.kids(n).strip()
            return f'<p id="{escape(n.attrs.get("id", ""))}">{body}</p>' if body else ""
        if tag in ("italic", "i"):
            return "<em>" + self.kids(n) + "</em>"
        if tag in ("bold", "b"):
            return "<b>" + self.kids(n) + "</b>"
        if tag in ("sup", "sub"):
            return f"<{tag}>" + self.kids(n) + f"</{tag}>"
        if tag == "monospace":
            return "<code>" + self.kids(n) + "</code>"
        if tag == "sc":
            return '<span class="sc">' + self.kids(n) + "</span>"
        if tag == "xref":
            rid = (n.attrs.get("rid") or "").split()[0] if n.attrs.get("rid") else ""
            inner = self.kids(n)
            return f'<a class="ref" href="#{escape(rid)}">{inner}</a>' if rid else inner
        if tag in ("ext-link", "uri"):
            href = n.attrs.get("xlink:href") or n.text()
            inner = self.kids(n)
            return f'<a class="ext" href="{escape(href)}">{inner}</a>' if _public_url(href) else inner
        if tag == "inline-formula":
            tex, ml = self.tex(n), self.mml(n)
            if not tex and not ml:
                return self.kids(n)
            return f'<span class="m" data-tex="{escape(tex)}">{ml or escape(tex)}</span>'
        if tag == "disp-formula":
            tex, ml = self.tex(n), self.mml(n)
            label = next((c for c in n.children if isinstance(c, Node) and c.tag == "label"), None)
            lab = re.sub(r"\s+", " ", label.text()).strip() if label is not None else ""
            g = n.find(lambda x: x.tag == "graphic")
            if not tex and not ml and g is not None:
                return f'<figure class="fig" id="{escape(n.attrs.get("id", ""))}"><div class="imgs">{self.jimg(g.attrs.get("xlink:href", ""))}</div></figure>'
            return f'<div class="eq" id="{escape(n.attrs.get("id", ""))}" data-tex="{escape(tex)}" data-tag="{escape(lab)}">{ml or escape(tex)}</div>'
        if tag in ("fig", "fig-group"):
            graphics = [self.jimg(g.attrs.get("xlink:href", "")) for g in n.find_all(lambda x: x.tag == "graphic")]
            cap = self.caption(n)
            return (f'<figure class="fig" id="{escape(n.attrs.get("id", ""))}"><div class="imgs">{"".join(graphics)}</div>'
                    f'{f"<figcaption>{cap}</figcaption>" if cap else ""}</figure>')
        if tag == "table-wrap":
            cap = self.caption(n)
            tables = [self.table(t) for t in n.find_all(lambda x: x.tag == "table")]
            if not tables:
                tables = [f'<div class="imgs">{self.jimg(g.attrs.get("xlink:href", ""))}</div>' for g in n.find_all(lambda x: x.tag == "graphic")]
            foot = n.find(lambda x: x.tag == "table-wrap-foot")
            foot_html = f"<figcaption>{self.kids(foot)}</figcaption>" if foot is not None else ""
            return (f'<figure class="tbl" id="{escape(n.attrs.get("id", ""))}">{f"<figcaption>{cap}</figcaption>" if cap else ""}'
                    f'{"".join(tables)}{foot_html}</figure>')
        if tag == "graphic":
            return f'<figure class="fig"><div class="imgs">{self.jimg(n.attrs.get("xlink:href", ""))}</div></figure>'
        if tag == "list":
            lt = "ol" if n.attrs.get("list-type") in ("order", "alpha-lower", "alpha-upper", "roman-lower", "roman-upper") else "ul"
            return f"<{lt}>" + self.kids(n) + f"</{lt}>"
        if tag == "list-item":
            return "<li>" + "".join(self.conv(c) for c in n.children if not (isinstance(c, Node) and c.tag == "label")) + "</li>"
        if tag == "disp-quote":
            return "<blockquote>" + self.kids(n) + "</blockquote>"
        if tag in ("boxed-text", "statement"):
            head = next((c for c in n.children if isinstance(c, Node) and c.tag in ("title", "label")), None)
            title = self.kids(head).strip() if head is not None else ""
            return f'<div class="thm">{f"<p class=th>{title}</p>" if title else ""}{self.kids(n)}</div>'
        if tag in ("preformat", "code"):
            return f"<pre>{escape(n.text().strip(chr(10)))}</pre>"
        if tag == "break":
            return "<br>"
        if tag == "fn":
            return ""   # collected into the notes section by convert_jats
        if tag in ("named-content", "styled-content", "span", "abbrev", "underline", "roman", "sans-serif", "email"):
            return self.kids(n)
        return self.kids(n)

    def jsec(self, n: Node, level: int | None = None) -> str:
        self.depth += 1
        level = min(self.depth, 4)
        sid = n.attrs.get("id", "")
        title = next((c for c in n.children if isinstance(c, Node) and c.tag == "title"), None)
        label = next((c for c in n.children if isinstance(c, Node) and c.tag == "label"), None)
        t_html = ((self.kids(label).strip() + " ") if label is not None else "") + (self.kids(title).strip() if title is not None else "")
        t_text = re.sub(r"\s+", " ", ((label.text() + " ") if label is not None else "") + (title.text() if title is not None else "")).strip()
        out = [f'<section id="{escape(sid)}" class="l{level}">']
        if t_html.strip():
            out.append(f'<h{level} class="h">{t_html}</h{level}>')
            if level <= 3 and sid:
                self.toc.append({"id": sid, "level": level, "title": t_text})
        out += [self.conv(c) for c in n.children if c is not title and c is not label]
        out.append("</section>")
        self.depth -= 1
        return "".join(out)

    def ref(self, n: Node) -> str:
        label = next((c for c in n.children if isinstance(c, Node) and c.tag == "label"), None)
        cit = n.find(lambda x: x.tag in ("mixed-citation", "element-citation", "citation", "nlm-citation"))
        if cit is None:
            body = self.kids(n)
        elif cit.tag == "mixed-citation":
            body = self.kids(cit)
        else:   # element-citation: fields without punctuation
            names = [re.sub(r"\s+", " ", f"{(nm.find(lambda x: x.tag == 'given-names') or Node('x')).text()} "
                                         f"{(nm.find(lambda x: x.tag == 'surname') or Node('x')).text()}").strip()
                     for nm in cit.find_all(lambda x: x.tag == "name")]
            parts = [", ".join(names[:6]) + (" et al." if len(names) > 6 else "")]
            for t in ("article-title", "source", "year", "volume", "fpage"):
                e = cit.find(lambda x, t=t: x.tag == t)
                if e is not None:
                    parts.append(self.kids(e).strip())
            body = ". ".join(p for p in parts if p)
        lab = escape(re.sub(r"\s+", " ", label.text()).strip()) if label is not None else ""
        return f'<li id="{escape(n.attrs.get("id", ""))}">{f"<span class=rt>[{lab}]</span> " if lab and not lab.startswith("[") else (f"<span class=rt>{lab}</span> " if lab else "")}{body}</li>'


def convert_jats(xml: str, ft: str) -> dict:
    # html.parser drops CDATA, where TeX in <tex-math> usually lives: turn it into escaped text first
    xml = re.sub(r"<!\[CDATA\[(.*?)\]\]>", lambda m: escape(m.group(1), quote=False), xml, flags=re.S)
    root = parse(xml)
    art = root.find(lambda x: x.tag == "article")
    if art is None:
        raise ValueError("not a JATS article")
    cv = JatsConverter(ft)
    out = []
    abstracts = [a for a in art.find_all(lambda x: x.tag == "abstract") if a.attrs.get("abstract-type") not in ("graphical", "teaser", "toc")]
    if abstracts:
        a = abstracts[0]
        body = "".join(cv.conv(c) if not (isinstance(c, Node) and c.tag == "sec") else cv.jsec(c) for c in a.children
                       if not (isinstance(c, Node) and c.tag == "title"))
        out.append(f'<section id="abstract" class="l2"><h2 class="h">Abstract</h2>{body}</section>')
        cv.toc.append({"id": "abstract", "level": 2, "title": "Abstract"})
    body = art.find(lambda x: x.tag == "body")
    if body is not None:
        out.append("".join(cv.conv(c) for c in body.children))
    back = art.find(lambda x: x.tag == "back")
    if back is not None:
        for c in back.children:
            if not isinstance(c, Node):
                continue
            if c.tag in ("ack", "app-group", "app", "sec", "glossary", "notes"):
                if c.tag in ("ack", "notes", "glossary") and not c.find(lambda x: x.tag == "title"):
                    c.children.insert(0, Node("title", parent=c))
                    c.children[0].children.append({"ack": "Acknowledgements", "notes": "Notes", "glossary": "Glossary"}[c.tag])
                if c.tag == "app-group":
                    out.append("".join(cv.jsec(a) for a in c.children if isinstance(a, Node) and a.tag == "app"))
                else:
                    c.attrs.setdefault("id", c.tag)
                    out.append(cv.jsec(c))
        refs = [r for r in back.find_all(lambda x: x.tag == "ref")]
        if refs:
            out.append('<section id="bib" class="l2"><h2 class="h">References</h2><ul>' + "".join(cv.ref(r) for r in refs) + "</ul></section>")
            cv.toc.append({"id": "bib", "level": 2, "title": "References"})
    fns = list(art.find_all(lambda x: x.tag == "fn" and x.attrs.get("id")))
    if fns:
        items = "".join(f'<li id="{escape(f.attrs["id"])}">{"".join(cv.conv(c) for c in f.children if not (isinstance(c, Node) and c.tag == "label"))}</li>' for f in fns)
        out.append(f'<section id="notes" class="l2"><h2 class="h">Notes</h2><ul>{items}</ul></section>')
    html_out = re.sub(r"<p id=\"[^\"]*\">\s*</p>", "", "".join(out))
    return {"html": html_out, "toc": cv.toc, "notes": cv.notes, "imgs": cv.imgs}


# ------------------------------------------------------------------ Europe PMC image packages

def _epmc_zip(ft: str) -> bytes | None:
    """The article's figure files (Europe PMC supplementaryFiles with inline images), cached per article."""
    path = _dir() / "zip" / f"{_safe(ft)}.zip"
    path.parent.mkdir(exist_ok=True)
    if path.exists():
        _touch(path)
        return path.read_bytes()
    r = httpx.get(f"{EPMC}/{ft}/supplementaryFiles", params={"includeInlineImage": "yes"}, headers={"User-Agent": UA},
                  timeout=120, follow_redirects=True)
    if r.status_code != 200 or not r.content.startswith(b"PK") or len(r.content) > 400_000_000:
        return None
    path.write_bytes(r.content)
    return r.content


IMG_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".tif", ".tiff")


def _epmc_member(ft: str, href: str) -> tuple[bytes, str] | None:
    import zipfile
    data = _epmc_zip(ft)
    if not data:
        return None
    z = zipfile.ZipFile(io.BytesIO(data))
    stem = Path(href).stem.lower() if Path(href).suffix.lower() in IMG_EXTS else Path(href).name.lower()
    cands = [i for i in z.infolist() if Path(i.filename).stem.lower() == stem and Path(i.filename).suffix.lower() in IMG_EXTS]
    if not cands:
        return None
    order = {e: k for k, e in enumerate((".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".gif"))}
    best = min(cands, key=lambda i: order.get(Path(i.filename).suffix.lower(), 9))
    raw = z.read(best)
    ext = Path(best.filename).suffix.lower()
    if ext in (".tif", ".tiff") or len(raw) > SHRINK_OVER:
        small = _shrink(raw)
        return (small[0], small[1]) if small else None
    return raw, {".jpeg": ".jpg"}.get(ext, ext)


async def pmc_first_figure(pmcid: str) -> bytes | None:
    """The first figure of a PubMed Central article (for the card picture)."""
    import zipfile

    def pick():
        data = _epmc_zip(pmcid)
        if not data:
            return None
        z = zipfile.ZipFile(io.BytesIO(data))
        imgs = [i for i in z.infolist() if Path(i.filename).suffix.lower() in IMG_EXTS and i.file_size > 15_000]
        if not imgs:
            return None
        return z.read(sorted(imgs, key=lambda i: i.filename)[0])
    try:
        return await asyncio.to_thread(pick)
    except Exception as ex:
        log.info("PMC figure %s failed: %r", pmcid, ex)
        return None
