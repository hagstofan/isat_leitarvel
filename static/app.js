(() => {
  const input = document.getElementById("q");
  const list = document.getElementById("results");
  const status = document.getElementById("status");
  const examples = document.getElementById("examples");
  let timer, seq = 0, active = -1;

  // Embed options, set in the iframe URL (e.g. /?title=0&select=1):
  //   title=0     hide the heading (for pages that have their own)
  //   examples=0  hide the example searches
  //   note=0      hide the "prototype" note
  //   select=1    the "Velja" button sends the code to the parent page (message "isat-search:select")
  //   copy=0      don't copy the picked code to the clipboard
  //   ai=0        hide the "ask AI" box under the results
  //   q=…         start with this search
  const params = new URLSearchParams(location.search);
  const off = (name) => params.get(name) === "0";
  const staticSearch = window.ISAT_STATIC;

  const opts = {
    title: !off("title"),
    examples: !off("examples"),
    note: !off("note"),
    select: params.get("select") === "1",
    copy: !off("copy"),
    ai: !staticSearch && !off("ai"),
  };
  const root = document.documentElement.classList;
  if (!opts.title) root.add("no-title");
  if (!opts.examples) root.add("no-examples");
  if (!opts.note) root.add("no-note");

  // "Not ready" notice: a modal that must be closed before the page can be used. Shown once per
  // browser session (sessionStorage can be blocked, e.g. in some iframes; then it shows every time).
  (function testNotice() {
    try { if (sessionStorage.getItem("isat-notice-seen")) return; } catch (e) { /* show it */ }
    const dlg = document.createElement("dialog");
    dlg.className = "notice";
    dlg.setAttribute("aria-labelledby", "notice-title");
    dlg.innerHTML = `
      <h2 id="notice-title">Frumgerð</h2>
      <p>Þessi leitarvél er ekki tilbúin og einungis ætluð til prófunar.</p>
      <form method="dialog"><button type="submit" autofocus>Ég skil</button></form>`;
    dlg.addEventListener("close", () => {
      try { sessionStorage.setItem("isat-notice-seen", "1"); } catch (e) { /* ignore */ }
      dlg.remove();
      input.focus();
    });
    document.body.append(dlg);
    dlg.showModal();
  })();

  const esc = (s) => s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  // Accent-insensitive fold, kept the same length as the input so highlight positions line up.
  const fold = (s) => [...s.toLowerCase()].map((c) => c.normalize("NFD")[0]).join("");

  function highlight(text, query) {
    // Same rough stemming as the server, so 'hárgreiðsla' also marks 'Hárgreiðslu-'.
    const f = fold(text), marks = new Array(text.length).fill(false);
    // The whole word if it is there, else its stem.
    const terms = fold(query).split(/\s+/).filter((t) => t.length > 1)
      .map((t) => (f.includes(t) || t.length < 6 ? t : t.slice(0, Math.max(4, t.length - 2))));
    if (!terms.length) return esc(text);
    for (const t of terms) {
      let i = f.indexOf(t);
      while (i !== -1) { marks.fill(true, i, i + t.length); i = f.indexOf(t, i + t.length); }
    }
    let out = "", open = false;
    [...text].forEach((c, i) => {
      if (marks[i] !== open) { out += marks[i] ? "<mark>" : "</mark>"; open = marks[i]; }
      out += esc(c);
    });
    return out + (open ? "</mark>" : "");
  }

  // Cut a long phrase down to the part around the first match.
  function snip(text, query, max = 80) {
    if (text.length <= max) return text;
    const t = fold(query).split(/\s+/).find(Boolean) || "";
    const i = Math.max(0, fold(text).indexOf(t.slice(0, Math.max(4, t.length - 2))));
    const start = Math.max(0, Math.min(i - 25, text.length - max));
    return (start > 0 ? "…" : "") + text.slice(start, start + max).trim() + (start + max < text.length ? "…" : "");
  }

  // What matched, when it isn't the title: an Icelandic search word or note, or an English one.
  function matchedHtml(matched, query) {
    if (!matched || !matched.length) return "";
    return `<span class="matched">${matched.map((m) =>
      `<span lang="${m.lang}">${highlight(snip(m.text, query), query)}${m.lang === "en" ? ' <span class="tag">EN</span>' : ""}</span>`
    ).join('<span class="sep"> · </span>')}</span>`;
  }

  function render(data, query) {
    active = -1;
    list.innerHTML = data.results.map((r) => `
      <li class="item"><button type="button" class="hit" data-code="${esc(r.code)}" aria-expanded="false">
        <span class="code">${esc(r.code)}</span>
        <span class="title">${highlight(r.title, query)}</span>
        <span class="path">${esc(r.section_title)}</span>
        ${matchedHtml(r.matched, query)}
      </button><div class="detail"><div class="detail-inner"><div class="detail-body"></div></div></div></li>`).join("");
    const n = data.total;
    status.textContent = !query ? "" : n === 0 ? `Engar niðurstöður fyrir „${query}“.`
      : n === 1 ? "1 niðurstaða" : `${n} niðurstöður`;
    if (openAfter) { const hit = list.querySelector(`.hit[data-code="${openAfter}"]`); openAfter = null; if (hit) toggle(hit); }
    if (ask) ask.hidden = !query;
    resize();
  }

  // Expanded result: description, includes and excludes, fetched on first open.
  const details = new Map();
  let openAfter = null;

  async function loadDetail(code) {
    if (!details.has(code)) {
      details.set(code, staticSearch
        ? staticSearch.detail(code)
        : fetch(`api/class/${encodeURIComponent(code)}`).then((r) => r.json()));
    }

    return details.get(code);
  }

  const refBtn = (r) => `<button type="button" class="ref ref-inline" data-code="${esc(r.code)}" title="${esc(r.title)}"><span>${esc(r.code)}</span></button>`;
  // A note item; lines after the first are its sub-points.
  const item = (t) => {
    const [head, ...sub] = t.split("\n");
    return `<li>${esc(head)}${sub.length ? `<ul class="sub">${sub.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}</li>`;
  };
  const paras = (text) => text.split(/\n+/).filter(Boolean).map((t) => `<p class="desc">${esc(t)}</p>`).join("");

  function detailHtml(d) {
    const pickLabel = opts.select ? "Velja" : opts.copy ? "Afrita" : "";
    const meta = [`<span>${d.path.map((p) => esc(p.title)).join(" › ")}</span>`,
      `<span lang="en">${esc(d.title_en)}</span>`,
      d.nace2.length ? `<span>NACE 2: ${d.nace2.map(esc).join(", ")}</span>` : ""].filter(Boolean).join("");
    const inc = d.includes.length ? `<section><h3>Nær til</h3><ul lang="${d.notes_lang}">${d.includes.map(item).join("")}</ul></section>` : "";
    const exc = d.excludes.length ? `<section><h3>Nær ekki til</h3><ul lang="${d.notes_lang}">${d.excludes.map((x) =>
      `<li>${esc(x.text.replace(/\n/g, "; "))} ${x.refs.map(refBtn).join("")}</li>`).join("")}</ul></section>` : "";
    const rules = d.rules ? `<details class="rules"><summary>Reglur um flokkun</summary><div lang="en">${paras(d.rules)}</div></details>` : "";
    return `<div class="meta">${meta}</div>
      ${d.description ? `<div lang="${d.notes_lang}">${paras(d.description)}</div>` : ""}
      ${inc || exc ? `<div class="cols">${inc}${exc}</div>` : ""}${rules}
      ${pickLabel ? `<div class="actions"><button type="button" class="pick" data-code="${esc(d.code)}">${pickLabel} ${esc(d.code)}</button></div>` : ""}`;
  }

  function closeAll(except) {
    list.querySelectorAll('.hit[aria-expanded="true"]').forEach((h) => {
      if (h === except) return;
      h.setAttribute("aria-expanded", "false");
      h.parentElement.classList.remove("open");
    });
  }

  async function toggle(hit) {
    const panel = hit.nextElementSibling.querySelector(".detail-body");
    const opening = hit.getAttribute("aria-expanded") !== "true";
    closeAll(hit);
    hit.setAttribute("aria-expanded", String(opening));
    hit.parentElement.classList.toggle("open", opening);
    if (opening && !panel.dataset.loaded) {
      panel.innerHTML = '<p class="desc loading">Sæki…</p>';
      try {
        panel.innerHTML = detailHtml(await loadDetail(hit.dataset.code));
        panel.dataset.loaded = "1";
      } catch {
        panel.innerHTML = '<p class="desc">Tókst ekki að sækja nánari upplýsingar.</p>';
        details.delete(hit.dataset.code);
      }
    }
    // Scroll into view once the opening animation is done.
    if (opening) setTimeout(() => hit.parentElement.scrollIntoView({ block: "nearest", behavior: "smooth" }), 240);
    resize();
  }

  // Copy the code and/or tell the parent page which code was picked.
  function pick(btn) {
    const code = btn.dataset.code;
    if (opts.copy) navigator.clipboard?.writeText(code).catch(() => {});
    if (opts.select && window.parent !== window) window.parent.postMessage({ type: "isat-search:select", code }, "*");
    btn.classList.add("done");
    btn.textContent = `${opts.copy && !opts.select ? "Afritað" : "Valið"}: ${code}`;
  }

  async function openCode(code) {
    const hit = list.querySelector(`.hit[data-code="${code}"]`);

    if (hit) {
      closeAll();
      toggle(hit);
      return;
    }

    const my = ++seq;
    status.textContent = "Sæki…";

    try {
      const detail = await loadDetail(code);
      if (my !== seq) return;

      openAfter = code;
      input.value = code;
      examples.hidden = true;
      syncUrl(code);

      render({
        total: 1,
        results: [{ ...detail, matched: [] }],
      }, code);
    } catch {
      details.delete(code);

      if (my === seq) {
        status.textContent = "Tókst ekki að sækja nánari upplýsingar.";
      }
    }
  }

  async function run(query) {
    const my = ++seq;
    examples.hidden = !!query;
    syncUrl(query);

    if (!query) {
      render({ total: 0, results: [] }, "");
      return;
    }

    try {
      status.textContent = "Leita…";

      const data = staticSearch
        ? await staticSearch.search(query)
        : await fetch(`api/search?q=${encodeURIComponent(query)}`)
            .then((r) => r.json());

      if (my === seq) {
        render(data, query);
      }
    } catch {
      if (my === seq) {
        list.innerHTML = "";
        status.textContent = "Leit tókst ekki. Reyndu aftur.";
        resize();
      }
    }
  }

  function syncUrl(query) {
    const url = new URL(location.href);
    query ? url.searchParams.set("q", query) : url.searchParams.delete("q");
    history.replaceState(null, "", url);
  }

  // Tell the parent page our height so the iframe can grow with the results.
  function resize() {
    if (window.parent === window) return;
    // body height, not scrollHeight: scrollHeight never drops below the iframe's current height.
    const height = Math.ceil(document.body.getBoundingClientRect().height);
    window.parent.postMessage({ type: "isat-search:height", height }, "*");
  }

  // Click a result to expand it; click anywhere outside the open result to close it.
  document.addEventListener("click", (e) => {
    const t = e.target;
    if (t.closest(".ask, .chat")) return;  // handled by the chat code below
    const ref = t.closest(".ref"), pickBtn = t.closest(".pick"), hit = t.closest(".hit");
    if (ref) openCode(ref.dataset.code);
    else if (pickBtn) pick(pickBtn);
    else if (hit) toggle(hit);
    else if (!t.closest(".detail")) { closeAll(); resize(); }
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && e.target !== input && !chat?.contains(e.target)) { closeAll(); resize(); }
  });
  // In an iframe, clicks on the host page can't be seen, but they take focus away from us.
  if (window.parent !== window) window.addEventListener("blur", () => { closeAll(); resize(); });

  input.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(() => run(input.value.trim()), 150);
  });

  // Arrow keys move through results, Enter picks one, Escape clears.
  input.addEventListener("keydown", (e) => {
    const hits = [...list.querySelectorAll(".hit")];
    if (e.key === "Escape") {
      if (list.querySelector('.hit[aria-expanded="true"]')) { closeAll(); resize(); return; }
      input.value = ""; run(""); return;
    }
    if (!hits.length) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      active = (active + (e.key === "ArrowDown" ? 1 : -1) + hits.length) % hits.length;
      hits.forEach((h, i) => h.classList.toggle("active", i === active));
      hits[active].scrollIntoView({ block: "nearest" });
    } else if (e.key === "Enter" && active >= 0) {
      hits[active].click();
    }
  });

  examples.addEventListener("click", (e) => {
    if (e.target.tagName !== "BUTTON") return;
    input.value = e.target.textContent;
    run(input.value);
    input.focus();
  });


  // ---- Ask AI ------------------------------------------------------------------------------
  // A box under the results opens a chat over the page. The server (/api/chat) replies with
  // text and suggested codes. A chat starts with /api/chat/start, which checks the captcha
  // (Cloudflare Turnstile, when the server has it on) and the usage limits. When a limit is hit,
  // the chat button is turned off.
  let ask = null, chat = null;
  const messages = [];  // the conversation sent to /api/chat

  if (opts.ai) {
    ask = document.createElement("div");
    ask.className = "ask";
    ask.hidden = true;
    ask.innerHTML = `
      <p class="ask-label"><strong>Fannstu ekki rétta númerið?</strong>
        Lýstu starfseminni og fáðu aðstoð gervigreindar.</p>
      <button type="button" class="ask-open">Spyrja gervigreind</button>`;
    list.after(ask);

    chat = document.createElement("div");
    chat.className = "chat";
    chat.hidden = true;
    chat.innerHTML = `
      <div class="chat-backdrop" data-close></div>
      <section class="chat-panel" role="dialog" aria-modal="true" aria-labelledby="chat-title">
        <header class="chat-head">
          <h2 id="chat-title">Spyrja gervigreind</h2>
          <span class="chat-badge" title="Prufuútgáfa: svörin geta verið röng">Prufa</span>
          <button type="button" class="chat-close" data-close aria-label="Loka">×</button>
        </header>
        <div class="chat-log" aria-live="polite"></div>
        <div class="chat-captcha"></div>
        <form class="chat-form">
          <input type="text" autocomplete="off" maxlength="2000" placeholder="Skrifaðu svar…" aria-label="Skilaboð">
          <button type="submit">Senda</button>
        </form>
      </section>`;
    document.body.append(chat);

    const askButton = ask.querySelector(".ask-open");
    const log = chat.querySelector(".chat-log");
    const chatForm = chat.querySelector(".chat-form");
    const chatInput = chatForm.querySelector("input");

    const bubble = (role, html) => {
      log.insertAdjacentHTML("beforeend", `<div class="msg ${role}">${html}</div>`);
      log.scrollTop = log.scrollHeight;
      return log.lastElementChild;
    };
    const suggestion = (s) => `
      <button type="button" class="chat-sugg" data-code="${esc(s.code)}">
        <span class="code">${esc(s.code)}</span>
        <span class="chat-sugg-title">${esc(s.title)}</span>
        <span class="chat-sugg-path">${esc(s.section_title)}</span>
      </button>`;

    // ---- Limits and captcha ----
    let session = null, siteKey = "", off = false;
    const captchaBox = chat.querySelector(".chat-captcha");
    const sendButton = chatForm.querySelector("button");
    const post = (url, body) => fetch(url, { method: "POST", headers: { "Content-Type": "application/json" },
                                             body: JSON.stringify(body) });

    function turnOff() {  // a limit was hit: no more chats from this page
      off = true;
      askButton.disabled = true;
      chatInput.disabled = sendButton.disabled = true;
      chatInput.placeholder = "";
    }

    fetch("api/chat/status").then((r) => r.json()).then((s) => {
      siteKey = s.captcha_site_key || "";
      if (!s.available) turnOff();
    }).catch(() => {});

    let turnstileLoaded = null;
    function captchaToken() {
      // Turnstile shows nothing unless it needs the user to tick a box (appearance: interaction-only).
      turnstileLoaded ??= new Promise((ok, fail) => {
        const s = document.createElement("script");
        s.src = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit";
        s.onload = ok; s.onerror = fail;
        document.head.append(s);
      });
      return turnstileLoaded.then(() => new Promise((ok, fail) => {
        captchaBox.replaceChildren();
        turnstile.render(captchaBox, {
          sitekey: siteKey, appearance: "interaction-only", language: "is",
          callback: (token) => { captchaBox.replaceChildren(); ok(token); },
          "error-callback": () => fail(new Error("captcha")),
        });
      }));
    }

    async function startSession() {
      const captcha = siteKey ? await captchaToken() : "";
      const r = await post("api/chat/start", { captcha });
      if (r.status === 429) { turnOff(); return null; }
      if (!r.ok) throw new Error(`start ${r.status}`);
      return (session = (await r.json()).session);
    }

    async function askServer(retry = true) {
      if (!session && !(await startSession())) return null;
      const r = await post("api/chat", { session, messages });
      if (r.status === 401 && retry) { session = null; return askServer(false); }  // session expired: new one
      if (r.status === 429) { turnOff(); return null; }
      if (!r.ok) throw new Error(`chat ${r.status}`);
      return r.json();
    }

    async function send(text) {
      text = text.trim();
      if (!text || off) return;
      messages.push({ role: "user", content: text });
      chatInput.placeholder = "Skrifaðu svar…";
      bubble("user", esc(text));
      const typing = bubble("assistant typing", '<span></span><span></span><span></span>');
      sendButton.disabled = true;
      try {
        const [res] = await Promise.all([
          askServer(),
          new Promise((r) => setTimeout(r, 700)),  // let the typing dots show for a moment
        ]);
        typing.remove();
        if (!res) {  // a limit was hit: the chat is turned off
          messages.pop();
          bubble("assistant error", "<p>Ekki er hægt að spjalla meira í bili.</p>");
          return;
        }
        messages.push({ role: "assistant", content: res.reply });
        bubble("assistant", `<p>${esc(res.reply)}</p>` +
          (res.suggestions.length ? `<div class="chat-suggs">${res.suggestions.map(suggestion).join("")}</div>` : ""));
        if (res.last) turnOff();
      } catch {
        typing.remove();
        messages.pop();
        bubble("assistant error", "<p>Ekki tókst að fá svar. Reyndu aftur.</p>");
      } finally {
        if (!off) { sendButton.disabled = false; chatInput.focus(); }
      }
    }

    function openChat(text = "") {
      // The conversation is kept when the chat is closed and opened again (until the page reloads).
      if (!log.children.length) {
        bubble("assistant", "<p>Lýstu starfseminni með eigin orðum og ég reyni að finna rétta atvinnugreinanúmerið.</p>");
      }
      chatInput.placeholder = messages.length ? "Skrifaðu svar…" : "Lýstu starfseminni…";
      chat.hidden = false;
      document.body.classList.add("chat-open");
      fitChat();
      log.scrollTop = log.scrollHeight;
      requestAnimationFrame(() => chat.classList.add("shown"));
      chatInput.focus();
      if (text) send(text);
      resize();
    }

    // Size of the dialog when embedded:
    // - an iframe no taller than the screen (few results) is filled, top to bottom;
    // - a taller iframe (long result list) gets the dialog in the part that is visible in the host
    //   page's window, at most one screen high. IntersectionObserver reports that part, also across
    //   domains. The host window's height can't be read across domains; the screen's available
    //   height, minus room for browser toolbars, stands in for it.
    function fitChat() {
      const panel = chat.querySelector(".chat-panel");
      panel.style.height = panel.style.marginTop = "";
      chat.classList.remove("fitted");
      if (window.parent === window) return;  // not embedded: the dialog already fits the window
      requestAnimationFrame(() => {  // after the iframe has grown to its chat-open minimum height
        const screenHeight = Math.max(480, screen.availHeight - 160);
        if (window.innerHeight <= screenHeight) return;  // short iframe: fill it
        const io = new IntersectionObserver(([entry]) => {
          io.disconnect();
          const seen = entry.intersectionRect;
          if (seen.height < 200) return;  // can't tell where it is visible: fill the iframe
          chat.classList.add("fitted");
          panel.style.marginTop = `${seen.top}px`;
          panel.style.height = `${Math.max(320, Math.min(screenHeight, seen.height) - 48)}px`;  // 24px above and below
        });
        io.observe(document.documentElement);
      });
    }

    function closeChat() {
      chat.classList.remove("shown");
      document.body.classList.remove("chat-open");
      setTimeout(() => { chat.hidden = true; resize(); }, matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : 200);
      askButton.focus();
    }

    askButton.addEventListener("click", () => openChat());
    chatForm.addEventListener("submit", (e) => {
      e.preventDefault();
      const text = chatInput.value;
      chatInput.value = "";
      send(text);
    });
    chat.addEventListener("click", (e) => {
      const sugg = e.target.closest(".chat-sugg");
      if (sugg) { closeChat(); openCode(sugg.dataset.code); return; }
      if (e.target.closest("[data-close]")) closeChat();
    });
    chat.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { e.stopPropagation(); closeChat(); }
      if (e.key === "Tab") {  // keep focus inside the dialog
        const els = [...chat.querySelectorAll("button:not([disabled]), input")];
        const i = els.indexOf(document.activeElement);
        if (e.shiftKey && i <= 0) { e.preventDefault(); els.at(-1).focus(); }
        else if (!e.shiftKey && i === els.length - 1) { e.preventDefault(); els[0].focus(); }
      }
    });
  }

  new ResizeObserver(resize).observe(document.body);

  const initial = params.get("q");
  if (initial) { input.value = initial; run(initial); }
})();
