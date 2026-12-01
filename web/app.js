/* PaperScroll front end: one file, no build step. Runs in a browser (served by the PC) or inside the Android APK. */
(() => {
  "use strict";
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => [...el.querySelectorAll(s)];
  const Cap = window.Capacitor;
  const native = !!(Cap && Cap.isNativePlatform && Cap.isNativePlatform());
  const plug = (n) => (Cap && Cap.Plugins && Cap.Plugins[n]) || null;
  const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;
  // opened from the home screen (iPhone/iPad "Add to Home Screen", Android PWA install)
  const standalone = matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;

  // ---------------------------------------------------------------- storage helpers
  const ls = {
    get(k, d) { try { const v = localStorage.getItem("ps." + k); return v == null ? d : JSON.parse(v); } catch { return d; } },
    set(k, v) { try { localStorage.setItem("ps." + k, JSON.stringify(v)); } catch { /* storage unavailable */ } },
  };
  const DEFAULT_SERVER = "http://127.0.0.1:8765";   // only used by an APK that bundles the UI; normal builds load it from the server
  const bundled = location.hostname === "localhost";   // old APKs ship the UI inside; new ones load it from the PC
  // the generic Android app (any user's server, saved on the phone) marks its WebView; it is switched with paperscroll:// links
  const shell2 = /PaperScrollShell\/2/.test(navigator.userAgent);
  // a phone or tablet (the pairing QR code only makes sense on the computer itself)
  const phone = /Android|iPhone|iPad|iPod|Mobile/.test(navigator.userAgent) || (/Macintosh/.test(navigator.userAgent) && navigator.maxTouchPoints > 1);
  // wide screens (desktop app, browser on a computer): sidebar + two-column paper spread
  const wideMQ = matchMedia("(min-width: 1024px)");
  const server = () => (native && bundled ? ls.get("server", DEFAULT_SERVER) : "").replace(/\/$/, "");
  const abs = (p) => (p && p.startsWith("/") ? server() + p : p);

  async function api(path, opts = {}) {
    const ctl = new AbortController();
    const t = setTimeout(() => ctl.abort(), opts.timeout || 25000);
    try {
      const r = await fetch(server() + path, {
        method: opts.method || "GET",
        headers: opts.body ? { "Content-Type": "application/json" } : {},
        body: opts.body ? JSON.stringify(opts.body) : undefined,
        signal: ctl.signal,
      });
      if (!r.ok) {
        if (r.status === 401) showUnpaired();
        let d = ""; try { d = (await r.json()).detail || ""; } catch { /* not JSON */ }
        throw new Error(d || `HTTP ${r.status}`);
      }
      return opts.raw ? r : r.json();
    } finally { clearTimeout(t); }
  }

  // the computer's pairing was reset (or this is another computer): only re-pairing helps
  function showUnpaired() {
    if (showUnpaired.done) return; showUnpaired.done = true;
    location.replace("/locked.html");
  }

  function toast(msg, ms = 1800) {
    const el = $("#toast");
    el.textContent = msg; el.classList.remove("hidden");
    el.style.animation = "none"; void el.offsetWidth; el.style.animation = "";
    clearTimeout(toast._t); toast._t = setTimeout(() => el.classList.add("hidden"), ms);
  }
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  function haptic(kind = "LIGHT") {
    try { if (plug("Haptics")) plug("Haptics").impact({ style: kind }); else navigator.vibrate?.(12); } catch { /* no haptics */ }
  }

  // ---------------------------------------------------------------- theme + reading settings
  const reading = { density: ls.get("density", "std"), font: ls.get("font", 16), theme: ls.get("theme", "auto") };
  // Android WebView multiplies text by the system font scale (Huawei "large text"), which the card layout
  // cannot absorb. New APKs switch that off natively; for older ones, measure it and zoom the page back.
  (function undoTextZoom() {
    try {
      const p = document.createElement("span");
      p.style.cssText = "position:absolute;left:-999px;top:0;visibility:hidden;display:inline-block;font:100px/1 serif";
      p.textContent = "X"; document.body.appendChild(p);
      const z = p.getBoundingClientRect().height / 100; p.remove();
      if (z > 1.04 && z < 3) document.documentElement.style.zoom = (1 / z).toFixed(4);
    } catch { /* optional */ }
  })();
  function applyReading() {
    const root = document.documentElement;
    root.style.setProperty("--fs", reading.font + "px");
    root.dataset.density = reading.density;
    if (reading.theme === "auto") root.removeAttribute("data-theme"); else root.dataset.theme = reading.theme;
    const night = reading.theme === "night" || (reading.theme === "auto" && matchMedia("(prefers-color-scheme: dark)").matches);
    try {
      plug("StatusBar")?.setStyle({ style: night ? "DARK" : "LIGHT" });
      plug("StatusBar")?.setBackgroundColor({ color: night ? "#15130F" : "#F3EEE4" });
    } catch { /* optional */ }
    $$("#s-density button").forEach((b) => b.classList.toggle("on", b.dataset.v === reading.density));
    $$("#s-theme button").forEach((b) => b.classList.toggle("on", b.dataset.v === reading.theme));
    $("#s-font").value = reading.font;
    $("#s-font-v").textContent = reading.font + "px";
  }

  // ---------------------------------------------------------------- prefs UI
  const PREFS = [
    ["recency", "时间 · RECENCY", [["newest", "只看最新"], ["fresh", "偏新"], ["any", "不在乎新旧"]]],
    ["fit", "主题贴合 · FIT", [["strict", "严格"], ["balanced", "适中"], ["broad", "发散"]]],
    ["quality", "论文成色 · QUALITY", [["all", "都看"], ["accepted", "优先中稿"], ["cited", "优先高引"], ["classic", "经典回顾"]]],
    ["novelty", "新鲜感 · NOVELTY", [["stable", "稳定"], ["balanced", "适中"], ["surprise", "多点惊喜"]]],
  ];
  function renderPrefs(host, prefs) {
    host.innerHTML = PREFS.map(([k, name, opts]) => `
      <div class="pref"><span class="name">${name}</span>
        <div class="seg" data-pref="${k}">${opts.map(([v, l]) => `<button data-v="${v}" class="${prefs[k] === v ? "on" : ""}">${l}</button>`).join("")}</div>
      </div>`).join("");
    $$(".seg", host).forEach((seg) => seg.addEventListener("click", (e) => {
      const b = e.target.closest("button"); if (!b) return;
      $$("button", seg).forEach((x) => x.classList.toggle("on", x === b));
    }));
  }
  const readPrefs = (host) => Object.fromEntries($$(".seg[data-pref]", host).map((s) => [s.dataset.pref, ($("button.on", s) || {}).dataset?.v]));

  // ---------------------------------------------------------------- icons (stroked line set, drawn for this app)
  const IC = {
    like: '<svg viewBox="0 0 24 24"><path d="M12 20.3s-7.6-4.6-9.4-9.3C1.4 7.7 3.5 4.5 6.9 4.5c2.1 0 3.6 1.2 5.1 3 1.5-1.8 3-3 5.1-3 3.4 0 5.5 3.2 4.3 6.5-1.8 4.7-9.4 9.3-9.4 9.3z"/></svg>',
    save: '<svg viewBox="0 0 24 24"><path d="M6.5 3.5h11v17l-5.5-4-5.5 4z"/></svg>',
    note: '<svg viewBox="0 0 24 24"><path d="M15.5 4.5l4 4L9 19H5v-4z"/><path d="M13 7l4 4"/></svg>',
    hide: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="8.5"/><path d="M6 18L18 6"/></svg>',
    share: '<svg viewBox="0 0 24 24"><path d="M12 15V3.5M7.5 8L12 3.5 16.5 8"/><path d="M5 12.5V20h14v-7.5"/></svg>',
    read: '<svg viewBox="0 0 24 24"><path d="M3 5.5c3-1 6-.8 9 1 3-1.8 6-2 9-1V19c-3-1-6-.8-9 1-3-1.8-6-2-9-1z"/><path d="M12 6.5V20"/></svg>',
    pdf: '<svg viewBox="0 0 24 24"><path d="M6 3h8.5L19 7.5V21H6z"/><path d="M14 3v5h5M9 13h7M9 17h5"/></svg>',
    heart: '<svg viewBox="0 0 24 24"><path d="M12 21s-8.2-5-10.1-10.1C.6 7.3 2.9 3.8 6.6 3.8c2.3 0 3.9 1.3 5.4 3.2 1.5-1.9 3.1-3.2 5.4-3.2 3.7 0 6 3.5 4.7 7.1C20.2 16 12 21 12 21z"/></svg>',
  };

  // ---------------------------------------------------------------- today's reading counter
  const today = () => new Date().toISOString().slice(0, 10);
  const counter = ls.get("readcount", { d: today(), ids: [] });
  function renderCount(bump) {
    if (counter.d !== today()) { counter.d = today(); counter.ids = []; }
    const el = $("#read-count");
    $("b", el).textContent = counter.ids.length;
    if (bump && !reduceMotion) { el.classList.remove("bump"); void el.offsetWidth; el.classList.add("bump"); }
  }
  function countRead(id) {
    if (counter.d !== today()) { counter.d = today(); counter.ids = []; }
    if (counter.ids.includes(id)) return;
    counter.ids.push(id); ls.set("readcount", counter); renderCount(true);
  }

  // ---------------------------------------------------------------- feed
  const feedEl = $("#feed");
  const state = { cards: [], loading: false, offline: false, current: null, enterTs: 0, pin: null, serial: ls.get("serial", 0),
    venue: null, venueInfo: null, venueOrder: "rel" };   // 会议 mode: the conference being swiped, its figures, the order

  // numbers and SOTA claims are what the eye should land on
  // Soft hyphens from TeX patterns: justified English then breaks inside long words instead of
  // stretching the spaces (the phone's WebView cannot hyphenate on its own).
  let hyph = (s) => s;
  try { if (window.createHyphenator && window.hyphenationPatternsEnUs) hyph = window.createHyphenator(window.hyphenationPatternsEnUs, { hyphenChar: "\u00AD", minWordLength: 6 }); } catch { /* optional */ }
  const hi = (s) => esc(hyph(s || "")).replace(/(?:(?:&gt;|[+~≈])?\d+(?:\.\d+)?\s?(?:%|×|x\b|-fold|\s?pp\b|\s?(?:percentage )?points\b))|\bstate-of-the-art\b|\bSOTA\b/gi, (m) => `<b class="num">${m}</b>`);
  const pct = (t) => (t < 1 ? "&lt;1%" : Math.round(t) + "%");
  function whyHTML(c) {
    if (c.explore) return `<span class="w-ex">邻近领域</span>换换口味，离你常看的方向不远`;
    const w = c.why || {}, bits = [];
    if (w.reason === "interest" && w.label) bits.push(`你常看 <i>${esc(w.label)}</i>`);
    else if (w.reason === "session") bits.push(w.label ? `接着刚才的 <i>${esc(w.label)}</i>` : "接着你刚才在看的");
    else if (w.reason === "author" && w.label) bits.push(`你喜欢过 <i>${esc(w.label)}</i> 的论文`);
    else if (w.reason === "venue" && w.label) bits.push(`你正在刷 <i>${esc(w.label)}</i>`);
    if (w.top != null && (w.reason === "venue" || !bits.length)) bits.push(`相关度 前 ${pct(w.top)}`);
    if (w.hits && w.hits.length) bits.push(`提到 ${w.hits.map((h) => `<i>${esc(h)}</i>`).join("、")}`);
    return bits.length ? `<span class="w-lb">为何推荐</span>${bits.join(" · ")}` : "";
  }
  function tierText(c) {
    const t = c.tier || {}, b = [];
    if (t.ccf) b.push("CCF-" + esc(t.ccf));
    if (t.core) b.push("CORE " + esc(t.core));
    return b.join(" · ");
  }
  function factsHTML(c) {
    const g = c.glance || {}, f = [];
    for (const u of g.code || []) f.push(`<button class="fact link" data-u="${esc(u)}">代码 ↗</button>`);
    for (const u of g.project || []) f.push(`<button class="fact link" data-u="${esc(u)}">项目页 ↗</button>`);
    if (g.code_soon) f.push(`<span class="fact">代码待公开</span>`);
    if (g.pages) f.push(`<span class="fact">${g.pages} 页${g.figures ? ` · ${g.figures} 图` : ""}</span>`);
    if (c.citations) f.push(`<span class="fact">${c.citations} 引用</span>`);
    const or = c.or;   // what OpenReview adds to a conference paper
    if (or && or.url) f.push(`<button class="fact link" data-u="${esc(or.url)}">OpenReview ↗</button>`);
    if (or && or.rating != null) f.push(`<span class="fact">评审均分 ${(+or.rating).toFixed(1)}${or.n ? ` · ${or.n} 份` : ""}</span>`);
    if (or && or.status_zh) f.push(`<span class="fact">${esc(or.status_zh)}</span>`);
    return f.join("");
  }

  function cardHTML(c, idx) {
    const d = reading.density;
    const g = c.glance || {};
    const authors = d === "full" && c.authors.length > 2   // 详读: every author
      ? c.authors.map(esc).join(", ") + (c.n_authors > c.authors.length ? ` <i>等 ${c.n_authors} 人</i>` : "")
      : c.n_authors > 2
      ? `${esc(c.first_author)} <i>…</i> ${esc(c.last_author)} <i>· ${c.n_authors} 人</i>`
      : c.authors.map(esc).join(" <i>&amp;</i> ");
    const venue = c.venue || (c.accepted ? "Accepted" : "");
    const tier = tierText(c);
    const seal = venue ? `<div class="seal${c.fig ? "" : " inline"}">${esc(venue)}${tier ? `<small>${tier}</small>` : ""}</div>` : "";
    const pageTag = c.fig_page ? `<span class="page-tag">论文首页</span>` : "";
    let i = 0;
    const r = () => `data-r style="--i:${i++}"`;
    const plate = c.fig ? `
      <figure class="plate loading${c.fig_page ? " page" : ""}" ${r()}>
        ${seal}${pageTag}
        <div class="plate-frame" data-act="zoom"><img alt="Key figure" decoding="async" src="${esc(abs(c.fig))}"
          onload="this.classList.add('ok');this.closest('.plate').classList.remove('loading');window.psFit(this.closest('.card'))"
          onerror="const k=this.closest('.card'),p=this.closest('.plate'),s=p.querySelector('.seal');if(s){s.classList.add('inline');p.after(s)}p.remove();window.psFit(k)"></div>
      </figure>` : (seal ? `<div ${r()}>${seal}</div>` : "");
    const rows = [["问题", g.problem, "p"], ["方法", g.method, "m"], ["结果", g.result, "r"]]
      .filter(([, t, k]) => t && (d !== "min" || k === "m"));
    const glance = rows.length
      ? `<div class="glance" data-act="detail" ${r()}>${rows.map(([l, t, k]) => `<p class="g-row g-${k}" lang="en"><span class="rh">${l}</span>${hi(t)}</p>`).join("")}</div>`
      : `<p class="tldr" lang="en" data-act="detail" ${r()}>${hi(c.tldr)}</p>`;
    const used = new Set(Object.values(c.roles || {}));
    const rest = rows.length && d !== "min" ? (c.sents || []).filter((_, k) => !used.has(k)).join(" ") : "";
    const kinds = [c.or && c.or.type, ...(g.kinds || [])].filter(Boolean).map((k) => `<span class="kind">${esc(k)}</span>`).join("");   // Oral / Spotlight / Poster lead
    const why = whyHTML(c);
    const facts = factsHTML(c);
    const folio = `<div class="folio" ${r()}><span class="no">No.${String(idx).padStart(4, "0")}</span><span>${esc(c.primary)}</span>
          <span class="grow"></span><span>${esc(c.published)}</span><button class="tr-btn" data-act="translate" aria-label="翻译这篇">译</button></div>`;
    const head = `${g.name || kinds ? `<div class="kick" ${r()}>${g.name ? `<span class="name">${esc(g.name)}</span>` : ""}${kinds}</div>` : ""}
        <h2 lang="en" ${r()}>${esc(c.title)}</h2>
        ${why ? `<div class="why" ${r()}>${why}</div>` : ""}`;
    const restP = rest ? `<p class="rest" lang="en" data-act="detail"><span class="lbl">摘要其余</span>${hi(rest)}</p>` : "";
    const text = `${glance}
        ${restP}`;
    const meta = `<div class="meta" ${r()}>
          ${d !== "min" ? `<div class="byline">${authors}${c.affiliations.length ? `<span class="affs"> · ${c.affiliations.slice(0, d === "full" ? 4 : 2).map(esc).join(" · ")}</span>` : ""}</div>` : ""}
          ${facts ? `<div class="facts">${facts}</div>` : ""}
        </div>`;
    const tail = text + meta;
    const body = wideMQ.matches && c.fig   // wide: headline across; figure + rest of the abstract | problem/method/result + authors
      ? `<div class="card-body wide">${folio}<div class="headline">${head}</div><div class="spread"><div class="col-fig">${plate}${restP}</div><div class="col-text">${glance}${meta}</div></div></div>`
      : wideMQ.matches
        ? `<div class="card-body wide">${folio}<div class="spread nofig"><div class="col-text">${head}${plate}${tail}</div></div></div>`
        : `<div class="card-body${c.fig ? "" : " nofig"}">${folio}${head}${plate}${tail}</div>`;
    return `${body}
      <div class="actions">
        <button data-act="like" class="like ${c.liked ? "on" : ""}" aria-label="喜欢">${IC.like}<span>喜欢</span></button>
        <button data-act="save" class="save ${c.saved ? "on" : ""}" aria-label="收藏">${IC.save}<span>收藏</span></button>
        <button data-act="note" class="note ${c.note ? "on" : ""}" aria-label="笔记">${IC.note}<span>笔记</span></button>
        <button data-act="detail" aria-label="精读">${IC.read}<span>精读</span></button>
        <button data-act="pdf" aria-label="打开 PDF">${IC.pdf}<span>PDF</span></button>
        <button data-act="share" aria-label="分享">${IC.share}<span>分享</span></button>
        <button data-act="hide" aria-label="不感兴趣">${IC.hide}<span>不想看</span></button>
      </div>`;
  }

  function skeletonHTML(first) {
    return `<article class="card skeleton">
      <div class="folio"><span class="no">No.····</span><span class="grow"></span></div>
      ${first ? `<div class="sk-msg" role="status"><span class="sk-t">正在从电脑取今天的论文…</span><span class="sk-help"></span>
        <button class="btn ghost small hidden" id="sk-retry">再试一次</button></div>` : ""}
      <div class="sk" style="height:34%;margin-top:4px"></div>
      <div class="sk" style="height:30px;width:92%"></div><div class="sk" style="height:30px;width:70%"></div>
      <div class="sk" style="height:15px;width:96%;margin-top:6px"></div><div class="sk" style="height:15px;width:88%"></div>
      <div class="sk" style="height:15px;width:60%"></div></article>`;
  }

  // ---------------------------------------------------------------- fit figure and text to the card
  // Fixed rules, no hiding:
  //  * the figure always spans the full text width (no side margins). Its box is the image's natural
  //    height at that width, capped at 42% of the card; a taller image is cropped from the top
  //    (tap shows the whole figure), so it is never shrunk into a thumbnail.
  //  * the three paragraphs get the rest. They are clamped (… then 精读 shows everything); only if even
  //    2 lines each do not fit does the figure give back height, down to 24% of the card.
  const CLAMPS = [2, 3, 4, 5, 6, 8, 12, 40];
  let scrolling = false, scrollT = 0;
  const fitQueue = new Set();
  feedEl.addEventListener("scroll", () => {
    scrolling = true; clearTimeout(scrollT);
    scrollT = setTimeout(() => { scrolling = false; const q = [...fitQueue]; fitQueue.clear(); q.forEach(fitCard); }, 220);
  }, { passive: true });
  function fits(body) {   // offsets ignore the reveal transform, unlike scrollHeight
    const last = body.lastElementChild;
    return !last || last.offsetTop + last.offsetHeight <= body.offsetTop + body.clientHeight + 1;
  }
  function fitCard(el) {
    if (!el || !el.isConnected) return;
    if (scrolling) { fitQueue.add(el); return; }       // changing layout mid-swipe makes scroll-snap jump back
    const wide = $(".spread:not(.nofig)", el);
    const body = wide ? $(".col-text", el) : $(".card-body", el); if (!body || !body.clientHeight) return;   // hidden view: refit later
    if (document.fonts && document.fonts.status !== "loaded" && !el._fontWait) {
      el._fontWait = true;
      document.fonts.ready.then(() => { el._fontWait = false; requestAnimationFrame(() => fitCard(el)); });
    }
    const paras = $$(".g-row, .tldr", el);
    if (window.psJustify) paras.forEach((d) => window.psJustify.apply(d));   // phones: final line breaks before measuring
    const set = (n) => paras.forEach((d) => { d.style.webkitLineClamp = String(d.classList.contains("g-m") ? n + 1 : d.classList.contains("tldr") ? n * 2 : n); });
    const rest = $(".rest", el); if (rest) rest.style.display = "none";
    const facts = $(".facts", el), why = wide ? null : $(".why", el), h2 = wide ? null : $("h2", el);   // wide: headline is outside the text column
    if (facts) facts.style.display = ""; if (why) why.style.display = ""; if (h2) h2.style.webkitLineClamp = "";
    if ($(".plate", el)) $(".plate", el).style.display = "";
    const H = body.clientHeight;
    let plate = $(".plate", el);
    const img = plate && $("img", plate);
    let fig = 0, figMin = 0;
    if (wide && plate) {
      // figure: span the whole spread when that makes it clearly bigger (landscape figures), otherwise its own column
      const colFig = $(".col-fig", el), meta = $(".meta", body);
      const dens = reading.density;
      wide.classList.remove("pano");
      plate.style.height = "0px";
      const colW = colFig.clientWidth, colH = colFig.clientHeight, fullW = wide.clientWidth, H2 = wide.clientHeight;
      const ar = img && img.naturalWidth ? img.naturalHeight / img.naturalWidth : 0.6;
      const capFull = H2 * (dens === "min" ? 0.66 : dens === "full" ? 0.4 : 0.56);   // 详读: text first; 精简: picture first
      const hCol = Math.min((colW - 14) * ar + 14, colH), hFull = Math.min((fullW - 14) * ar + 14, capFull);
      const pano = hFull > hCol * 1.25;
      wide.classList.toggle("pano", pano);
      const natural = ((pano ? fullW : colW) - 14) * ar + 14;
      let room = pano ? capFull : (dens === "full" ? colH * 0.62 : colH);   // 详读: the figure gives way to text
      if (pano) {
        // how tall the text wants to be with everything shown: the figure takes what is left (never less than 30%)
        paras.forEach((d) => { d.style.webkitLineClamp = "40"; });
        if (rest) { colFig.appendChild(rest); rest.style.display = "-webkit-box"; rest.style.webkitLineClamp = "60"; }
        wide.classList.add("measuring");   // natural heights: the paragraphs must not stretch to the column while measured
        const need = Math.max([...body.children].reduce((a, x) => a + x.offsetHeight + 12, 0), rest ? rest.offsetHeight : 0);
        wide.classList.remove("measuring");
        if (rest) rest.style.display = "none";
        room = Math.max(H2 * 0.3, Math.min(capFull, H2 - 22 - need));
      }
      plate.style.height = Math.min(natural, room) + "px";
      plate.classList.toggle("crop", natural > room + 2);
      // the rest of the abstract: under the figure while there is room there, otherwise in the text column
      if (rest) {
        const leftSpare = pano ? Infinity : colH - plate.offsetHeight - 16;
        const target = leftSpare > 90 ? colFig : body;
        if (rest.parentNode !== target) { if (target === body) body.insertBefore(rest, meta); else colFig.appendChild(rest); }
      }
      plate = null;          // the text column below is fitted on its own
    }
    if (plate) {
      const W = plate.clientWidth;
      const natural = img && img.naturalWidth ? (W - 14) * img.naturalHeight / img.naturalWidth + 14 : H * 0.34;  // loading: placeholder
      fig = Math.min(natural, H * (reading.density === "min" ? 0.55 : 0.4));
      figMin = Math.min(natural, H * (reading.density === "full" ? 0.18 : 0.24));
      plate.style.height = fig + "px";
      plate.classList.toggle("crop", natural > fig + 2);
    }
    // largest clamp that fits with the full figure
    let n = CLAMPS.length - 1;
    for (; n > 0; n--) { set(CLAMPS[n]); if (fits(body)) break; }
    set(CLAMPS[n]);
    // 详读: the three paragraphs come first; the figure gives back height until they are complete
    if (reading.density === "full" && plate) {
      set(40);
      while (!fits(body) && fig > figMin) { fig = Math.max(figMin, fig - 12); plate.style.height = fig + "px"; plate.classList.add("crop"); }
      if (!fits(body)) { for (n = CLAMPS.length - 1; n > 0; n--) { set(CLAMPS[n]); if (fits(body)) break; } }
    }
    // still overflowing at 2 lines: let the figure give back height (cropped from the top)
    while (plate && !fits(body) && fig > figMin) {
      fig = Math.max(figMin, fig - 12);
      plate.style.height = fig + "px";
      plate.classList.add("crop");
    }
    // still too much: drop the least useful bits in order, then shrink the figure further, then hide it
    for (const step of [() => facts && (facts.style.display = "none"), () => why && (why.style.display = "none"),
                        () => h2 && (h2.style.webkitLineClamp = "2")]) {
      if (fits(body)) break;
      step();
    }
    while (plate && !fits(body) && fig > H * 0.14) { fig -= 12; plate.style.height = fig + "px"; plate.classList.add("crop"); }
    if (plate && !fits(body)) plate.style.display = "none";
    // then give spare lines one at a time: method first, then result, then problem
    const order = [".g-m", ".g-r", ".g-p", ".tldr"].map((k) => $(k, el)).filter(Boolean);
    const cur = new Map(order.map((d) => [d, parseInt(d.style.webkitLineClamp, 10) || 3]));
    for (let grew = true; grew;) {
      grew = false;
      for (const d of order) {
        const v = cur.get(d); if (v >= 40) continue;
        d.style.webkitLineClamp = String(v + 1);
        if (fits(body) && d.scrollHeight > d.clientHeight + 1) { cur.set(d, v + 1); grew = true; }
        else if (fits(body)) { cur.set(d, 40); d.style.webkitLineClamp = "40"; }   // already shows everything
        else d.style.webkitLineClamp = String(v);
      }
    }
    if (plate && img && img.naturalWidth) {        // re-check crop against the final box
      const natural = (plate.clientWidth - 14) * img.naturalHeight / img.naturalWidth + 14;
      plate.classList.toggle("crop", natural > fig + 2);
    }
    // space left over: show the rest of the abstract
    // wide: the rest fills the space under the figure (or, under a panorama figure, the left column)
    const restInText = rest && rest.parentNode === body;
    const restFits = () => (wide && !restInText ? rest.getBoundingClientRect().bottom <= wide.getBoundingClientRect().bottom + 1 : fits(body));
    if (rest && ((wide && !restInText) || fits(body))) {
      rest.style.display = "-webkit-box";
      window.psJustify?.apply(rest);
      let lines = wide ? 60 : 30; rest.style.webkitLineClamp = String(lines);
      while (lines >= 2 && !restFits()) { lines -= 1; rest.style.webkitLineClamp = String(lines); }
      if (lines < 2) rest.style.display = "none";
    }
  }
  window.psFit = fitCard;
  const refitAll = () => $$(".card:not(.skeleton)", feedEl).forEach(fitCard);
  const refitSoon = () => { clearTimeout(refitAll._t); refitAll._t = setTimeout(refitAll, 120); };
  window.addEventListener("resize", refitSoon);
  // the feed's height can change without a window resize (WebView bars, first layout): watch it directly
  if (window.ResizeObserver) {
    let lastH = 0;
    new ResizeObserver((es) => { const h = Math.round(es[0].contentRect.height); if (h && h !== lastH) { lastH = h; refitSoon(); } }).observe(feedEl);
  }
  // web fonts change line lengths: refit once they arrive (otherwise fallback-font metrics leave gaps)
  if (document.fonts) {
    document.fonts.ready.then(() => requestAnimationFrame(refitAll));
    document.fonts.addEventListener("loadingdone", () => requestAnimationFrame(refitAll));
  }

  function appendCards(cards) {
    $$(".card.skeleton", feedEl).forEach((x) => x.remove());
    const frag = document.createDocumentFragment();
    for (const c of cards) {
      if (state.cards.some((x) => x.id === c.id)) continue;
      state.cards.push(c);
      c._no = ++state.serial;
      const el = document.createElement("article");
      el.className = "card"; el.dataset.id = c.id;
      el.innerHTML = cardHTML(c, c._no);
      frag.appendChild(el);
      io.observe(el);
    }
    ls.set("serial", state.serial);
    feedEl.appendChild(frag);
    requestAnimationFrame(refitAll);
    if (!state.offline && !state.venue) ls.set("cache", state.cards.slice(-40));   // the offline copy is of the main feed
    const first = $(".card", feedEl);
    if (first && state.cards.length <= cards.length) {
      first.classList.add("in");
      if (!ls.get("hinted", false)) {
        const h = document.createElement("div");
        h.className = "swipe-hint"; h.innerHTML = wideMQ.matches ? "↓<span>滚轮或 ↓ 键看下一篇 · L 喜欢</span>" : "↑<span>上滑看下一篇 · 双击喜欢</span>";
        first.appendChild(h); ls.set("hinted", true);
        setTimeout(() => h.remove(), 4500);
      }
    }
  }

  wideMQ.addEventListener("change", () => rerenderCards());
  function rerenderCards() {
    $$(".card:not(.skeleton)", feedEl).forEach((el) => {
      const c = state.cards.find((x) => x.id === el.dataset.id);
      if (c) el.innerHTML = cardHTML(c, c._no);
    });
    requestAnimationFrame(refitAll);
  }

  function showMsg(html) {
    const m = $("#feed-msg");
    if (!html) { m.classList.add("hidden"); return; }
    m.innerHTML = html; m.classList.remove("hidden");
  }

  async function loadMore() {
    if (state.loading) return;
    state.loading = true;
    if (!state.cards.length) { feedEl.innerHTML = skeletonHTML(true); waitHints(); }
    else if (!$(".card.skeleton", feedEl)) feedEl.insertAdjacentHTML("beforeend", skeletonHTML());   // visible "loading next" page at the end
    try {
      const pre = state.prefetch; state.prefetch = null;   // started at boot, in parallel with the profile
      const r = await (pre || (state.venue
        ? api("/api/venue_feed", { method: "POST", body: { code: state.venue, n: 6, order: state.venueOrder }, timeout: 40000 })
        : api("/api/feed", { method: "POST", body: { n: 6, pin: state.pin }, timeout: 40000 })));
      state.pin = null;
      if (state.offline) { state.offline = false; $(".offline-bar")?.remove(); }
      if (state.venue) updateVenueInfo();
      if (!r.cards.length && !state.cards.length) {
        feedEl.innerHTML = "";
        const j = r.job || {};
        if (state.venue) {
          const none = state.venueInfo && !state.venueInfo.papers;
          showMsg(`<div class="big">${none ? "这一届还没有论文" : "这一届刷完了"}</div>
            <div class="small">${none ? "保存设置后要等同步把论文拉下来，进度见设置页。" : `${esc(state.venueInfo?.name || "这一届会议")} 的论文都看过了。可以重刷一遍，或者换一届。`}</div>
            <div class="btn-row">${none ? "" : `<button class="btn ghost" id="retry">重刷这一届</button>`}<button class="btn ghost" id="ven-switch">换一届</button></div>`);
          $("#retry")?.addEventListener("click", async () => {
            await api("/api/venue/reset_seen", { method: "POST", body: { code: state.venue } });
            showMsg(""); updateVenueInfo(); loadMore();
          });
          $("#ven-switch")?.addEventListener("click", openVenues);
        } else {
          showMsg(r.indexed === 0
            ? `<div class="big">正在印刷第一期…</div><div class="small">${esc(j.step || "")} ${esc(j.ingest || "")} ${esc(j.embed || "")}<br>首次建库约 10–30 分钟</div><button class="btn ghost" id="retry">再试一次</button>`
            : `<div class="big">这一期读完了</div><div class="small">在设置里放宽「时间」或「主题贴合」，或者重置已看记录</div><button class="btn ghost" id="retry">再试一次</button>`);
          $("#retry")?.addEventListener("click", () => { showMsg(""); loadMore(); });
        }
      } else {
        showMsg("");
        appendCards(r.cards);
      }
    } catch (e) {
      $$(".card.skeleton", feedEl).forEach((x) => x.remove());
      if (!state.cards.length && !state.venue) {
        const cache = ls.get("cache", []);
        if (cache.length) {
          state.offline = true;
          appendCards(cache);
          const bar = document.createElement("div");
          bar.className = "offline-bar"; bar.textContent = "OFFLINE · 连不上电脑，显示缓存";
          $("#view-feed").appendChild(bar);
        } else {
          showMsg(`<div class="big">连不上电脑</div><div class="small">${esc(server() || location.origin)}<br>确认手机 Tailscale 已连接、电脑开机</div><button class="btn ghost" id="retry">重试</button>`);
          $("#retry")?.addEventListener("click", () => { showMsg(""); loadMore(); });
        }
      } else {
        toast("加载失败：" + e.message);
      }
    } finally { state.loading = false; clearTimeout(waitHints.t1); clearTimeout(waitHints.t2); }
  }
  // the first batch can take a while (computer just started, a sync running, a slow Tailscale relay): say so
  function waitHints() {
    clearTimeout(waitHints.t1); clearTimeout(waitHints.t2);
    waitHints.t1 = setTimeout(() => {
      const h = $(".sk-help", feedEl); if (!h) return;
      h.textContent = "电脑正在挑选，稍等。电脑刚启动、正在同步或经 Tailscale 中转时，第一批会慢一些。";
    }, 6000);
    waitHints.t2 = setTimeout(() => {
      const t = $(".sk-t", feedEl), h = $(".sk-help", feedEl), b = $("#sk-retry"); if (!t) return;
      t.textContent = "电脑还没回应";
      h.textContent = "确认电脑开着、PaperScroll 在运行；不在同一个 Wi-Fi 时手机的 Tailscale 要保持连接。";
      b.classList.remove("hidden");
      b.onclick = () => location.reload();
    }, 20000);
  }

  // dwell tracking → view / skip events; reveal animation; prefetch when near the end
  const io = new IntersectionObserver((entries) => {
    for (const en of entries) {
      const id = en.target.dataset.id;
      if (en.isIntersecting && en.intersectionRatio > 0.6) {
        leaveCurrent();
        state.current = id; state.enterTs = Date.now();
        en.target.classList.add("in");
        const t = en.target; requestAnimationFrame(() => fitCard(t));
        const idx = state.cards.findIndex((c) => c.id === id);
        if (idx >= state.cards.length - 3 && !state.offline) loadMore();
      } else if (!en.isIntersecting) {
        en.target.classList.remove("in");   // replay the reveal next time it comes into view
      }
    }
  }, { root: feedEl, threshold: [0, 0.6] });
  function leaveCurrent() {
    if (!state.current || state.offline) return;
    const dwell = (Date.now() - state.enterTs) / 1000;
    if (dwell >= 1.5) countRead(state.current);
    sendEvent(state.current, dwell < 1.5 ? "skip" : "view", { dwell });
    state.current = null;
  }
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) leaveCurrent();
    else { if (state.current == null) state.enterTs = Date.now(); checkUpdate(); }
  });

  // ---------------------------------------------------------------- UI updates without reinstalling
  let webVersion = null;
  async function checkUpdate() {
    if (bundled && native) return;   // an old APK with the UI baked in cannot reload a newer one
    try {
      const st = await api("/api/status", { timeout: 8000 });
      if (!st.web_version) return;
      if (webVersion == null) { webVersion = st.web_version; return; }
      if (st.web_version !== webVersion && !$(".update-bar")) {
        const bar = document.createElement("button");
        bar.className = "update-bar"; bar.textContent = "界面有更新 · 点此载入";
        bar.onclick = () => location.reload();
        $("#app").appendChild(bar);
      }
    } catch { /* offline: try next time */ }
  }

  // strong implicit signals for the recommender (figure, close reading, links, share), once per card and kind
  const engaged = new Set();
  function engage(c, kind) {
    if (!c || state.offline) return;
    const k = c.id + "|" + kind;
    if (engaged.has(k)) return;
    engaged.add(k); sendEvent(c.id, kind);
  }

  const pending = ls.get("pending", []);
  async function sendEvent(id, kind, extra = {}) {
    // eid lets the server drop a resend of an event it already stored (a timed-out request may have arrived)
    const ev = { id, kind, eid: Date.now().toString(36) + Math.random().toString(36).slice(2, 8), ...extra };
    try { await api("/api/event", { method: "POST", body: ev, timeout: 8000 }); }
    catch { pending.push(ev); ls.set("pending", pending.slice(-200)); }
  }
  let flushing = false;
  async function flushPending() {
    if (flushing) return;   // two overlapping flushes would send the same event twice
    flushing = true;
    try {
      while (pending.length) {
        try { await api("/api/event", { method: "POST", body: pending[0], timeout: 8000 }); pending.shift(); ls.set("pending", pending); }
        catch { return; }
      }
    } finally { flushing = false; }
  }

  // taps: buttons, plus double-tap anywhere else on the card = like
  let lastTap = { t: 0, x: 0, y: 0 };
  feedEl.addEventListener("click", (e) => {
    const el = e.target.closest(".card"); if (!el || el.classList.contains("skeleton")) return;
    const c = state.cards.find((x) => x.id === el.dataset.id);
    const b = e.target.closest("[data-act]");
    const now = Date.now();
    const dbl = now - lastTap.t < 320 && Math.hypot(e.clientX - lastTap.x, e.clientY - lastTap.y) < 40;
    lastTap = { t: now, x: e.clientX, y: e.clientY };
    if (dbl && !(b && b.closest(".actions"))) {
      clearTimeout(feedEl._zoomT);
      burst(el, e.clientX, e.clientY);
      if (!c.liked) act("like", c, $(".actions .like", el), el);
      else haptic("LIGHT");
      return;
    }
    const link = e.target.closest("[data-u]");
    if (link) { engage(c, "link"); openUrl(link.dataset.u); return; }
    if (!b) return;
    if (b.dataset.act === "zoom" || (b.dataset.act === "detail" && !b.closest(".actions"))) {   // wait: may become a double tap
      clearTimeout(feedEl._zoomT);
      const k = b.dataset.act;
      feedEl._zoomT = setTimeout(() => { engage(c, k === "zoom" ? "fig" : "read"); k === "zoom" ? openViewer(abs(c.fig)) : openDetail(c); }, 330);
      return;
    }
    act(b.dataset.act, c, b, el);
  });

  function burst(cardEl, x, y) {
    const r = cardEl.getBoundingClientRect();
    const h = document.createElement("div");
    h.className = "burst"; h.innerHTML = IC.heart;
    h.style.left = (x - r.left) + "px"; h.style.top = (y - r.top) + "px";
    cardEl.appendChild(h);
    setTimeout(() => h.remove(), 850);
  }

  function popBtn(btn) { if (!btn || reduceMotion) return; btn.classList.remove("pop"); void btn.offsetWidth; btn.classList.add("pop"); }

  function act(kind, c, btn, cardEl) {
    if (kind === "like" || kind === "save") {
      const key = kind === "like" ? "liked" : "saved";
      c[key] = !c[key];
      btn?.classList.toggle("on", c[key]);
      if (c[key]) { popBtn(btn); haptic(kind === "like" ? "MEDIUM" : "LIGHT"); }
      sendEvent(c.id, c[key] ? kind : "un" + kind);
      toast(c[key] ? (kind === "like" ? "喜欢 · 会推荐更多类似的" : "已收进书房") : "已取消");
    } else if (kind === "hide") {
      c.hidden = true;
      sendEvent(c.id, "hide");
      haptic("LIGHT");
      toast("少推这类");
      const next = cardEl?.nextElementSibling;
      if (next) next.scrollIntoView({ behavior: reduceMotion ? "auto" : "smooth" });
    } else if (kind === "note") {
      openNote(c, btn);
    } else if (kind === "share") {
      engage(c, "share"); share(c);
    } else if (kind === "pdf") {
      engage(c, "link");
      // bioRxiv / medRxiv do not let programs download their PDFs: those open in the browser, like papers without one
      const inApp = window.psReader && c.pdf_url && !/^(biorxiv|medrxiv)$/.test(c.source || "");
      if (inApp) window.psReader.open(c, "pdf"); else openUrl(c.pdf_url || c.page_url || c.arxiv_url);
    } else if (kind === "detail") {
      engage(c, "read"); openDetail(c);
    } else if (kind === "translate") {
      translateCard(c, cardEl, btn);
    }
  }

  // ---------------------------------------------------------------- 会议: one conference at a time (OpenReview)
  // The conference being swiped takes the brand's place in the masthead; a tap on it (or on 会议) opens the list of
  // followed conferences with the order and the way back to the everyday feed.
  const VENUE_ORDERS = [["rel", "相关度"], ["rating", "评分"], ["new", "最新"]];
  function renderVenueBar() {
    const on = !!state.venue;
    $("#venue-bar").classList.toggle("hidden", !on);
    $("#btn-venues").classList.toggle("on", on);
    $("#app").classList.toggle("venue", on);
    if (!on) return;
    const v = state.venueInfo || {};
    $("#venue-bar").innerHTML = `<span class="vb-lb">会议</span>${esc(v.name || state.venue)}` +
      (v.papers != null ? `<small>未读 ${v.unread.toLocaleString()} / ${v.papers.toLocaleString()}</small>` : "");
  }
  async function updateVenueInfo() {   // the unread count follows what was shown
    if (!state.venue) return;
    try {
      const v = ((await api("/api/venues", { timeout: 15000 })).venues || []).find((x) => x.code === state.venue);
      if (v) { state.venueInfo = v; renderVenueBar(); }
    } catch { /* offline: the last count stays */ }
  }
  async function enterVenue(v) {
    closeSheet();
    state.venue = v.code; state.venueInfo = v;
    renderVenueBar();
    await refreshFeed(true);
  }
  async function exitVenue() {
    closeSheet();
    state.venue = null; state.venueInfo = null;
    renderVenueBar();
    await refreshFeed(true);
  }
  async function openVenues() {
    openSheet(`<h3>按会议刷</h3>
      <div class="row"><span>排序</span><div class="seg" id="ven-order">${VENUE_ORDERS.map(([k, l]) => `<button data-o="${k}" class="${state.venueOrder === k ? "on" : ""}">${l}</button>`).join("")}</div></div>
      <p class="hint">选一届会议，一屏一篇往下刷；看过的记为已读，刷完了可以重刷。论文来自 OpenReview：在设置里关注会议。</p>
      <div id="ven-list" class="ven-list"><div class="ven-empty">正在读取…</div></div>
      <div class="btn-row">${state.venue ? `<button class="btn ghost" id="ven-exit">退出会议模式，回到日常推荐</button>` : ""}<button class="btn ghost small" id="ven-settings">去设置里关注会议</button></div>`);
    $("#ven-order").addEventListener("click", (e) => {
      const b = e.target.closest("button"); if (!b || b.dataset.o === state.venueOrder) return;
      state.venueOrder = b.dataset.o;
      $$("#ven-order button").forEach((x) => x.classList.toggle("on", x === b));
      if (state.venue) { closeSheet(); refreshFeed(true); }
    });
    $("#ven-exit")?.addEventListener("click", exitVenue);
    $("#ven-settings").addEventListener("click", () => { closeSheet(); showView("settings"); setTimeout(() => $("#or-section").scrollIntoView({ behavior: "smooth" }), 300); });
    let r;
    try { r = await api("/api/venues", { timeout: 15000 }); }
    catch (e) { $("#ven-list").innerHTML = `<div class="ven-empty">连不上电脑：${esc(e.message)}</div>`; return; }
    if (!r.venues.length) {
      $("#ven-list").innerHTML = `<div class="ven-empty">${r.configured ? "还没有关注会议。在设置里选几届，保存后 PaperScroll 会把录用论文拉下来。" : "还没有填 OpenReview 账号，也没有关注会议：先在设置里填账号、选会议。"}</div>`;
      return;
    }
    $("#ven-list").innerHTML = r.venues.map((v) => `<button class="ven-item${v.code === state.venue ? " on" : ""}" data-code="${esc(v.code)}">
        <span class="n">${esc(v.name)}</span><span class="c">${v.papers ? (v.code === state.venue ? `未读 ${v.unread.toLocaleString()} / ` : "") + v.papers.toLocaleString() + " 篇" : esc(v.note ? "拉不到论文" : "还没有论文")}</span></button>`).join("")
      + r.venues.filter((v) => !v.papers && v.note).map((v) => `<div class="ven-empty">${esc(v.note)}</div>`).join("");
    $$("#ven-list .ven-item").forEach((b) => b.addEventListener("click", () => {
      const v = r.venues.find((x) => x.code === b.dataset.code);
      if (v.code === state.venue) closeSheet(); else enterVenue(v);
    }));
  }
  $("#btn-venues").addEventListener("click", openVenues);
  $("#venue-bar").addEventListener("click", openVenues);

  // ---------------------------------------------------------------- refresh: button + pull-down on the first card
  async function refreshFeed(fromPull) {
    checkUpdate();
    const btn = $("#btn-refresh");
    btn.classList.add("spin");
    haptic("LIGHT");
    leaveCurrent();
    state.cards = []; state.offline = false; $(".offline-bar")?.remove();
    io.disconnect();
    feedEl.scrollTop = 0;
    feedEl.innerHTML = "";
    await loadMore();
    btn.classList.remove("spin");
    if (!fromPull && state.cards.length) toast("换了一批");
  }
  $("#btn-refresh").addEventListener("click", () => refreshFeed(false));

  const ptr = $("#ptr");
  let pull = null;
  feedEl.addEventListener("touchstart", (e) => {
    pull = feedEl.scrollTop <= 0 && !state.loading ? { y: e.touches[0].clientY, d: 0 } : null;
  }, { passive: true });
  feedEl.addEventListener("touchmove", (e) => {
    if (!pull) return;
    pull.d = Math.max(0, e.touches[0].clientY - pull.y);
    if (feedEl.scrollTop > 0) { pull = null; ptr.style.opacity = 0; return; }
    const d = Math.min(pull.d, 140);
    ptr.style.opacity = Math.min(1, d / 60);
    ptr.style.transform = `translate(-50%, ${-60 + d * 0.75}px)`;
    const ready = d > 90;
    if (ready && !ptr.classList.contains("ready")) haptic("LIGHT");
    ptr.classList.toggle("ready", ready);
    $(".ptr-text", ptr).textContent = ready ? "松手换一批" : "下拉换一批";
    $(".ptr-seal svg", ptr).style.transform = `rotate(${d * 2.6}deg)`;
  }, { passive: true });
  feedEl.addEventListener("touchend", async () => {
    if (!pull) return;
    const go = pull.d > 90 && ptr.classList.contains("ready");
    pull = null;
    if (go) {
      ptr.classList.add("loading"); $(".ptr-text", ptr).textContent = "正在排新的一期…";
      await refreshFeed(true);
      ptr.classList.remove("loading");
    }
    ptr.classList.remove("ready");
    ptr.style.transition = "transform .3s, opacity .3s";
    ptr.style.opacity = 0; ptr.style.transform = "translate(-50%, -60px)";
    setTimeout(() => (ptr.style.transition = ""), 320);
  });

  // ---------------------------------------------------------------- translation (only on request)
  // A tap on 译 translates this paper's title and abstract sentences (DeepL on the computer, cached there);
  // a second tap shows the original again. Selecting any text offers to translate just the selection.
  const LANG_ATTR = { "ZH-HANS": "zh-Hans", "ZH-HANT": "zh-Hant", "EN-US": "en", "PT-BR": "pt" };
  const langAttr = (l) => LANG_ATTR[l] || (l || "zh").toLowerCase();
  async function getTranslation(c) {
    if (c._tr) return c._tr;
    c._tr = await api("/api/translate", { method: "POST", body: { id: c.id }, timeout: 120000 });   // a free model is slow and often "busy" at first
    return c._tr;
  }
  function trError(e) {
    const m = e.message || "";
    toast(/no DeepL/.test(m) ? "先在设置里填 DeepL key" : /quota/.test(m) ? "DeepL 本月额度用完了" : "翻译失败：" + m, 2600);
  }
  async function translateCard(c, el, btn) {
    if (!el) return;
    if (el._orig) {   // back to the original
      for (const [node, html, lang] of el._orig) { node.innerHTML = html; node.setAttribute("lang", lang); }
      el._orig = null; el.classList.remove("translated"); btn?.classList.remove("on"); if (btn) btn.textContent = "译";
      fitCard(el); return;
    }
    btn?.classList.add("busy");
    let tr;
    try { tr = await getTranslation(c); } catch (e) { trError(e); return; } finally { btn?.classList.remove("busy"); }
    const L = langAttr(tr.lang), roles = c.roles || {}, S = tr.sents || [];
    const orig = [];
    const swap = (node, html) => { if (!node) return; window.psJustify?.restore(node); orig.push([node, node.innerHTML, node.getAttribute("lang") || "en"]); node.innerHTML = html; node.setAttribute("lang", L); };
    swap($("h2", el), esc(tr.title));
    const lbl = { p: "问题", m: "方法", r: "结果" }, key = { p: "problem", m: "method", r: "result" };
    for (const k of ["p", "m", "r"]) {
      const row = $(".g-" + k, el), i = roles[key[k]];
      if (row && i != null && S[i]) swap(row, `<span class="rh">${lbl[k]}</span>${hi(S[i])}`);
    }
    const used = new Set(Object.values(roles));
    const rest = $(".rest", el);
    const sep = /^(zh|ja)/.test(L) ? "" : " ";   // no space between CJK sentences
    if (rest) swap(rest, `<span class="lbl">摘要其余</span>${hi(S.filter((_, k) => !used.has(k)).join(sep))}`);
    const tldr = $(".tldr", el);
    if (tldr) swap(tldr, hi(S.slice(0, 2).join(sep)));
    el._orig = orig; el.classList.add("translated");
    if (btn) { btn.classList.add("on"); btn.textContent = "原文"; }
    fitCard(el);
  }
  async function translateSheet(c, btn) {
    const box = $("#sheet-content");
    if (box._orig) {
      for (const [node, html, lang] of box._orig) { node.innerHTML = html; node.setAttribute("lang", lang); }
      box._orig = null; btn.classList.remove("on"); btn.textContent = "译";
      window.psJustify?.apply($(".abs", box)); return;
    }
    btn.classList.add("busy");
    let tr;
    try { tr = await getTranslation(c); } catch (e) { trError(e); return; } finally { btn.classList.remove("busy"); }
    const L = langAttr(tr.lang), orig = [];
    const swap = (node, html) => { if (!node) return; orig.push([node, node.innerHTML, node.getAttribute("lang") || "en"]); node.innerHTML = html; node.setAttribute("lang", L); };
    swap($("h3", box), esc(tr.title));
    const abs = $(".abs", box);
    window.psJustify?.restore(abs);   // translate the original sentences, not the justified lines
    if (abs) {
      const sep = /^(zh|ja)/.test(L) ? "" : " ";
      swap(abs, $$(":scope > span", abs).map((sp, i) => `<span class="${sp.className}">${tr.sents[i] != null ? hi(tr.sents[i]) : sp.innerHTML}</span>`).join(sep));
    }
    box._orig = orig; btn.classList.add("on"); btn.textContent = "原文";
  }

  // translate a selection: a small 译 button appears under the selected text
  const selBtn = document.createElement("button");
  selBtn.className = "sel-tr hidden"; selBtn.textContent = "译 选中内容";
  const selPop = document.createElement("div");
  selPop.className = "tr-pop hidden";
  document.addEventListener("DOMContentLoaded", () => { $("#app").append(selBtn, selPop); });
  if (document.readyState !== "loading") $("#app")?.append(selBtn, selPop);
  let selText = "", selT = 0;
  document.addEventListener("selectionchange", () => {
    clearTimeout(selT);
    selT = setTimeout(() => {
      const sel = document.getSelection();
      let t = "";
      if (sel && !sel.isCollapsed && sel.rangeCount) {   // without our own labels (问题 / 方法 / 结果 …)
        const frag = sel.getRangeAt(0).cloneContents();
        for (const x of frag.querySelectorAll(".rh, .lbl, .w-lb, .tr-btn, .jhy")) x.textContent = "";
        t = frag.textContent.replace(/­/g, "").replace(/\s+/g, " ").trim();
      }
      const node = sel && sel.anchorNode && (sel.anchorNode.nodeType === 1 ? sel.anchorNode : sel.anchorNode.parentElement);
      if (t.length < 2 || t.length > 4000 || !node || !node.closest("#feed, #sheet, #library, #reader")) { selBtn.classList.add("hidden"); return; }
      selText = t;
      const r = sel.getRangeAt(0).getBoundingClientRect(), app = $("#app").getBoundingClientRect();
      const top = Math.min(r.bottom - app.top + 10, app.height - 120);
      selBtn.style.top = Math.max(8, top) + "px";
      selBtn.style.left = Math.min(Math.max(8, r.left - app.left + r.width / 2 - 56), app.width - 128) + "px";
      selBtn.classList.remove("hidden");
    }, 350);
  });
  selBtn.addEventListener("pointerdown", (e) => e.preventDefault());   // keep the selection while tapping
  selBtn.addEventListener("click", async () => {
    const text = selText; selBtn.classList.add("hidden");
    selPop.innerHTML = `<div class="tp-src">${esc(text.length > 160 ? text.slice(0, 160) + "…" : text)}</div><div class="tp-out">翻译中…</div>`;
    selPop.classList.remove("hidden");
    try {
      const r = await api("/api/translate", { method: "POST", body: { texts: [text] }, timeout: 120000 });
      $(".tp-out", selPop).textContent = r.texts[0];
      $(".tp-out", selPop).setAttribute("lang", langAttr(r.lang));
    } catch (e) { selPop.classList.add("hidden"); trError(e); }
  });
  document.addEventListener("pointerdown", (e) => { if (!selPop.contains(e.target) && e.target !== selBtn) selPop.classList.add("hidden"); }, true);

  // ---------------------------------------------------------------- sheet / viewer
  function openSheet(html) {
    $("#sheet-content").innerHTML = html;
    $("#sheet").classList.remove("hidden");
  }
  const closeSheet = () => $("#sheet").classList.add("hidden");
  $(".sheet-backdrop").addEventListener("click", closeSheet);

  function openDetail(c) {
    const roles = c.roles || {}, tag = {};
    for (const [k, v] of Object.entries(roles)) tag[v] = k[0];
    const sents = c.sents && c.sents.length ? c.sents : [c.abstract];
    const g = c.glance || {};
    const kinds = [c.or && c.or.type, ...(g.kinds || [])].filter(Boolean);   // Oral / Spotlight / Poster lead
    const facts = factsHTML(c);
    openSheet(`
      <div class="kicker">${esc(c.primary)} · ${esc(c.published)}${c.venue ? " · " + esc(c.venue) : ""}${tierText(c) ? " · " + tierText(c) : ""}</div>
      <button class="tr-btn sheet-tr" aria-label="翻译这篇">译</button>
      <h3 lang="en">${esc(c.title)}</h3>
      ${c.fig ? `<figure class="sheet-fig" data-zoom="${esc(abs(c.fig))}"><img alt="Key figure" src="${esc(abs(c.fig))}" onerror="this.parentNode.remove()"></figure>` : ""}
      ${g.name || kinds.length ? `<div class="kick">${g.name ? `<span class="name">${esc(g.name)}</span>` : ""}${kinds.map((k) => `<span class="kind">${esc(k)}</span>`).join("")}</div>` : ""}
      ${Object.keys(roles).length ? `<div class="legend"><span class="lg-p">问题</span><span class="lg-m">方法</span><span class="lg-r">结果</span><em>原文摘要，按句子作用着色</em></div>` : ""}
      <p class="abs" lang="en">${sents.map((t, i) => `<span class="${tag[i] ? "s-" + tag[i] : ""}">${hi(t)}</span>`).join(" ")}</p>
      <button class="read-full" data-full="html">读全文<span>正文 · 图表 · 公式，点段落即可翻译</span></button>
      ${facts ? `<div class="facts">${facts}</div>` : ""}
      <p class="authors-all">${c.authors.map(esc).join(", ")}</p>
      ${c.affiliations.length ? `<p class="meta-line">${c.affiliations.map(esc).join(" · ")}</p>` : ""}
      ${c.comment ? `<p class="meta-line">COMMENT · ${esc(c.comment)}</p>` : ""}
      <p class="meta-line">${!c.source || c.source === "arxiv" ? `arXiv:${esc(c.id)} · ${esc(c.categories.join(" "))}` : c.source === "openreview" ? `OpenReview · ${esc((c.tags || []).join(" · "))}` : `${esc(c.doi ? "DOI " + c.doi : c.id)} · ${esc((c.tags || []).join(" · "))}`}</p>
      <div class="links">
        ${c.pdf_url && !/^(biorxiv|medrxiv)$/.test(c.source || "") ? `<button data-full="pdf">PDF</button>` : ""}
        <button data-u="${esc(c.page_url || c.arxiv_url)}">${esc(c.page_label || "arXiv 页面")}</button>
        ${c.or && c.or.url && c.source !== "openreview" ? `<button data-u="${esc(c.or.url)}">OpenReview</button>` : ""}
        ${c.doi ? `<button data-u="https://doi.org/${esc(c.doi)}">DOI</button>` : ""}
      </div>`);
    $$("#sheet-content [data-u]").forEach((b) => b.addEventListener("click", () => openUrl(b.dataset.u)));
    $$("#sheet-content [data-full]").forEach((b) => b.addEventListener("click", () => {
      engage(c, "link");
      if (window.psReader) window.psReader.open(c, b.dataset.full); else openUrl(b.dataset.full === "pdf" ? c.pdf_url : c.html_url);
    }));
    $("#sheet-content .sheet-fig")?.addEventListener("click", (e) => openViewer(e.currentTarget.dataset.zoom));
    $("#sheet-content")._orig = null;
    $("#sheet-content .sheet-tr").addEventListener("click", (e) => translateSheet(c, e.currentTarget));
    window.psJustify?.apply($("#sheet-content .abs"));
  }

  function openNote(c, btn) {
    openSheet(`<div class="kicker">Marginalia · 笔记</div><h3>${esc(c.title)}</h3>
      <textarea id="note-text" rows="5" placeholder="写点想法，会出现在书房和导出里">${esc(c.note)}</textarea>
      <div class="btn-row" style="margin-top:12px"><button class="btn" id="note-save">保存</button><button class="btn ghost" id="note-cancel">取消</button></div>`);
    $("#note-cancel").onclick = closeSheet;
    $("#note-save").onclick = () => {
      c.note = $("#note-text").value.trim();
      sendEvent(c.id, "comment", { text: c.note });
      btn?.classList.toggle("on", !!c.note);
      closeSheet(); toast("笔记已保存");
    };
  }

  // ---------------------------------------------------------------- figure viewer: pinch, drag, double tap
  // The page itself cannot be zoomed (the app's layout depends on it), so the viewer does its own gestures:
  // two fingers zoom around the point between them, one finger drags a zoomed figure, a double tap zooms in
  // or back out where it lands, a tap beside the figure (or the back button) closes. Mouse wheel zooms too.
  const viewer = $("#viewer"), stage = $(".viewer-scroll", viewer), vimg = $("img", viewer);
  const V = { z: 1, tx: 0, ty: 0, bw: 0, bh: 0, ox: 0, oy: 0, ptrs: new Map(), pinch: null, pan: null, lastTap: 0, tapT: 0 };
  function vLayout() {   // the figure fitted to the screen at zoom 1
    const W = stage.clientWidth, H = stage.clientHeight, iw = vimg.naturalWidth || 1, ih = vimg.naturalHeight || 1;
    const fit = Math.min(W / iw, H / ih);
    V.bw = iw * fit; V.bh = ih * fit; V.ox = (W - V.bw) / 2; V.oy = (H - V.bh) / 2;
    vimg.style.width = V.bw + "px"; vimg.style.height = V.bh + "px";
  }
  function vApply(animate) {
    const W = stage.clientWidth, H = stage.clientHeight, w = V.bw * V.z, h = V.bh * V.z;
    // keep the figure on screen: centred while smaller than the screen, edges never pulled inside otherwise
    let left = V.ox + V.tx, top = V.oy + V.ty;
    left = w <= W ? (W - w) / 2 : Math.min(0, Math.max(W - w, left));
    top = h <= H ? (H - h) / 2 : Math.min(0, Math.max(H - h, top));
    V.tx = left - V.ox; V.ty = top - V.oy;
    vimg.style.transition = animate ? "transform .22s var(--ease)" : "none";
    vimg.style.transform = `translate(${left}px, ${top}px) scale(${V.z})`;
    viewer.classList.toggle("zoom", V.z > 1.01);
  }
  function vZoomAt(z, px, py, animate) {   // zoom to z keeping the point under (px, py) where it is
    z = Math.max(1, Math.min(6, z));
    const r = stage.getBoundingClientRect(), x = px - r.left, y = py - r.top;
    const cx = (x - V.ox - V.tx) / V.z, cy = (y - V.oy - V.ty) / V.z;
    V.z = z; V.tx = x - V.ox - cx * z; V.ty = y - V.oy - cy * z;
    vApply(animate);
  }
  function openViewer(src) {
    if (!src) return;
    Object.assign(V, { z: 1, tx: 0, ty: 0, pinch: null, pan: null });
    V.ptrs.clear();
    vimg.style.transform = ""; vimg.style.width = vimg.style.height = "";
    vimg.onload = () => { vLayout(); vApply(false); };
    vimg.onerror = () => { viewer.classList.add("hidden"); toast("图片加载失败"); };
    vimg.src = src;
    viewer.classList.remove("hidden", "zoom");
    if (vimg.complete && vimg.naturalWidth) { vLayout(); vApply(false); }
  }
  const vInside = (x, y) => { const b = vimg.getBoundingClientRect(); return x >= b.left && x <= b.right && y >= b.top && y <= b.bottom; };
  stage.addEventListener("pointerdown", (e) => {
    stage.setPointerCapture(e.pointerId);
    V.ptrs.set(e.pointerId, { x: e.clientX, y: e.clientY, x0: e.clientX, y0: e.clientY, t0: Date.now() });
    if (V.ptrs.size === 2) {
      const [a, b] = [...V.ptrs.values()];
      V.pinch = { d: Math.hypot(a.x - b.x, a.y - b.y) || 1, z: V.z }; V.pan = null;
    } else if (V.ptrs.size === 1) V.pan = { x: e.clientX, y: e.clientY, tx: V.tx, ty: V.ty };
  });
  stage.addEventListener("pointermove", (e) => {
    const p = V.ptrs.get(e.pointerId); if (!p) return;
    p.x = e.clientX; p.y = e.clientY;
    if (V.pinch && V.ptrs.size >= 2) {
      const [a, b] = [...V.ptrs.values()];
      vZoomAt(V.pinch.z * Math.hypot(a.x - b.x, a.y - b.y) / V.pinch.d, (a.x + b.x) / 2, (a.y + b.y) / 2, false);
    } else if (V.pan && V.z > 1.01) {
      V.tx = V.pan.tx + (e.clientX - V.pan.x); V.ty = V.pan.ty + (e.clientY - V.pan.y);
      vApply(false);
    }
  });
  const vUp = (e) => {
    const p = V.ptrs.get(e.pointerId); if (!p) return;
    V.ptrs.delete(e.pointerId);
    if (V.ptrs.size < 2) V.pinch = null;
    if (V.ptrs.size === 1) { const q = [...V.ptrs.values()][0]; V.pan = { x: q.x, y: q.y, tx: V.tx, ty: V.ty }; return; }   // pinch -> drag
    V.pan = null;
    const moved = Math.hypot(e.clientX - p.x0, e.clientY - p.y0) > 10, quick = Date.now() - p.t0 < 350;
    if (e.type === "pointercancel" || moved || !quick) return;
    const now = Date.now();
    if (now - V.lastTap < 300) {   // double tap: zoom in where it landed, or back to the whole figure
      clearTimeout(V.tapT); V.lastTap = 0;
      if (V.z > 1.01) { V.z = 1; V.tx = V.ty = 0; vApply(true); } else vZoomAt(2.5, e.clientX, e.clientY, true);
      return;
    }
    V.lastTap = now;
    const x = e.clientX, y = e.clientY;
    V.tapT = setTimeout(() => { if (!vInside(x, y) && V.z <= 1.01) viewer.classList.add("hidden"); }, 300);   // tap beside it: close
  };
  stage.addEventListener("pointerup", vUp);
  stage.addEventListener("pointercancel", vUp);
  stage.addEventListener("wheel", (e) => { e.preventDefault(); vZoomAt(V.z * Math.exp(-e.deltaY / 300), e.clientX, e.clientY, false); }, { passive: false });
  addEventListener("resize", () => { if (!viewer.classList.contains("hidden")) { vLayout(); vApply(false); } });

  async function share(c) {
    try {
      if (plug("Share")) return await plug("Share").share({ title: c.title, text: c.title, url: c.arxiv_url, dialogTitle: "分享论文" });
      if (navigator.share) return await navigator.share({ title: c.title, url: c.arxiv_url });
      copyText(`${c.title}\n${c.arxiv_url}`);
    } catch { /* user cancelled */ }
  }
  // clipboard API needs HTTPS; over plain http (Tailscale IP) fall back to the old selection-copy
  function copyText(t) {
    if (navigator.clipboard && window.isSecureContext) { navigator.clipboard.writeText(t).then(() => toast("链接已复制")).catch(() => legacyCopy(t)); return; }
    legacyCopy(t);
  }
  function legacyCopy(t) {
    const ta = document.createElement("textarea");
    ta.value = t; ta.setAttribute("readonly", ""); ta.style.cssText = "position:fixed;top:0;left:0;opacity:0";
    document.body.appendChild(ta); ta.select(); ta.setSelectionRange(0, t.length);
    let ok = false; try { ok = document.execCommand("copy"); } catch { /* unsupported */ }
    ta.parentNode.removeChild(ta);
    toast(ok ? "链接已复制" : t, ok ? 1800 : 5000);
  }

  function openUrl(u) {
    if (plug("Browser")) plug("Browser").open({ url: u });
    else if (window.pywebview && window.pywebview.api && window.pywebview.api.open_url) window.pywebview.api.open_url(u);
    else window.open(u, "_blank", "noopener");
  }

  // ---------------------------------------------------------------- library
  let libKind = "like";
  async function loadLibrary() {
    const list = $("#lib-list");
    list.innerHTML = '<div class="empty">翻书中…</div>';
    try {
      const r = await api(`/api/library?kind=${libKind}`);
      ls.set("lib." + libKind, r.cards);
      renderLibrary(r.cards);
    } catch {
      renderLibrary(ls.get("lib." + libKind, []), true);
    }
  }
  function renderLibrary(cards, offline) {
    const list = $("#lib-list");
    if (!cards.length) {
      list.innerHTML = `<div class="empty">${offline ? "连不上电脑，也没有缓存" : { like: "还没有喜欢的论文。<br>刷论文时双击卡片试试。", save: "书架还空着。", note: "还没写过笔记。", hidden: "没有被标为不感兴趣的论文。" }[libKind]}</div>`;
      return;
    }
    list.innerHTML = cards.map((c, i) => `
      <div class="lib-item" data-i="${i}">
        <div class="t"><span class="marks">${c.liked ? "♥" : ""}${c.saved ? "❘" : ""}</span>${esc(c.title)}</div>
        <div class="s">${esc(c.first_author)}${c.n_authors > 1 ? " et al." : ""} · ${esc(c.published)}${c.venue ? " · " + esc(c.venue) : ""} · ${c.source === "openreview" ? "OpenReview" : esc(c.id)}</div>
        ${c.note ? `<div class="n">${esc(c.note)}</div>` : ""}
      </div>`).join("");
    $$(".lib-item", list).forEach((el) => el.addEventListener("click", () => {
      const c = cards[+el.dataset.i];
      openDetail(c);
      const links = $("#sheet-content .links");
      const mk = (label, fn) => { const b = document.createElement("button"); b.textContent = label; b.onclick = fn; links.appendChild(b); };
      if (libKind === "hidden") mk("恢复推荐", () => { sendEvent(c.id, "unhide"); closeSheet(); setTimeout(loadLibrary, 300); });
      else {
        mk(c.liked ? "取消喜欢" : "喜欢", () => { sendEvent(c.id, c.liked ? "unlike" : "like"); closeSheet(); setTimeout(loadLibrary, 300); });
        mk(c.saved ? "取消收藏" : "收藏", () => { sendEvent(c.id, c.saved ? "unsave" : "save"); closeSheet(); setTimeout(loadLibrary, 300); });
        mk("笔记", () => openNote(c));
      }
    }));
  }
  $("#lib-tabs").addEventListener("click", (e) => {
    const b = e.target.closest("button"); if (!b) return;
    libKind = b.dataset.k;
    $$("#lib-tabs button").forEach((x) => x.classList.toggle("on", x === b));
    loadLibrary();
  });
  $("#exp-go").addEventListener("click", async () => {
    const kind = $("#exp-kind").value, fmt = $("#exp-fmt").value;
    try {
      const r = await api(`/api/export?kind=${kind}&fmt=${fmt}`, { raw: true });
      const text = await r.text();
      const ext = { bibtex: "bib", md: "md", csv: "csv", json: "json" }[fmt];
      const name = `paperscroll-${kind}-${today()}.${ext}`;
      if (native && plug("Filesystem") && plug("Share")) {
        const w = await plug("Filesystem").writeFile({ path: name, data: text, directory: "CACHE", encoding: "utf8" });
        await plug("Share").share({ title: name, files: [w.uri], dialogTitle: "导出到…" });
      } else if (window.pywebview && window.pywebview.api && window.pywebview.api.save_file) {   // desktop app window
        if (await window.pywebview.api.save_file(name, text)) toast("已保存");
      } else {
        const a = document.createElement("a");
        a.href = URL.createObjectURL(new Blob([text], { type: "text/plain;charset=utf-8" }));
        a.download = name; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 5000);
      }
    } catch (e) { if (!/cancel/i.test(String(e))) toast("导出失败：" + (e.message || e)); }
  });

  // ---------------------------------------------------------------- settings
  let cats = [], catsLoaded = false;
  async function loadSettings() {
    try {
      const [p, s] = await Promise.all([api("/api/profile"), api("/api/status")]);
      $("#s-topic").value = p.topic; $("#s-keywords").value = p.keywords;
      renderPrefs($("#prefs"), p.prefs);
      cats = s.categories.slice(); catsLoaded = true; renderCats();
      $("#s-window").value = String(s.window_days);
      renderStatus(s);
      renderOpenReview(s, true);
      renderCats();   // again: a conference chip shows the name, which came with the status
      renderAbout();
      api("/api/recsys").then(renderRecsys).catch(() => { $("#s-recsys").textContent = "—"; });
      renderKeys(s);
      api("/api/translate/info").then(renderTranslate).catch(() => { $("#s-tr-usage").textContent = "—"; });
      if (!native && !phone) api("/api/connect").then(renderConnect).catch(() => {});
    } catch { $("#s-status").textContent = "连不上电脑端"; }
    $("#s-server").value = server() || (native ? location.origin : DEFAULT_SERVER);
    $("#server-section").classList.toggle("hidden", !native);
    if (shell2) {   // the address lives in the app; changing it goes back to the setup page
      $("#s-server").readOnly = true;
      $("#s-save-server").textContent = "重新配对 / 换一台电脑";
    }
  }
  // which keys are saved (last 4 characters) and how much of the OpenAlex budget is used
  function renderKeys(s) {
    const k = s.keys || {};
    for (const [id, v] of [["openalex", k.openalex], ["s2", k.s2], ["deepl", k.deepl]]) {
      const el = $("#k-" + id); if (!el) continue;
      el.innerHTML = v ? `<b>已保存</b> <code>${esc(v)}</code> · 要换就填新的再保存` : "<span>未设置</span>";
      el.classList.toggle("on", !!v);
    }
    const u = s.openalex_usage; if (!u) return;
    const srv = u.server && (u.server.remaining || u.server.limit)
      ? `<br>OpenAlex 报告：剩余 ${esc(u.server.remaining ?? "?")}${u.server.limit ? ` / ${esc(u.server.limit)}` : ""}（${esc(u.server.at || "")}）` : "";
    $("#s-oa-usage").innerHTML = `今天已用 ${u.used} / ${u.cap} 次请求（每次补 ${u.papers_per_request} 篇）` +
      (u.has_key ? " · 用你的 key" : " · 没有 key，用共享免费额度") + srv;
  }
  $("#s-oa-check").addEventListener("click", async () => {
    $("#s-oa-usage").textContent = "正在检查…";
    const typed = $("#s-oakey").value.trim();
    try {
      const r = await api("/api/openalex/check", { method: "POST", body: typed ? { key: typed } : {} });
      const st = await api("/api/status"); renderKeys(st);
      $("#s-oa-usage").innerHTML = (r.ok ? (typed ? "这个 key 可以用（还没保存，点下面「保存」）<br>" : "key 正常<br>") : `<b>${esc(r.error)}</b><br>`) + $("#s-oa-usage").innerHTML;
    } catch (e) { $("#s-oa-usage").textContent = "检查失败：" + e.message; }
  });
  function renderStatus(s) {
    renderKeys(s);
    lastStatus = s;
    const j = s.job || {};
    const st = j.state === "running" ? "同步中 · " + esc(j.step) + " " + esc(j.ingest || "") + " " + esc(j.step === "embedding" ? j.embed : j.step === "Semantic Scholar" ? j.s2 : j.step === "OpenAlex" ? j.openalex : /OpenReview/.test(j.step) ? (j.openreview || "") : "")
      : j.state === "error" ? "出错 " + esc(j.last_error) : "空闲";
    $("#s-status").innerHTML = `论文 ${s.papers.toLocaleString()} 篇 · 索引 ${s.indexed.toLocaleString()}<br>
      引用/出处补全：OpenAlex ${(s.oa_enriched || 0).toLocaleString()} · S2 ${s.s2_enriched.toLocaleString()}${j.openalex ? `<br>OpenAlex：${esc(j.openalex)}` : ""}<br>
      最新 ${esc((s.newest || "—").slice(0, 10))} · 上次同步 ${esc(j.last_sync || "—")}<br>
      每天 ${esc(s.sync_times.join(" / "))} 自动更新 · 状态 ${st}
      ${s.has_openalex_key ? "" : "<br>未设 OpenAlex key：用共享免费额度，每天补约 2 万篇"}`;
    if (s.openreview) renderOpenReview(s, false);
  }
  // OpenReview conferences: the account; the conferences followed (the presets by year, others by their venue id).
  // The selection is kept here until 保存并同步 sends it together with the other categories.
  let lastStatus = null, orVenues = [], orLoaded = false, orPending = {}, orNote = "";
  const orCode = (id) => id.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 60);   // the server's rule (openreview.custom_code)
  function orName(id) {   // "CoRL.cc/2025/Conference" -> "CoRL 2025"
    const p = id.replace(/^\/+|\/+$/g, "").split("/");
    const y = p.findIndex((x) => /^20\d\d$/.test(x));
    const a = y > 0 ? p[y - 1].replace(/\.(cc|org|com|net|edu|ai)$/i, "") : p[0];
    return y >= 0 ? `${a} ${p[y]}` : a;
  }
  function renderOpenReview(s, reload) {
    const o = s.openreview;
    if (!o) return;
    if (reload || !orLoaded) { orVenues = (o.followed || []).map((v) => v.code); orPending = {}; orLoaded = true; }
    $("#k-or").innerHTML = o.login ? `<b>已保存</b> <code>${esc(o.email)}</code> · 要换就填新的再保存` : "<span>还没有填 OpenReview 账号</span>";
    $("#k-or").classList.toggle("on", !!o.login);
    const presets = o.presets || [], byName = {};
    for (const v of presets) (byName[v.name.split(" ")[0]] ||= []).push(v);
    const known = new Set(presets.map((v) => v.code));
    const custom = orVenues.filter((c) => !known.has(c));
    $("#or-presets").innerHTML = Object.entries(byName).map(([acro, vs]) => `<div class="row"><span>${esc(acro)}</span><div class="seg">${
      vs.map((v) => `<button data-code="${esc(v.code)}" class="${orVenues.includes(v.code) ? "on" : ""}">${esc(v.name.split(" ")[1])}</button>`).join("")}</div></div>`).join("");
    const names = Object.fromEntries((o.followed || []).map((v) => [v.code, v.name]));
    $("#or-custom-list").innerHTML = custom.map((c) => `<span class="chip"><b>OpenReview</b><span class="cn">${esc(orPending[c]?.name || names[c] || c)}</span><button data-code="${esc(c)}" aria-label="取消关注">×</button></span>`).join("");
    $$("#or-all button").forEach((b) => b.classList.toggle("on", (b.dataset.v === "1") === !!o.all));
    const j = s.job || {}, followed = o.followed || [];
    $("#or-status").textContent = [orNote,
      o.login ? `账号：${o.email}` : "还没有账号：填好后点「保存并同步」",
      followed.length ? `已关注：${followed.map((v) => v.name).join("、")}` : "还没有关注会议",
      j.openreview ? `上次同步：${j.openreview}` : "还没有同步过",
      o.all ? "范围：录用论文 + 公开的被拒 / 撤稿投稿" : "范围：只拉录用论文"].filter(Boolean).join("\n");
  }
  const pickVenue = (code, on) => { orVenues = on ? [...new Set([...orVenues, code])] : orVenues.filter((c) => c !== code); renderOpenReview(lastStatus, false); };
  $("#or-presets").addEventListener("click", (e) => { const b = e.target.closest("button[data-code]"); if (b) pickVenue(b.dataset.code, !orVenues.includes(b.dataset.code)); });
  $("#or-custom-list").addEventListener("click", (e) => { const b = e.target.closest("button[data-code]"); if (b) pickVenue(b.dataset.code, false); });
  $("#or-all").addEventListener("click", (e) => { const b = e.target.closest("button"); if (!b) return; $$("#or-all button").forEach((x) => x.classList.toggle("on", x === b)); });
  $("#or-add").addEventListener("click", () => {
    const id = $("#or-custom").value.trim();
    if (!id) return;
    const code = orCode(id);
    if (!/^[A-Za-z0-9_.\-/|]{3,120}$/.test(id) || code.length < 2) { toast("这不像一个会议 ID"); return; }
    orPending[code] = { id, name: orName(id) };
    if (!orVenues.includes(code)) orVenues.push(code);
    $("#or-custom").value = "";
    renderOpenReview(lastStatus, false);
    toast(`已加入 ${orPending[code].name}，保存后同步时会核对`);
  });
  $("#or-custom").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); $("#or-add").click(); } });
  $("#or-check").addEventListener("click", async () => {   // checks what is SAVED: the account and the followed conferences
    const box = $("#or-status");
    box.textContent = "正在检查（用的是已保存的账号和会议）…";
    const typed = $("#or-custom").value.trim();
    try {
      const r = await api("/api/openreview/check", { method: "POST", body: typed ? { venue_id: typed } : {}, timeout: 120000 });
      const lines = [];
      // a conference can exist and still show nothing yet (AAAI 2027 did): said so, apart from a missing id
      const say = (v) => !v.ok ? `✗ ${v.name}：账号看不到这个会议，请核对会议 ID`
        : v.papers > 0 ? `✓ ${v.name}：公开 ${v.papers.toLocaleString()} 篇录用论文`
        : `△ ${v.name}：找得到，但 OpenReview 上还没有公开的论文（0 篇${v.private ? "；这个会议不公开投稿" : ""}），暂时拉不到`;
      if (r.error) lines.push(r.error);
      else {
        for (const v of r.venues || []) lines.push(say(v));
        if (r.custom) lines.push(say(r.custom));
        if (!(r.venues || []).length && !r.custom) lines.push("账号可以用；还没有关注会议");
      }
      box.textContent = lines.join("\n");
    } catch (e) { box.textContent = "检查失败：" + e.message; }
  });
  $("#s-or-save").addEventListener("click", async () => {
    if (!catsLoaded) { toast("正在读取设置，稍等"); return; }
    const body = { openreview_all: $("#or-all button.on")?.dataset.v === "1" };
    const email = $("#s-or-email").value.trim(), pw = $("#s-or-pass").value;
    if (email) body.openreview_email = email;
    if (pw) body.openreview_password = pw;
    if (Object.keys(orPending).length) body.openreview_venues = orPending;
    body.categories = [...cats.filter((c) => !c.startsWith("openreview.")), ...orVenues.map((c) => "openreview." + c)];
    if (!body.categories.length) { toast("至少选一个类目或会议"); return; }
    try {
      const s = await api("/api/config", { method: "PUT", body });
      cats = s.categories.slice();
      $("#s-or-pass").value = ""; $("#s-or-email").value = "";
      orNote = "";
      renderStatus(s); renderOpenReview(s, true); renderCats();
      toast("已保存，后台开始同步");
    } catch (e) { toast("保存失败：" + e.message); }
  });
  // 手机连接: a QR code that pairs a phone with this computer (only shown in a desktop browser)
  function renderConnect(c) {
    const list = c.addresses || [];
    $("#connect-section").classList.toggle("hidden", false);
    const code = (c.pair && c.pair.code) || "";
    $("#c-code").textContent = code ? code.slice(0, 3) + " " + code.slice(3) : "—";
    renderTsWizard(c);
    if (!c.pair_url) {
      $("#c-qr").innerHTML = ""; $("#c-qr-ts").innerHTML = "";
      $("#c-qr-item").classList.add("hidden"); $("#c-qr-ts-item").classList.add("hidden");
      $("#c-list").innerHTML = `<p class="hint">手机还连不到这台电脑：让手机和电脑连同一个 Wi-Fi，或者按下面的步骤开启 Tailscale。</p>`;
      return;
    }
    // One code per way in: a camera opens only the address a link starts with, and the fallback list inside the link
    // is tried by the Android app alone. So iPhones on a Wi-Fi that keeps devices apart (or away from home) need a
    // code whose link starts with the Tailscale address.
    const links = c.pair_urls ? c.pair_urls.slice() : [{ url: c.pair_url, how: "同一 Wi-Fi" }];
    if (!c.pair_urls) {   // a server started before this page: make the Tailscale link from the addresses it lists
      const ts = (c.targets || []).filter((u) => /^http:\/\/100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\./.test(u));   // Tailscale's range
      if (ts.length && !c.pair_url.startsWith(ts[0])) {
        const q = new URL(c.pair_url).searchParams;
        links.push({ url: `${ts[0]}/pair?t=${encodeURIComponent(q.get("t") || "")}&a=${encodeURIComponent(ts.join(","))}&n=${encodeURIComponent(c.name || "")}`, how: "Tailscale" });
      }
    }
    const draw = (id, url) => {
      if (!window.qrcode) return;
      const q = window.qrcode(0, "M"); q.addData(url); q.make();
      $(id).innerHTML = q.createSvgTag({ cellSize: 4, margin: 2, scalable: true });
    };
    const caption = (item, how) => {
      $(".qr-cap b", item).textContent = how;
      $(".qr-cap span", item).textContent = how === "Tailscale" ? "手机打开 Tailscale 后扫这个：校园网、公司网络，或人在外面时用" : "手机和电脑连着同一个路由器时用";
    };
    $("#c-qr-item").classList.remove("hidden");
    caption($("#c-qr-item"), links[0].how);
    draw("#c-qr", links[0].url);
    const ts = links.find((p) => p.how === "Tailscale" && p.url !== links[0].url);
    $("#c-qr-ts-item").classList.toggle("hidden", !ts);
    if (ts) draw("#c-qr-ts", ts.url);
    $("#c-list").innerHTML = list.map((a) => `<div class="addr"><code>${esc(a.url)}</code><span>${esc(a.how)}</span></div>`).join("");
    fetch("/download/PaperScroll.apk", { method: "HEAD" }).then((r) => {
      if (r.ok) $("#c-apk").innerHTML = ` · 或<a href="/download/PaperScroll.apk">从这台电脑下载</a>`;
    }).catch(() => {});
  }
  // 在外面也能用: Tailscale step by step. Buttons only in the desktop app's own window; elsewhere the steps are text.
  const TS_DL = { win32: "https://tailscale.com/download/windows", darwin: "https://tailscale.com/download/mac", linux: "https://tailscale.com/download/linux" };
  function renderTsWizard(c) {
    const host = $("#ts-wizard"); if (!host) return;
    const d = desk() && window.pywebview.api.tailscale_login ? window.pywebview.api : null;
    const done = [c.tailscale, c.tailscale_on, c.tailscale_serving];
    const n = done.filter(Boolean).length;
    const step = (i, title, ok, body) => `<li class="${ok ? "ok" : ""}"><b>${ok ? "✓" : i}</b><div><div class="ts-t">${title}</div>${ok ? "" : body}</div></li>`;
    const btn = (id, label, ghost) => d ? `<button class="btn small${ghost ? " ghost" : ""}" id="${id}">${label}</button>` : "";
    const state = c.tailscale_state === "NeedsLogin" ? "（已安装，还没登录）" : c.tailscale_state === "Stopped" ? "（Tailscale 已停止，打开 Tailscale 应用或点登录）" : "";
    host.innerHTML = `<h3>在外面也能用 <span>Tailscale · ${n === 3 ? "电脑这边已就绪" : `电脑这边 ${n}/3`}</span></h3>
      <p class="hint">同一个 Wi-Fi 下不需要这些。想在实验室、路上也能刷，电脑和手机都装上免费的 Tailscale 并登录同一个账号，它会在两台设备之间建一条加密的私人通道（不经过公网，也不需要公网 IP）。</p>
      <ol class="ts-steps">
        ${step(1, "电脑：安装 Tailscale", done[0], `<p>${d ? "" : `下载：<a href="${TS_DL[c.os] || "https://tailscale.com/download"}" target="_blank" rel="noopener">${TS_DL[c.os] || "tailscale.com/download"}</a>，装好后回到这里。`}</p>${btn("ts-dl", "下载 Tailscale")} ${btn("ts-re1", "装好了，重新检测", true)}`)}
        ${step(2, "电脑：登录 Tailscale" + state, done[1], `<p>${d ? "点下面的按钮会在浏览器里打开登录页（可以用 Google / Microsoft / GitHub 账号）。" : "打开 Tailscale 应用登录，或在终端运行 <code>tailscale up</code>。"}</p>${btn("ts-login", "登录 Tailscale")} ${btn("ts-re2", "登录好了，重新检测", true)}`)}
        ${step(3, "电脑：开启外网访问", done[2], `<p>${c.tailscale_taken ? "Tailscale 的 8766 端口已经转发到别的程序，PaperScroll 没有改动它。" : d ? "把 PaperScroll 通过 Tailscale 共享给你自己的设备（只有登录同一账号的设备能连）。" : `在终端运行：<code>tailscale serve --bg --tcp=8766 tcp://127.0.0.1:${c.port}</code>`}</p>${c.tailscale_error ? `<p class="err">${esc(c.tailscale_error)}</p>` : ""}${c.tailscale_taken ? "" : btn("ts-serve", "开启外网访问")}`)}
        <li><b>4</b><div><div class="ts-t">手机：安装 Tailscale，登录同一个账号</div>
          <p>iPhone / iPad：<a href="https://apps.apple.com/app/tailscale/id1470499037" target="_blank" rel="noopener">App Store</a> · 安卓：<a href="https://play.google.com/store/apps/details?id=com.tailscale.ipn" target="_blank" rel="noopener">Google Play</a>，没有 Google Play 的手机用 <a href="https://pkgs.tailscale.com/stable/#android" target="_blank" rel="noopener">官方 APK</a></p></div></li>
        <li><b>5</b><div><div class="ts-t">手机：重新扫一次上面的二维码</div><p>${done[2] ? "安卓 App 扫哪个都行，它会自己挑能连通的地址。iPhone / iPad 扫「Tailscale」那个二维码，以后不在同一个 Wi-Fi 时也能用。" : "做完前 3 步后会出现「Tailscale」二维码。"}</p></div></li>
      </ol><p class="hint ts-msg" id="ts-msg"></p>`;
    if (!d) return;
    const refresh = async () => { renderConnect(await api("/api/connect")); };
    const msg = (t) => { const m = $("#ts-msg"); if (m) m.textContent = t; };
    $("#ts-dl")?.addEventListener("click", () => d.open_url(TS_DL[c.os] || "https://tailscale.com/download"));
    $("#ts-re1")?.addEventListener("click", refresh);
    $("#ts-re2")?.addEventListener("click", refresh);
    $("#ts-login")?.addEventListener("click", async () => {
      msg("正在启动 Tailscale 登录…");
      const r = await d.tailscale_login();
      if (!r.ok) { msg(r.error); return; }
      if (r.already) { msg("已经登录"); refresh(); return; }
      msg("已在浏览器打开登录页。登录完成后点「登录好了，重新检测」。");
    });
    $("#ts-serve")?.addEventListener("click", async () => {
      msg("正在开启…");
      const r = await d.tailscale_enable();
      msg(r.result === "started" || r.result === "already" ? "已开启。手机装好 Tailscale 后重新扫码。" : r.result === "taken" ? "8766 端口已被别的转发占用，没有改动。" : "开启失败：" + (r.error || r.result));
      refresh();
    });
  }

  $("#c-reset").addEventListener("click", async () => {
    if (!confirm("取消所有手机和浏览器的配对？它们需要重新扫码。")) return;
    try { await api("/api/connect/reset", { method: "POST" }); toast("已重置，请重新扫码"); renderConnect(await api("/api/connect")); }
    catch (e) { toast("重置失败：" + e.message); }
  });
  // translation: a chat model on an OpenAI-compatible API (Zhipu's glm-4.7-flash is free) or DeepL; the server picks
  // the one that is set up unless one is chosen here
  let trInfo = null;
  function renderTranslate(t) {
    trInfo = t;
    $("#s-tr-lang").innerHTML = Object.entries(t.langs).map(([k, v]) => `<option value="${esc(k)}" ${k === t.lang ? "selected" : ""}>${esc(v)}</option>`).join("");
    $$("#s-tr-provider button").forEach((b) => b.classList.toggle("on", b.dataset.v === (t.want || "auto")));
    const llm = t.llm || {}, providers = t.providers || [];
    const same = (x) => x.base_url === llm.base_url && x.model === llm.model;
    const match = providers.find(same);
    $("#s-llm-preset").innerHTML = `<option value="">自定义</option>` + providers.map((x) => `<option value="${esc(x.id)}" ${x === match ? "selected" : ""}>${esc(x.name)}</option>`).join("");
    $("#s-llm-url").value = llm.base_url || "";
    $("#s-llm-model").value = llm.model || "";
    const doc = $("#s-llm-doc"); doc.href = (match || providers[0] || {}).doc; doc.classList.toggle("hidden", !doc.href);
    const set = !!(llm.key && llm.model);
    $("#k-llm").innerHTML = set ? `<b>已保存</b> <code>${esc(llm.key)}</code> · 模型 <code>${esc(llm.model)}</code> · 要换就填新的再保存` : "<span>还没有填大模型的 key</span>";
    $("#k-llm").classList.toggle("on", set);
    const u = t.usage, host = (llm.base_url || "").replace(/^https?:\/\//, "").replace(/\/$/, "");
    $("#s-tr-usage").textContent = !t.provider ? "还没有可用的翻译服务：填一个大模型的 key（推荐）或 DeepL 的 key，然后点「保存」"
      : t.provider === "llm" ? `现在用大模型翻译：${llm.model}（${host}）。只在你点「译」时翻译，结果会缓存，同一篇只翻一次。`
      : u && u.limit ? `现在用 DeepL 翻译。本月已用 ${u.used.toLocaleString()} / ${u.limit.toLocaleString()} 字符（每篇约 1,500）`
      : "现在用 DeepL 翻译";
  }
  $("#s-tr-provider").addEventListener("click", (e) => {
    const b = e.target.closest("button"); if (!b) return;
    $$("#s-tr-provider button").forEach((x) => x.classList.toggle("on", x === b));
  });
  $("#s-llm-preset").addEventListener("change", (e) => {   // a known service fills in its address and model
    const p = ((trInfo && trInfo.providers) || []).find((x) => x.id === e.target.value);
    if (!p) return;
    $("#s-llm-url").value = p.base_url; $("#s-llm-model").value = p.model;
  });
  $("#s-tr-save").addEventListener("click", async () => {
    const body = { translate_lang: $("#s-tr-lang").value, translate_provider: $("#s-tr-provider button.on")?.dataset.v || "auto",
                   llm_base_url: $("#s-llm-url").value.trim(), llm_model: $("#s-llm-model").value.trim() };
    const p = ((trInfo && trInfo.providers) || []).find((x) => x.base_url === body.llm_base_url && x.model === body.llm_model);
    // what the service choice implies (output limit, requests at once, thinking off) is left to the server, which knows
    // the service; only a service of the user's own keeps what was saved for it
    body.llm_max_tokens = p ? 0 : ((trInfo && trInfo.llm && trInfo.llm.max_tokens) || 0);
    body.llm_workers = p ? 0 : ((trInfo && trInfo.llm && trInfo.llm.workers) || 0);
    body.llm_extra = p ? {} : ((trInfo && trInfo.llm && trInfo.llm.extra) || {});
    const lk = $("#s-llm-key").value.trim(); if (lk) body.llm_api_key = lk;
    const k = $("#s-deepl").value.trim(); if (k) body.deepl_api_key = k;
    try {
      await api("/api/config", { method: "PUT", body }); $("#s-deepl").value = ""; $("#s-llm-key").value = "";
      state.cards.forEach((c) => { c._tr = null; });
      toast("已保存"); renderTranslate(await api("/api/translate/info")); renderKeys(await api("/api/status"));
    } catch (e) { toast("保存失败：" + e.message); }
  });
    function renderRecsys(r) {
    if (r.version === "v1") { $("#s-recsys").textContent = "当前使用旧版推荐（只用课题和喜欢）"; return; }
    const ints = r.interests || [];
    $("#s-recsys").innerHTML = (ints.length
      ? ints.map((x) => `· ${esc(x.label || "未命名")} <span class="muted">${x.papers} 篇</span>`).join("<br>")
      : "还在了解你：多刷几篇，看得久的、点开图或精读的会被记住") +
      `<br>已记录 ${esc(String(r.signals || 0))} 篇论文的反馈`;
  }
  // 关于与更新: the desktop app installs updates itself; phones and browsers show the computer's version
  const desk = () => (window.pywebview && window.pywebview.api && window.pywebview.api.check_update) ? window.pywebview.api : null;
  async function renderAbout() {
    try { $("#s-version").textContent = (await api("/api/ping")).version || "—"; } catch { /* offline */ }
    if (desk()) {
      $("#s-update").textContent = "点「检查更新」看看有没有新版本";
      $("#s-check-update").classList.remove("hidden");
    } else {
      $("#s-update").innerHTML = native || phone
        ? "手机上看到的是电脑里的 PaperScroll：在电脑的 PaperScroll 里更新，手机这边自动用上新界面"
        : `新版本在 <a href="https://github.com/yanggoumao2/paperscroll/releases/latest" target="_blank" rel="noopener">GitHub Releases</a>`;
      $("#s-check-update").classList.add("hidden");
    }
    $("#s-do-update").classList.add("hidden");
  }
  $("#s-check-update").addEventListener("click", async () => {
    const d = desk(); if (!d) return;
    $("#s-update").textContent = "正在检查…";
    const r = await d.check_update();
    if (r.error) { $("#s-update").textContent = r.error; return; }
    if (!r.newer) { $("#s-update").textContent = `已经是最新版本（${r.current}）`; return; }
    $("#s-update").textContent = `有新版本 ${r.latest}（当前 ${r.current}）`;
    $("#s-do-update").classList.toggle("hidden", !r.can_install);
    if (!r.can_install) $("#s-update").innerHTML += `<br>请到 <a href="https://github.com/yanggoumao2/paperscroll/releases/latest" target="_blank" rel="noopener">GitHub</a> 下载`;
  });
  $("#s-do-update").addEventListener("click", async () => {
    const d = desk(); if (!d) return;
    $("#s-do-update").disabled = true;
    const tick = setInterval(async () => {
      const u = await d.update_progress();
      $("#s-update").textContent = u.state === "downloading" ? `正在下载 ${Math.round(u.progress * 100)}%`
        : u.state === "installing" ? "下载完成，正在安装，PaperScroll 会关闭并自动重新打开…" : "正在准备…";
    }, 500);
    const r = await d.update_now();
    if (!r.ok) { clearInterval(tick); $("#s-update").textContent = "更新没有完成：" + r.error; $("#s-do-update").disabled = false; }
  });

  $("#s-recsys-reset").addEventListener("click", async () => {
    if (!confirm("清空推荐系统从你的阅读中学到的东西（看图、精读、快速划走、「不想看」标记），从你写的课题重新开始？\n喜欢、收藏、笔记会保留。")) return;
    try {
      await api("/api/recsys/reset", { method: "POST" });
      toast("已重置，接下来按你的课题重新推荐");
      api("/api/recsys").then(renderRecsys).catch(() => {});
      refreshFeed(true);
    } catch (e) { toast("重置失败：" + e.message); }
  });
  const CAT_EN = Object.fromEntries((window.ARXIV_CATS || []).flatMap((g) => g.items.map(([k, en]) => [k, en])));
  // a topic written from the categories alone (when the user leaves it empty)
  const topicFromCats = (cs) => [...new Set(cs.map((k) => CAT_EN[k]).filter(Boolean))].slice(0, 6).join("; ");
  // suggested topics for these categories: examples of the fields that overlap them most
  function topicSuggestions(cs) {
    const set = new Set(cs);
    return (window.ARXIV_FIELDS || []).map((f) => [f, f.cats.filter((k) => set.has(k)).length / f.cats.length])
      .filter(([, o]) => o > 0).sort((a, b) => b[1] - a[1]).slice(0, 3).flatMap(([f]) => f.ex);
  }
  function renderTopicSugg() {
    const host = $("#s-topic-sugg"); if (!host) return;
    const ex = [...new Set(topicSuggestions(cats))].slice(0, 12);
    host.innerHTML = ex.map((x) => `<button>${esc(x)}</button>`).join("") + `<button class="auto">按类目自动生成</button>`;
  }
  $("#s-topic-sugg").addEventListener("click", (e) => {
    const b = e.target.closest("button"); if (!b) return;
    const t = $("#s-topic");
    if (b.classList.contains("auto")) t.value = topicFromCats(cats);
    else t.value = t.value.trim() ? t.value.trim() + "; " + b.textContent : b.textContent;
  });
  const CAT_NAMES = Object.fromEntries((window.ARXIV_CATS || []).flatMap((g) => g.items.map(([k, , zh]) => [k, zh])));
  // the code shown next to a category: arXiv's own code, or the source for bioRxiv / medRxiv / journals / conferences
  const catCode = (k) => ({ journal: "期刊", biorxiv: "bioRxiv", medrxiv: "medRxiv", openreview: "OpenReview" }[k.split(".")[0]] || k);
  // a followed conference shows its name on the chip, like a category shows its Chinese name
  const catZh = (c) => CAT_NAMES[c] || (c.startsWith("openreview.") ? (lastStatus?.openreview?.followed || []).find((v) => "openreview." + v.code === c)?.name : "");
  function renderCats() {
    renderTopicSugg();
    $("#s-cats").innerHTML = cats.map((c, i) => `<span class="chip"><b>${esc(catCode(c))}</b>${catZh(c) ? `<span class="cn">${esc(catZh(c))}</span>` : ""}<button data-i="${i}" aria-label="删除 ${esc(c)}">×</button></span>`).join("");
  }
  // all arXiv categories by field, searchable in Chinese, English or by code
  function openCatPicker() {
    if (!catsLoaded) { toast("正在读取设置，稍等"); return; }
    const FIELDS = window.ARXIV_FIELDS || [];
    openSheet(`<h3>选择类目与来源</h3>
      <p class="hint">arXiv 类目、bioRxiv / medRxiv 学科和各领域顶级期刊都在这里。勾选想看的，点「完成」后再点论文库里的「保存」开始同步。选得越多，同步越慢、占用空间越大。</p>
      <div class="cp-label">按研究方向一键添加</div>
      <div class="ob-fields cp-fields">${FIELDS.map((f, i) => `<button data-f="${i}">${esc(f.name)}</button>`).join("")}</div>
      <div class="cp-label">或者逐个挑选</div>
      <div class="cp-jump">${(window.ARXIV_CATS || []).map((g, i) => `<button data-g="${i}">${esc(g.zh)}</button>`).join("")}</div>
      <input id="cp-q" placeholder="搜索：机器人 / robotics / cs.RO / 神经科学 / Nature" autocomplete="off">
      <div id="cp-list" class="cat-picker"></div>
      <div class="cp-done"><span id="cp-n" class="muted"></span><button class="btn ghost small" id="cp-clear">全部清空</button><button class="btn" id="cp-ok">完成</button></div>`);
    const list = $("#cp-list");
    const draw = () => {
      const q = $("#cp-q").value.trim().toLowerCase();
      list.innerHTML = (window.ARXIV_CATS || []).map((g, gi) => {
        const items = g.items.filter(([k, en, zh]) => !q || k.toLowerCase().includes(q) || en.toLowerCase().includes(q) || zh.includes(q));
        return items.length ? `<section id="cp-g${gi}"><h4>${esc(g.zh)}<span>${esc(g.en)}</span><em class="cp-bulk"><button data-all="${gi}">全选</button><button data-none="${gi}">清空</button></em></h4>${items.map(([k, en, zh]) =>
          `<label class="cp-item"><input type="checkbox" value="${esc(k)}" ${cats.includes(k) ? "checked" : ""}><code>${esc(catCode(k))}</code><span class="zh">${esc(zh)}</span><span class="en">${esc(en)}</span></label>`).join("")}</section>` : "";
      }).join("") || `<p class="empty">没有匹配的类目</p>`;
      $("#cp-n").textContent = `已选 ${cats.length} 个`;
    };
    draw();
    $("#cp-q").addEventListener("input", draw);
    $(".cp-jump").addEventListener("click", (e) => {
      const b = e.target.closest("button"); if (!b) return;
      if ($("#cp-q").value) { $("#cp-q").value = ""; draw(); }
      $("#cp-g" + b.dataset.g)?.scrollIntoView({ behavior: reduceMotion ? "auto" : "smooth", block: "start" });
    });
    $(".cp-fields").addEventListener("click", (e) => {
      const b = e.target.closest("button"); if (!b) return;
      const f = FIELDS[+b.dataset.f]; let added = 0;
      for (const k of f.cats) if (!cats.includes(k)) { cats.push(k); added++; }
      draw(); renderCats();
      toast(added ? `已加入 ${f.name} 的 ${added} 个类目${f.sparse ? "（这个领域的预印本还没全部接入）" : ""}` : `${f.name} 的类目都已选上`);
    });
    list.addEventListener("click", (e) => {
      const b = e.target.closest("button[data-all], button[data-none]"); if (!b) return;
      e.preventDefault();
      const codes = [...$$(`#cp-g${b.dataset.all ?? b.dataset.none} input[type=checkbox]`, list)].map((x) => x.value);
      if (b.dataset.all !== undefined) codes.forEach((k) => { if (!cats.includes(k)) cats.push(k); });
      else cats = cats.filter((k) => !codes.includes(k));
      draw(); renderCats();
    });
    $("#cp-clear").addEventListener("click", () => { cats = []; draw(); renderCats(); });
    list.addEventListener("change", (e) => {
      const k = e.target.value; if (!k) return;
      if (e.target.checked) { if (!cats.includes(k)) cats.push(k); } else cats = cats.filter((x) => x !== k);
      $("#cp-n").textContent = `已选 ${cats.length} 个`; renderCats();
    });
    $("#cp-ok").addEventListener("click", () => { closeSheet(); renderCats(); toast("记得点「保存」开始同步"); });
  }
  $("#s-cat-pick").addEventListener("click", openCatPicker);
  $("#s-cats").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) { cats.splice(+b.dataset.i, 1); renderCats(); } });
  $("#s-save-profile").addEventListener("click", async () => {
    await api("/api/profile", { method: "PUT", body: { topic: $("#s-topic").value, keywords: $("#s-keywords").value, prefs: readPrefs($("#prefs")) } });
    toast("已更新");
    refreshFeed(true); showView("feed");
  });
  $("#s-save-lib").addEventListener("click", async () => {
    if (!cats.length) { toast("至少选一个类目"); return; }
    const body = { categories: cats, window_days: +$("#s-window").value };
    const key = $("#s-s2key").value.trim(); if (key) body.s2_api_key = key;
    const oak = $("#s-oakey").value.trim(); if (oak) body.openalex_api_key = oak;
    try { const s = await api("/api/config", { method: "PUT", body }); $("#s-s2key").value = ""; $("#s-oakey").value = ""; renderStatus(s); toast("已保存，后台开始同步"); }
    catch (e) { toast("保存失败：" + e.message); }
  });
  $("#s-sync").addEventListener("click", async () => { const r = await api("/api/sync", { method: "POST" }); toast(r.started ? "已开始同步" : "已经在同步了"); setTimeout(loadSettings, 800); });
  $("#s-reset-seen").addEventListener("click", async () => { await api("/api/reset_seen", { method: "POST" }); toast("已重置"); refreshFeed(true); });
  $("#s-save-server").addEventListener("click", () => {
    if (shell2) { location.href = "paperscroll://reset"; return; }
    const v = ($("#s-server").value.trim() || DEFAULT_SERVER).replace(/\/$/, "");
    ls.set("server", v);
    if (!bundled && v !== location.origin) { location.href = v + "/"; return; }   // the UI lives on the PC: go there
    toast("已保存"); refreshFeed(true); loadSettings();
  });
  $("#s-density").addEventListener("click", (e) => { const b = e.target.closest("button"); if (!b) return; reading.density = b.dataset.v; ls.set("density", reading.density); applyReading(); rerenderCards(); });
  $("#s-theme").addEventListener("click", (e) => { const b = e.target.closest("button"); if (!b) return; reading.theme = b.dataset.v; ls.set("theme", reading.theme); applyReading(); });
  $("#s-font").addEventListener("input", (e) => { reading.font = +e.target.value; ls.set("font", reading.font); applyReading(); requestAnimationFrame(refitAll); $("#s-font-v").textContent = reading.font + "px"; });

  // ---------------------------------------------------------------- navigation
  function showView(v) {
    $$(".view").forEach((x) => x.classList.toggle("active", x.id === "view-" + v));
    $$(".tabbar button").forEach((b) => b.classList.toggle("on", b.dataset.view === v));
    if (v !== "feed") leaveCurrent(); else requestAnimationFrame(refitAll);
    if (v === "library") loadLibrary();
    if (v === "settings") loadSettings();
  }
  $(".tabbar").addEventListener("click", (e) => { const b = e.target.closest("button[data-view]"); if (b) showView(b.dataset.view); });
  $("#side-connect").addEventListener("click", () => { showView("settings"); setTimeout(() => $("#connect-section").scrollIntoView({ behavior: "smooth" }), 300); });
  if (native || phone) $("#side-connect").classList.add("hidden");

  // keyboard (computer): up/down page through papers, letters act on the current one
  document.addEventListener("keydown", (e) => {
    if (e.ctrlKey || e.metaKey || e.altKey || e.isComposing) return;
    if (e.target.closest && e.target.closest("input, textarea, select, [contenteditable]")) return;
    if (!viewer.classList.contains("hidden") || !$("#sheet").classList.contains("hidden")) {
      if (e.key === "Escape") { viewer.classList.add("hidden"); closeSheet(); }
      return;
    }
    if (!$("#view-feed").classList.contains("active")) return;
    const h = feedEl.clientHeight; if (!h) return;
    const i = Math.round(feedEl.scrollTop / h);
    const go = (d) => { e.preventDefault(); feedEl.scrollTo({ top: Math.max(0, i + d) * h, behavior: reduceMotion ? "auto" : "smooth" }); };
    const k = e.key.length === 1 ? e.key.toLowerCase() : e.key;
    if (k === "ArrowDown" || k === "PageDown" || k === "j" || (k === " " && !e.shiftKey)) return go(1);
    if (k === "ArrowUp" || k === "PageUp" || k === "k" || (k === " " && e.shiftKey)) return go(-1);
    if (k === "r") { e.preventDefault(); $("#btn-refresh").click(); return; }
    const el = $$(".card", feedEl)[i]; if (!el || el.classList.contains("skeleton")) return;
    const c = state.cards.find((x) => x.id === el.dataset.id); if (!c) return;
    const acts = { l: "like", s: "save", n: "note", p: "pdf", x: "hide" };
    if (acts[k]) { e.preventDefault(); act(acts[k], c, $(`.actions [data-act="${acts[k]}"]`, el), el); }
    else if (k === "Enter") { e.preventDefault(); engage(c, "read"); openDetail(c); }
  });
  if (plug("App")) plug("App").addListener("backButton", () => {
    if (!viewer.classList.contains("hidden")) viewer.classList.add("hidden");
    else if (window.psReader && window.psReader.back()) { /* reader handled it */ }
    else if (!$("#sheet").classList.contains("hidden")) closeSheet();
    else if (!$("#view-feed").classList.contains("active")) showView("feed");
    else plug("App").minimizeApp();
  });

  // ---------------------------------------------------------------- boot
  const EXAMPLES = ["bimanual manipulation, diffusion policy", "vision-language-action models", "video generation, controllability",
    "LLM reasoning with reinforcement learning", "sim-to-real robot learning", "3D gaussian splatting"];
  async function boot() {
    applyReading();
    renderCount(false);
    state.pin = new URLSearchParams(location.search).get("p");
    // the page is up: the start-up screen gives way to the feed's own loading card; the first batch is asked
    // for right away, together with the profile, instead of one after the other
    window.psSplashDone?.();
    feedEl.innerHTML = skeletonHTML(true); waitHints();
    state.prefetch = api("/api/feed", { method: "POST", body: { n: 6, pin: state.pin }, timeout: 40000 });
    state.prefetch.catch(() => {});   // handled where it is used
    let profile = null;
    try { profile = await api("/api/profile", { timeout: 10000 }); } catch { /* offline: fall through to cached feed */ }
    if (profile && !profile.topic) {
      state.prefetch = null; feedEl.innerHTML = "";
      renderPrefs($("#o-prefs"), profile.prefs);
      const FIELDS = window.ARXIV_FIELDS || [];
      const picked = new Set();
      const drawExamples = () => {
        const ex = picked.size ? [...picked].flatMap((i) => FIELDS[i].ex) : EXAMPLES;
        $("#ob-examples").innerHTML = ex.map((x) => `<button>${esc(x)}</button>`).join("");
        $("#o-topic").placeholder = picked.size ? `例如：${ex[0]}` : "robot manipulation, especially VLA models and diffusion policies for bimanual tasks";
        const sparse = [...picked].filter((i) => FIELDS[i].sparse).map((i) => FIELDS[i].name);
        $("#ob-note").textContent = sparse.length ? `${sparse.join("、")}：这个领域的预印本（如 ChemRxiv）还没接入，期刊只收了各领域的顶级期刊，能看到的会少一些。` : "";
        $("#ob-note").classList.toggle("hidden", !sparse.length);
      };
      $("#ob-fields").innerHTML = FIELDS.map((f, i) => `<button data-i="${i}">${esc(f.name)}</button>`).join("");
      $("#ob-fields").onclick = (e) => {
        const b = e.target.closest("button"); if (!b) return;
        const i = +b.dataset.i;
        picked.has(i) ? picked.delete(i) : picked.add(i);
        b.classList.toggle("on", picked.has(i));
        drawExamples();
      };
      drawExamples();
      $("#ob-examples").onclick = (e) => {
        const b = e.target.closest("button"); if (!b) return;
        const t = $("#o-topic"); t.value = t.value.trim() ? t.value.trim() + "; " + b.textContent : b.textContent;
      };
      $("#onboard").classList.remove("hidden");
      $("#o-go").onclick = async () => {
        let topic = $("#o-topic").value.trim();
        let categories = null;
        if (picked.size) {   // the field decides which arXiv categories are synced (before the first sync starts)
          categories = [...new Set([...picked].flatMap((i) => FIELDS[i].cats))];
          await api("/api/config", { method: "PUT", body: { categories } });
        }
        if (!topic) {        // nothing written: start from the categories, the feed then learns from what you like
          const cs = categories || (await api("/api/status")).categories;
          topic = topicFromCats(cs);
        }
        await api("/api/profile", { method: "PUT", body: { topic, keywords: $("#o-keywords").value, prefs: readPrefs($("#o-prefs")) } });
        $("#onboard").classList.add("hidden");
        loadMore();
      };
      return;
    }
    loadMore();
    checkUpdate();
    flushPending();
    setInterval(flushPending, 60000);
    const toConnect = () => { if (location.hash === "#connect") { showView("settings"); setTimeout(() => $("#connect-section").scrollIntoView(), 300); } };
    toConnect(); addEventListener("hashchange", toConnect);
    keepTokenForHomeScreen();
  }
  // iPhone/iPad: an app added to the Home Screen does not share Safari's cookies, so the address it is added
  // with has to carry the token (the server turns ?t= back into a cookie and removes it from the address)
  async function keepTokenForHomeScreen() {
    const ios = /iPhone|iPad|iPod/.test(navigator.userAgent) || (/Macintosh/.test(navigator.userAgent) && navigator.maxTouchPoints > 1);
    if (!ios || standalone || native) return;
    try {
      const { token } = await api("/api/session");
      const u = new URL(location.href); u.searchParams.set("t", token);
      history.replaceState(history.state, "", u.pathname + u.search + u.hash);
    } catch { /* not paired or offline */ }
  }
  // shared with reader.js (全文精读)
  window.psApp = { $, $$, api, abs, esc, toast, openUrl, openViewer, trError, langAttr, ls };
  boot();
})();
