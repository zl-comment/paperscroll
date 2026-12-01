# Changelog

PaperScroll is actively maintained; this file lists user-visible changes. Dates are UTC+8.

## Unreleased

- Conferences from OpenReview (设置 → OpenReview 会议). Follow conferences — ICLR, NeurIPS and ICML 2024–2026 are
  preset, any other one is added by its venue id — and swipe one conference's accepted papers a screen at a time
  (*会议* in the feed's header): by similarity to your topic, by the reviewers' mean score or newest first; what was
  shown counts as seen, *重刷这一届* starts over. Cards carry the conference stamp, the presentation (Oral / Spotlight /
  Poster), the reviewers' mean score and the link to the OpenReview forum; the picture is the PDF's first page and the
  reader shows the PDF. A paper that is already in the library from arXiv is not shown twice: its arXiv card only gains
  the conference and the reviews. Papers that are not on arXiv are stored with an `openreview:` id and appear in the
  会议 feed only. Optional: also the public rejected and withdrawn submissions. Conference papers do not age out; they
  go when their conference is unfollowed. Needs an OpenReview account (anonymous requests are stopped by OpenReview's
  human-verification page); an account with two-step verification cannot log in unattended.
- Fix: once a journal, a bioRxiv / medRxiv subject or a conference was followed, the server started a sync at every
  launch (only the arXiv codes were compared with the synced ones).
- Conferences that show nothing (设置 → OpenReview 会议): a conference can exist on OpenReview and have no public
  paper there — AAAI 2027, whose submissions are not public, showed 0 on 1 December 2026. The status and the 会议
  sheet now say so instead of “0 篇”, a conference id that leads nowhere is told apart from one that merely has
  nothing public yet, such conferences are looked at again at every sync (the weekly rule is for lists that exist),
  and 检查账号和会议 reports how many papers each followed conference shows.
- Pairing (设置 → 手机连接): a second QR code, *Tailscale*, next to the Wi-Fi one. A camera opens only the address a
  pairing link starts with, and the fallback addresses inside the link are tried by the Android app alone, so iPhones
  on a Wi-Fi that keeps devices apart (campuses, offices) or away from home could never get past the first address.
  Scan it with Tailscale switched on on the phone. Also: the *Tailscale HTTPS* address is now listed only when
  `https://<name>` really answers (it used to appear whenever port 443 accepted a connection, which Tailscale does
  with nothing behind it).
- Translation no longer needs DeepL: a chat model on any OpenAI-compatible API translates instead (设置 → 翻译: pick
  智谱, DeepSeek, 豆包 or OpenAI, or type an address and a model). Zhipu's `glm-4.7-flash` is free and is the
  recommended choice; it takes the platform's standard API key, not a GLM Coding Plan key. Sentences go to the model
  in small groups as a JSON array and come back the same way; a formula mark the model loses is asked for again, and
  the original is kept (uncached) if it is lost again. DeepL still works and is used when it is the only key or is
  chosen. Requests to an address on this computer bypass the system proxy, so a local model (Ollama & co.) works.
  At most `llm_workers` requests go out at once (the default is 4; the 智谱 choice sets 1, since its free model is
  allowed few), and requests refused together do not retry together.
- Translation, continued. Today's chat models think before they answer by default, which for a translation only costs
  time and tokens (measured on the free glm-4.7-flash: 14 s and 699 output tokens for one sentence with thinking, 1.6 s
  and 16 without), so thinking is switched off for the services where it is on by default (智谱, DeepSeek). Strings go
  in groups of up to 3,000 characters. The free model refuses most requests on a busy day ("该模型当前访问量过大",
  HTTP 429): such an answer is retried up to eight times over about half a minute, and the reader is told the model
  is crowded, not that money is missing; a missing balance, a used-up quota or a missing real-name verification are
  told apart and not retried. The interface waits longer for a translation. A second 智谱 choice, `glm-5.3-flash`
  (pay per use, covered by a resource pack), is offered for when the free model is too crowded. That model always
  thinks: asking it not to is refused (error 1210), and it thinks at effort `max` unless told otherwise. The choice
  sets `reasoning_effort` to `low` — measured on 1 December 2026: a card in 4–6 s, forty paragraphs of the reader
  in 18 s, no request refused, about 540,000 tokens (input and output) per million characters.

## 0.5.1 — 2026-11-30

- Starting the app no longer shows an empty page: a start-up screen appears as soon as the page arrives and says
  what is happening; if the computer is slow it says why it may be, and after 15 s offers to reconnect. The feed
  shows its loading card at once, with the same kind of hints.
- Faster start, measured on a slow link (300 ms round trip, 1.5 Mbit/s, like a Tailscale relay): first thing on
  screen 2.3 s → 0.4 s; first paper 24.6 s → 7.9 s after an update and 13.7 s → 3.0 s on a normal start;
  814 KB → 255 KB transferred after an update, 14 KB on a normal start. How: the computer compresses pages,
  scripts and data (gzip); scripts and styles carry the UI version and are kept by the phone until the next
  update; the formula library loads only when a full text is opened; profile and first papers are asked for at
  the same time; choosing papers no longer scans every paper's categories (1.5 s per batch, up to 15 s after
  the computer starts); a batch waits at most 1.5 s for new pictures (they appear when ready).
