"""Profile (topic + Rocchio feedback) and feed ranking: hybrid BM25 + embedding + recency/quality/novelty."""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timezone

import numpy as np

from . import config, db, glance, tiers
from .embed import INDEX, encode
from .enrich import comment_venue

DEFAULT_PREFS = {"recency": "fresh", "fit": "balanced", "quality": "all", "novelty": "balanced"}

STOP = set("""a an the and or of for in on to with without by from via using use based towards toward into
over under than this that these those is are be we our their its as at it new novel approach method methods
model models paper study learning especially particularly about more less faster better efficient""".split())

CAT_NAMES = {
    "cs.AI": "AI", "cs.LG": "机器学习", "cs.CV": "视觉", "cs.CL": "NLP", "cs.RO": "机器人", "cs.IR": "检索",
    "cs.SD": "声音", "eess.AS": "语音", "eess.IV": "图像视频", "cs.HC": "人机交互", "cs.MA": "多智能体",
    "cs.NE": "神经进化", "cs.GR": "图形学", "eess.SY": "控制", "cs.SY": "控制", "stat.ML": "统计学习",
}


# ---------------------------------------------------------------- profile

def get_profile() -> dict:
    raw = db.kv_get("profile")
    p = json.loads(raw) if raw else {"topic": "", "keywords": "", "prefs": dict(DEFAULT_PREFS)}
    p["prefs"] = {**DEFAULT_PREFS, **(p.get("prefs") or {})}
    return p


def set_profile(topic: str, keywords: str, prefs: dict) -> dict:
    old = get_profile()
    p = {"topic": topic.strip(), "keywords": keywords.strip(), "prefs": {**DEFAULT_PREFS, **(prefs or {})}}
    db.kv_set("profile", json.dumps(p, ensure_ascii=False))
    if (old.get("topic"), old.get("keywords")) != (p["topic"], p["keywords"]):
        db.kv_set("topic_vec", None)
    return p


def topic_vector(p: dict) -> np.ndarray | None:
    text = " ".join(x for x in (p.get("topic"), p.get("keywords")) if x)
    if not text:
        return None
    cached = db.kv_get("topic_vec")
    if cached:
        d = json.loads(cached)
        if d.get("text") == text:
            return np.array(d["v"], dtype=np.float32)
    v = encode([text])[0]
    db.kv_set("topic_vec", json.dumps({"text": text, "v": v.tolist()}))
    return v


def query_vector(p: dict) -> np.ndarray | None:
    """Rocchio: topic + 0.7*mean(liked/saved/commented) - 0.35*mean(not interested)."""
    q = topic_vector(p)
    con = db.connect()
    pos = [r["id"] for r in con.execute(
        "SELECT id FROM interactions WHERE liked=1 OR saved=1 OR (comment IS NOT NULL AND comment!='')")]
    neg = [r["id"] for r in con.execute("SELECT id FROM interactions WHERE hidden=1")]
    con.close()
    with INDEX.lock:
        P = [INDEX.M[INDEX.pos[i]] for i in pos if i in INDEX.pos]
        N = [INDEX.M[INDEX.pos[i]] for i in neg if i in INDEX.pos]
    if q is None and not P:
        return None
    v = np.zeros(INDEX.M.shape[1] if INDEX.M.size else 384, dtype=np.float32) if q is None else q.copy()
    if P:
        v += 0.7 * np.mean(P, axis=0)
    if N:
        v -= 0.35 * np.mean(N, axis=0)
    return v / max(np.linalg.norm(v), 1e-9)


def fts_query(p: dict) -> str:
    terms = []
    for kw in re.split(r"[,，;；\n]", p.get("keywords") or ""):
        kw = kw.strip()
        if kw and re.search(r"[A-Za-z]", kw):
            terms.append('"' + kw.replace('"', "") + '"')
    for w in re.findall(r"[A-Za-z][A-Za-z0-9\-]{2,}", p.get("topic") or ""):
        if w.lower() not in STOP:
            terms.append('"' + w + '"')
    return " OR ".join(dict.fromkeys(terms))


