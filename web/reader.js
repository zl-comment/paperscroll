/* 全文精读: the whole paper inside the app.
 *
 * arXiv's HTML version (rewritten by the server, see server/paperscroll/fulltext.py) is set like the rest of the
 * app: our fonts, justified paragraphs with paragraph-level line breaks on phones (justify.js), formulas with KaTeX
 * (the MathML from arXiv stays as the fallback), figures that open full screen, citations and footnotes that open
 * in a small card instead of jumping away, a table of contents and the reading position kept per paper.
 * Tapping a paragraph translates it (DeepL on the computer, cached there); a heading's 译 translates the section.
 * Papers without an HTML version open as PDF pages (pdf.js), where selected text can be translated as everywhere.
 */
(() => {
  "use strict";
  const A = window.psApp;
  if (!A) return;
  const { $, $$, api, abs, esc, toast, openUrl, openViewer, trError, langAttr, ls } = A;
  const R = $("#reader");
  const scroller = $(".rd-scroll", R), docEl = $(".rd-doc", R), pop = $(".rd-pop", R), tocEl = $(".rd-toc", R), bar = $(".rd-prog i", R);
  const phoneMQ = matchMedia("(max-width: 600px)");
  let hyph = (s) => s;
  try { if (window.createHyphenator && window.hyphenationPatternsEnUs) hyph = window.createHyphenator(window.hyphenationPatternsEnUs, { hyphenChar: "­", minWordLength: 6 }); } catch { /* optional */ }
  const MACROS = { "\\bm": "\\boldsymbol{#1}", "\\mathbbm": "\\mathbb{#1}", "\\bbm": "\\mathbb{#1}", "\\textsc": "\\text{#1}",
    "\\operatornamewithlimits": "\\operatorname*{#1}", "\\nicefrac": "{#1}/{#2}", "\\dif": "\\mathrm{d}", "\\coloneqq": "\\mathrel{:=}" };

  let cur = null, doc = null, io = null, mode = "html", saveT = 0;

  // KaTeX (formulas) is 300 KB: fetched the first time a paper is opened, not with every start of the app
  let katexP = null;
  function loadKatex() {
    if (window.katex) return Promise.resolve();
    if (!katexP) katexP = new Promise((done) => {
      const v = window.PS_V && !/^__/.test(window.PS_V) ? "?v=" + window.PS_V : "";
      const l = document.createElement("link");
      l.rel = "stylesheet"; l.href = abs("/vendor/katex/katex.min.css") + v; document.head.appendChild(l);
      const sc = document.createElement("script");
      sc.src = abs("/vendor/katex/katex.min.js") + v; sc.onload = done; sc.onerror = () => { katexP = null; done(); };
      document.head.appendChild(sc);
    });
    return katexP;
  }

  // ---------------------------------------------------------------- open / close
  async function open(c, want) {
    cur = c; mode = want || "html";
    R.classList.remove("hidden");
    $(".rd-title", R).textContent = c.title;
    tocEl.classList.add("hidden"); hidePop();
    docEl.className = "rd-doc"; docEl.innerHTML = `<div class="rd-wait">正在取全文…</div>`;
    scroller.scrollTop = 0;
    if (mode === "pdf") return openPdf(c);
    let d;
    const kp = loadKatex();   // in parallel with the text
    try { d = await api(`/api/fulltext/${c.id}`, { timeout: 90000 }); }
    catch (e) {
      if (cur !== c) return;
      docEl.innerHTML = `<div class="rd-wait">取全文失败：${esc(e.message)}<br><button class="rd-btn" data-retry>再试一次</button> <button class="rd-btn" data-pdf>看 PDF</button></div>`;
      return;
    }
    if (cur !== c) return;
    if (d.source === "pdf") { mode = "pdf"; c._noHtml = true; toast("这篇没有可排版的全文，改用 PDF", 2200); return openPdf(c); }
    if (d.source === "external") {   // bioRxiv / medRxiv without a Europe PMC copy, closed-access journal papers
      c._noHtml = true; mode = "external";
      const why = /^(biorxiv|medrxiv)$/.test(c.source || "")
        ? `${c.source === "biorxiv" ? "bioRxiv" : "medRxiv"} 不允许程序下载全文，Europe PMC 也还没有收录这篇的全文。`
        : "这篇没有开放获取的全文（出版社未开放，或 Europe PMC 没有收录）。";
      docEl.className = "rd-doc ext"; updateBar();
      docEl.innerHTML = `<div class="rd-wait">${esc(why)}<br>可以在浏览器里打开原文阅读（学校网络或机构登录后可能能看全文）。<br>
        <button class="rd-btn" data-open-page>在浏览器打开原文</button></div>`;
      return;
    }
    await kp;
    if (cur !== c) return;
    render(c, d);
  }
  function close() {
    saveProgress();
    R.classList.add("hidden");
    io && io.disconnect(); io = null;
    if (pdfState) { try { pdfState.doc.destroy(); } catch { /* already gone */ } pdfState = null; }
    docEl.innerHTML = ""; cur = null; doc = null;
  }
  const isOpen = () => !R.classList.contains("hidden");

  // ---------------------------------------------------------------- HTML version
  function render(c, d) {
    doc = d; mode = "html";
    docEl.className = "rd-doc html";
    const authors = (c.authors || []).slice(0, 12).map(esc).join(", ") + ((c.authors || []).length > 12 ? " …" : "");
    const origin = d.source === "epmc"
      ? `${esc(c.doi ? "DOI " + c.doi : c.id)} · ${esc(c.venue || c.primary || "")} · 全文来自 Europe PMC（出版社提供的 XML）`
      : `arXiv:${esc(c.id)} · ${esc(c.primary || "")} · 由作者的 LaTeX 转换（arXiv HTML）`;
    docEl.innerHTML = `<header class="rd-head">
        <div class="kicker">${origin}</div>
        <h1 lang="en">${esc(c.title)}</h1><p class="rd-authors">${authors}</p>
        <p class="rd-hint">点任意段落翻译这段 · 标题旁「译」翻译整节 · 选中文字也能翻译</p></header>
      <div class="rd-body" lang="en">${d.html}</div>`;
    const body = $(".rd-body", docEl);
    // images from this computer; equation numbers; translate buttons on section headings
    for (const img of $$("img", body)) {
      img.src = abs(img.getAttribute("src"));
      img.addEventListener("error", () => {   // arXiv was slow once: ask the computer again a moment later
        if (img._retry) return; img._retry = true;
        setTimeout(() => { img.src = img.src.split("?")[0] + "?r=1"; }, 1500);
      });
    }
    for (const eq of $$(".eq[data-tag]", body)) if (eq.dataset.tag) eq.insertAdjacentHTML("beforeend", `<span class="eqn">${esc(eq.dataset.tag)}</span>`);
    for (const h of $$("section > .h", body)) if (!h.closest("#bib, .ltx_bibliography") && !/^references$/i.test(h.textContent.trim())) h.insertAdjacentHTML("beforeend", ` <button class="tr-sec" aria-label="翻译本节">译</button>`);
    for (const p of $$("p", body)) if (!p.closest("figcaption, td, th, li")) { hyphenate(p); p.classList.add("tp"); }
    buildToc(d.toc || []);
    // formulas and line breaks are done section by section as they come near, so opening stays fast
    io = new IntersectionObserver((es) => es.forEach((e) => { if (e.isIntersecting) { io.unobserve(e.target); prepare(e.target); } }),
      { root: scroller, rootMargin: "1500px 0px" });
    for (const s of chunks(body)) io.observe(s);
    const pos = ls.get("rd." + c.id, null);
    if (pos && pos.m === "html") requestAnimationFrame(() => { restoreTo(pos); });
  }
  // blocks prepared on their own: every child of the body or of a section that is not itself a section
  // (paragraphs, formulas, figures, headings), in document order
  function chunks(body) {
    return [body, ...$$("section", body)].flatMap((s) => [...s.children].filter((x) => x.tagName !== "SECTION"));
  }
  function prepare(block) {
    const all = (sel) => (block.matches(sel) ? [block] : []).concat($$(sel, block));
    for (const m of all(".m, .eq")) renderMath(m);
    if (phoneMQ.matches && window.psJustify) for (const p of all("p.tp")) if (!p.querySelector("br")) window.psJustify.apply(p);
  }
  function renderMath(el) {
    if (el._k || !window.katex) return;
    el._k = true;
    const tex = el.dataset.tex; if (!tex) return;
    const disp = el.classList.contains("eq"), tag = disp ? $(".eqn", el) : null;
    const box = document.createElement("span");
    try {
      window.katex.render(tex, box, { displayMode: disp, throwOnError: true, strict: false, trust: false, macros: { ...MACROS }, output: "html" });
    } catch { return; }   // keep arXiv's MathML
    if (disp) box.className = "eqf";   // the formula scrolls sideways if wider than the screen; the number keeps its place
    el.textContent = ""; el.appendChild(box);
    if (tag) el.appendChild(tag);
    el.classList.add("k");
    if (disp) fitEquation(box);
  }
  // a display formula wider than the column is set smaller until it fits (down to 65%); beyond that it scrolls
  function fitEquation(box) {
    const over = box.scrollWidth / Math.max(1, box.clientWidth);
    if (over <= 1.01) return;
    const scale = Math.max(0.65, 0.98 / over);
    box.style.fontSize = (scale * 100).toFixed(1) + "%";
    if (box.scrollWidth > box.clientWidth + 1) box.classList.add("wide");
  }
  function hyphenate(el) {
    const w = document.createTreeWalker(el, NodeFilter.SHOW_TEXT, { acceptNode: (n) => (n.parentElement.closest(".m, code, a.ext, .rt") ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT) });
    const nodes = []; for (let n; (n = w.nextNode());) nodes.push(n);
    for (const n of nodes) n.data = hyph(n.data);
  }

  // ---------------------------------------------------------------- table of contents, progress
  function buildToc(toc) {
    $(".rd-toclist", tocEl).innerHTML = toc.length
      ? toc.map((t) => `<a href="#${esc(t.id)}" class="t${t.level}">${esc(t.title)}</a>`).join("")
      : `<p class="muted">这篇没有章节目录</p>`;
  }
  $(".rd-tocbtn", R).addEventListener("click", () => tocEl.classList.toggle("hidden"));
  tocEl.addEventListener("click", (e) => {
    const a = e.target.closest("a"); if (!a) { if (e.target === tocEl) tocEl.classList.add("hidden"); return; }
    e.preventDefault(); tocEl.classList.add("hidden");
    jump(a.getAttribute("href").slice(1));
  });
  function jump(id) {
    const t = docEl.querySelector(`[id="${CSS.escape(id)}"]`); if (!t) return;
    prepareUpTo(t);
    scroller.scrollTo({ top: t.getBoundingClientRect().top - scroller.getBoundingClientRect().top + scroller.scrollTop - 12 });
    t.classList.add("flash"); setTimeout(() => t.classList.remove("flash"), 1400);
  }
  // jumping far ahead: lay out everything above the target first so the position does not move afterwards
  function prepareUpTo(t) {
    if (!io) return;
    for (const s of chunks($(".rd-body", docEl) || docEl)) {
      if (s.compareDocumentPosition(t) & Node.DOCUMENT_POSITION_FOLLOWING || s.contains(t)) { io.unobserve(s); prepare(s); }
    }
  }
  scroller.addEventListener("scroll", () => {
    const max = scroller.scrollHeight - scroller.clientHeight;
    bar.style.width = (max > 0 ? (100 * scroller.scrollTop) / max : 0).toFixed(1) + "%";
    clearTimeout(saveT); saveT = setTimeout(saveProgress, 600);
  }, { passive: true });
  function saveProgress() {
    if (!cur) return;
    if (mode === "pdf") { if (pdfState) ls.set("rd." + cur.id, { m: "pdf", page: currentPage() }); return; }
    // the paragraph at the top of the screen, so a different width or font size still lands in the right place
    const top = scroller.getBoundingClientRect().top + 8;
    const p = $$(".rd-body [id]", docEl).find((x) => x.getBoundingClientRect().bottom > top && x.id);
    if (p) ls.set("rd." + cur.id, { m: "html", id: p.id });
  }
  function restoreTo(pos) { if (pos.id) jump(pos.id); }

  // ---------------------------------------------------------------- taps: references, footnotes, figures, paragraphs
  docEl.addEventListener("click", (e) => {
    if (document.getSelection && !document.getSelection().isCollapsed) return;   // finishing a selection
    const t = e.target;
    if (t.closest("[data-retry]")) return open(cur);
    if (t.closest("[data-pdf]")) return open(cur, "pdf");
    const sec = t.closest(".tr-sec"); if (sec) { e.stopPropagation(); return translateSection(sec.closest("section"), sec); }
    const a = t.closest("a");
    if (a && a.classList.contains("ext")) { e.preventDefault(); return openUrl(a.href); }
    if (a && a.classList.contains("fn")) { e.preventDefault(); return showPop(`<div class="pop-k">脚注</div>${doc.notes[+a.dataset.fn] || ""}`, a); }
    if (a && a.classList.contains("ref")) { e.preventDefault(); return showRef(a); }
    const img = t.closest("figure.fig img"); if (img) return openViewer(img.src);
    const p = t.closest("p.tp, .p-tr");
    if (p) return translatePara(p.classList.contains("p-tr") ? p.previousElementSibling : p);
  });
  function showRef(a) {
    const id = decodeURIComponent(a.getAttribute("href").slice(1));
    const t = docEl.querySelector(`[id="${CSS.escape(id)}"]`);
    if (!t) return;
    if (t.matches("li")) return showPop(`<div class="pop-k">参考文献</div>${t.innerHTML}<div class="pop-acts">${searchLink(t)}</div>`, a);
    const fig = t.closest("figure, .eq, .thm, .proof");
    if (fig) {   // a figure, table, equation or theorem: show it here, with a way to go there
      const clone = fig.cloneNode(true); clone.removeAttribute("id"); $$("[id]", clone).forEach((x) => x.removeAttribute("id"));
      showPop("", a); pop.querySelector(".pop-body").appendChild(clone);
      pop.querySelector(".pop-body").insertAdjacentHTML("beforeend", `<div class="pop-acts"><button class="rd-btn" data-go="${esc(fig.id || id)}">跳到原处</button></div>`);
      $$(".m, .eq", clone).forEach((m) => { m._k = false; renderMath(m); });
      return;
    }
    jump(id);
  }
  function searchLink(li) {
    const text = li.textContent.replace(/\s+/g, " ").replace(/^\S+\s/, "").trim().slice(0, 200);
    return `<button class="rd-btn" data-q="${esc(text)}">在 Google Scholar 查这篇</button>`;
  }
  function showPop(html, anchor) {
    pop.innerHTML = `<button class="pop-x" aria-label="关闭">×</button><div class="pop-body">${html}</div>`;
    $$(".pop-body .m, .pop-body .eq", pop).forEach((m) => { m._k = false; renderMath(m); });
    pop.classList.remove("hidden");
  }
  function hidePop() { pop.classList.add("hidden"); pop.innerHTML = ""; }
  pop.addEventListener("click", (e) => {
    if (e.target.closest(".pop-x")) return hidePop();
    const go = e.target.closest("[data-go]"); if (go) { hidePop(); return jump(go.dataset.go); }
    const q = e.target.closest("[data-q]"); if (q) return openUrl("https://scholar.google.com/scholar?q=" + encodeURIComponent(q.dataset.q));
    const a = e.target.closest("a"); if (a && a.classList.contains("ext")) { e.preventDefault(); openUrl(a.href); }
    if (a && a.classList.contains("ref")) { e.preventDefault(); showRef(a); }
  });

  // ---------------------------------------------------------------- translation
  // A paragraph goes to DeepL as XML: formulas, citations and footnote marks become <x i="n"/> and come back
  // untouched; emphasis stays as <em>/<b>. The translation appears under the paragraph; tapping toggles it.
  function source(p) {   // the paragraph before justify.js split it into lines
    if (p._jsrc != null) { const d = document.createElement("p"); d.innerHTML = p._jsrc; return d; }
    return p;
  }
  function toXml(node, keep) {
    let s = "";
    for (const n of node.childNodes) {
      if (n.nodeType === 3) { s += n.data.replace(/­/g, "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;"); continue; }
      if (n.nodeType !== 1) continue;
      if (n.matches(".m, a.ref, a.fn, code, sup, sub, .jhy")) {
        if (n.matches(".jhy")) continue;
        keep.push(n.cloneNode(true)); s += `<x i="${keep.length - 1}"/>`; continue;
      }
      if (n.matches("em, i")) { s += "<em>" + toXml(n, keep) + "</em>"; continue; }
      if (n.matches("b, strong")) { s += "<b>" + toXml(n, keep) + "</b>"; continue; }
      s += toXml(n, keep);
    }
    return s;
  }
  function fromXml(xml, keep, L) {
    const div = document.createElement("div");
    div.className = "p-tr"; div.setAttribute("lang", L);
    const tpl = document.createElement("template");
    tpl.innerHTML = xml.replace(/<x\s+i="(\d+)"\s*\/?>(?:<\/x>)?/g, '<span data-x="$1"></span>');
    for (const el of [...tpl.content.querySelectorAll("*")]) {
      if (el.matches("span[data-x]")) { const k = keep[+el.dataset.x]; el.replaceWith(k ? k.cloneNode(true) : ""); }
      else if (!el.matches("em, b")) el.replaceWith(...el.childNodes);
    }
    div.appendChild(tpl.content);
    $$(".m", div).forEach((m) => { m._k = false; renderMath(m); });
    return div;
  }
  async function translatePara(p) {
    if (!p) return;
    const next = p.nextElementSibling;
    if (next && next.classList.contains("p-tr")) { next.classList.toggle("hidden"); return; }
    if (p._busy) return;
    p._busy = true; p.classList.add("busy");
    const keep = [], xml = toXml(source(p), keep);
    try {
      const r = await api("/api/translate", { method: "POST", body: { texts: [xml], xml: true }, timeout: 120000 });
      p.after(fromXml(r.texts[0], keep, langAttr(r.lang)));
    } catch (e) { trError(e); }
    finally { p._busy = false; p.classList.remove("busy"); }
  }
  async function translateSection(sec, btn) {
    if (!sec || btn.classList.contains("busy")) return;
    const ps = $$("p.tp", sec).filter((p) => !(p.nextElementSibling && p.nextElementSibling.classList.contains("p-tr")));
    if (!ps.length) { $$(".p-tr", sec).forEach((x) => x.classList.remove("hidden")); return; }
    btn.classList.add("busy");
    try {
      for (let i = 0; i < ps.length; i += 40) {
        const part = ps.slice(i, i + 40), keeps = part.map(() => []);
        const texts = part.map((p, k) => toXml(source(p), keeps[k]));
        const r = await api("/api/translate", { method: "POST", body: { texts, xml: true }, timeout: 360000 });   // forty paragraphs, a few groups, a slow free model
        part.forEach((p, k) => p.after(fromXml(r.texts[k], keeps[k], langAttr(r.lang))));
      }
    } catch (e) { trError(e); }
    finally { btn.classList.remove("busy"); }
  }

  // ---------------------------------------------------------------- PDF (papers without an HTML version)
  let pdfState = null;
  async function openPdf(c) {
    mode = "pdf";
    docEl.className = "rd-doc pdf";
    docEl.innerHTML = `<div class="rd-wait">正在取 PDF…</div>`;
    let pdfjs;
    try {
      pdfjs = await import(abs("/vendor/pdfjs/pdf.min.mjs"));
      pdfjs.GlobalWorkerOptions.workerSrc = abs("/vendor/pdfjs/pdf.worker.min.mjs");
    } catch (e) { docEl.innerHTML = `<div class="rd-wait">这台设备打不开内置 PDF 阅读器<br><button class="rd-btn" data-ext>用浏览器打开 PDF</button></div>`; return; }
    let pdf;
    try { pdf = await pdfjs.getDocument({ url: abs(`/api/ft/pdf/${c.id}`), withCredentials: true }).promise; }
    catch (e) { if (cur === c) docEl.innerHTML = `<div class="rd-wait">取 PDF 失败<br><button class="rd-btn" data-retry-pdf>再试一次</button></div>`; return; }
    if (cur !== c) { pdf.destroy(); return; }
    pdfState = { doc: pdf, pdfjs, zoom: 1, pages: [] };
    docEl.innerHTML = `<div class="rd-hint pdf-hint">PDF 版 · 长按选中文字可翻译 · 右上角可放大</div><div class="pdf-pages"></div>`;
    const wrap = $(".pdf-pages", docEl);
    const first = await pdf.getPage(1);
    const vp1 = first.getViewport({ scale: 1 });
    for (let i = 1; i <= pdf.numPages; i++) {
      const d = document.createElement("div");
      d.className = "pdf-page"; d.dataset.n = i;
      d.style.aspectRatio = `${vp1.width} / ${vp1.height}`;
      wrap.appendChild(d); pdfState.pages.push(d);
    }
    // pages are drawn as they come near and dropped again far away: a phone cannot keep 30 page bitmaps
    io = new IntersectionObserver((es) => es.forEach((e) => {
      if (e.isIntersecting) drawPage(e.target);
      else if (e.target._z) { e.target._z = 0; e.target.replaceChildren(); }
    }), { root: scroller, rootMargin: "1600px 0px" });
    pdfState.pages.forEach((d) => io.observe(d));
    const pos = ls.get("rd." + c.id, null);
    if (pos && pos.m === "pdf" && pos.page > 1) requestAnimationFrame(() => pdfState.pages[pos.page - 1]?.scrollIntoView());
  }
  async function drawPage(d) {
    const st = pdfState; if (!st) return;
    const z = st.zoom;
    if (d._z === z) return; d._z = z;
    const page = await st.doc.getPage(+d.dataset.n);
    if (pdfState !== st || d._z !== z) return;
    const w = d.clientWidth, vp0 = page.getViewport({ scale: 1 }), scale = w / vp0.width, vp = page.getViewport({ scale });
    d.style.aspectRatio = `${vp0.width} / ${vp0.height}`;
    const dpr = Math.min(window.devicePixelRatio || 1, 2) * Math.min(1, 2.2 / z);   // zoomed pages: fewer pixels per CSS px
    const canvas = document.createElement("canvas");
    canvas.width = Math.floor(vp.width * dpr); canvas.height = Math.floor(vp.height * dpr);
    await page.render({ canvasContext: canvas.getContext("2d"), viewport: vp, transform: dpr !== 1 ? [dpr, 0, 0, dpr, 0, 0] : null }).promise;
    if (pdfState !== st || d._z !== z) return;
    const tl = document.createElement("div");
    tl.className = "textLayer";
    d.style.setProperty("--scale-factor", scale);
    d.replaceChildren(canvas, tl);
    try { await new st.pdfjs.TextLayer({ textContentSource: page.streamTextContent(), container: tl, viewport: vp }).render(); }
    catch { /* text layer is optional */ }
  }
  function currentPage() {
    if (!pdfState) return 1;
    const top = scroller.getBoundingClientRect().top;
    const i = pdfState.pages.findIndex((d) => d.getBoundingClientRect().bottom > top + 40);
    return i < 0 ? 1 : i + 1;
  }
  $(".rd-zoom", R).addEventListener("click", () => {
    if (mode !== "pdf" || !pdfState) return;
    const page = currentPage();
    pdfState.zoom = pdfState.zoom === 1 ? 1.6 : pdfState.zoom === 1.6 ? 2.2 : 1;
    docEl.style.setProperty("--pdf-zoom", pdfState.zoom);
    docEl.classList.toggle("zoomed", pdfState.zoom > 1);
    pdfState.pages.forEach((d) => { d._z = 0; });
    requestAnimationFrame(() => { pdfState.pages[page - 1]?.scrollIntoView(); pdfState.pages.forEach((d) => { io.unobserve(d); io.observe(d); }); });
    toast(pdfState.zoom === 1 ? "适合宽度" : `放大 ${pdfState.zoom}×，左右滑动`);
  });
  docEl.addEventListener("click", (e) => {
    if (e.target.closest("[data-retry-pdf]")) open(cur, "pdf");
    if (e.target.closest("[data-ext]") && cur) openUrl(cur.pdf_url);
    if (e.target.closest("[data-open-page]") && cur) openUrl(cur.page_url || cur.arxiv_url);
  });

  // ---------------------------------------------------------------- header
  $(".rd-back", R).addEventListener("click", close);
  $(".rd-mode", R).addEventListener("click", () => { if (!cur) return; saveProgress(); open(cur, mode === "pdf" ? "html" : "pdf"); });
  const updateBar = () => {   // header buttons follow the mode and what this paper has
    const canPdf = !!(cur && cur.pdf_url && !/^(biorxiv|medrxiv)$/.test(cur.source || ""));
    $(".rd-mode", R).textContent = mode === "pdf" ? "网页版" : "PDF";
    $(".rd-mode", R).classList.toggle("hidden", mode === "external" || (mode === "pdf" && !!(cur && cur._noHtml)) || (mode === "html" && !canPdf));
    $(".rd-zoom", R).classList.toggle("hidden", mode !== "pdf");
    $(".rd-tocbtn", R).classList.toggle("hidden", mode !== "html");
  };
  new MutationObserver(updateBar).observe(docEl, { attributes: true, attributeFilter: ["class", "data-m"] });

  window.psReader = {
    open, close, isOpen,
    back() {   // Android back: close the card, then the table of contents, then the reader
      if (!pop.classList.contains("hidden")) { hidePop(); return true; }
      if (!tocEl.classList.contains("hidden")) { tocEl.classList.add("hidden"); return true; }
      if (isOpen()) { close(); return true; }
      return false;
    },
  };
})();
