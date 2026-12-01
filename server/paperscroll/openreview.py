"""Conference papers from OpenReview (api2.openreview.net), a fourth source besides arXiv, bioRxiv / medRxiv and journals.

OpenReview's API needs an account: the email and password live in data/config.json like the other keys. A conference
is followed through a category code (openreview.iclr-2026) that maps to a venue id (ICLR.cc/2026/Conference): one of
the presets below, or one the user added. A sync pulls the accepted papers of every followed conference (all public
submissions when "openreview_all" is on), 1,000 per request together with their reviews, and

* a paper that is already in the library from arXiv (same title) only gets the conference, the ratings and the link
  to its OpenReview forum, so it is never shown twice;
* a paper that is not on arXiv is stored as "openreview:<note id>" and appears in the 会议 feed only.

Anonymous requests are stopped by OpenReview's human-verification page, so nothing here works without the account."""
from __future__ import annotations

import asyncio
import html
import json
import logging
import os
import re
import threading
import time
from datetime import datetime, timedelta, timezone

import httpx

from . import config, db

log = logging.getLogger("paperscroll.openreview")
UA = "paperscroll/0.1 (personal paper reader)"
BASE = (os.environ.get("PAPERSCROLL_OPENREVIEW_URL") or "https://api2.openreview.net").rstrip("/")   # the env var is for local tests
PAGE = "https://openreview.net"
LIMIT = 1000            # the API's maximum per request
DELAY = 1.0             # seconds between pages; OpenReview publishes no rate limit, so stay polite
AGAIN_AFTER = 7 * 86400  # a conference releases its papers in one batch and the list barely changes after that:
                        # read it whole, then look again at most once a week (18 minutes for four conferences)
FORUM = PAGE + "/forum?id="
PDF = PAGE + "/pdf?id="

# followed conferences are category codes; the presets are the three big machine-learning conferences
VENUES: dict[str, tuple[str, str]] = {
    f"{acro.lower()}-{year}": (f"{domain}/{year}/Conference", f"{acro} {year}")
    for acro, domain in (("ICLR", "ICLR.cc"), ("NeurIPS", "NeurIPS.cc"), ("ICML", "ICML.cc")) for year in (2024, 2025, 2026)}
STATUS_ZH = {"rejected": "被拒", "withdrawn": "撤稿", "desk_rejected": "直接拒稿", "submission": "未录用"}
CODE_RE = re.compile(r"^[a-z0-9\-]{2,60}$")
VENUE_ID_RE = re.compile(r"^[A-Za-z0-9_.\-/|]{3,120}$")