def bm25_scores(p: dict, limit: int = 1500) -> dict[str, float]:
    q = fts_query(p)
    if not q:
        return {}
    con = db.connect()
    try:
        rows = con.execute(
            "SELECT papers.id AS id, bm25(fts, 3.0, 1.0) AS s FROM fts JOIN papers ON papers.rid = fts.rowid "
            "WHERE fts MATCH ? ORDER BY s LIMIT ?", (q, limit)).fetchall()
    except Exception:
        rows = []
    finally:
        con.close()
    if not rows:
        return {}
    best = -rows[0]["s"] or 1.0
    return {r["id"]: max(0.0, -r["s"] / best) for r in rows}


# ---------------------------------------------------------------- feed

def feed(n: int = 6, window_days: int = 90, pin: str | None = None, version: str = "v2") -> tuple[list[str], set[str], dict]:
    """Pick the next batch; returns (paper ids in display order, ids that are explore cards, why-recommended per id)."""
    if version != "v1":
        try:
            return _feed_v2(n, window_days, pin)
        except Exception:   # never leave the feed empty because of the new recommender
            import logging
            logging.getLogger("paperscroll.rank").exception("recommender v2 failed; falling back to v1")
    return _feed_v1(n, window_days, pin)


_OUTSIDE: dict = {"key": None, "ids": frozenset()}


def _outside_categories(con) -> set[str]:
    """Papers from categories the user no longer follows (they stay in the library until they age out, but are
    not recommended). Liked / saved / annotated papers are kept regardless.

    Scanning 70,000 papers' categories took 1.5 s per feed (and 15 s with a cold disk, since every row also holds
    an embedding): the covering index papers_cats lets SQLite read categories alone, and the result is kept until
    the followed categories or the library change."""
    cats = set(config.load().get("categories") or [])
    if not cats:
        return set()
    stamp = con.execute("SELECT MAX(rid) AS m, COUNT(*) AS n FROM papers").fetchone()
    key = (tuple(sorted(cats)), stamp["m"], stamp["n"])
    if _OUTSIDE["key"] != key:
        out = set()
        for r in con.execute("SELECT id, categories FROM papers INDEXED BY papers_cats"):
            pc = (r["categories"] or "").split()
            if not any(c in cats or c.split(".")[0] in cats for c in pc):
                out.add(r["id"])
        _OUTSIDE.update(key=key, ids=frozenset(out))
    keep = {r["id"] for r in con.execute(
        "SELECT id FROM interactions WHERE liked=1 OR saved=1 OR (comment IS NOT NULL AND comment!='')")}
    return set(_OUTSIDE["ids"]) - keep


_CONF: dict = {"key": None, "ids": frozenset()}


def _conference_only(con) -> set[str]:
    """Papers that exist only on OpenReview: they belong to the 会议 feed, never to the main one. Kept until the library
    changes, like _outside_categories."""
    stamp = con.execute("SELECT MAX(rid) AS m, COUNT(*) AS n FROM papers").fetchone()
    key = (stamp["m"], stamp["n"])
    if _CONF["key"] != key:
        _CONF.update(key=key, ids=frozenset(
            r["id"] for r in con.execute("SELECT id FROM papers INDEXED BY papers_src WHERE source='openreview'")))
    return set(_CONF["ids"])


def _excluded() -> set[str]:
    con = db.connect()
    ex = {r["id"] for r in con.execute("SELECT id FROM seen")} | \
         {r["id"] for r in con.execute("SELECT id FROM interactions WHERE hidden=1")} | \
         _outside_categories(con) | _conference_only(con)
    con.close()
    return ex


def _keyword_hits(p: dict, picked: list[str], why: dict) -> None:
    kws = [k.strip() for k in re.split(r"[,，;；]", p.get("keywords") or "") if k.strip()]
    if not kws:
        return
    con = db.connect()
    for pid in picked:
        r = con.execute("SELECT title, abstract FROM papers WHERE id=?", (pid,)).fetchone()
        if r:
            text = f"{r['title']} {r['abstract']}".lower()
            why.setdefault(pid, {})["hits"] = [k for k in kws if k.lower() in text][:3]
    con.close()


