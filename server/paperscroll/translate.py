"""Translation of titles and abstract sentences, on demand: through a chat model on any OpenAI-compatible API
(Zhipu's GLM-4.7-Flash is free) or through DeepL. Keys in data/config.json.

Only text the reader asks for is sent, sentence by sentence so the close-reading colours still line up, and every
result is cached in the database: a paper is translated into a language at most once."""
from __future__ import annotations

import hashlib
import json
import logging
import random
import re
import time
from concurrent.futures import ThreadPoolExecutor

import httpx

from . import config, db

log = logging.getLogger("paperscroll.translate")

# DeepL target codes → name shown in settings
LANGS = {
    "ZH-HANS": "简体中文", "ZH-HANT": "繁體中文", "JA": "日本語", "KO": "한국어", "EN-US": "English",
    "DE": "Deutsch", "FR": "Français", "ES": "Español", "IT": "Italiano", "PT-BR": "Português (Brasil)",
    "RU": "Русский", "UK": "Українська", "PL": "Polski", "NL": "Nederlands", "TR": "Türkçe",
    "AR": "العربية", "ID": "Bahasa Indonesia",
}
DEFAULT_LANG = "ZH-HANS"
# the same codes as a chat model is told them
LANG_NAMES = {
    "ZH-HANS": "Simplified Chinese", "ZH-HANT": "Traditional Chinese", "JA": "Japanese", "KO": "Korean",
    "EN-US": "English", "DE": "German", "FR": "French", "ES": "Spanish", "IT": "Italian",
    "PT-BR": "Brazilian Portuguese", "RU": "Russian", "UK": "Ukrainian", "PL": "Polish", "NL": "Dutch",
    "TR": "Turkish", "AR": "Arabic", "ID": "Indonesian",
}
SOURCE_NAMES = {"EN": "English"}

# services with an OpenAI-compatible chat API, offered as a choice in Settings. max_tokens: output limit sent (0 =
# the service's default). workers: requests at once, a free model is allowed very few. extra: sent with every request.
# Today's chat models think before they answer by default, which for a translation only costs time and tokens
# (measured on the free glm-4.7-flash: 14 s and 699 output tokens for one sentence with thinking, 1.6 s and 16
# without), so thinking is switched off where the model allows it. glm-5.3-flash cannot: it always thinks, at
# effort "max" unless told otherwise (Zhipu answers thinking.type disabled with error 1210), so it is set to "low".
PROVIDERS = [
    {"id": "zhipu", "name": "智谱 GLM（glm-4.7-flash，免费）", "base_url": "https://open.bigmodel.cn/api/paas/v4",
     "model": "glm-4.7-flash", "max_tokens": 4096, "workers": 1, "extra": {"thinking": {"type": "disabled"}},
     "doc": "https://bigmodel.cn/usercenter/proj-mgmt/apikeys"},
    {"id": "zhipu-paid", "name": "智谱 GLM（glm-5.3-flash，按量计费，可用资源包）", "base_url": "https://open.bigmodel.cn/api/paas/v4",
     "model": "glm-5.3-flash", "max_tokens": 4096, "workers": 4,
     "extra": {"thinking": {"type": "enabled"}, "reasoning_effort": "low"},
     "doc": "https://bigmodel.cn/usercenter/proj-mgmt/apikeys"},
    {"id": "deepseek", "name": "DeepSeek（deepseek-flash，按量计费）", "base_url": "https://api.deepseek.com/v1", "model": "deepseek-flash",
     "max_tokens": 4096, "workers": 4, "extra": {"thinking": {"type": "disabled"}}, "doc": "https://platform.deepseek.com/api_keys"},
    {"id": "doubao", "name": "火山引擎 豆包（doubao-seed-2.0-mini，按量计费）", "base_url": "https://ark.cn-beijing.volces.com/api/v3",
     "model": "doubao-seed-2.0-mini", "max_tokens": 4096, "workers": 4, "doc": "https://console.volcengine.com/ark"},
    {"id": "openai", "name": "OpenAI（gpt-5-nano，按量计费）", "base_url": "https://api.openai.com/v1", "model": "gpt-5-nano",
     "max_tokens": 0, "workers": 4, "doc": "https://platform.openai.com/api-keys"},
]

CHUNK_CHARS = 3000   # strings go to the chat model in small groups: short answers stay faithful and within any output limit
CHUNK_TEXTS = 12
WORKERS = 4          # groups in parallel by default (llm_workers): a section of the reader is some forty paragraphs
BUSY_TRIES = 8       # asks for one group when the model keeps answering "too busy" (429): a free model often does


class TranslateError(Exception):
    """The reader can fix it (no key, wrong model) or should know it (rate-limited)."""


