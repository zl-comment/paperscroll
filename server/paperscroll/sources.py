"""Papers from sources other than arXiv.

* bioRxiv and medRxiv preprints, from their official API (api.biorxiv.org), by subject.
* Peer-reviewed journals (a curated list of leading journals per field, journals.json), from OpenAlex.
* Conference papers from OpenReview (openreview.py), followed by conference.

They are stored in the same table as arXiv papers with an id that cannot clash with an arXiv id ("doi:10.1101/…",
or "openalex:W…" when a work has no DOI) and with category codes in the same dotted style, so following,
recommending and pruning work the same way:  biorxiv.neuroscience, medrxiv.epidemiology, journal.S137773608
(an OpenAlex source id), openreview.iclr-2026. Following the bare prefix (biorxiv, medrxiv, journal) follows all of it."""
from __future__ import annotations

import html
import json
import logging
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

from . import config, db

log = logging.getLogger("paperscroll.sources")
UA = "paperscroll/0.1 (personal paper reader)"

BIORXIV_SUBJECTS = [
    "animal behavior and cognition", "biochemistry", "bioengineering", "bioinformatics", "biophysics", "cancer biology",
    "cell biology", "clinical trials", "developmental biology", "ecology", "epidemiology", "evolutionary biology", "genetics",
    "genomics", "immunology", "microbiology", "molecular biology", "neuroscience", "paleontology", "pathology",
    "pharmacology and toxicology", "physiology", "plant biology", "scientific communication and education",
    "synthetic biology", "systems biology", "zoology"]
MEDRXIV_SUBJECTS = [
    "addiction medicine", "allergy and immunology", "anesthesia", "cardiovascular medicine", "dentistry and oral medicine",
    "dermatology", "emergency medicine", "endocrinology", "epidemiology", "forensic medicine", "gastroenterology",
    "genetic and genomic medicine", "geriatric medicine", "health economics", "health informatics", "health policy",
    "health systems and quality improvement", "hematology", "hiv aids", "infectious diseases",
    "intensive care and critical care medicine", "medical education", "medical ethics", "nephrology", "neurology",
    "nursing", "nutrition", "obstetrics and gynecology", "occupational and environmental health", "oncology",
    "ophthalmology", "orthopedics", "otolaryngology", "pain medicine", "palliative medicine", "pathology", "pediatrics",
    "pharmacology and therapeutics", "primary care research", "psychiatry and clinical psychology",
    "public and global health", "radiology and imaging", "rehabilitation medicine and physical therapy",
    "respiratory medicine", "rheumatology", "sexual and reproductive health", "sports medicine", "surgery", "toxicology",
    "transplantation", "urology"]
JOURNALS: list[dict] = json.loads((Path(__file__).with_name("journals.json")).read_text("utf-8"))
JOURNAL_BY_ID = {j["id"]: j for j in JOURNALS}
PREFIXES = ("biorxiv", "medrxiv", "journal", "openreview")


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def is_arxiv_cat(c: str) -> bool:
    return c.split(".")[0] not in PREFIXES


def is_arxiv_id(pid: str) -> bool:
    return ":" not in pid


def split(cats: list[str]) -> dict:
    """{"arxiv": [...], "biorxiv": [slugs] | ["*"], "medrxiv": [...], "journal": [source ids] | ["*"],
    "openreview": [conference codes]}"""
    out = {"arxiv": [], "biorxiv": [], "medrxiv": [], "journal": [], "openreview": []}
    for c in cats:
        head, _, rest = c.partition(".")
        if head in PREFIXES:
            if head != "openreview" or rest:   # a conference is followed one by one; there is no "all of OpenReview"
                out[head].append(rest or "*")
        else:
            out["arxiv"].append(c)
    return out