class OpenReviewError(Exception):
    """Something the reader can fix (no account, wrong password, unknown conference) or should know (rate-limited)."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


# ------------------------------------------------------------------ account

_token: dict = {"value": "", "email": "", "until": 0.0}
_lock = threading.Lock()


def configured() -> bool:
    cfg = config.load()
    return bool((cfg.get("openreview_email") or "").strip() and (cfg.get("openreview_password") or "").strip())


def _account() -> tuple[str, str]:
    cfg = config.load()
    email, password = (cfg.get("openreview_email") or "").strip(), (cfg.get("openreview_password") or "").strip()
    if not email or not password:
        raise OpenReviewError("还没有填 OpenReview 账号（设置 → OpenReview 会议）")
    return email, password


def login() -> str:
    """A bearer token for the configured account. Tokens last an hour, so one is kept until then. A wrong password,
    or an account with two-step verification (which no unattended sync can finish), is reported in so many words."""
    with _lock:
        email, password = _account()
        if _token["value"] and _token["email"] == email and time.time() < _token["until"]:
            return _token["value"]
        try:
            with httpx.Client(headers={"User-Agent": UA, "Accept": "application/json"}, timeout=30) as client:
                r = client.post(BASE + "/login", json={"id": email, "password": password})
        except Exception as ex:
            raise OpenReviewError(f"连不上 OpenReview（{type(ex).__name__}）") from ex
        d = _json(r)
        if r.status_code != 200:
            if r.status_code in (400, 401, 403) and "Challenge" not in str(d.get("name")):
                raise OpenReviewError("OpenReview 账号或密码不对", r.status_code)
            if r.status_code == 429:
                raise OpenReviewError("OpenReview 限流了，过一会儿再试", r.status_code)
            raise OpenReviewError(_message(r, d), r.status_code)
        if d.get("mfaPending"):
            raise OpenReviewError("这个账号开了两步验证，后台同步没法自动完成；请换一个没开两步验证的账号")
        if not d.get("token"):
            raise OpenReviewError("OpenReview 没有返回登录令牌")
        _token.update(value=str(d["token"]), email=email, until=time.time() + 50 * 60)
        return _token["value"]


def forget() -> None:
    _token.update(value="", until=0.0)


def _json(r: httpx.Response) -> dict:
    try:
        d = r.json()
    except Exception:
        d = {}
    return d if isinstance(d, dict) else {}


def _message(r: httpx.Response, d: dict) -> str:
    return f"OpenReview 拒绝了请求（HTTP {r.status_code}）：{str(d.get('message') or r.text[:80])}"


def _get(path: str, params: dict | None = None) -> dict:
    """One API call with the account's token: logs in again when the token has expired, waits when OpenReview
    rate-limits (429) or hiccups (5xx)."""
    for attempt in range(6):
        try:
            r = httpx.get(BASE + path, params=params, timeout=90, follow_redirects=True,
                          headers={"User-Agent": UA, "Accept": "application/json", "Authorization": "Bearer " + login()})
        except OpenReviewError:
            raise
        except Exception as ex:
            raise OpenReviewError(f"连不上 OpenReview（{type(ex).__name__}）") from ex
        if r.status_code == 200:
            return _json(r)
        if r.status_code == 401 and attempt == 0:
            forget()
            continue
        if r.status_code in (429, 500, 502, 503, 504):
            after = r.headers.get("Retry-After", "")
            time.sleep(min(120.0, float(after)) if re.fullmatch(r"\d+(\.\d+)?", after) else min(60, 2 * 2 ** attempt))
            continue
        raise OpenReviewError(_message(r, _json(r)), r.status_code)
    raise OpenReviewError("OpenReview 限流或暂时不可用，下次同步继续", 429)


# ------------------------------------------------------------------ conferences

def venue(code: str) -> tuple[str, str]:
    """(venue id, display name) of a followed conference."""
    if code in VENUES:
        return VENUES[code]
    custom = (config.load().get("openreview_venues") or {}).get(code)
    if custom:
        return custom["id"], custom.get("name") or guess_name(custom["id"])
    raise OpenReviewError(f"未知的会议代码：{code}")


def custom_code(venue_id: str) -> str:
    """The category code for a conference the user adds: a slug of its venue id."""
    return re.sub(r"[^a-z0-9]+", "-", venue_id.lower()).strip("-")[:60]


def guess_name(venue_id: str) -> str:
    """"ICLR.cc/2026/Conference" -> "ICLR 2026": the word before the year, for a conference without a preset."""
    parts = [p for p in venue_id.strip("/").split("/") if p]
    year = next((p for p in parts if re.fullmatch(r"20\d\d", p)), "")
    i = parts.index(year) if year else len(parts)
    acro = parts[i - 1] if i > 0 else (parts[0] if parts else venue_id)
    acro = re.split(r"[.\-_]", acro)[0] if re.fullmatch(r"[A-Za-z]+\.(cc|org|com|net|edu|ai)", acro) else acro
    return f"{acro} {year}".strip()


def followed() -> list[str]:
    """Codes of the followed conferences, in the order they were chosen."""
    return [c.split(".", 1)[1] for c in config.load().get("categories") or [] if c.startswith("openreview.") and c.count(".") == 1]


def venue_group(venue_id: str) -> dict | None:
    """The conference's group (it names the submission stage), None when the account cannot see such a conference."""
    try:
        groups = _get("/groups", {"id": venue_id}).get("groups") or []
    except OpenReviewError as ex:
        if ex.status in (400, 404):
            return None
        raise
    return groups[0] if groups else None


def _public_papers(venue_id: str) -> int:
    """How many of the conference's accepted papers the account can see on OpenReview."""
    try:
        return int(_get("/notes", {"content.venueid": venue_id, "limit": 1, "count": "true"}).get("count") or 0)
    except OpenReviewError:
        return -1


def _keeps_private(group: dict | None) -> bool:
    """Whether the conference does not make its submissions public while under review (most do not; a conference
    may still publish the accepted ones afterwards, as ICML and CVPR do)."""
    v = ((group or {}).get("content") or {}).get("public_submissions")
    return (v.get("value") if isinstance(v, dict) else v) is False