class _Bad(Exception):
    """The chat model answered something that is not a usable translation: try the strings one by one."""


def provider() -> str | None:
    """Which service translates now: "llm" (a chat model), "deepl", or None when nothing is set up."""
    cfg = config.load()
    llm = bool((cfg.get("llm_api_key") or "").strip() and (cfg.get("llm_model") or "").strip())
    deepl = bool((cfg.get("deepl_api_key") or "").strip())
    want = cfg.get("translate_provider") or "auto"
    if want == "llm":
        return "llm" if llm else None
    if want == "deepl":
        return "deepl" if deepl else None
    return "llm" if llm else "deepl" if deepl else None


def _endpoint(key: str) -> str:
    return "https://api-free.deepl.com" if key.endswith(":fx") else "https://api.deepl.com"


def _key() -> str:
    k = (config.load().get("deepl_api_key") or "").strip()
    if not k:
        raise TranslateError("no DeepL API key")
    return k


def _preset(base: str, model: str) -> dict:
    """The service whose address and model these are, {} for any other (the user's own address or model)."""
    return next((p for p in PROVIDERS if p["base_url"] == base.rstrip("/") and p["model"] == model), {})


def _llm() -> tuple[str, str, str, int, dict, int]:
    """(base URL, model, key, requests at once, what is sent with every request, output limit) of the chat model.
    What the settings leave open is taken from the service that has this address and model."""
    cfg = config.load()
    key = (cfg.get("llm_api_key") or "").strip()
    model, base = (cfg.get("llm_model") or "").strip(), (cfg.get("llm_base_url") or "").strip()
    if not (key and model and base):
        raise TranslateError("大模型翻译还没有填完整：接口地址、模型和 key 都要有")
    p = _preset(base, model)
    return (base.rstrip("/"), model, key,
            int(cfg.get("llm_workers") or 0) or p.get("workers") or WORKERS,
            cfg.get("llm_extra") or p.get("extra") or {},
            int(cfg.get("llm_max_tokens") or 0) or p.get("max_tokens") or 0)


def _h(lang: str, text: str, xml: bool = False) -> str:
    return hashlib.sha1(f"{lang}\0{'xml' + chr(0) if xml else ''}{text}".encode("utf-8")).hexdigest()


def translate(texts: list[str], lang: str, source: str | None = "EN", xml: bool = False) -> list[str]:
    """Translate a list of strings (English by default; source=None lets the service detect it, for selected text).
    xml: the strings are XML fragments whose <x .../> elements (formulas, citations) must come back untouched.
    Cached strings are not sent again."""
    if lang not in LANGS:
        raise TranslateError(f"unsupported language {lang}")
    out: list[str | None] = [None] * len(texts)
    todo: list[int] = []
    con = db.connect()
    for i, t in enumerate(texts):
        if not (t or "").strip():
            out[i] = t
            continue
        r = con.execute("SELECT text FROM translations WHERE h=?", (_h(lang, t, xml),)).fetchone()
        if r:
            out[i] = r[0]
        else:
            todo.append(i)
    con.close()
    if not todo:
        return [x if x is not None else "" for x in out]

    def store(i: int, tr: str) -> None:
        out[i] = tr
        with db.writer() as w:
            w.execute("INSERT OR REPLACE INTO translations(h, lang, text, ts) VALUES(?,?,?,?)",
                      (_h(lang, texts[i], xml), lang, tr, time.time()))

    which = provider()
    if which == "llm":
        base, model, key, workers, extra, mt = _llm()
        items = [(i, texts[i]) for i in todo]

        def run(chunk):   # in a worker thread: translate a group; what the model got wrong is tried alone
            ask = (base, model, key, lang, source, xml, extra, mt)
            try:
                try:
                    trs = _chat(base, model, key, [t for _, t in chunk], lang, source, xml, extra, mt)
                    if len(trs) != len(chunk):
                        raise _Bad("count")
                except _Bad:
                    return [(i, _alone(t, *ask)) for i, t in chunk]
                res = []
                for (i, src), tr in zip(chunk, trs):
                    if xml and not _same_marks(src, tr):   # a formula mark lost or moved: once more, alone
                        tr = _alone(src, *ask)
                    res.append((i, tr))
                return res
            except TranslateError as ex:
                return ex
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for res in pool.map(run, _chunks(items)):
                if isinstance(res, TranslateError):
                    raise res
                for i, tr in res:
                    if tr is None:
                        log.info("translation kept the original of a string the model could not handle")
                        out[i] = texts[i]   # not cached: the reader sees the original, and it is tried again next time
                    else:
                        store(i, tr)
    elif which == "deepl":
        key = _key()
        with httpx.Client(timeout=30) as client:
            for s in range(0, len(todo), 50):   # DeepL accepts up to 50 texts per request
                chunk = todo[s:s + 50]
                res = _post(client, key, [texts[i] for i in chunk], lang, source, xml)
                for i, tr in zip(chunk, res):
                    store(i, tr)
    else:
        raise TranslateError("还没有设置翻译服务：设置 → 翻译，填一个大模型的 key（智谱 glm-4.7-flash 免费）或 DeepL 的 key")
    return [x if x is not None else "" for x in out]