UPSERT = """
INSERT INTO papers(id, version, title, abstract, authors, categories, primary_cat, published, updated, comment,
                   journal_ref, doi, venue, citations, source, url, pdf_link, pmcid, oa_at, fig_state, added)
VALUES(:id, :version, :title, :abstract, :authors, :categories, :primary_cat, :published, :updated, '',
       :journal_ref, :doi, :venue, :citations, :source, :url, :pdf_link, :pmcid, :oa_at, :fig_state, :added)
ON CONFLICT(id) DO UPDATE SET
  version=excluded.version, title=excluded.title, abstract=excluded.abstract, authors=excluded.authors,
  categories=CASE WHEN instr(' ' || papers.categories || ' ', ' ' || excluded.categories || ' ') > 0 THEN papers.categories
                  ELSE papers.categories || ' ' || excluded.categories END,
  updated=excluded.updated, journal_ref=excluded.journal_ref, venue=COALESCE(excluded.venue, papers.venue),
  citations=COALESCE(excluded.citations, papers.citations), url=excluded.url, pdf_link=excluded.pdf_link,
  pmcid=COALESCE(excluded.pmcid, papers.pmcid),
  emb=CASE WHEN papers.abstract IS excluded.abstract AND papers.title IS excluded.title THEN papers.emb ELSE NULL END
WHERE excluded.version >= papers.version
"""


def _strip_html(s: str) -> str:
    s = re.sub(r"<[^>]+>", " ", s or "")
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def _save(rows: list[dict]) -> int:
    if not rows:
        return 0
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for r in rows:
        r.setdefault("added", now)
    with db.writer() as w:
        w.executemany(UPSERT, rows)
    return len(rows)


# ------------------------------------------------------------------ bioRxiv / medRxiv

def _rxiv_authors(s: str, corr: str, inst: str) -> list[dict]:
    out = []
    for a in (s or "").split(";"):
        a = a.strip()
        if not a:
            continue
        last, _, first = a.partition(",")
        name = f"{first.strip()} {last.strip()}".strip() if first else last.strip()
        out.append({"name": name, "aff": []})
    if inst and out:   # only the corresponding author's institution is given
        k = next((i for i, a in enumerate(out) if corr and a["name"].split()[-1:] == corr.split()[-1:]), len(out) - 1)
        out[k]["aff"] = [inst]
    return out


def ingest_rxiv(server: str, subjects: list[str], since: datetime, until: datetime, progress=None) -> int:
    """All versions posted in [since, until] for the subjects (or every subject for "*"); newest version wins."""
    wanted = None if "*" in subjects else {s for s in subjects}
    cats = [None] if wanted is None else sorted(wanted)
    n = 0
    with httpx.Client(headers={"User-Agent": UA}, timeout=60, follow_redirects=True) as client:
        for cat in cats:
            cursor, total = 0, None
            while total is None or cursor < total:
                url = f"https://api.biorxiv.org/details/{server}/{since:%Y-%m-%d}/{until:%Y-%m-%d}/{cursor}"
                params = {"category": cat.replace("-", "_")} if cat else None
                for attempt in range(5):
                    try:
                        r = client.get(url, params=params)
                        if r.status_code == 200:
                            break
                    except Exception as ex:
                        log.info("%s API error %r", server, ex)
                    time.sleep(3 * 2 ** attempt)
                else:
                    raise RuntimeError(f"{server} API unavailable")
                d = r.json()
                msg = (d.get("messages") or [{}])[0]
                total = int(msg.get("total") or 0)
                col = d.get("collection") or []
                if not col:
                    break
                rows = {}
                for it in col:
                    sub = slug(it.get("category") or "")
                    if wanted is not None and sub not in wanted:
                        continue
                    doi = (it.get("doi") or "").lower()
                    if not doi:
                        continue
                    ver = int(it.get("version") or 1)
                    pid = "doi:" + doi
                    if pid in rows and rows[pid]["version"] >= ver:
                        continue
                    page = f"https://www.{server}.org/content/{it['doi']}v{ver}"
                    pub = it.get("published") if it.get("published") not in (None, "", "NA") else ""
                    rows[pid] = {
                        "id": pid, "version": ver, "title": _strip_html(it.get("title")),
                        "abstract": _strip_html(it.get("abstract")),
                        "authors": json.dumps(_rxiv_authors(it.get("authors"), it.get("author_corresponding") or "",
                                                            it.get("author_corresponding_institution") or ""), ensure_ascii=False),
                        "categories": f"{server}.{sub}", "primary_cat": f"{server}.{sub}",
                        "published": (it.get("date") or "") + "T00:00:00Z", "updated": (it.get("date") or "") + "T00:00:00Z",
                        "journal_ref": f"doi:{pub}" if pub else "", "doi": it.get("doi"), "venue": None, "citations": None,
                        "source": server, "url": page, "pdf_link": page + ".full.pdf", "pmcid": None,
                        "oa_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "fig_state": 2,
                    }
                n += _save([r for r in rows.values() if r["title"] and r["abstract"]])
                cursor += len(col)
                if progress:
                    progress(f"{server} {cat or 'all'} {min(cursor, total)}/{total}")
                time.sleep(0.4)
    return n


