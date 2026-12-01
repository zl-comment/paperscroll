# Configuration

## In the app (*设置 / Settings*)

| Section | Setting | Effect |
|---|---|---|
| 我的课题 (Topic) | one-sentence research description | the main query vector; write it in English |
| | keywords (comma-separated) | boost exact matches (BM25) and appear in *why recommended* |
| | 时间 (recency) | newest only · fresher first · don't care |
| | 主题贴合 (fit) | strict · balanced · broad (also controls how many adjacent-field cards appear) |
| | 成色 (quality) | everything · prefer accepted papers (CCF-A / CORE A* count more) · prefer highly cited · classics |
| | 新鲜感 (novelty) | stable · balanced · more surprises (adds randomness to the ranking) |
| 阅读 (Reading) | theme | follow system · paper · night |
| | density | minimal (method only) · standard · full |
| | font size | 14–21 px; the card re-flows to fit |
| 翻译 (Translation) | 译成 | the language cards, the close reading and selected text are translated into |
| | 用哪个 | 自动 · 大模型 · DeepL (自动 = the chat model when its key is set, else DeepL) |
| | 服务商 · 接口地址 · 模型 · API key | any chat model with an OpenAI-compatible API. 智谱 `glm-4.7-flash` (free; crowded at busy hours, so a translation can take a while), 智谱 `glm-5.3-flash` and DeepSeek / 豆包 / OpenAI (pay per use, a resource pack covers the 智谱 one) are a choice; anything else by address and model ([get a Zhipu key](https://bigmodel.cn/usercenter/proj-mgmt/apikeys), the standard API kind, not a Coding Plan key) |
| | DeepL API key | optional, the alternative to the chat model ([get one](https://www.deepl.com/pro-api)) |
| 论文库 (Library) | arXiv categories | any arXiv category code, e.g. `cs.RO`, `eess.SY`, `q-bio.NC`; new ones are backfilled |
| | retention window | 30 / 60 / 90 / 180 / 365 days; older papers are pruned unless liked, saved or noted (conference papers never age out) |
| | OpenAlex API key | faster citation/venue enrichment ([get one](https://openalex.org/settings/api)) |
| | Semantic Scholar API key | enables TL;DR summaries ([apply](https://www.semanticscholar.org/product/api)) |
| | 立即同步 / 重置已看 | sync now · forget which papers you have already seen |
| OpenReview 会议 | account (email, password) | OpenReview stops anonymous requests, so conferences need a login; an account with two-step verification cannot be used |
| | conferences | ICLR / NeurIPS / ICML 2024–2026 as toggles; any other conference by its venue id (`openreview.net/group?id=…`). They become codes `openreview.<code>` in `categories` |
| | 被拒稿件 | accepted papers only (default) · also the public rejected and withdrawn submissions |
| | 检查账号和会议 / 保存并同步 | log in with the saved account and look up the saved conferences · save and start a sync |
| 连接 (Connection) | server address | only in the Android app; switches to another PaperScroll server |

## `data/config.json`

Created on first start. Edit it while the server is stopped, or use the app for the settings above.

```json
{
  "categories": ["cs.AI", "cs.LG", "cs.CV", "cs.CL", "cs.RO", "cs.IR", "cs.SD", "eess.AS", "eess.IV"],
  "window_days": 90,
  "sync_times": ["12:35", "23:30"],
  "host": "0.0.0.0",
  "port": 8765,
  "access_token": "…created on first start…",
  "openalex_api_key": "",
  "s2_api_key": ""
}
```

| Key | Default | Notes |
|---|---|---|
| `categories` | 9 AI-related categories (the first-run page replaces them with your field's) | arXiv category codes; Settings → 论文库 has a picker with all of them |
| `window_days` | `90` | rolling window kept in the database |
| `sync_times` | `["12:35", "23:30"]` | local times for the incremental sync; arXiv publishes new papers once a day (~20:00 US Eastern) |
| `host` | `0.0.0.0` | all interfaces, so phones on the same Wi-Fi can pair; `127.0.0.1` = this computer (and `tailscale serve`) only. Configs created before 0.3.0 keep `127.0.0.1` |
| `port` | `8765` | the desktop app moves to the next free port if 8765 is taken |
| `access_token` | random | what pairing hands out; every request needs it ([Security](server.md#security)). Delete it (server stopped) or use *取消所有设备的配对* to unpair every device |
| `auto_tailscale` | `false` (`true` in the desktop app) | run `tailscale serve --bg --tcp=8766 tcp://127.0.0.1:<port>` on start when Tailscale is signed in and 8766 is free |
| `openalex_api_key` | empty | without a key: ≤400 requests/day on the shared anonymous budget (≈20k papers/day) |
| `deepl_api_key` | empty | DeepL, used for translation when it is the only key (or chosen) |
| `translate_provider` | `auto` | `auto`, `llm` or `deepl`: which of the two translates |
| `llm_base_url`, `llm_api_key`, `llm_model` | empty | a chat model on an OpenAI-compatible API, for translation (e.g. `https://open.bigmodel.cn/api/paas/v4` and `glm-4.7-flash`) |
| `llm_max_tokens` | `0` | output limit sent to the chat model; `0` = the service's own default |
| `llm_workers` | `0` | requests sent to the chat model at once (`0` = what the service allows by its choice: 1 for the free 智谱 model, else 4) |
| `llm_extra` | `{}` | sent with every request to the chat model (`{}` = the choice's own: thinking switched off for `glm-4.7-flash` and DeepSeek, whose models think by default; set to its lowest effort for `glm-5.3-flash`, which always thinks — at the highest effort unless told otherwise) |
| `s2_api_key` | empty | without a key Semantic Scholar is usually rate-limited and simply skipped |
| `openreview_email`, `openreview_password` | empty | the OpenReview account the conferences are read with (Settings → OpenReview 会议) |
| `openreview_all` | `false` | also store the public rejected / withdrawn submissions, not only the accepted papers |
| `openreview_venues` | `{}` | conferences added by venue id: code → `{"id", "name"}`; the presets (ICLR, NeurIPS, ICML) are built in |
| `categories` (conferences) | — | a followed conference is a code `openreview.<code>` in `categories`, like a journal is `journal.<id>` |

## Environment variables

| Variable | Effect |
|---|---|
| `PAPERSCROLL_DATA` | put `data/` somewhere else (e.g. a bigger disk) |
| `PAPERSCROLL_WEB` | serve the interface from another folder (the desktop build uses its bundled copy) |
| `PAPERSCROLL_AUTH=0` | switch the pairing check off — for local tests only |
| `HF_ENDPOINT` | Hugging Face mirror for the model download (set automatically to hf-mirror.com when huggingface.co is unreachable) |
| `HTTPS_PROXY` / `HTTP_PROXY` | proxy for arXiv / OpenAlex / model download (honoured by httpx and Hugging Face) |
| `PAPERSCROLL_SERVER` | default server address for `app/build-apk.*` |
| `PAPERSCROLL_OPENREVIEW_URL` | another OpenReview API address — for local tests against the stand-in in `server/dev/openreview_test.py` only |

## Files in `data/`

| Path | Content |
|---|---|
| `paperscroll.db` | SQLite database: papers, embeddings, full-text index, your interactions, notes, profile |
| `figs/` | cached key figures (JPEG, ≤1280 px) |
| `models/` | the embedding model |
| `config.json` | settings above, including API keys |
| `paperscroll.log`, `server-console.log` | logs (rotated at 2 MB) |

Back up `paperscroll.db` and `config.json` to keep your library; everything else can be re-downloaded.