def _chunks(items: list) -> list[list]:
    out, cur, size = [], [], 0
    for i, t in items:
        if cur and (size + len(t) > CHUNK_CHARS or len(cur) >= CHUNK_TEXTS):
            out.append(cur)
            cur, size = [], 0
        cur.append((i, t))
        size += len(t)
    if cur:
        out.append(cur)
    return out


# ------------------------------------------------------------------ the chat model

def _prompt(lang: str, source: str | None, xml: bool) -> str:
    src = f"from {SOURCE_NAMES.get(source or '', source)} " if source else ""
    p = (f"You translate computer-science research papers. Translate every string of the JSON array the user sends {src}into "
         f"{LANG_NAMES[lang]}. Keep the order and the number of strings. Translate completely and faithfully: keep technical "
         "terms accurate and consistent, keep numbers, units, names of methods and models, LaTeX, code, DOIs and URLs exactly "
         "as they are, and add no notes. Reply with the JSON array of the translated strings and nothing else.")
    if xml:
        p += (" Each string is a fragment in a simple markup: <x i=\"N\"/> stands for a formula, a citation, a footnote or code, "
              "and must be copied exactly, with the same N, in the corresponding place of the sentence; <em> and <b> mark "
              "emphasis and stay around the matching words; &amp; &lt; &gt; are escaped characters and stay escaped.")
    return p


_X = re.compile(r"<x\s+i\s*=\s*\"?(\d+)\"?\s*/?\s*(?:>\s*</x\s*>|>)")   # what a model may make of <x i="N"/>
_XS = re.compile(r"<x\s+i=\"(\d+)\"\s*/?>")


def _marks(s: str) -> list[str]:
    return sorted(_XS.findall(s))


def _same_marks(src: str, tr: str) -> bool:
    return _marks(_X.sub(lambda m: f'<x i="{m.group(1)}"/>', tr)) == _marks(src)


def _parse_array(content) -> list[str]:
    """The JSON array the model was asked for, also when it came inside a code fence or with a sentence around it."""
    s = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", str(content or "").strip())
    a, b = s.find("["), s.rfind("]")
    if a < 0 or b <= a:
        raise _Bad("no array")
    try:
        arr = json.loads(s[a:b + 1])
    except ValueError:
        raise _Bad("not JSON")
    if not isinstance(arr, list) or not all(isinstance(x, str) for x in arr):
        raise _Bad("not strings")
    return arr


def _refusal(r: httpx.Response) -> tuple[str, bool]:
    """What to tell the reader about an answer that is not 200, and whether asking again may help. Services word
    their refusals differently, so both their error code and their message are looked at: Zhipu answers an
    overloaded free model with 429 and code 1305 ("访问量过大"), an account without money with 1113, a missing
    real-name verification with 1211; OpenAI words a used-up quota "insufficient_quota"."""
    code = r.status_code
    try:
        e = r.json().get("error") or {}
        e = e if isinstance(e, dict) else {"message": str(e)}
        ecode, msg = str(e.get("code") or ""), str(e.get("message") or r.json().get("message") or "")
    except Exception:
        ecode, msg = "", r.text[:80]
    low = msg.lower()
    tail = f"：{msg[:80]}" if msg else ""
    if ecode == "1113" or any(w in msg for w in ("余额不足", "欠费", "充值")) or any(w in low for w in ("insufficient_quota", "billing", "exceeded your current quota")):
        return f"账户余额或额度不够：这个模型要付费，需要到服务商那里充值（{code}）{tail}", False
    if ecode == "1211" or "实名" in msg:
        return f"需要先在服务商的平台上完成实名认证（{code}）{tail}", False
    if code == 401:
        return f"大模型接口不认这个 key（401）{tail}", False
    if code == 403:
        return f"这个 key 没有权限调用这个模型（403）{tail}", False
    if code == 404:
        return f"接口地址或模型名不对（404）{tail}", False
    if code == 429:
        if ecode in ("1305", "1304", "1310") or any(w in msg for w in ("访问量过大", "频率", "并发", "稍后再试")) \
                or any(w in low for w in ("rate limit", "too many requests", "overloaded")):
            # the usual case for a free model: not short of money, just crowded
            return f"这个模型现在用的人太多（限流 429），不必付费，稍等一会儿再试{tail}", True
        return f"大模型接口限流（429）：请求太频繁，稍等再试{tail}", True
    return f"大模型接口 HTTP {code}{tail}", code in (500, 502, 503, 504)