# ------------------------------------------------------------------ journals (OpenAlex)

def _abstract(inv: dict | None) -> str:
    if not inv:
        return ""
    pos = [(i, w) for w, idx in inv.items() for i in idx]
    return " ".join(w for _, w in sorted(pos))


def ingest_journals(source_ids: list[str], since: datetime, until: datetime, progress=None, status=None) -> int:
    from . import openalex
    ids = [j["id"] for j in JOURNALS] if "*" in source_ids else [s for s in source_ids if s in JOURNAL_BY_ID]
    if not ids:
        return 0
    key = (config.load().get("openalex_api_key") or "").strip()
    cap = openalex.DAILY_CAP_KEY if key else openalex.DAILY_CAP_NOKEY
    con = db.connect()
    have_arxiv = {r["id"] for r in con.execute("SELECT id FROM papers WHERE id NOT LIKE '%:%'")}
    con.close()
    n = 0
    sel = ("id,doi,title,ids,publication_date,type,abstract_inverted_index,authorships,primary_location,"
           "best_oa_location,cited_by_count")
    with httpx.Client(headers={"User-Agent": UA}, timeout=60, follow_redirects=True) as client:
        for k in range(0, len(ids), 10):   # 10 journals per query keeps each under OpenAlex's 10,000-result paging limit
            chunk = ids[k:k + 10]
            page = 1
            while page:
                _, used = openalex._budget()
                if used >= cap:
                    if status is not None:
                        status["journals"] = "OpenAlex 今日额度已用完，期刊明天继续"
                    return n
                params = {"filter": f"primary_location.source.id:{'|'.join(chunk)},from_publication_date:{since:%Y-%m-%d},"
                                    f"to_publication_date:{until:%Y-%m-%d},type:article|review,has_abstract:true",
                          "select": sel, "per-page": 200, "page": page}   # page numbers: cursors need an API key
                if key:
                    params["api_key"] = key
                r = client.get(openalex.URL, params=params)
                db.kv_set("oa_count", str(used + 1))
                openalex._remember_limits(r)
                if r.status_code in (401, 403, 429):
                    if status is not None:
                        status["journals"] = ("OpenAlex 共享额度已用完，期刊明天继续" if r.status_code == 429
                                              else f"OpenAlex 拒绝请求（{r.status_code}），检查设置里的 OpenAlex key")
                    log.warning("OpenAlex journals HTTP %s: %s", r.status_code, r.text[:200])
                    return n
                r.raise_for_status()
                d = r.json()
                rows = []
                now = datetime.now(timezone.utc).isoformat(timespec="seconds")
                for w in d.get("results") or []:
                    wid = w["id"].rsplit("/", 1)[-1]
                    arx = (w.get("ids") or {}).get("arxiv") or ""
                    m = re.search(r"arxiv\.org/abs/([^v\s]+)", arx)
                    if m and m.group(1) in have_arxiv:
                        continue   # the arXiv version is already in the library (it gets the venue from enrichment)
                    doi = (w.get("doi") or "").replace("https://doi.org/", "").lower()
                    src = ((w.get("primary_location") or {}).get("source") or {})
                    sid = (src.get("id") or "").rsplit("/", 1)[-1]
                    if sid not in JOURNAL_BY_ID:
                        continue
                    pmc = (w.get("ids") or {}).get("pmcid") or ""
                    pmc = (re.search(r"PMC\d+", pmc) or [None])[0]
                    oa = w.get("best_oa_location") or {}
                    authors = []
                    for a in w.get("authorships") or []:
                        authors.append({"name": (a.get("author") or {}).get("display_name") or a.get("raw_author_name") or "",
                                        "aff": [i.get("display_name") for i in a.get("institutions") or [] if i.get("display_name")][:2]})
                    title = _strip_html(w.get("title"))
                    abstract = _strip_html(_abstract(w.get("abstract_inverted_index")))
                    if not title or len(abstract) < 120:
                        continue
                    date = w.get("publication_date") or ""
                    rows.append({
                        "id": "doi:" + doi if doi else "openalex:" + wid, "version": 1, "title": title, "abstract": abstract,
                        "authors": json.dumps(authors, ensure_ascii=False), "categories": f"journal.{sid}",
                        "primary_cat": f"journal.{sid}", "published": date + "T00:00:00Z", "updated": date + "T00:00:00Z",
                        "journal_ref": JOURNAL_BY_ID[sid]["name"], "doi": doi or None, "venue": JOURNAL_BY_ID[sid]["name"],
                        "citations": w.get("cited_by_count"), "source": "journal",
                        "url": (w.get("primary_location") or {}).get("landing_page_url") or (f"https://doi.org/{doi}" if doi else w["id"]),
                        "pdf_link": oa.get("pdf_url"), "pmcid": pmc, "oa_at": now, "fig_state": 2 if not (pmc or oa.get("pdf_url")) else 0,
                    })
                n += _save(rows)
                meta = d.get("meta") or {}
                page = page + 1 if page * 200 < min(int(meta.get("count") or 0), 10000) else 0
                if progress:
                    progress(f"期刊 {n}")
                time.sleep(0.25 if key else 1.0)
    return n


