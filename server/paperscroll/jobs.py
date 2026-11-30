"""Background pipeline: arXiv ingest -> local embeddings -> index reload -> prune -> S2 enrichment.
Runs once at startup if needed, then at the configured local times (default 12:35 and 23:30)."""
from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime, timedelta, timezone

from . import arxiv, config, db, embed, enrich, openalex, sources

log = logging.getLogger("paperscroll.jobs")

STATUS: dict = {"state": "idle", "step": "", "ingest": "", "embed": "", "s2": "", "openalex": "", "openreview": "",
                "last_sync": None, "last_error": None}
_stop = threading.Event()
_run_lock = threading.Lock()


def _utc(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _unsynced() -> set[str]:
    synced = set(json.loads(db.kv_get("synced_cats") or "[]"))
    for c in json.loads(db.kv_get("synced_src") or "[]"):      # bioRxiv / medRxiv / journals / conferences ("biorxiv.*" = all)
        synced.add(c[:-2] if c.endswith(".*") else c)
    return set(config.load()["categories"]) - synced


def _prune(now: datetime, window: int, cats: list[str]) -> None:
    """Drop what is older than the window (never a liked, saved or annotated paper). Conference papers arrive in one
    batch and never age out: they leave when their conference is not followed any more."""
    cutoff = (now - timedelta(days=window + 2)).isoformat()
    with db.writer() as w:
        w.execute("DELETE FROM papers WHERE published < ? AND source IS NOT 'openreview' AND id NOT IN "
                  "(SELECT id FROM interactions WHERE liked=1 OR saved=1 OR comment IS NOT NULL)", (cutoff,))
    _drop_unfollowed_conferences(cats)


def _drop_unfollowed_conferences(cats: list[str]) -> int:
    """Papers that exist only on OpenReview and belong to no conference the user follows any more. Everything else in
    the library leaves when it ages out; these do not age, so this is how they go. Liked, saved and annotated ones stay."""
    con = db.connect()
    if con.execute("SELECT 1 FROM papers INDEXED BY papers_src WHERE source='openreview' LIMIT 1").fetchone() is None:
        con.close()
        return 0
    ours = {r["id"] for r in con.execute("SELECT id FROM papers INDEXED BY papers_src WHERE source='openreview'")}
    keep = {r["id"] for r in con.execute("SELECT id FROM interactions WHERE liked=1 OR saved=1 OR comment IS NOT NULL")}
    followed = {c for c in cats if c.startswith("openreview.") and c.count(".") == 1}
    for c in followed:   # a conference paper's categories are exactly its code, so this is a seek in papers_cats
        keep |= {r["id"] for r in con.execute("SELECT id FROM papers INDEXED BY papers_cats WHERE categories=?", (c,))}
    con.close()
    stale = list(ours - keep)
    if stale:
        with db.writer() as w:
            w.executemany("DELETE FROM papers WHERE id=?", [(i,) for i in stale])
        log.info("removed %d papers of unfollowed conferences", len(stale))
    return len(stale)


def run_pipeline(full: bool = False) -> None:
    if not _run_lock.acquire(blocking=False):
        return
    again = False
    try:
        cfg = config.load()
        cats = cfg["categories"]
        window = int(cfg["window_days"])
        now = datetime.now(timezone.utc)
        STATUS.update(state="running", last_error=None)

        all_cats = cats
        cats = [c for c in cats if sources.is_arxiv_cat(c)]   # bioRxiv / medRxiv / journals: sources.ingest_all below
        synced_cats = set(json.loads(db.kv_get("synced_cats") or "[]"))
        new_cats = [c for c in cats if c not in synced_cats]
        old_cats = [c for c in cats if c in synced_cats]
        con = db.connect()
        latest = con.execute("SELECT MAX(published) AS m FROM papers WHERE id NOT LIKE '%:%'").fetchone()["m"]
        con.close()

        STATUS["step"] = "arXiv"
        prog = lambda s: STATUS.__setitem__("ingest", s)
        if new_cats:      # first run or newly added categories: backfill the whole window
            arxiv.ingest(new_cats, now - timedelta(days=window), now, progress=prog)
            db.kv_set("synced_cats", json.dumps(sorted(synced_cats | set(new_cats))))
        if old_cats:      # incremental: from 3 days before the newest paper we have
            since = (_utc(latest) - timedelta(days=3)) if (latest and not full) else now - timedelta(days=window)
            arxiv.ingest(old_cats, since, now, progress=prog)

        if any(not sources.is_arxiv_cat(c) for c in all_cats):
            STATUS["step"] = "bioRxiv / medRxiv / 期刊 / OpenReview"
            sources.ingest_all(all_cats, window, full, progress=prog, status=STATUS)
            STATUS["step"] = "Europe PMC 全文"
            sources.resolve_fulltext(_stop, STATUS)

        STATUS["step"] = "embedding"
        embed.embed_pending(_stop, STATUS)

        STATUS["step"] = "pruning"
        _prune(now, window, all_cats)
        embed.INDEX.reload()
        try:
            from . import fulltext
            fulltext.prune()
        except Exception:
            log.exception("full-text cache prune failed")

        STATUS["last_sync"] = datetime.now().isoformat(timespec="minutes")
        db.kv_set("last_sync", STATUS["last_sync"])

        STATUS["step"] = "OpenAlex"
        openalex.enrich_pending(_stop, STATUS)
        embed.INDEX.reload()

        STATUS["step"] = "Semantic Scholar"
        enrich.enrich_pending(_stop, STATUS)
        embed.INDEX.reload()   # citation/venue features changed
        STATUS.update(state="idle", step="")
        again = bool(_unsynced())   # categories were added while this run was going: fetch them now
    except Exception as ex:
        log.exception("pipeline failed")
        STATUS.update(state="error", last_error=repr(ex))
    finally:
        _run_lock.release()
    if again and not _stop.is_set():
        trigger()


def trigger(full: bool = False) -> bool:
    if _run_lock.locked():
        return False
    threading.Thread(target=run_pipeline, args=(full,), daemon=True).start()
    return True


def _scheduler() -> None:
    fired: set[str] = set()
    while not _stop.is_set():
        cfg = config.load()
        now = datetime.now()
        key = now.strftime("%Y-%m-%d %H:%M")
        if now.strftime("%H:%M") in cfg.get("sync_times", []) and key not in fired:
            fired.add(key)
            trigger()
        _stop.wait(20)


def start() -> None:
    STATUS["last_sync"] = db.kv_get("last_sync")
    # loading a large library takes several seconds (about 15 s for 67k papers): do it in the background so the
    # server answers at once; /api/feed waits for it (INDEX.ready)
    threading.Thread(target=embed.INDEX.reload, name="index-load", daemon=True).start()
    threading.Thread(target=embed.model, daemon=True).start()   # warm the model so the first topic is fast
    threading.Thread(target=_scheduler, daemon=True).start()
    # catch up on start: never synced, a category or source was added since, or last sync > 12 h ago
    last = STATUS["last_sync"]
    stale = (not last) or (datetime.now() - datetime.fromisoformat(last) > timedelta(hours=12))
    synced = set(json.loads(db.kv_get("synced_cats") or "[]"))
    profile = json.loads(db.kv_get("profile") or "{}")
    if not synced and not (profile.get("topic") or "").strip():
        # fresh install: the first-run page asks for the field (categories) first; saving it starts the sync
        log.info("waiting for the first-run setup before the first sync")
        return
    if stale or _unsynced():   # every source counts (arXiv codes alone would start a sync at each launch once a journal or a conference is followed)
        trigger()


def stop() -> None:
    _stop.set()