def _mark_seen(picked: list[str]) -> None:
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with db.writer() as w:
        w.executemany("INSERT OR IGNORE INTO seen(id, ts) VALUES(?,?)", [(i, stamp) for i in picked])


def _feed_v2(n: int, window_days: int, pin: str | None) -> tuple[list[str], set[str], dict]:
    from . import recsys
    p = get_profile()
    picked, exp_ids, why = recsys.recommend(p, topic_vector(p), bm25_scores(p), n, window_days, _excluded())
    if pin and pin not in picked:
        picked.insert(0, pin)
    _keyword_hits(p, picked, why)
    _mark_seen(picked)
    return picked, exp_ids, why


def _feed_v1(n: int = 6, window_days: int = 90, pin: str | None = None) -> tuple[list[str], set[str], dict]:
    p = get_profile()
    prefs = p["prefs"]
    q = query_vector(p)
    bm = bm25_scores(p)
    con = db.connect()
    excluded = {r["id"] for r in con.execute("SELECT id FROM seen")} | \
               {r["id"] for r in con.execute("SELECT id FROM interactions WHERE hidden=1")} | \
               _outside_categories(con) | _conference_only(con)
    con.close()

    with INDEX.lock:
        ids, M, pub, cites, acc = INDEX.ids, INDEX.M, INDEX.pub, INDEX.cites, INDEX.accepted
    if not ids:
        return ([pin] if pin else []), set(), {}
    now = time.time()
    age_days = (now - pub) / 86400.0
    mask = age_days <= window_days
    mask &= np.array([i not in excluded for i in ids])

    if q is not None:
        sem = M @ q
        sub = sem[mask] if mask.any() else sem
        semz = (sem - sub.mean()) / (sub.std() + 1e-6)
    else:
        semz = np.zeros(len(ids))
    bmv = np.array([bm.get(i, 0.0) for i in ids])

    fit = prefs["fit"]
    w_bm = {"strict": 1.6, "balanced": 1.0, "broad": 0.5}.get(fit, 1.0)
    score = semz + w_bm * bmv

    rec = prefs["recency"]
    if rec == "newest":
        score += 1.5 * np.exp(-age_days / 4.0)
        newest_mask = mask & (age_days <= 10)
        if newest_mask.sum() >= n * 3:
            mask = newest_mask
    elif rec == "fresh":
        score += 0.7 * np.exp(-age_days / 21.0)

    qual = prefs["quality"]
    if qual == "accepted":
        score += 0.9 * acc
    elif qual == "cited":
        score += 0.45 * np.log1p(cites)
    elif qual == "classic":
        score += 0.8 * np.log1p(cites)

    nov = prefs["novelty"]
    noise = {"stable": 0.0, "balanced": 0.2, "surprise": 0.55}.get(nov, 0.2)
    rng = np.random.default_rng()
    if noise:
        score = score + noise * rng.gumbel(size=len(score))

    if fit == "strict" and q is not None:
        mask &= (semz > 1.0) | (bmv > 0.2)
        if mask.sum() < n:   # never return an empty feed just because the filter is strict
            mask = (age_days <= window_days) & np.array([i not in excluded for i in ids])

    score = np.where(mask, score, -np.inf)
    n_explore = {"strict": 0, "balanced": 1, "broad": 2}.get(fit, 1) + (1 if nov == "surprise" else 0)
    n_explore = min(n_explore, max(0, n - 2))
    order = np.argsort(-score)
    main = [i for i in order[: n - n_explore] if np.isfinite(score[i])]

    explore: list[int] = []
    if n_explore and q is not None:
        # neighbouring topics: moderately similar papers (z between 0.8 and 1.8) not already picked
        cand = np.where(mask & (semz > 0.8) & (semz < 1.8))[0]
        cand = np.setdiff1d(cand, main)
        if len(cand):
            explore = list(rng.choice(cand, size=min(n_explore, len(cand)), replace=False))

    picked = [ids[i] for i in main]
    exp_ids = {ids[i] for i in explore}
    for k, e in enumerate(explore):   # interleave explore cards
        picked.insert(min(len(picked), 2 + k * 3), ids[e])
    if pin and pin not in picked:
        picked.insert(0, pin)

    # why each card was picked: semantic rank among candidates + which of the user's keywords it mentions
    why: dict[str, dict] = {}
    pool = semz[mask] if (q is not None and mask.any()) else None
    kws = [k.strip() for k in re.split(r"[,，;；]", p.get("keywords") or "") if k.strip()]
    pos = {pid: i for i, pid in enumerate(ids)}
    con = db.connect()
    for pid in picked:
        w: dict = {}
        i = pos.get(pid)
        if pool is not None and i is not None:
            w["top"] = round(max(0.1, float((pool > semz[i]).mean() * 100)), 1)
        if kws:
            r = con.execute("SELECT title, abstract FROM papers WHERE id=?", (pid,)).fetchone()
            if r:
                text = f"{r['title']} {r['abstract']}".lower()
                w["hits"] = [k for k in kws if k.lower() in text][:3]
        why[pid] = w
    con.close()

    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with db.writer() as w:
        w.executemany("INSERT OR IGNORE INTO seen(id, ts) VALUES(?,?)", [(i, stamp) for i in picked])
    return picked, exp_ids, why


