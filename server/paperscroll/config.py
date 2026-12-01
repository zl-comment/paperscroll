"""Paths and the editable config file (data/config.json)."""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]          # repository root
DATA = Path(os.environ.get("PAPERSCROLL_DATA") or ROOT / "data")   # database, figures, model, config, logs
WEB = Path(os.environ.get("PAPERSCROLL_WEB") or ROOT / "web")   # the desktop build points this at its bundled copy
DB_PATH = DATA / "paperscroll.db"
FIG_DIR = DATA / "figs"
MODEL_DIR = DATA / "models"
LOG_PATH = DATA / "paperscroll.log"
CONFIG_PATH = DATA / "config.json"

EMBED_MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"

DEFAULT_CATEGORIES = ["cs.AI", "cs.LG", "cs.CV", "cs.CL", "cs.RO", "cs.IR", "cs.SD", "eess.AS", "eess.IV"]

DEFAULTS = {
    "categories": DEFAULT_CATEGORIES,
    "window_days": 90,
    "s2_api_key": "",
    "openalex_api_key": "",
    "deepl_api_key": "",
    "translate_lang": "ZH-HANS",
    "translate_provider": "auto",   # auto | llm | deepl: which service translates (auto = the chat model if set up, else DeepL)
    "llm_base_url": "",             # a chat model on any OpenAI-compatible API (translate.py): base URL, model, key
    "llm_api_key": "",
    "llm_model": "",
    "llm_max_tokens": 0,            # 0 = the service's default limit
    "llm_workers": 0,              # requests sent at once (0 = the service's choice, else 4); a free model is often allowed one
    "llm_extra": {},               # sent with every request ({} = the service's choice, e.g. thinking switched off)
    "sync_times": ["12:35", "23:30"],
    "host": "0.0.0.0",       # reachable from phones on the same Wi-Fi; every request needs the pairing token (auth.py)
    "auto_tailscale": False,  # desktop app: forward port 8766 over Tailscale automatically when Tailscale is signed in
    "port": 8765,
    "recommender": "v2",     # "v1" = the original Rocchio ranking
}

_lock = threading.Lock()


def load() -> dict:
    DATA.mkdir(parents=True, exist_ok=True)
    cfg = dict(DEFAULTS)
    if CONFIG_PATH.exists():
        try:
            cfg.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
        except Exception:
            pass
    else:
        save(cfg)
    return cfg


def save(cfg: dict) -> None:
    with _lock:
        DATA.mkdir(parents=True, exist_ok=True)
        tmp = CONFIG_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(CONFIG_PATH)
