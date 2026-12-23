(() => {
  "use strict";
  const $ = (q, el = document) => el.querySelector(q), all = (q, el = document) => [...el.querySelectorAll(q)];
  const data = JSON.parse($("#data").textContent), root = document.documentElement;
  const tip = $("#tip"), said = $("#said"), state = $("#state"), NS = "http://www.w3.org/2000/svg";
  let charts = data.charts, now = null;

  // Light or dark. The reader's choice is kept for the next visit where the browser allows it.
  const kept = { get: () => { try { return localStorage.getItem("querion-theme"); } catch { return null; } }, set: v => { try { localStorage.setItem("querion-theme", v); } catch { /* a page from a file may not keep anything */ } } };
  if (kept.get() === "light" || kept.get() === "dark") root.dataset.theme = kept.get();
  $("#theme").onclick = () => {
    const dark = root.dataset.theme ? root.dataset.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
    root.dataset.theme = dark ? "light" : "dark";
    kept.set(root.dataset.theme);
  };
  $("#print").onclick = () => print();
  let opened = [];
  addEventListener("beforeprint", () => { opened = all(".sources details:not([open])"); opened.forEach(d => { d.open = true; }); });
  addEventListener("afterprint", () => opened.forEach(d => { d.open = false; }));

  // What a point says, for a pointer, a finger or the arrow keys.
  const picture = plot => all("svg", plot).find(s => s.getClientRects().length);
  const parts = svg => charts[svg.dataset.chart].sizes[svg.dataset.size];
  const hide = () => { tip.hidden = true; all(".over").forEach(g => g.replaceChildren()); };
  const shape = (g, name, set) => { const el = document.createElementNS(NS, name); for (const k in set) el.setAttribute(k, set[k]); g.append(el); };

  function show(plot, i, speak) {
    const svg = picture(plot), part = svg && parts(svg), hit = part && part.hits[i];
    if (!hit) return hide();
    plot.dataset.at = i;
    now = plot;
    const g = $(".over", svg), [x, y, w, h] = hit.b;
    all(".over").forEach(o => o.replaceChildren());
    if (part.guide) {
      const at = hit.p.length ? hit.p[0][0] : x + w / 2;
      shape(g, "path", { d: `M${at} ${part.top}V${part.foot}`, stroke: "var(--q-axis)", "stroke-width": 1 });
    } else if (!hit.p.length) {
      shape(g, "rect", { x, y, width: w, height: h, fill: "var(--q-ink)", "fill-opacity": .06, rx: 3 });
    }
    hit.p.forEach(([px, py, c]) => shape(g, "circle", { cx: px, cy: py, r: 5.5, fill: c, stroke: "var(--q-surface)", "stroke-width": 2 }));
    const name = document.createElement("b");
    name.textContent = hit.l;
    tip.replaceChildren(name, ...hit.r.map(([colour, words, value]) => {
      const row = document.createElement("div");
      if (colour) { const dot = document.createElement("i"); dot.style.background = colour; row.append(dot); }
      if (words) { const s = document.createElement("span"); s.textContent = words; row.append(s); }
      const v = document.createElement("em");
      v.textContent = value;
      if (!words) v.style.cssText = "margin:0;padding:0";
      row.append(v);
      return row;
    }));
    tip.hidden = false;
    const box = svg.getBoundingClientRect(), k = box.width / svg.viewBox.baseVal.width;
    const ax = box.left + (hit.p.length ? hit.p[0][0] : x + w / 2) * k, ay = box.top + (hit.p.length ? Math.min(...hit.p.map(p => p[1])) : y) * k;
    const tw = tip.offsetWidth, th = tip.offsetHeight, room = 12;
    const left = ax + room + tw > innerWidth - 8 ? Math.max(8, ax - room - tw) : ax + room;
    tip.style.transform = `translate(${Math.round(left)}px,${Math.round(Math.max(8, Math.min(innerHeight - th - 8, ay - th / 2)))}px)`;
    if (speak) said.textContent = `${hit.l}. ${hit.r.map(r => [r[1], r[2]].filter(Boolean).join(": ")).join(". ")}`;
  }

  function near(plot, e) {
    const svg = picture(plot);
    if (!svg) return -1;
    const hits = parts(svg).hits, slice = e.target.closest("[data-i]");
    if (slice) return +slice.dataset.i;
    const box = svg.getBoundingClientRect(), k = svg.viewBox.baseVal.width / box.width;
    const x = (e.clientX - box.left) * k, y = (e.clientY - box.top) * k;
    let inside = hits.findIndex(({ b }) => x >= b[0] && x <= b[0] + b[2] && y >= b[1] && y <= b[1] + b[3]);
    if (inside >= 0 && hits[inside].b[2] !== 24) return inside;
    let best = 28 * k;                                      // points: the nearest one wins
    hits.forEach((h, i) => { if (h.b[2] === 24 && h.p.length) { const d = Math.hypot(h.p[0][0] - x, h.p[0][1] - y); if (d < best) { best = d; inside = i; } } });
    if (inside < 0 && parts(svg).guide && hits.length) inside = x < hits[0].b[0] ? 0 : x > hits.at(-1).b[0] ? hits.length - 1 : -1;
    return inside;
  }

  const main = $("#main");
  main.addEventListener("pointermove", e => { const plot = e.target.closest(".plot"); if (!plot || e.pointerType === "touch") return; const i = near(plot, e); i < 0 ? hide() : show(plot, i); });
  main.addEventListener("pointerdown", e => { const plot = e.target.closest(".plot"); if (!plot) return hide(); const i = near(plot, e); i < 0 ? hide() : show(plot, i); });
  main.addEventListener("pointerout", e => { if (e.pointerType !== "touch" && !(e.relatedTarget && e.relatedTarget.closest && e.relatedTarget.closest(".plot"))) hide(); });
  main.addEventListener("focusout", hide);
  main.addEventListener("focusin", e => { if (e.target.matches(".plot:focus-visible")) show(e.target, Math.min(+(e.target.dataset.at || 0), parts(picture(e.target)).hits.length - 1), true); });
  addEventListener("scroll", () => { if (!tip.hidden && now) show(now, +now.dataset.at); }, { passive: true });
  main.addEventListener("keydown", e => {
    const plot = e.target.closest(".plot");
    if (!plot) return;
    const last = parts(picture(plot)).hits.length - 1, at = +(plot.dataset.at || 0);
    const to = { ArrowRight: at + 1, ArrowDown: at + 1, ArrowLeft: at - 1, ArrowUp: at - 1, Home: 0, End: last }[e.key];
    if (e.key === "Escape") return hide();
    if (to === undefined || last < 0) return;
    e.preventDefault();
    show(plot, Math.max(0, Math.min(last, tip.hidden ? at : to)), true);
  });

  // Tables: sort by a column, and show every row.
  main.addEventListener("click", e => {
    const more = e.target.closest(".all"), head = e.target.closest("th button");
    if (more) { all("tr.more", more.previousElementSibling.matches(".table") ? more.previousElementSibling : more.parentElement).forEach(r => { r.hidden = false; r.classList.remove("more"); }); more.remove(); return; }
    if (!head) return;
    const th = head.closest("th"), table = th.closest("table"), i = th.cellIndex, body = table.tBodies[0];
    const number = th.classList.contains("number"), up = th.getAttribute("aria-sort") === "none" ? !number : th.getAttribute("aria-sort") !== "ascending";
    all("th", table).forEach(o => o.setAttribute("aria-sort", "none"));
    th.setAttribute("aria-sort", up ? "ascending" : "descending");
    const key = r => { const c = r.cells[i], v = c.dataset.v ?? c.textContent; return v === "" ? null : number ? Number(v) : v; };
    const order = new Intl.Collator(undefined, { numeric: true, sensitivity: "base" });
    const rows = [...body.rows], hidden = rows.filter(r => r.hidden).length;
    rows.map(r => [key(r), r]).sort(([a], [b]) => a === null ? (b === null ? 0 : 1) : b === null ? -1 : (number ? a - b : order.compare(a, b)) * (up ? 1 : -1))
      .forEach(([, r], n, list) => { const off = n >= list.length - hidden; r.hidden = off; r.classList.toggle("more", off); body.append(r); });
  });

  // Fresh numbers from the address the page was given. The old ones stay until the new ones are here.
  const button = $("#refresh");
  if (button && data.refresh) {
    let busy = false;
    const refresh = async () => {
      if (busy) return;
      busy = button.disabled = true;
      main.classList.add("busy");
      state.textContent = "";
      try {
        const reply = await fetch(data.refresh, { headers: { Accept: "application/json" }, credentials: "same-origin", redirect: "error", cache: "no-store" });
        if (!reply.ok) throw new Error(reply.status);
        const next = await reply.json();
        if (typeof next.main !== "string" || !Array.isArray(next.charts)) throw new Error("shape");
        hide();
        const at = scrollY;
        main.innerHTML = next.main;
        charts = next.charts;
        if (next.title) { document.title = next.title; $("#title").textContent = next.title; }
        if (next.as_of && $("#asof")) $("#asof").textContent = next.as_of;
        scrollTo(0, at);
      } catch {
        const old = $("#asof");
        state.textContent = `The numbers could not be refreshed. These are still the ones${old ? ` from ${old.textContent}` : " from before"}.`;
      }
      busy = button.disabled = false;
      main.classList.remove("busy");
    };
    button.onclick = refresh;
    if (data.every) setInterval(() => { if (!document.hidden) refresh(); }, Math.max(15, data.every) * 1000);
  }
})();