# ---------------------------------------------------------------- cards

def _tldr_fallback(abstract: str) -> str:
    sents = re.split(r"(?<=[.!?])\s+(?=[A-Z])", abstract or "")
    out = ""
    for s in sents:
        if len(out) + len(s) > 330 and out:
            break
        out = (out + " " + s).strip()
    return out


def card(row, inter=None) -> dict:
    authors = json.loads(row["authors"] or "[]")
    names = [a["name"] for a in authors]
    affs = json.loads(row["affiliations"]) if row["affiliations"] else []
    if not affs:   # occasionally the arXiv API itself carries affiliations
        for a in authors:
            for x in a.get("aff") or []:
                if x not in affs:
                    affs.append(x)
    cv, accepted = comment_venue(row["comment"], row["journal_ref"])
    keys = row.keys()
    or_meta = json.loads(row["or_meta"]) if ("or_meta" in keys and row["or_meta"]) else None
    if or_meta and row["or_venue"]:   # a conference has accepted it (OpenReview knows for certain): that is the stamp
        cv, accepted = row["or_venue"], True
    oa_venue = row["oa_venue"] if "oa_venue" in keys else None
    if cv and re.search(r"\bfindings\b", row["comment"] or "", re.I):
        cv = "Findings of " + cv          # Findings tracks are not the main conference
    if oa_venue and "findings" in oa_venue.lower():
        cv = cv if cv.startswith("Findings") else ""
    src = cv or row["venue"] or oa_venue or ""
    t = tiers.lookup(src)
    year = re.search(r"\b20\d\d\b", src or "")
    if src and len(src) > 30 and not t["short"]:
        src = src[:28].rsplit(" ", 1)[0] + "…"
    venue = cv or ((t["short"] + (" " + year.group(0) if year else "")) if t["short"] else "") or src
    cats = (row["categories"] or "").split()
    pid = row["id"]
    source = (row["source"] if "source" in keys else None) or "arxiv"
    if source != "arxiv":   # bioRxiv / medRxiv / journals / OpenReview: links and labels of their own
        from . import sources
        page = row["url"] or (f"https://doi.org/{row['doi']}" if row["doi"] else "")
        pdf = row["pdf_link"] or ""
        page_label = {"biorxiv": "bioRxiv 页面", "medrxiv": "medRxiv 页面",
                      "openreview": "OpenReview 页面"}.get(source, "期刊页面")
        # the journal's name is on the stamp (venue); the folio says what kind of source it is
        primary = (sources.SOURCE_NAMES.get(source, source) + " · " + sources.code_label(row["primary_cat"] or "")) \
            if source != "journal" else "期刊"
        tags = [sources.code_label(c) for c in cats[:4]]
        if source in ("biorxiv", "medrxiv"):
            venue = venue if row["journal_ref"] else ""   # a preprint: only show a venue once it is published
            accepted = bool(row["journal_ref"])
    else:
        from . import sources
        page, pdf, page_label = f"https://arxiv.org/abs/{pid}", f"https://arxiv.org/pdf/{pid}", "arXiv 页面"
        primary = row["primary_cat"]
        tags = [CAT_NAMES[c] if c in CAT_NAMES else sources.code_label(c) if c.split(".")[0] in sources.PREFIXES else c
                for c in cats[:4]]   # a code of another source (a conference it was matched to) by its name
    g = glance.analyze(row["title"], row["abstract"], row["comment"])
    or_card = None
    if or_meta:   # what OpenReview adds: the forum, the presentation, the reviewers' scores
        from . import openreview
        or_card = {"url": row["or_url"] or page, **or_meta,
                   "status_zh": "" if or_meta.get("status") == "accepted" else openreview.STATUS_ZH.get(or_meta.get("status"), "")}
    return {
        "id": pid,
        "title": g["title"],
        "glance": {k: g[k] for k in ("problem", "method", "result", "name", "kinds", "code", "project", "code_soon", "pages", "figures")},
        "sents": g["sents"], "roles": g["roles"],
        "tldr": glance.clean(row["tldr"] or _tldr_fallback(row["abstract"])),
        "tldr_src": "s2" if row["tldr"] else "abstract",
        "abstract": glance.clean(row["abstract"]),
        "authors": names,
        "n_authors": len(names),
        "first_author": names[0] if names else "",
        "last_author": names[-1] if len(names) > 1 else "",
        "affiliations": affs[:4],
        "venue": venue,
        "accepted": bool(accepted or row["venue"] or oa_venue) if source in ("arxiv", "journal") else bool(accepted),
        "tier": {"ccf": t["ccf"], "core": t["core"]},
        "citations": row["citations"],
        "primary": primary,
        "source": source,
        "tags": tags,
        "categories": cats,
        "published": (row["published"] or "")[:10],
        "comment": row["comment"],
        "has_fig": row["fig_state"] == 1,
        "fig_state": row["fig_state"],
        # state 0/3 = not looked up yet / transient error: let the image endpoint try lazily
        # no figure in the HTML: the server sends the PDF's first page. Other sources with neither a PubMed Central
        # figure nor an open PDF (fig_state 2 from the start) have no picture at all.
        "fig": None if (source != "arxiv" and row["fig_state"] == 2) else f"/api/img/{pid}",
        # an OpenReview paper has no HTML figure: its picture is always the PDF's first page
        "fig_page": (row["fig_state"] == 2 and source == "arxiv") or source == "openreview",
        "or": or_card,
        "arxiv_url": page,                         # the paper's own page (name kept for older app versions)
        "page_url": page, "page_label": page_label,
        "pdf_url": pdf,
        "html_url": f"https://arxiv.org/html/{pid}" if source == "arxiv" else page,
        "doi": row["doi"],
        "liked": bool(inter and inter["liked"]),
        "saved": bool(inter and inter["saved"]),
        "hidden": bool(inter and inter["hidden"]),
        "note": (inter["comment"] if inter else None) or "",
    }