def _why_empty(venue_id: str, name: str) -> str:
    """What to say in the status when a conference gave no papers: it is looked at again at every sync."""
    group = venue_group(venue_id)
    if group is None:
        return f"{name}：OpenReview 上找不到这个会议 ID，请核对"
    if _keeps_private(group):
        return f"{name}：OpenReview 上还没有公开的论文（录用 0 篇；这个会议不公开投稿），每次同步会再看一眼"
    return f"{name}：OpenReview 上还没有公开的录用论文，每次同步会再看一眼"


def check(venue_id: str | None = None) -> dict:
    """For 设置 → 检查账号和会议: logs in and looks up the followed conferences (and how many papers each shows),
    or the one being added."""
    try:
        login()

        def look(vid: str, name: str) -> dict:
            group = venue_group(vid)
            return {"name": name, "ok": group is not None,
                    "papers": _public_papers(vid) if group is not None else -1, "private": _keeps_private(group)}
        venues = []
        for code in followed():
            vid, name = venue(code)
            venues.append({**look(vid, name), "code": code})
        custom = None
        if venue_id:
            venue_id = venue_id.strip()
            custom = ({**look(venue_id, guess_name(venue_id)), "id": venue_id} if VENUE_ID_RE.match(venue_id)
                      else {"ok": False, "name": guess_name(venue_id), "papers": -1, "id": venue_id})
        return {"ok": all(v["ok"] for v in venues) and (custom is None or custom["ok"]), "venues": venues, "custom": custom}
    except OpenReviewError as ex:
        return {"ok": False, "error": str(ex)}


# ------------------------------------------------------------------ one note -> one paper

def _v(note: dict, key: str):
    """A field of an API 2 note: content.<key>.value."""
    v = (note.get("content") or {}).get(key)
    return v.get("value") if isinstance(v, dict) else v


def _clean(s) -> str:
    s = re.sub(r"<[^>]+>", " ", str(s or ""))
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def _iso(ms) -> str:
    try:
        return datetime.fromtimestamp(int(ms) / 1000, timezone.utc).isoformat(timespec="seconds") if ms else ""
    except (TypeError, ValueError, OSError, OverflowError):
        return ""


def _type(venue_value) -> str:
    """"ICLR 2026 poster" -> "Poster" (Oral / Spotlight / Poster are the words every conference uses)."""
    m = re.search(r"\b(oral|spotlight|poster)\b", str(venue_value or ""), re.I)
    return m.group(1).capitalize() if m else ""


def _status(venueid, venue_id: str, decision) -> str:
    """Accepted papers carry the conference's own venue id; withdrawn and desk-rejected ones sit in groups of their own;
    the rest are told apart by the decision (after the decision day a paper left in the submission group was rejected)."""
    vid = str(venueid or "")
    tail = vid.rsplit("/", 1)[-1].lower()
    if "withdraw" in tail:
        return "withdrawn"
    if "desk" in tail and "reject" in tail:
        return "desk_rejected"
    if vid == venue_id:
        return "accepted"
    if decision and re.search(r"\breject", str(decision), re.I):
        return "rejected"
    return "submission"


def _ratings(replies: list) -> tuple[float | None, int]:
    """Mean of the reviewers' scores ("4: Ok but not good enough": the number comes first) and how many there were."""
    scores = []
    for r in replies:
        if not any(str(i).endswith("Official_Review") for i in r.get("invitations") or []):
            continue
        m = re.match(r"\s*(\d+(?:\.\d+)?)", str(_v(r, "rating") or ""))
        if m:
            scores.append(float(m.group(1)))
    return (round(sum(scores) / len(scores), 2), len(scores)) if scores else (None, 0)