- Figures: pinch with two fingers to zoom, drag with one finger, double tap to zoom in or back out, tap beside
  the figure to close (mouse wheel zooms on computers).

## 0.5.0 — 2026-11-30

- More sources besides arXiv: **bioRxiv** and **medRxiv** preprints by subject (official bioRxiv API), and the
  leading **journals** of each field — 98 of them, from Nature, Science, Cell, NEJM and The Lancet to TPAMI,
  Science Robotics, PRL, JACS, AER and Econometrica — from OpenAlex. Pick them in Settings → 论文库 → 选择类目与来源
  (bioRxiv / medRxiv subjects and journals grouped by field, searchable); the field presets include them. Journal
  papers whose arXiv version is already in the library are not added twice.
- Full text for them in the same reader: journal articles in PubMed Central through Europe PMC (the publisher's
  XML, with figures from the article's image package), open-access PDFs in the app, otherwise the paper's own page
  in the browser (bioRxiv / medRxiv do not let programs download their full text). Journal papers in PubMed
  Central get their first figure as the card picture.
- Titles and abstracts: TeX math is shown as readable text (15×, π₀, ℝᵈ, √n, x̂, …) instead of "15times";
  \cite, \href and similar commands are cleaned up.
- Full text: long inline formulas may break at operators, so far fewer paragraphs fall back to the browser's own
  justification; display formulas wider than the screen are set smaller (down to 65%) instead of being cut off.
- The full-text cache cleans itself: what was not opened for 60 days is removed (never for liked, saved or noted
  papers), and the cache stays under 1.5 GB.
- Cards without a picture keep their text in the middle of the page; a venue stamp keeps its own width.

## 0.4.0 — 2026-11-30

- Full text (读全文): the whole paper inside the app instead of a PDF in the browser. arXiv's HTML version
  (converted from the authors' LaTeX; about 5 in 6 papers) is rewritten on the computer into the app's own
  typography: sections with a table of contents, formulas with KaTeX (arXiv's MathML as fallback), figures that
  open full screen, scrollable tables, pseudocode, theorems, footnotes; citations and references to figures or
  equations open in a small card instead of jumping away. Tap a paragraph to translate it (formulas and
  citations stay as they are), or 译 next to a heading for the whole section; translations are cached. The
  reading position is kept per paper. Papers without an HTML version open as PDF pages inside the app (pdf.js),
  where selected text can be translated as everywhere else. Pages, images and PDFs are fetched by the computer
  and cached under `data/fulltext`, so the phone never needs to reach arXiv itself.
- The PDF button on a card opens the PDF inside the app.

## 0.3.5 — 2026-11-30

- Phones: close reading and the feed cards are justified again, without the big gaps between words. Line breaks
  are now chosen for the whole paragraph at once (as TeX does) instead of line by line, with hyphenation and a
  touch of letter spacing; at phone width the widest gap in a line is at most about twice a normal space in 95%
  of lines (before: four times).

## 0.3.4 — 2026-11-29

- Fix (crash): the desktop app could close by itself shortly after opening the feed. Papers without a figure get
  their PDF's first page rendered with PDFium, which is not thread-safe; several such cards at once crashed the
  whole app (Windows: `pdfium.dll`, 0xc0000409). Rendering now runs one at a time in a helper process, so even a
  broken PDF only loses that picture. Papers whose PDF cannot be rendered are remembered instead of being
  downloaded again on every view; the helper process exits by itself if the app is killed. (Introduced in 0.3.1.)

## 0.3.3 — 2026-11-29

- Fix: with a large library (tens of thousands of papers) the desktop app could quit at start with "server did not
  start", also right after an in-app update: loading the library took about as long as the app waited (15 s).
  The library now loads in the background (the server answers within a second, the first feed waits for it) and the
  app waits as long as the server is still starting.

## 0.3.2 — 2026-11-29

- Phones: English text is set ragged-right instead of justified (a narrow column left big, uneven gaps between
  words, most visible in close reading); tablets and computers keep the justified column. Close reading follows
  the font-size setting.

## 0.3.1 — 2026-11-29

- Desktop app has its own window (pywebview + the WebView2 component built into Windows) instead of an Edge app
  window: own taskbar icon, storage separate from the browser, closing the window keeps PaperScroll in the tray,
  starting it again brings the window back, exports open a Save dialog.
- Wide-screen layout (≥ 1024 px: desktop app, browser on a computer): sidebar instead of the bottom tab bar, each
  paper as a spread (headline across; figure with the rest of the abstract | problem / method / result, authors and
  links; very wide figures span the spread), actions on the right edge, reading drawer from the right, settings in
  two columns, keyboard shortcuts (↑/↓, L, S, N, Enter, P, X, R). Phones keep the old layout.
- Category picker: all 155 arXiv categories by field with Chinese and English names, searchable; chips show the
  Chinese name (`web/categories.js`).
- Not only for computer science: the first-run page asks for the research field (16 presets from AI to physics,
  biology, economics, earth science; multi-select) and syncs that field's arXiv categories; example topics follow
  the field. A fresh install waits for this choice before its first sync. The picker can add a whole field in one
  click and jump to any discipline. Fields that publish mostly outside arXiv (biology, chemistry, neuroscience) are
  flagged.
- Papers from categories you no longer follow are not recommended any more (they used to stay in the feed until
  they aged out); liked / saved / annotated ones are kept. Categories added during a sync are fetched right after it.
- Every card fills the page and has a picture: landscape figures span the spread and get the room the text
  does not need, the rest of the abstract goes under the figure or into the text column (whichever has room),
  short paragraphs spread over the column; papers without a usable figure show the first page of their PDF
  (pypdfium2, marked 论文首页).
- Reading options all do something: 详读 lets the figure give way so the text is complete (it was identical to
  标准), 精简 gives the figure more room, the font size is no longer undone by the page filling.
- Recommender: dwell time is no longer used (a screen left on while you are away looked like interest); quick
  swipes still count slightly against a paper. Settings → 重置推荐系统 forgets the learned history (likes, saves,
  notes stay).
- Topic suggestions from your categories (first run and Settings → 我的课题); an empty topic is written from the
  categories. Category picker: 全选 / 清空 per field and 全部清空.
- Settings show which API keys are saved (last 4 characters), today's OpenAlex usage and what OpenAlex reports;
  "检查 OpenAlex key 和额度" tests a key before saving.
- Desktop app updates itself: tray menu or Settings → 关于与更新 downloads the new installer from GitHub,
  checks size and SHA-256, installs silently and reopens; the library is kept.
- Away from home: Settings → 手机连接 → 在外面也能用 walks through Tailscale (install, sign in, forward, phone
  app, rescan) with buttons in the desktop window; a forwarding left over from an old PaperScroll is taken over.
- The pairing QR code used the address of a proxy's TUN adapter (Clash/Mihomo 198.18.x.x) or of a VM adapter
  that phones cannot reach; it now lists the real Wi-Fi / Ethernet addresses (Wi-Fi first, up to 3).
- Large screens get larger type (up to +7 px on 1920 px, on top of the font-size setting).
- Linux (x86_64, Qt WebEngine, tar.gz with install.sh) and macOS (Apple silicon, .app) packages, built and
  start-tested by GitHub Actions (`.github/workflows/desktop.yml`, `desktop/build.sh`). Without a tray (e.g. plain
  GNOME) closing the window quits instead of hiding.
- Checked on iPhone SE / Pro Max, small and large Android, iPad portrait / landscape, 1280 and 1920 px windows
  (`server/dev/device_matrix.py`).
- Settings → 手机连接 was hidden in the desktop app's window (it counted as an installed web app); it now shows on
  every computer and only hides on phones and tablets.

## 0.3.0 — 2026-11-28

- **Windows desktop app** (0.3.0, `desktop/`): one installer (`PaperScroll-Setup-<version>.exe`, per-user, no
  Python or admin rights) that runs the server in the background with a tray icon, opens the interface in its own
  window, starts at login, checks GitHub for new versions and keeps data in `%APPDATA%\PaperScroll`. Built with
  PyInstaller + Inno Setup (`desktop/build-windows.ps1`). Guide `docs/desktop.md`.
- **Pairing instead of open access**: every request needs an access token (`server/paperscroll/auth.py`). Devices
  pair by scanning the QR code in Settings → 手机连接 (`/pair` page: opens the Android app, or pairs Safari and keeps
  the token for Add to Home Screen) or with a 6-digit code (10 min, single use, 5 attempts). Settings can unpair all
  devices. `run.py --url` prints the link for the computer itself. **Existing browsers and phones must pair once.**
- The server now listens on the local network by default (new configs: `"host": "0.0.0.0"`), announces itself via
  mDNS (`_paperscroll._tcp`, new dependency `zeroconf`), and the desktop app sets up `tailscale serve` on 8766 when
  Tailscale is signed in (only if 8766 is not already forwarded elsewhere).
- Android app 0.3.0: setup page scans the QR code (jsQR), lists computers on the same Wi-Fi and pairs with the
  6-digit code, or takes an address; remembers all of the computer's addresses and uses the first that answers;
  `paperscroll://pair` deep link from the browser.
- Model download falls back to hf-mirror.com when huggingface.co is unreachable.

- One Android APK for everybody (0.2.0): nothing is built in; first launch shows a setup page that tests and
  remembers the address of your own server (`ServerConfigPlugin`, `paperscroll://set|reset|retry`), Settings →
  更换电脑 switches it, the offline page can change it too. Release signing via `PAPERSCROLL_KEYSTORE`.
- Settings → 手机连接 (desktop browser): the addresses this computer can be reached at (Tailscale, LAN) with a QR code.
- iPhone / iPad: Home Screen web app (apple-touch-icon, full-screen meta, safe areas), centred reading column on
  tablets and desktop browsers, clipboard fallback over plain HTTP. New guide `docs/ios.md`.

- On-demand translation through DeepL (free key is enough, set in Settings → 翻译): 译 on a card translates the
  title and the problem/method/result lines, 译 in close reading translates the abstract sentence by sentence
  (colours kept), and selecting any text offers to translate only the selection. Nothing is translated
  automatically; results are cached per language. 17 target languages.

- Recommender v2 (`server/paperscroll/recsys.py`): dwell time relative to your usual pace, figure / close-reading /
  link / share signals, multiple interests (weighted spherical k-means, item-to-item recall), recall channels for
  topic, session, liked authors and exploration, Thompson-sampling allocation between channels, online-learned
  weights for recency / citations / venue / keywords, near-duplicate filtering. `"recommender": "v1"` in
  `data/config.json` switches back. Settings page shows the learned interests.
- Events carry a client id; resent events are stored once (older versions could record the same view twice).
- `server/dev/rec_eval.py`: offline replay of your own history (read vs skipped, ROC-AUC, v1 vs v2).

- Contribution guide in English and Chinese (fork → pull request, how to get credited), pull request template,
  contributors gallery in the README.

## 0.1.0 — 2026-11-27

First public release.

- Swipeable one-paper-per-screen feed with pull-to-refresh, double-tap to like, reading counter.
- *At a glance*: problem / method / result sentences picked from the abstract by rules (no LLM), numbers highlighted,
  method name and paper type, code and project links, page/figure counts.
- Key figure from arXiv HTML, full-width with top crop for tall figures, full-screen viewer.
- Venue stamp with CCF and CORE levels; citations and published venue from OpenAlex; optional Semantic Scholar TL;DR.
- Ranking: multilingual MiniLM embeddings + BM25 + recency + quality, Rocchio feedback from likes/saves/notes/hides,
  four preference knobs, adjacent-field exploration cards, *why recommended* line.
- Library with notes; export to BibTeX, Markdown, CSV, JSON.
- Daily incremental arXiv sync of configurable categories with a rolling window.
- Paper and night themes, adjustable font size, justified text with TeX-pattern hyphenation.
- Android shell (Capacitor 7) that loads the UI from the server (UI updates without reinstalling), native splash,
  haptics, share sheet, offline page; ignores the system font scale.
- Windows scheduled-task installer, systemd unit, launchd example.
