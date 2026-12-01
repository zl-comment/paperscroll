<p align="center">
  <img src="docs/images/logo.png" width="96" alt="PaperScroll logo">
</p>

<h1 align="center">PaperScroll</h1>

<p align="center">
  <b>Scroll arXiv and top conferences like short videos — a private, self-hosted paper feed for your phone.</b><br>
  One paper per screen · the problem, method and result at a glance · recommendations that learn from you.
</p>

<p align="center">
  Inspired by <a href="https://paperdance.org">PaperDance</a> · <a href="README.zh-CN.md">中文说明</a> ·
  <a href="docs/desktop.md">Desktop app</a> ·
  <a href="docs/server.md">Server setup</a> ·
  <a href="docs/android.md">Android app</a> ·
  <a href="docs/ios.md">iPhone / iPad</a> ·
  <a href="docs/how-it-works.md">How it works</a> ·
  <a href="docs/faq.md">FAQ</a>
</p>

https://github.com/user-attachments/assets/83b980bd-9705-48e1-a686-40216ee145d5

<p align="center"><sub>▶ One-minute introduction (English voice-over, Chinese subtitles)</sub></p>

<p align="center">
  <img src="docs/images/feed.jpg" width="820" alt="Three PaperScroll cards on a phone">
</p>

> **Status: actively maintained.** New features and fixes land regularly; see [CHANGELOG.md](CHANGELOG.md).
> Questions, bugs or ideas: open an issue or write to **kyyang26@m.fudan.edu.cn**.

---

## Why