def cards_for(pids: list[str]) -> list[dict]:
    if not pids:
        return []
    con = db.connect()
    q = ",".join("?" * len(pids))
    rows = {r["id"]: r for r in con.execute(f"SELECT * FROM papers WHERE id IN ({q})", pids)}
    inters = {r["id"]: r for r in con.execute(f"SELECT * FROM interactions WHERE id IN ({q})", pids)}
    con.close()
    return [card(rows[i], inters.get(i)) for i in pids if i in rows]


# ---------------------------------------------------------------- one conference at a time (the 会议 feed)

def _conference_unread(con, code: str) -> list:
    """The conference's papers that were not served yet and not hidden: their own rows and the arXiv papers matched to
    them (both carry the conference's code in their categories). Two index-only steps, because reading categories from
    the table rows costs 1.5 s per call (they hold the embeddings)."""
    ids = [r["id"] for r in con.execute(
        "SELECT id FROM papers INDEXED BY papers_cats WHERE instr(' ' || categories || ' ', ?) > 0", (f" openreview.{code} ",))]
    seen = {r["id"] for r in con.execute("SELECT id FROM seen")}
    hidden = {r["id"] for r in con.execute("SELECT id FROM interactions WHERE hidden=1")}
    ids = [i for i in ids if i not in seen and i not in hidden]
    rows = {}
    for k in range(0, len(ids), 500):
        chunk = ids[k:k + 500]
        rows.update((r["id"], r) for r in con.execute(
            f"SELECT id, published, or_meta FROM papers WHERE id IN ({','.join('?' * len(chunk))})", chunk))
    return [rows[i] for i in ids if i in rows]