# ------------------------------------------------------------------ the sync step

def ingest_all(cats: list[str], window_days: int, full: bool, progress=None, status=None) -> int:
    """Fetch every non-arXiv source the user follows: the whole window for newly followed codes, otherwise from
    three days before the last successful fetch of that source. Conferences (OpenReview) are fetched whole, then
    looked at again at most once a week: their papers come out in one batch."""
    parts = split(cats)
    now = datetime.now(timezone.utc)
    synced = set(json.loads(db.kv_get("synced_src") or "[]"))
    n = 0
    if parts["openreview"]:
        from . import openreview
        try:
            done, got = openreview.ingest(parts["openreview"], bool(config.load().get("openreview_all")), full, progress, status)
        except Exception as ex:   # a bug in the OpenReview ingest must not keep bioRxiv / medRxiv / journals from syncing
            log.exception("openreview ingest failed")
            if status is not None:
                status["openreview"] = f"OpenReview：失败：{ex!r}"[:160]
        else:
            synced |= {f"openreview.{c}" for c in done}
            n += got
            if done:
                db.kv_set("last_openreview", now.isoformat(timespec="seconds"))
    for name in ("biorxiv", "medrxiv", "journal"):
        codes = parts[name]
        if not codes:
            continue
        new = [c for c in codes if f"{name}.{c}" not in synced]
        old = [c for c in codes if f"{name}.{c}" in synced]
        last = db.kv_get(f"last_{name}")
        jobs = []
        if new:
            jobs.append((new, now - timedelta(days=window_days)))
        if old:
            since = now - timedelta(days=window_days)
            if last and not full:
                since = max(since, datetime.fromisoformat(last) - timedelta(days=3))
            jobs.append((old, since))
        for codes_, since in jobs:
            try:
                if name == "journal":
                    n += ingest_journals(codes_, since, now, progress, status)
                else:
                    n += ingest_rxiv(name, codes_, since, now, progress)
            except Exception as ex:
                log.warning("%s ingest failed: %r", name, ex)
                if status is not None:
                    status[name] = f"失败：{ex!r}"[:120]
                continue
            synced |= {f"{name}.{c}" for c in codes_}
        db.kv_set(f"last_{name}", now.isoformat(timespec="seconds"))
    db.kv_set("synced_src", json.dumps(sorted(synced)))
    return n