def _trust_env(base: str) -> bool:
    """Whether to go through the system's proxy (httpx reads it): yes for a service on the internet, never for an
    address on this computer, where a local model such as Ollama runs and proxies refuse to forward."""
    import ipaddress
    from urllib.parse import urlparse
    host = (urlparse(base).hostname or "").lower()
    try:
        return not ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host not in ("localhost",) and not host.endswith((".local", ".lan", ".home", ".internal"))


def _chat(base: str, model: str, key: str, texts: list[str], lang: str, source: str | None, xml: bool,
          extra: dict | None = None, max_tokens: int = 0) -> list[str]:
    """The strings translated by the chat model, as a list of the same length. extra goes with every request
    (e.g. thinking switched off); max_tokens is the output limit, 0 for the service's own."""
    body = {"model": model, "messages": [{"role": "system", "content": _prompt(lang, source, xml)},
                                         {"role": "user", "content": json.dumps(texts, ensure_ascii=False)}]}
    body.update(extra or {})
    if max_tokens > 0:
        body["max_tokens"] = max_tokens
    for attempt in range(BUSY_TRIES):
        try:
            with httpx.Client(timeout=90, trust_env=_trust_env(base)) as client:
                r = client.post(base + "/chat/completions", json=body, headers={"Authorization": f"Bearer {key}"})
        except Exception as ex:
            raise TranslateError(f"连不上大模型接口（{type(ex).__name__}）") from ex
        if r.status_code == 200:
            try:
                content = r.json()["choices"][0]["message"]["content"]
            except Exception:
                raise TranslateError("大模型接口的返回不是 OpenAI 兼容的格式（缺少 choices[0].message.content）")
            trs = _parse_array(content)
            return [_X.sub(lambda m: f'<x i="{m.group(1)}"/>', t) for t in trs] if xml else trs
        why, again = _refusal(r)
        if not again or attempt == BUSY_TRIES - 1:
            raise TranslateError(why)
        if r.status_code == 429:   # crowded: a free model refuses most requests at busy hours, and it takes its time
            time.sleep(min(8, 2 * (attempt + 1)) + random.uniform(0, 1.5))
        else:                     # a hiccup on the service's side
            time.sleep(1.5 * 2 ** attempt)
    raise TranslateError("大模型接口暂时不可用")


def _alone(src: str, base: str, model: str, key: str, lang: str, source: str | None, xml: bool,
           extra: dict | None = None, max_tokens: int = 0) -> str | None:
    """One string on its own; None when the model still fails or loses a formula mark (the original is kept then)."""
    try:
        tr = _chat(base, model, key, [src], lang, source, xml, extra, max_tokens)[0]
    except (_Bad, TranslateError, IndexError) as ex:
        log.info("translation of one string failed: %r", ex)
        return None
    return tr if not xml or _same_marks(src, tr) else None


# ------------------------------------------------------------------ DeepL

def _post(client: httpx.Client, key: str, texts: list[str], lang: str, source: str | None, xml: bool = False) -> list[str]:
    body = {"text": texts, "target_lang": lang, "preserve_formatting": True}
    if xml:
        body.update(tag_handling="xml", ignore_tags=["x"])
    if source:
        body["source_lang"] = source
    for attempt in range(4):
        r = client.post(_endpoint(key) + "/v2/translate", json=body,
                        headers={"Authorization": f"DeepL-Auth-Key {key}"})
        if r.status_code == 200:
            return [t["text"] for t in r.json()["translations"]]
        if r.status_code in (429, 500, 502, 503, 504) and attempt < 3:
            time.sleep(1.5 * 2 ** attempt)
            continue
        msg = {403: "DeepL key rejected", 456: "DeepL monthly quota used up"}.get(r.status_code, f"DeepL HTTP {r.status_code}")
        raise TranslateError(msg)
    raise TranslateError("DeepL unavailable")


def usage() -> dict | None:
    """DeepL's monthly use; nothing to ask a chat model's service."""
    if provider() == "llm":
        return None
    k = (config.load().get("deepl_api_key") or "").strip()
    if not k:
        return None
    try:
        r = httpx.get(_endpoint(k) + "/v2/usage", headers={"Authorization": f"DeepL-Auth-Key {k}"}, timeout=10)
        r.raise_for_status()
        d = r.json()
        return {"used": d.get("character_count", 0), "limit": d.get("character_limit", 0)}
    except Exception as e:   # usage is informational only
        log.info("DeepL usage failed: %s", e)
        return {"error": str(e)[:80]}
