/* PNO dropdowns, drawn inside the page.
   Every <select> in PNO stays in the page as the source of truth (its value, options, data-* and change wiring are
   unchanged), but its list is no longer the web engine's own popup window, which does not appear on some PCs.
   A click (or Enter, Space, Alt+Down, F4) opens this list instead; picking an item sets the select's value and fires the
   same input and change events a normal pick would, so every screen keeps working as before. */
(() => {
  "use strict";
  let cur = null;          // { sel, box, list, filter, items, on }

  const esc = s => String(s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

  function close(refocus) {
    if (!cur) return;
    const s = cur.sel;
    cur.box.remove();
    s.classList.remove("pdd-open");
    cur = null;
    if (refocus && document.contains(s)) s.focus({ preventScroll: true });
  }

  function pick(i) {
    if (!cur) return;
    const it = cur.items[i];
    if (!it || it.disabled) return;
    const s = cur.sel;
    close(true);
    if (s.selectedIndex === it.index) return;
    s.selectedIndex = it.index;
    s.dispatchEvent(new Event("input", { bubbles: true }));
    s.dispatchEvent(new Event("change", { bubbles: true }));
  }

  function visible() { return cur ? cur.items.filter(it => !it.hidden) : []; }

  function mark(i, scroll = true) {
    if (!cur) return;
    cur.on = i;
    cur.items.forEach((it, k) => it.el.classList.toggle("on", k === i));
    if (scroll && cur.items[i]) cur.items[i].el.scrollIntoView({ block: "nearest" });
  }

  function step(d) {
    const v = visible().filter(it => !it.disabled);
    if (!v.length) return;
    const at = v.findIndex(it => it.k === cur.on);
    const next = at < 0 ? (d > 0 ? 0 : v.length - 1) : Math.max(0, Math.min(v.length - 1, at + d));
    mark(v[next].k);
  }

  function applyFilter() {
    const q = cur.filter.value.trim().toLowerCase();
    let first = -1;
    cur.items.forEach(it => {
      it.hidden = !!q && !it.text.toLowerCase().includes(q);
      it.el.hidden = it.hidden;
      if (!it.hidden && !it.disabled && first < 0) first = it.k;
    });
    cur.groups.forEach(g => { g.el.hidden = g.items.every(it => it.hidden); });
    cur.empty.hidden = first >= 0;
    if (first >= 0) mark(first); else mark(-1);
  }

  function place() {
    if (!cur) return;
    const r = cur.sel.getBoundingClientRect(), box = cur.box;
    const vw = window.innerWidth, vh = window.innerHeight, gap = 4, edge = 8;
    const width = Math.min(Math.max(r.width, 200), vw - 2 * edge);
    box.style.minWidth = width + "px";
    box.style.maxWidth = Math.max(width, Math.min(420, vw - 2 * edge)) + "px";
    const below = vh - r.bottom - gap - edge, above = r.top - gap - edge;
    const want = Math.min(box.scrollHeight, 380);
    const up = want > below && above > below;
    const room = Math.max(120, up ? above : below);
    box.style.maxHeight = Math.min(380, room) + "px";
    const h = Math.min(want, room);
    box.style.top = (up ? Math.max(edge, r.top - gap - h) : r.bottom + gap) + "px";
    const w = box.offsetWidth;
    box.style.left = Math.max(edge, Math.min(r.left, vw - w - edge)) + "px";
    box.classList.toggle("up", up);
  }

  function open(s) {
    close(false);
    if (s.disabled || s.multiple) return;
    const box = document.createElement("div");
    box.className = "pdd";
    box.setAttribute("role", "listbox");
    const items = [], groups = [];
    let html = "", k = 0;
    const addOpt = (o, g) => {
      items.push({ k, index: o.index, text: o.textContent.trim(), disabled: o.disabled, hidden: false, group: g });
      html += `<div class="pdd-i${o.disabled ? " off" : ""}${o.index === s.selectedIndex ? " sel" : ""}" role="option" data-k="${k}">${esc(o.textContent.trim() || "\u00a0")}</div>`;
      k++;
    };
    [...s.children].forEach(c => {
      if (c.tagName === "OPTGROUP") {
        const g = { label: c.label, items: [] };
        groups.push(g);
        html += `<div class="pdd-g" data-g="${groups.length - 1}">${esc(c.label)}</div>`;
        [...c.children].forEach(o => { if (o.tagName === "OPTION" && !o.hidden) { addOpt(o, g); g.items.push(items[items.length - 1]); } });
      } else if (c.tagName === "OPTION" && !c.hidden) addOpt(c, null);
    });
    const withFilter = items.length > 8;
    box.innerHTML = (withFilter ? `<div class="pdd-f"><input type="text" placeholder="Type to find…" autocomplete="off" spellcheck="false"></div>` : "")
      + `<div class="pdd-l">${html}<div class="pdd-none" hidden>Nothing matches</div></div>`;
    document.body.appendChild(box);
    const list = box.querySelector(".pdd-l");
    list.querySelectorAll(".pdd-i").forEach(el => { items[+el.dataset.k].el = el; });
    list.querySelectorAll(".pdd-g").forEach(el => { groups[+el.dataset.g].el = el; });
    cur = { sel: s, box, list, items, groups, filter: box.querySelector(".pdd-f input"), empty: list.querySelector(".pdd-none"), on: -1 };
    s.classList.add("pdd-open");
    place();
    const selK = items.findIndex(it => it.index === s.selectedIndex);
    mark(selK >= 0 ? selK : -1);
    if (cur.filter) {
      cur.filter.addEventListener("input", applyFilter);
      cur.filter.focus({ preventScroll: true });
    } else {
      box.tabIndex = -1;
      box.focus({ preventScroll: true });
    }
    box.addEventListener("mousedown", e => { if (!e.target.closest(".pdd-f")) e.preventDefault(); });   // keep focus where it is
    box.addEventListener("mousemove", e => { const it = e.target.closest(".pdd-i"); if (it && !it.classList.contains("off")) mark(+it.dataset.k, false); });
    box.addEventListener("click", e => { const it = e.target.closest(".pdd-i"); if (it) pick(+it.dataset.k); });
    box.addEventListener("keydown", e => {
      if (e.key === "ArrowDown") { e.preventDefault(); step(1); }
      else if (e.key === "ArrowUp") { e.preventDefault(); step(-1); }
      else if (e.key === "PageDown") { e.preventDefault(); step(8); }
      else if (e.key === "PageUp") { e.preventDefault(); step(-8); }
      else if (e.key === "Home" && !cur.filter) { e.preventDefault(); step(-1e6); }
      else if (e.key === "End" && !cur.filter) { e.preventDefault(); step(1e6); }
      else if (e.key === "Enter") { e.preventDefault(); if (cur.on >= 0) pick(cur.on); else close(true); }
      else if (e.key === "Escape") { e.preventDefault(); close(true); }
      else if (e.key === "Tab") { close(false); return; }
      else if (!cur.filter && e.key.length === 1) {          // short lists: jump to the first item starting with the letter
        const v = visible().filter(it => !it.disabled);
        const at = v.findIndex(it => it.k === cur.on);
        const hit = v.slice(at + 1).concat(v.slice(0, at + 1)).find(it => it.text.toLowerCase().startsWith(e.key.toLowerCase()));
        if (hit) mark(hit.k);
      }
      e.stopPropagation();                                 // the page's own shortcuts (Esc closes a window, G jumps…) stay out of it
    });
  }

  // A press on a select opens our list instead of the engine's popup.
  document.addEventListener("mousedown", e => {
    if (cur && !cur.box.contains(e.target) && e.target !== cur.sel) close(false);
    const s = e.target.closest && e.target.closest("select");
    if (!s || e.button !== 0 || s.multiple) return;
    e.preventDefault();
    if (s.disabled) return;
    if (cur && cur.sel === s) { close(true); return; }
    s.focus({ preventScroll: true });
    open(s);
  }, true);

  // Keyboard on a closed select: the keys that would open the engine's popup open ours; arrows still change the value.
  document.addEventListener("keydown", e => {
    const s = e.target;
    if (!s || s.tagName !== "SELECT" || s.multiple || cur) return;
    if (e.key === "Enter" || e.key === " " || e.key === "F4" || (e.altKey && (e.key === "ArrowDown" || e.key === "ArrowUp"))) {
      e.preventDefault(); e.stopPropagation(); open(s);
    }
  }, true);

  // Anything that moves the page closes the list (scrolling inside the list itself is fine).
  document.addEventListener("scroll", e => { if (cur && !cur.box.contains(e.target)) close(false); }, true);
  window.addEventListener("resize", () => close(false));
  window.addEventListener("blur", () => close(false));
  // If the screen redraws and the select is gone, the list goes with it.
  new MutationObserver(() => { if (cur && !document.contains(cur.sel)) close(false); })
    .observe(document.documentElement, { childList: true, subtree: true });

  window.PNO_dropdown = { open, close, isOpen: () => !!cur };
})();