SUBJECT_ZH = {
    # bioRxiv
    "animal-behavior-and-cognition": "动物行为与认知", "biochemistry": "生物化学", "bioengineering": "生物工程",
    "bioinformatics": "生物信息学", "biophysics": "生物物理", "cancer-biology": "癌症生物学", "cell-biology": "细胞生物学",
    "clinical-trials": "临床试验", "developmental-biology": "发育生物学", "ecology": "生态学", "epidemiology": "流行病学",
    "evolutionary-biology": "进化生物学", "genetics": "遗传学", "genomics": "基因组学", "immunology": "免疫学",
    "microbiology": "微生物学", "molecular-biology": "分子生物学", "neuroscience": "神经科学", "paleontology": "古生物学",
    "pathology": "病理学", "pharmacology-and-toxicology": "药理与毒理", "physiology": "生理学", "plant-biology": "植物生物学",
    "scientific-communication-and-education": "科学传播与教育", "synthetic-biology": "合成生物学",
    "systems-biology": "系统生物学", "zoology": "动物学",
    # medRxiv
    "addiction-medicine": "成瘾医学", "allergy-and-immunology": "过敏与免疫", "anesthesia": "麻醉学",
    "cardiovascular-medicine": "心血管医学", "dentistry-and-oral-medicine": "口腔医学", "dermatology": "皮肤病学",
    "emergency-medicine": "急诊医学", "endocrinology": "内分泌学", "forensic-medicine": "法医学", "gastroenterology": "消化病学",
    "genetic-and-genomic-medicine": "遗传与基因组医学", "geriatric-medicine": "老年医学", "health-economics": "卫生经济学",
    "health-informatics": "健康信息学", "health-policy": "卫生政策", "health-systems-and-quality-improvement": "卫生体系与质量改进",
    "hematology": "血液学", "hiv-aids": "艾滋病", "infectious-diseases": "传染病", "intensive-care-and-critical-care-medicine": "重症医学",
    "medical-education": "医学教育", "medical-ethics": "医学伦理", "nephrology": "肾脏病学", "neurology": "神经病学",
    "nursing": "护理学", "nutrition": "营养学", "obstetrics-and-gynecology": "妇产科学", "occupational-and-environmental-health": "职业与环境健康",
    "oncology": "肿瘤学", "ophthalmology": "眼科学", "orthopedics": "骨科学", "otolaryngology": "耳鼻喉科学", "pain-medicine": "疼痛医学",
    "palliative-medicine": "姑息医学", "pediatrics": "儿科学", "pharmacology-and-therapeutics": "药理与治疗学",
    "primary-care-research": "基层医疗研究", "psychiatry-and-clinical-psychology": "精神病学与临床心理", "public-and-global-health": "公共与全球健康",
    "radiology-and-imaging": "放射与影像", "rehabilitation-medicine-and-physical-therapy": "康复医学与物理治疗",
    "respiratory-medicine": "呼吸医学", "rheumatology": "风湿病学", "sexual-and-reproductive-health": "性与生殖健康",
    "sports-medicine": "运动医学", "surgery": "外科学", "toxicology": "毒理学", "transplantation": "器官移植", "urology": "泌尿外科学",
}
SOURCE_NAMES = {"biorxiv": "bioRxiv", "medrxiv": "medRxiv", "journal": "期刊", "openreview": "OpenReview"}