def to_row(note: dict, code: str, venue_id: str, name: str) -> tuple[dict, tuple[str, str, str]]:
    """A paper row for sources.UPSERT, and what goes into the or_* columns (conference shown on the stamp, forum link,
    details as JSON)."""
    nid = str(note.get("id") or "")
    replies = (note.get("details") or {}).get("replies") or []
    decision = next((_v(r, "decision") for r in replies if any(str(i).endswith("Decision") for i in r.get("invitations") or [])), None)
    status = _status(_v(note, "venueid"), venue_id, decision)
    pdate = note.get("pdate") or note.get("cdate") or note.get("tcdate")
    rating, n = _ratings(replies)
    accepted = status == "accepted"
    pdf = PDF + nid if _v(note, "pdf") else None
    meta = {
        "code": code, "status": status, "type": _type(_v(note, "venue")), "rating": rating, "n": n,
        "decision": decision, "number": note.get("number"), "bibtex": str(_v(note, "_bibtex") or "")[:6000] or None,
    }
    row = {
        "id": "openreview:" + nid, "version": int(note.get("tmdate") or 1),
        "title": _clean(_v(note, "title")), "abstract": _clean(_v(note, "abstract")),
        "authors": json.dumps([{"name": a, "aff": []} for a in (_v(note, "authors") or []) if a], ensure_ascii=False),
        "categories": f"openreview.{code}", "primary_cat": f"openreview.{code}",
        "published": _iso(pdate), "updated": _iso(note.get("tmdate") or pdate),
        "journal_ref": name if accepted else "", "doi": None, "venue": name if accepted else None, "citations": None,
        "source": "openreview", "url": FORUM + str(note.get("forum") or nid), "pdf_link": pdf, "pmcid": None,
        "oa_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "fig_state": 0 if pdf else 2,
    }
    return row, (name if accepted else "", row["url"], json.dumps(meta, ensure_ascii=False))


def _norm_title(title: str) -> str:
    """Titles as arXiv and OpenReview spell them differ in case, punctuation and TeX: compare letters and digits only."""
    from .glance import clean
    return re.sub(r"[^a-z0-9]+", "", clean(title or "").lower())


def _arxiv_titles() -> dict[str, str]:
    con = db.connect()
    rows = con.execute("SELECT id, title FROM papers WHERE id NOT LIKE '%:%'").fetchall()
    con.close()
    return {t: r["id"] for r in rows if len(t := _norm_title(r["title"])) >= 20}


# ------------------------------------------------------------------ the sync step

def _notes(params: dict, progress=None):
    """Every note matching the query, reviews included, a page at a time."""
    offset = 0
    while True:
        d = _get("/notes", {**params, "limit": LIMIT, "offset": offset, "details": "replies"})
        notes = d.get("notes") or []
        yield from notes
        offset += len(notes)
        if progress:
            progress(offset)
        if len(notes) < LIMIT:
            return
        time.sleep(DELAY)


def _store(rows: list[dict], ors: list[tuple], merges: list[tuple]) -> tuple[int, int]:
    """Write a batch: new OpenReview papers, the or_* columns of all of them, and the merges into existing arXiv papers."""
    from . import sources
    new = sources._save(rows) if rows else 0
    with db.writer() as w:
        for pid, venue, url, meta in ors:
            w.execute("UPDATE papers SET or_venue=?, or_url=?, or_meta=? WHERE id=?", (venue, url, meta, pid))
        for arxiv_id, code, venue, url, meta in merges:
            old = w.execute("SELECT or_meta FROM papers WHERE id=?", (arxiv_id,)).fetchone()
            if old and old["or_meta"]:   # an acceptance is the better result: do not replace it with a rejection
                try:
                    if json.loads(old["or_meta"]).get("status") == "accepted" and json.loads(meta).get("status") != "accepted":
                        continue
                except ValueError:
                    pass
            w.execute("UPDATE papers SET categories=CASE WHEN instr(' ' || categories || ' ', ?) > 0 THEN categories "
                      "ELSE categories || ' ' || ? END, or_venue=?, or_url=?, or_meta=? WHERE id=?",
                      (f" openreview.{code} ", f"openreview.{code}", venue, url, meta, arxiv_id))
    return new, len(merges)