def _meta(row) -> dict:
    try:
        return json.loads(row["or_meta"] or "{}")
    except ValueError:
        return {}


def venues() -> list[dict]:
    """The followed conferences for the 会议 sheet: name, how many papers, how many of them not seen yet."""
    from . import openreview
    con = db.connect()
    seen = {r["id"] for r in con.execute("SELECT id FROM seen")}
    hidden = {r["id"] for r in con.execute("SELECT id FROM interactions WHERE hidden=1")}
    out = []
    for code in openreview.followed():
        try:
            name = openreview.venue(code)[1]
        except openreview.OpenReviewError:
            name = code
        ids = [r["id"] for r in con.execute(
            "SELECT id FROM papers INDEXED BY papers_cats WHERE instr(' ' || categories || ' ', ?) > 0", (f" openreview.{code} ",))]
        out.append({"code": code, "name": name, "papers": len(ids),
                    "unread": sum(1 for i in ids if i not in seen and i not in hidden),
                    "note": db.kv_get(f"or_note_{code}") if not ids else None})   # why there are none, when the sync said so
    con.close()
    return out


def venue_feed(code: str, n: int = 6, order: str = "rel") -> tuple[list[str], dict]:
    """The next batch of one conference's papers, not seen yet: the most similar to the topic first (the reviewers' mean
    score, or the newest, when asked). Whatever is served counts as seen."""
    from . import openreview
    _, name = openreview.venue(code)
    con = db.connect()
    rows = _conference_unread(con, code)
    con.close()
    ids = [r["id"] for r in rows]
    score = np.zeros(len(ids))
    embedded = np.ones(len(ids), dtype=bool)   # false for papers not in the vector index yet (just synced)
    if order == "rating":
        score = np.array([(_meta(r).get("rating") or -1.0) for r in rows], dtype=float)
    elif order == "new":
        dates = sorted({r["published"] or "" for r in rows})
        score = np.array([{d: k for k, d in enumerate(dates)}[r["published"] or ""] for r in rows], dtype=float)
    else:
        q = topic_vector(get_profile())
        with INDEX.lock:
            pos, M = INDEX.pos, INDEX.M
        for k, i in enumerate(ids):
            j = pos.get(i)
            if q is not None and j is not None:
                score[k] = float(M[j] @ q)
            else:   # the reviewers' score stands in, below every embedded paper
                embedded[k] = False
                score[k] = -9.0 + (_meta(rows[k]).get("rating") or 0.0) / 100.0
        score = score + np.random.default_rng().gumbel(size=len(ids)) * 0.02   # near-equal papers do not always come in the same order
    ranked = [i for _, i in sorted(zip(score.tolist(), ids), key=lambda t: -t[0])]
    picked = ranked[:max(1, min(20, n))]
    _mark_seen(picked)
    why = {}
    for i in picked:
        k = ids.index(i)
        w = {"reason": "venue", "label": name}
        if order == "rel" and embedded[k]:   # among this conference's papers, by similarity to the topic
            w["top"] = round(max(0.1, float((score[embedded] > score[k]).mean() * 100)), 1)
        why[i] = w
    return picked, why


def reset_venue_seen(code: str) -> int:
    """Forget that the conference's papers were served, so the 会议 feed starts over."""
    con = db.connect()
    ids = [r["id"] for r in con.execute(
        "SELECT id FROM papers INDEXED BY papers_cats WHERE instr(' ' || categories || ' ', ?) > 0", (f" openreview.{code} ",))]
    con.close()
    if not ids:
        return 0
    with db.writer() as w:
        for k in range(0, len(ids), 500):
            chunk = ids[k:k + 500]
            w.execute(f"DELETE FROM seen WHERE id IN ({','.join('?' * len(chunk))})", chunk)
    return len(ids)