def code_label(code: str) -> str:
    """Short display name of a non-arXiv category code (journal or conference name, or the subject in Chinese)."""
    head, _, rest = code.partition(".")
    if head == "journal":
        return JOURNAL_BY_ID.get(rest, {}).get("name", "期刊")
    if head == "openreview":
        from . import openreview
        try:
            return openreview.venue(rest)[1]
        except openreview.OpenReviewError:
            return rest
    if head in ("biorxiv", "medrxiv"):
        return SUBJECT_ZH.get(rest, rest.replace("-", " "))
    return code


# ------------------------------------------------------------------ full text in Europe PMC, looked up in advance

EPMC = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"


def resolve_fulltext(stop_event=None, status=None, batch: int = 10) -> int:
    """Ask Europe PMC which bioRxiv / medRxiv / journal papers it has as full text (PMC or preprint record), DOIs in batches
    of 10, so that opening a paper never waits for a search. Asked again after a week (deposits lag)."""
    stale = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat(timespec="seconds")
    con = db.connect()
    rows = con.execute("SELECT id, doi FROM papers WHERE source IN ('biorxiv','medrxiv','journal') AND doi IS NOT NULL "
                       "AND pmcid IS NULL AND (ft_at IS NULL OR ft_at < ?) ORDER BY published DESC", (stale,)).fetchall()
    con.close()
    found = fails = 0
    with httpx.Client(headers={"User-Agent": UA}, timeout=60) as client:
        for i in range(0, len(rows), batch):
            if stop_event is not None and stop_event.is_set():
                break
            chunk = rows[i:i + batch]
            by_doi = {}
            for r in chunk:
                d = r["doi"].lower()
                by_doi[d] = r["id"]
                base = re.sub(r"\.\d{1,2}$", "", d)          # eLife-style versioned DOIs
                if base != d and base.startswith("10.7554/"):
                    by_doi.setdefault(base, r["id"])
            q = "(" + " OR ".join(f'DOI:"{d}"' for d in by_doi) + ") AND HAS_FT:Y"   # records with their text only
            res, err = None, None
            for attempt in range(3):   # Europe PMC answers in 1 s or in 40 s, and sometimes not at all
                try:
                    r = client.get(EPMC, params={"query": q, "format": "json", "resultType": "lite", "pageSize": 100})
                    r.raise_for_status()
                    res = (r.json().get("resultList") or {}).get("result") or []
                    break
                except Exception as ex:
                    err = ex
                    time.sleep(3 * (attempt + 1))
            if res is None:
                log.info("Europe PMC lookup failed: %r", err)
                fails += 1
                if status is not None:
                    status["fulltext"] = f"Europe PMC 暂时连不上（{type(err).__name__}），下次同步继续"
                if fails >= 3:
                    break
                continue
            fails = 0
            hits = {}
            for it in res:
                pid = by_doi.get((it.get("doi") or "").lower())
                if not pid:
                    continue
                if it.get("pmcid"):
                    hits[pid] = it["pmcid"]
                elif it.get("source") == "PPR" and it.get("inEPMC") == "Y":
                    hits.setdefault(pid, it["id"])
            now = datetime.now(timezone.utc).isoformat(timespec="seconds")
            with db.writer() as w:
                w.executemany("UPDATE papers SET ft_at=?, pmcid=COALESCE(?, pmcid), "
                              "fig_state=CASE WHEN ? IS NOT NULL AND fig_state=2 THEN 0 ELSE fig_state END WHERE id=?",
                              [(now, hits.get(x["id"]), hits.get(x["id"]), x["id"]) for x in chunk])
            found += len(hits)
            if status is not None:
                status["fulltext"] = f"Europe PMC：{min(i + batch, len(rows))}/{len(rows)}，{found} 篇有全文"
            time.sleep(0.3)
    return found