def _ingest_venue(code: str, venue_id: str, name: str, all_public: bool, titles: dict[str, str], progress=None) -> tuple[int, int]:
    params = {"content.venueid": venue_id}   # accepted papers carry the conference's own venue id
    if all_public:   # every submission the account can see (ICLR publishes them all; most conferences only the accepted ones)
        group = venue_group(venue_id)
        if group is None:
            raise OpenReviewError(f"找不到会议 {name}（{venue_id}），请核对会议 ID")
        stage = ((group.get("content") or {}).get("submission_name") or {})
        stage = stage.get("value") if isinstance(stage, dict) else stage
        params = {"invitation": f"{venue_id}/-/{stage or 'Submission'}"}
    new = merged = 0
    rows: list[dict] = []
    ors: list[tuple] = []       # (paper id, stamp venue, forum url, meta json)
    merges: list[tuple] = []    # (arXiv id, code, stamp venue, forum url, meta json)
    for note in _notes(params, progress=lambda k: progress and progress(f"{name} {k}")):
        row, (venue, url, meta) = to_row(note, code, venue_id, name)
        if not row["title"] or not row["abstract"]:
            continue
        arxiv = titles.get(_norm_title(row["title"]))
        if arxiv:
            merges.append((arxiv, code, venue, url, meta))
        else:
            rows.append(row)
            ors.append((row["id"], venue, url, meta))
        if len(rows) + len(merges) >= 200:
            a, b = _store(rows, ors, merges)
            new += a
            merged += b
            rows, ors, merges = [], [], []
    a, b = _store(rows, ors, merges)
    return new + a, merged + b


def ingest(codes: list[str], all_public: bool, full: bool = False, progress=None, status=None) -> tuple[set[str], int]:
    """Pull every followed conference that is new, or was last asked about more than AGAIN_AFTER ago. Returns the codes
    that succeeded and how many papers were stored or matched; a conference that failed is described in
    status["openreview"] and asked again next time."""
    titles = _arxiv_titles()
    synced = set(json.loads(db.kv_get("synced_src") or "[]"))
    last = db.kv_get("last_openreview")
    try:
        last = datetime.fromisoformat(last) if last else None
    except ValueError:
        last = None
    done: set[str] = set()
    total = 0
    empty = set(json.loads(db.kv_get("openreview_empty") or "[]"))   # conferences whose last look found no papers
    for code in codes:
        venue_id, name = venue(code)
        # a list that exists is read again at most once a week; one that was empty is looked at at every sync
        if f"openreview.{code}" in synced and code not in empty and not full and last \
                and datetime.now(timezone.utc) - last < timedelta(seconds=AGAIN_AFTER):
            continue
        if status is not None:
            status["openreview"] = f"{name}：正在拉取"
        try:
            new, merged = _ingest_venue(code, venue_id, name, all_public, titles, progress)
        except OpenReviewError as ex:
            log.warning("OpenReview %s failed: %s", name, ex)
            if status is not None:
                status["openreview"] = f"{name}：{ex}"[:160]
            if not ex.status or ex.status in (400, 401, 403):   # the account itself: the other conferences would fail alike
                break
            continue
        log.info("OpenReview %s: %d new, %d matched to arXiv papers", name, new, merged)
        note = f"{name}：{new} 篇新论文，{merged} 篇已在 arXiv"
        if new + merged == 0:   # nothing came: say why (AAAI & co. keep their submissions private on OpenReview)
            empty.add(code)
            try:
                note = _why_empty(venue_id, name)
            except OpenReviewError as ex:
                note = f"{name}：{ex}"
        else:
            empty.discard(code)
        db.kv_set(f"or_note_{code}", note)
        if status is not None:
            status["openreview"] = note[:160]
        done.add(code)
        total += new + merged
    db.kv_set("openreview_empty", json.dumps(sorted(empty)))
    return done, total


# ------------------------------------------------------------------ PDFs (the picture is the first page; the reader shows all of it)

def pdf_url(pid: str) -> str:
    """The API address of a paper's PDF; the web address (papers.pdf_link) is the one for browsers."""
    return BASE + "/pdf?id=" + pid.split(":", 1)[1]


def pdf_headers() -> dict:
    return {"User-Agent": UA, "Authorization": "Bearer " + login()}


async def fetch_pdf(pid: str, timeout: float = 60) -> tuple[bytes | None, str | None]:
    """A paper's PDF from the API, with the account's token; a second attempt with a fresh login when the token has
    expired. (bytes, None), or (None, why) so that the caller can fall back to the public web address."""
    for attempt in range(2):
        try:
            headers = await asyncio.to_thread(pdf_headers)
        except OpenReviewError as ex:
            return None, str(ex)
        async with httpx.AsyncClient(headers=headers, follow_redirects=True, timeout=timeout) as client:
            r = await client.get(pdf_url(pid))
        if r.status_code == 200:
            return r.content, None
        if r.status_code != 401 or attempt:
            return None, f"HTTP {r.status_code}"
        forget()
    return None, "HTTP 401"