PaperScroll is **inspired by [PaperDance](https://paperdance.org)** (纸上跳舞), which showed how pleasant it is to
browse new papers as a swipeable feed. We built PaperScroll as an open-source, self-hosted take on that idea:
it runs entirely on your own computer (desktop app for Windows, Linux and macOS), comes with an Android app and an iPhone/iPad home-screen app, and adds a few things of its own
(problem / method / result at a glance, venue levels, local recommendations that learn from you).


Keeping up with arXiv means skimming hundreds of new titles a day. PaperScroll turns that into a feed you
can swipe through on the bus: every card shows the key figure and the three sentences of the abstract that
state the **problem**, the **method** and the **result**, so you can decide in a few seconds whether a paper
deserves a closer read. Your likes, saves and skips quietly steer what comes next.

Everything runs on a computer you own. There is no account and no cloud service, and the recommendations need no
LLM: papers come straight from arXiv and OpenReview, embeddings are computed locally on the CPU, and the phone
talks to your computer over your Wi-Fi at home and over [Tailscale](https://tailscale.com) (a private network
between your own devices) elsewhere.

## Features

**Reading**
- One paper per screen; swipe (or mouse wheel / ↑↓ on a computer); pull down or tap ↻ for a fresh batch.
- *At a glance*: the problem / method / result sentences picked out of the abstract (verbatim, never invented),
  with numbers such as `+12.3%` or `2.5×` highlighted.
- Every paper has a picture: the key figure from the official arXiv HTML version, or the first page of the PDF when
  there is none; tap for a full-screen, zoomable view.
- Method name and paper type (benchmark, dataset, survey, real-robot, theory) as a kicker above the title.
- Venue stamp with its level, e.g. **CVPR 2026 · CCF-A · CORE A\***, from the CCF list and the CORE ranking
  (computer science only).
- Citation counts and published venues from [OpenAlex](https://openalex.org) (optionally Semantic Scholar).
- Links to code and project pages found in the abstract; page and figure counts from the arXiv comment.
- *Close reading*: the full abstract with each sentence coloured by its role, plus PDF / HTML / arXiv links.
- *Sources*: arXiv, plus bioRxiv / medRxiv preprints by subject, 98 leading journals across fields (via OpenAlex) and
  conferences from OpenReview (*会议*: follow a conference and swipe its accepted papers).
- *Full text* (读全文): the whole paper inside the app, set like the rest of it: sections with a table of contents,
  formulas (KaTeX), figures and tables, citations and footnotes that open in place; tap a paragraph to translate it.
  Built from arXiv's HTML version of the LaTeX source; papers without one open as PDF pages in the app.
- On-demand translation: tap 译 on a card for the whole abstract, tap a paragraph in the full text for that
  paragraph, or select text to translate just that (see *Translation* below).
- Paper and night themes, font size, and three densities: 精简 (method only, larger figure), 标准, 详读 (text
  complete, every author).
- On a computer each paper is a two-column spread that fills the screen; phones and tablets in portrait get cards.
- The interface is in Simplified Chinese (papers stay in English); an English UI is on the roadmap.

**Recommending**
- First run: pick your field (16 presets — AI, robotics, mathematics, physics, statistics, biology, economics, …),
  then tap suggested topics, write one English sentence, or leave it empty.
- Ranking by semantic similarity (multilingual MiniLM embeddings), keyword match (SQLite FTS5 / BM25),
  freshness and venue quality.
- Learns from likes, saves, notes, opening figures, close reading and links (more like these) and from
  "not interested" and instant swipes (fewer). **Dwell time is not used** — a screen left on while you are away is
  not interest. Several interests are tracked separately. Settings → 重置推荐系统 starts over.
- Four knobs: recency, topical strictness, quality (accepted / highly cited) and novelty; occasional
  *adjacent-field* cards keep you out of a bubble.
- Every card says why it was picked ("top 1% match · mentions *diffusion policy*").

**Conferences (OpenReview)**
- Follow conferences in Settings (ICLR, NeurIPS and ICML 2024–2026 are preset; any other by its venue id). Needs an
  OpenReview account: anonymous access is stopped by OpenReview's human-verification page.
- *会议* in the feed's header lists them; pick one and swipe its accepted papers a screen at a time, ordered by
  similarity to your topic, by the reviewers' mean score or newest. What you saw counts as seen; 重刷这一届 starts over.
- Cards carry the conference stamp, the presentation (Oral / Spotlight / Poster), the reviewers' mean score and the
  link to the OpenReview forum; the picture is the PDF's first page. A paper already in the library from arXiv is
  never shown twice: its arXiv card only gains the conference and the reviews.
- What can be pulled is what a conference publishes on OpenReview: ICLR, NeurIPS, ICML and CVPR do, several thousand
  papers each (ICLR 2026 ≈ 5,350, NeurIPS 2026 ≈ 7,900, ICML 2026 ≈ 6,300, CVPR 2026 ≈ 5,000). AAAI and the like
  publish nothing there; the status in Settings says so when you follow one.

**Translation**
- Any chat model with an OpenAI-compatible API, or DeepL. 智谱, DeepSeek, 豆包 and OpenAI are a choice in Settings;
  switching is a choice and a key.
- Recommended: Zhipu's `glm-4.7-flash` is free but crowded at busy hours (a sentence can take a dozen seconds; it is
  retried for you). Zhipu's `glm-5.3-flash` (pay per use, a resource pack covers it) measured at about 5 s a card and
  18 s for forty paragraphs of a section, about 445 tokens a card.
- Formulas, citations and footnotes stay as they are in the translation; results are cached, a paper is translated
  once.
- Zhipu takes the platform's standard API key. A GLM Coding Plan key is limited to coding tools by its terms and
  cannot be used here.

**Keeping**
- Library of liked / saved / noted / hidden papers with margin notes.
- Export to BibTeX, Markdown, CSV or JSON.
- Daily sync of the arXiv categories you choose (all 155, listed with Chinese and English names, select / clear by
  field), keeping a rolling window (90 days by default; liked, saved and noted papers are never pruned).

**Running**
- Desktop app for Windows, Linux and macOS: no Python needed, its own window, tray icon, starts at login,
  updates itself in place (the library is kept).
- Phones: Android app (pair by QR code); iPhone / iPad via Safari → *Add to Home Screen*, no App Store needed.
  Both load the interface from your computer, so UI updates need no reinstall.
- Same Wi-Fi: just works. Away from home: Tailscale, set up step by step in Settings. Only paired devices get in.
- About 0.6 GB for ~50k papers, near-zero CPU when idle.

<p align="center">
  <img src="docs/images/desktop.png" width="820" alt="PaperScroll on a computer: figure and the rest of the abstract on the left, problem / method / result on the right">
</p>

## Architecture

```
 ┌───────────── your computer ─────────────┐          ┌──── your phone ────┐
 │ arXiv API ──► ingest ──► SQLite + FTS5   │          │                    │
 │ arXiv HTML ─► key figure, affiliations   │  private │  PaperScroll APK   │
 │ OpenReview ─► accepted papers, ratings   │          │                    │
 │ OpenAlex ───► citations, venue           │◄────────►│  (Capacitor shell) │
 │ fastembed ──► local embeddings (CPU)     │ network  │   or any browser   │
 │ FastAPI ────► /api/feed, /api/... + web/ │ Tailscale│                    │
 └──────────────────────────────────────────┘          └────────────────────┘
```

| Path | What |
|---|---|
| `server/` | Python backend: ingest, enrichment, ranking, HTTP API ([details](docs/how-it-works.md)) |
| `web/` | The interface — plain HTML/CSS/JS, no build step, served by the backend |
| `desktop/` | Desktop app (tray, own window, updates), PyInstaller spec, Windows installer, Linux / macOS build |
| `app/` | Android shell (Capacitor 7) and build scripts |
| data folder | Database, figure cache, model, `config.json`, logs: `%APPDATA%\PaperScroll`, `~/Library/Application Support/PaperScroll`, `~/.local/share/paperscroll` (desktop app) or `data/` (running `server/run.py`) |
| `docs/` | Guides |

## Quick start

### 1. Computer: install PaperScroll

Download the package for your system from [Releases](https://github.com/yanggoumao2/paperscroll/releases/latest):

| System | File | Install |
|---|---|---|
| Windows 10 / 11 | `PaperScroll-Setup-<version>.exe` | Run it; no administrator rights. SmartScreen may warn (the installer is not code-signed): *More info → Run anyway*. When Windows asks whether PaperScroll may use the network, click **Allow** |
| Linux (x86_64) | `PaperScroll-<version>-linux-x86_64.tar.gz` | Unpack and run `./install.sh` (installs for your user, adds a menu entry) |
| macOS (Apple silicon) | `PaperScroll-<version>-macos.zip` | Unzip, drag PaperScroll to Applications; the first time right-click → *Open* (not notarised) |

> Linux and macOS packages are available from v0.3.1 on, built and start-tested by GitHub Actions; the macOS window
> and tray have not been tried on a real Mac yet — please report problems.

Pick your field and topic, and PaperScroll downloads papers and the embedding model (~120 MB) in the background
(the first library takes 10–30 minutes; you can use it meanwhile). It then stays in the tray, starts at login and
syncs daily. Closing the window does not quit it; reopen it from the tray icon.

### 2. Phone: scan to pair

On the computer: tray icon → *连接手机…* (or *Settings → 手机连接*) shows two QR codes and a 6-digit code.
*同一 Wi-Fi* is for a home network; *Tailscale* is for campus and office Wi-Fi (which often keep devices apart, so
the first code does not open there) and for being away — switch Tailscale on on the phone before scanning it. The
Android app takes either: it picks whichever address answers.

**Android**
1. Scan the QR code with the camera or a browser.
2. Without the app, the page offers the APK (Android 6.0+); install it, come back and tap *用 App 打开*.
3. Or open the app and scan from there, or pick your computer under *同一个 Wi-Fi 下的电脑* and type the code.

**iPhone / iPad** (no App Store version; *Add to Home Screen* gives the same full-screen app)
1. Scan the QR code with the Camera app and open the link in **Safari** (from WeChat: *Open in Safari* first).
2. Tap *开始使用* — the device is paired.
3. Safari → *Share* → *Add to Home Screen* → *Add*; from now on open PaperScroll from its icon.

Details: [docs/android.md](docs/android.md), [docs/ios.md](docs/ios.md).

### 3. Away from home (optional)

Not needed on the same Wi-Fi. To read in the lab or on the train, open *Settings → 手机连接 → 在外面也能用* on the
computer and follow the buttons: install [Tailscale](https://tailscale.com) → sign in → turn on access; install
Tailscale on the phone too (App Store / Google Play / official APK), sign in with the same account and scan the
QR code again. The phone then uses whichever address answers. Tailscale is free, encrypts the traffic between your
own devices and needs no public IP. Details: [docs/desktop.md](docs/desktop.md).

### 4. Updates

Tray menu or *Settings → 关于与更新*: the Windows app downloads, verifies and installs the new version and reopens;
the library, likes, notes and settings are kept, nothing is rebuilt. Phones get the new interface automatically.

<details>
<summary>Run from source (developers, macOS, Linux)</summary>

You need Python 3.11–3.12 and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/yanggoumao2/paperscroll.git
cd paperscroll/server
uv sync                      # creates server/.venv with the dependencies
uv run python run.py         # prints the address with your access token: http://127.0.0.1:8765/?t=…
```

Open the printed address. Background service: [docs/server.md](docs/server.md#run-it-in-the-background).
Tray app from source: `python desktop/paperscroll_desktop.py` ([docs/desktop.md](docs/desktop.md)).
Phones: [docs/android.md](docs/android.md), [docs/ios.md](docs/ios.md).
</details>

If huggingface.co is unreachable (e.g. mainland China), the model is downloaded from hf-mirror.com automatically.
Translation through the Chinese services (智谱, DeepSeek, 豆包) needs no proxy.

## Configuration

Most settings live in the app (*Settings*): research topic and keywords, the four ranking knobs, theme,
font size, density, arXiv categories, retention window, the OpenReview account and its conferences, the
translation service, API keys (shown by their last 4 characters once saved, with today's OpenAlex usage) and
resetting the recommender. They are stored in `data/config.json` and the
database. See [docs/configuration.md](docs/configuration.md) for every option, including environment variables.

All of these are optional; without them you only miss the feature they stand for:
- **OpenAlex** (citations, venues) — <https://openalex.org/settings/api>. Without a key PaperScroll uses
  the small anonymous daily budget and backfills over a few days.
- **Semantic Scholar** (TL;DR summaries) — <https://www.semanticscholar.org/product/api>.
- **OpenReview account** (conferences) — sign up at <https://openreview.net>, free. Anonymous access is stopped by
  OpenReview's human-verification page, so the account is required.
- **Translation** — a **standard** API key from Zhipu's open platform
  (<https://bigmodel.cn/usercenter/proj-mgmt/apikeys>; `glm-4.7-flash` is free, `glm-5.3-flash` is pay per use and a
  resource pack covers it), or DeepL (<https://www.deepl.com/pro-api>, 500,000 characters a month free). Without a
  key there is no translation; everything else works.

## Privacy and security

- Your topic, interactions and notes never leave your computer. Outgoing requests go only to arXiv,
  OpenAlex, Semantic Scholar (if a key is set), bioRxiv / medRxiv, Europe PMC, OpenReview (while conferences are
  followed: the account's login and the conferences' ids) and, for what you ask to translate, DeepL or the chat
  model's service; apart from that login and that text they contain paper identifiers only. The OpenReview email and
  password are kept in `data/config.json` on this computer.
- Only devices **paired** with the computer can use it (QR code, or a 6-digit code valid for 10 minutes and
  5 attempts). The server listens on the local network so phones on the same Wi-Fi can connect; never forward the
  port to the internet — use Tailscale away from home. See [docs/server.md](docs/server.md#security).

## Roadmap

- [ ] English interface (i18n)
- [x] PDF first page for papers without a usable figure
- [ ] Optional on-device or local-LLM one-line summaries
- [x] Release-signed APK in GitHub Releases; iPhone/iPad as a Home Screen web app
- [x] Windows desktop installer with QR pairing for phones
- [x] macOS / Linux packages (CI builds)
- [x] Step-by-step Tailscale set-up, in-app updates
- [x] Journal papers (OpenAlex), conferences from OpenReview
- [ ] Native iOS shell (needs a Mac and an Apple developer account — contributions welcome)
- [x] bioRxiv / medRxiv preprints; following conferences
- [ ] Other preprint servers; author follow lists

Suggestions are welcome — open an issue, or pick an item and send a pull request.

## Contributing

PaperScroll is open to everyone: bug fixes, better designs, new paper sources, docs.
Have a better approach? Open an issue to discuss it, then fork the repository and send a pull request —
every merged pull request makes you a contributor. See [CONTRIBUTING.md](CONTRIBUTING.md) for the workflow and
how to make sure you are credited. For anything else, contact **Kunyu Yang** at **kyyang26@m.fudan.edu.cn**.

<a href="https://github.com/yanggoumao2/paperscroll/graphs/contributors">
  <img src="https://contrib.rocks/image?repo=yanggoumao2/paperscroll" alt="Contributors">
</a>

## Acknowledgements

Inspired by [PaperDance](https://paperdance.org); PaperScroll is an independent project and not affiliated with it.
Data from [arXiv](https://arxiv.org) (thank you to arXiv for use of its open access interoperability),
[OpenAlex](https://openalex.org) and [Semantic Scholar](https://www.semanticscholar.org).
Venue levels from the [CCF recommended list](https://www.ccf.org.cn/) via
[CCFrank4dblp](https://github.com/WenyanLiu/CCFrank4dblp) and the [CORE rankings](https://portal.core.edu.au/conf-ranks/).
Third-party components are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## License

[MIT](LICENSE) © 2026 Kunyu Yang. Paper metadata, abstracts and figures belong to their authors and are shown
under arXiv's terms; PaperScroll only caches them locally for personal reading.
