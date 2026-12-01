"""Translation through a chat model (any OpenAI-compatible API) against a throw-away data directory and a local
stand-in for such an API (no network): which service is used, caching, grouping, formula marks, what happens when
the model answers wrongly or the service refuses, the settings API. DeepL itself is not called.
Run: .venv\\Scripts\\python.exe dev\\translate_test.py"""
import json
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

os.environ.setdefault("PAPERSCROLL_DATA", tempfile.mkdtemp(prefix="ps-translate-"))
os.environ["PAPERSCROLL_AUTH"] = "0"
sys.path.insert(0, str(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from paperscroll import config, db, jobs, translate as tr  # noqa: E402

KEY = "test-key-123456"
STATE = {"reqs": [], "status": [], "fence": False, "drop": False, "mangle": 0, "loose": False, "live": 0, "max_live": 0}
LOCK = threading.Lock()


def take():
    """The requests since the last take()."""
    with LOCK:
        r, STATE["reqs"] = STATE["reqs"], []
        return r


def flag(name, value=True):
    with LOCK:
        STATE[name] = value


class Fake(BaseHTTPRequestHandler):
    """What an OpenAI-compatible chat API answers: /chat/completions with a JSON array of translated strings."""

    def log_message(self, *a):
        pass

    def _send(self, code, body):
        data = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        with LOCK:
            STATE["live"] += 1
            STATE["max_live"] = max(STATE["max_live"], STATE["live"])
        try:
            time.sleep(0.08)   # a request takes a moment, so parallel ones overlap
            self._handle()
        finally:
            with LOCK:
                STATE["live"] -= 1

    def _handle(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        with LOCK:
            if self.headers.get("Authorization") != f"Bearer {KEY}":
                return self._send(401, {"error": {"message": "Invalid API key"}})
            if self.path != "/v1/chat/completions":
                return self._send(404, {"error": {"message": "Not found"}})
            if STATE["status"]:   # what the service answers first: a status, or (status, error code, message)
                s = STATE["status"].pop(0)
                code, ecode, msg = s if isinstance(s, tuple) else (s, "", "the service is busy")
                return self._send(code, {"error": {"code": ecode, "message": msg}})
            texts = json.loads(body["messages"][1]["content"])
            STATE["reqs"].append({"model": body.get("model"), "max_tokens": body.get("max_tokens"), "thinking": body.get("thinking"),
                                  "system": body["messages"][0]["content"], "n": len(texts), "chars": sum(map(len, texts))})
            out = ["译" + t for t in texts]
            fence, drop, loose = STATE["fence"], STATE["drop"], STATE["loose"]
            STATE["fence"] = STATE["drop"] = False
            if STATE["mangle"] and any("<x" in t for t in out):   # the model loses a formula mark
                STATE["mangle"] -= 1
                out = [t.replace('<x i="1"/>', "") for t in out]
            if loose:   # the model writes a mark in another way
                out = [t.replace('<x i="1"/>', "<x i = 1></x>") for t in out]
            content = json.dumps(out[:-1] if drop else out, ensure_ascii=False)
        if fence:
            content = "Sure! Here is the translation:\n```json\n" + content + "\n```"
        self._send(200, {"id": "x", "choices": [{"index": 0, "message": {"role": "assistant", "content": content}}]})


ok = True


def check(name, cond, detail=""):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail else ""), flush=True)


def cfg_set(**kw):
    c = config.load()
    c.update(kw)
    config.save(c)


def err_of(fn):
    try:
        fn()
    except tr.TranslateError as ex:
        return str(ex)
    return None


def main():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}/v1"
    jobs.trigger = jobs.start = lambda *a, **k: True   # nothing syncs behind the API calls below
    db.init()
    cfg_set(translate_lang="ZH-HANS", translate_provider="auto", llm_base_url=base, llm_api_key="", llm_model="",
            llm_max_tokens=0, deepl_api_key="")

    # ---- which service translates
    check("nothing set up: no service", tr.provider() is None)
    e = err_of(lambda: tr.translate(["Hello."], "ZH-HANS"))
    check("nothing set up: translating says where to set it up", e is not None and "设置" in e, e)
    cfg_set(deepl_api_key="deepl-key:fx")
    check("only DeepL: DeepL", tr.provider() == "deepl")
    cfg_set(llm_api_key=KEY, llm_model="test-model")
    check("both: the chat model (and no DeepL usage is asked for)", tr.provider() == "llm" and tr.usage() is None)
    cfg_set(translate_provider="deepl")
    check("both, DeepL chosen: DeepL", tr.provider() == "deepl")
    cfg_set(translate_provider="llm", llm_api_key="")
    check("the chat model chosen without a key: nothing", tr.provider() is None)
    cfg_set(llm_api_key=KEY, translate_provider="auto", llm_max_tokens=4096, llm_model="", deepl_api_key="")
    e = err_of(lambda: tr.translate(["Hello."], "ZH-HANS"))
    check("key but no model name, no DeepL: says where to set it up", e is not None and "设置" in e, e)
    cfg_set(llm_base_url="", llm_model="test-model")
    e = err_of(lambda: tr.translate(["Hello."], "ZH-HANS"))
    check("the chat model without its address: a message", e is not None and "填完整" in e, e)
    cfg_set(llm_base_url=base, llm_model="test-model")
    take()
    zhipu = next(p for p in tr.PROVIDERS if p["id"] == "zhipu")
    cfg_set(llm_base_url=zhipu["base_url"], llm_model=zhipu["model"], llm_max_tokens=0, llm_workers=0)
    got = tr._llm()   # no request: only what would be sent, and how
    check("a known service brings its own output limit, one request at a time for its free model, and thinking switched off",
          got[0] == zhipu["base_url"] and got[2] == KEY and got[3:] == (1, {"thinking": {"type": "disabled"}}, 4096), got[3:])
    cfg_set(llm_base_url=base, llm_model="test-model")
    check("a service of the user's own: four at a time, nothing extra, no output limit", tr._llm()[3:] == (tr.WORKERS, {}, 0), tr._llm()[3:])
    cfg_set(llm_extra={"thinking": {"type": "disabled"}})
    tr.translate(["Extra goes with the request."], "ZH-HANS")
    check("what the settings add to every request is sent", take()[0]["thinking"] == {"type": "disabled"})
    cfg_set(llm_extra={}, llm_max_tokens=4096)

    # ---- plain sentences
    two = ["Hello world.", "A second sentence, with 12.3% more."]
    got = tr.translate(two, "ZH-HANS")
    reqs = take()
    check("sentences translated, in order", got == ["译" + t for t in two], got)
    check("one request for a few sentences, with model and output limit", len(reqs) == 1 and reqs[0]["model"] == "test-model" and reqs[0]["max_tokens"] == 4096, reqs)
    check("the prompt names the languages and asks for a JSON array",
          "into Simplified Chinese" in reqs[0]["system"] and "from English" in reqs[0]["system"] and "JSON array" in reqs[0]["system"])
    tr.translate(two, "ZH-HANS")
    check("cached: the same sentences are not sent again", take() == [])
    tr.translate(["Detect my source."], "ZH-HANS", source=None)   # the cache is per language: another string
    tr.translate(["Detect my source."], "JA", source=None)
    last = take()
    check("another language, source to be detected: the prompt follows",
          len(last) == 2 and "into Simplified Chinese" in last[0]["system"] and "from English" not in last[0]["system"]
          and "into Japanese" in last[1]["system"], [r["system"][:90] for r in last])

    # ---- grouping
    tr.translate([f"Paragraph {k} " + "word " * 130 for k in range(30)], "ZH-HANS")   # 30 strings of ~700 characters
    reqs = take()
    check("long input goes in small groups", len(reqs) == 8 and all(r["chars"] <= tr.CHUNK_CHARS and r["n"] <= tr.CHUNK_TEXTS for r in reqs),
          (len(reqs), sorted({r["n"] for r in reqs}), max(r["chars"] for r in reqs)))
    check("and nothing is lost on the way", tr.translate([f"Paragraph {k} " + "word " * 130 for k in range(30)], "ZH-HANS")[29].startswith("译Paragraph 29"))
    with LOCK:
        parallel = STATE["max_live"]
    check("several requests are in flight at once by default", parallel >= 2, parallel)
    cfg_set(llm_workers=1)
    flag("max_live", 0)
    tr.translate([f"Alone {k} " + "word " * 130 for k in range(30)], "ZH-HANS")
    reqs = take()
    check("one request at a time when the service allows that little (llm_workers = 1)", STATE["max_live"] == 1 and len(reqs) == 8, (STATE["max_live"], len(reqs)))
    check("empty strings stay empty", tr.translate(["", "   "], "ZH-HANS") == ["", "   "])

    # ---- formula marks (the reader sends paragraphs with <x i="N"/> where a formula or citation was)
    para = 'We minimise <b>L</b> over <x i="0"/> &amp; report <x i="1"/> as well.'
    flag("loose")
    got = tr.translate([para], "ZH-HANS", xml=True)
    flag("loose", False)
    reqs = take()
    check("marks come back, in the exact form the reader expects even when the model writes them loosely", got == ["译" + para], got)
    check("the prompt explains the markup", '<x i="N"/>' in reqs[0]["system"] and "&amp;" in reqs[0]["system"])
    flag("fence")
    got = tr.translate(["Fenced answer."], "ZH-HANS")
    check("an answer inside a code fence is read", got == ["译Fenced answer."], got)
    flag("drop")
    got = tr.translate(["One string too few", "comes back"], "ZH-HANS")
    check("a string missing from an answer: every string is asked for on its own", got == ["译One string too few", "译comes back"], got)
    flag("mangle", 2)
    broken = 'A formula <x i="1"/> the model loses'
    got = tr.translate([broken], "ZH-HANS", xml=True)
    take()
    check("a lost formula mark: tried once more, then the original is kept", got == [broken], got)
    tr.translate([broken], "ZH-HANS", xml=True)
    check("the original is not cached as a translation: it is asked again", len(take()) == 1)

    # ---- the service refuses
    real_sleep, tr.time.sleep = tr.time.sleep, lambda s: None
    try:
        flag("status", [500, 500])
        got = tr.translate(["Back off and retry."], "ZH-HANS")
        check("a service that fails twice and then answers", got == ["译Back off and retry."], got)
        busy = (429, "1305", "该模型当前访问量过大，请您稍后再试")   # Zhipu's free model on a busy day
        flag("status", [busy] * tr.BUSY_TRIES)
        e = err_of(lambda: tr.translate(["Always busy."], "ZH-HANS"))
        flag("status", [])
        check("a model that stays crowded: said so, and said that no money is missing", e is not None and "用的人太多" in e and "不必付费" in e and "429" in e, e)
        flag("status", [busy, busy, (500, "1300", "系统异常")])
        got = tr.translate(["Busy twice, one hiccup, then an answer."], "ZH-HANS")
        check("crowded twice, one hiccup, then an answer: asked again each time", got == ["译Busy twice, one hiccup, then an answer."], got)
        for item, word in (((429, "1113", "您的账户已欠费，请充值后重试。"), "充值"),
                           ((429, "", "You exceeded your current quota, please check your plan and billing details."), "付费"),
                           ((403, "1211", "实名认证错误，请先完成实名认证"), "实名"),
                           ((401, "1000", "Invalid API key"), "key"),
                           ((404, "1201", "模型不存在"), "模型名")):
            flag("status", [item] * tr.BUSY_TRIES)
            e = err_of(lambda i=item: tr.translate([f"Refused {i[0]} {i[1]}."], "ZH-HANS"))
            with LOCK:
                left = len(STATE["status"])
            flag("status", [])
            check(f"HTTP {item[0]} {item[1] or ''}: explained in so many words, and not asked again", e is not None and word in e and str(item[0]) in e and left == tr.BUSY_TRIES - 1, e)
        flag("status", [(429, "", "Rate limit reached for requests")] * tr.BUSY_TRIES)
        e = err_of(lambda: tr.translate(["Generic limit."], "ZH-HANS"))
        flag("status", [])
        check("a limit without a reason given: retried, then called a limit", e is not None and "限流" in e and "429" in e, e)
        cfg_set(llm_api_key="wrong-key")
        e = err_of(lambda: tr.translate(["Wrong key."], "ZH-HANS"))
        check("a wrong key is recognised", e is not None and "401" in e, e)
        cfg_set(llm_api_key=KEY, llm_base_url=base.replace("/v1", "/nope"))
        e = err_of(lambda: tr.translate(["Wrong path."], "ZH-HANS"))
        check("a wrong address is recognised", e is not None and "404" in e, e)
        cfg_set(llm_base_url="http://127.0.0.1:9/nothing", deepl_api_key="")
        e = err_of(lambda: tr.translate(["Nothing there."], "ZH-HANS"))
        check("nothing listening: said in so many words", e is not None and "连不上" in e, e)
        cfg_set(llm_base_url=base)
    finally:
        tr.time.sleep = real_sleep

    # ---- the settings API
    from fastapi.testclient import TestClient
    from paperscroll.main import app
    cli = TestClient(app)                               # no lifespan: nothing syncs, no model is downloaded
    r = cli.get("/api/translate/info").json()
    check("the settings page gets what it shows", r["provider"] == "llm" and r["want"] == "auto" and r["llm"]["model"] == "test-model"
          and r["llm"]["key"].endswith("3456") and r["llm"]["base_url"] == base and r["llm"]["workers"] == 1
          and len(r["providers"]) >= 4 and {p["workers"] for p in r["providers"]} == {1, 4},
          {k: r[k] for k in ("provider", "want", "llm")})
    check("…and the key itself stays on this computer", KEY not in json.dumps(r))
    r = cli.post("/api/translate", json={"texts": ["Selected text."]}).json()
    check("POST /api/translate translates", r == {"lang": "ZH-HANS", "texts": ["译Selected text."]}, r)
    check("an unknown service is refused", cli.put("/api/config", json={"translate_provider": "nope"}).status_code == 400)
    cfg_set(deepl_api_key="deepl-key:fx")
    cli.put("/api/config", json={"translate_provider": "deepl", "llm_api_key": "", "llm_model": "another-model", "llm_max_tokens": 999999, "llm_workers": 99})
    c = config.load()
    check("a blank key keeps the saved one; the output limit and the parallelism are capped",
          c["llm_api_key"] == KEY and c["llm_model"] == "another-model" and c["llm_max_tokens"] == 65536 and c["llm_workers"] == 16
          and c["translate_provider"] == "deepl" and tr.provider() == "deepl", {k: c[k] for k in ("llm_api_key", "llm_model", "llm_max_tokens", "llm_workers")})
    cli.put("/api/config", json={"translate_provider": "auto", "llm_max_tokens": 0, "deepl_api_key": ""})
    take()
    r = cli.post("/api/translate", json={"texts": ["No limit now."]}).json()
    check("DeepL removed: the chat model, with the output limit left to the service",
          tr.provider() == "llm" and take()[0]["max_tokens"] is None and r["texts"] == ["译No limit now."], r)
    k = cli.get("/api/status").json()["keys"]["llm"]
    check("the status shows the chat model's key the way it shows the others", bool(k) and k.endswith("3456"), k)
    srv.shutdown()
    print("ALL PASS" if ok else "SOME FAILED")
    sys.exit(0 if ok else 1)


def serve(port: int = 8799) -> None:
    """Keep the stand-in chat API running, to look at the translation in a browser: base URL
    http://127.0.0.1:<port>/v1 with the key test-key-123456; every string comes back with 译 in front of it."""
    print(f"stand-in chat API on http://127.0.0.1:{port}/v1 (key {KEY})", flush=True)
    ThreadingHTTPServer(("127.0.0.1", port), Fake).serve_forever()


if __name__ == "__main__":
    if "--serve" in sys.argv:
        serve(int(sys.argv[-1]) if sys.argv[-1].isdigit() else 8799)
    else:
        main()
