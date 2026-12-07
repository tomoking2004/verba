"use strict";

/* The UI only mirrors the server's state. The source of truth for a session is session.json on disk. */

const $ = (id) => document.getElementById(id);
const ME = "自分", OTHER = "相手";  // SPEAKER_ME and SPEAKER_OTHER in verba/config.py
const WEEK = "日月火水木金土";
const UNTITLED = "無題の記録";  // UNTITLED in verba/store.py
const FADE = 200;  // Time for a toast to fade out (a little longer than --dur in style.css)

/* The icons are one set: drawn on a 16 grid with a 1.5 stroke, round caps and joins. In HTML, write <svg data-icon="name">. */
/* The only icons outside the set are the two glyphs inside the round play button (index.html): filled, on a 12 grid, because a stroke is too thin on a filled disc. */
const MIC = '<rect x="6" y="2" width="4" height="7.5" rx="2"/><path d="M3.5 7.5a4.5 4.5 0 0 0 9 0M8 12v2"/>';
const SPEAKER = '<path d="M2.5 6.2h2.3L8 3.5v9L4.8 9.8H2.5z"/><path d="M10.5 6a2.8 2.8 0 0 1 0 4M12.3 4.2a5.4 5.4 0 0 1 0 7.6"/>';
const SLASH = '<path d="M2.5 2.5l11 11"/>';  // Drawn over a track's icon while the track is muted
const ICONS = {
  plus: '<path d="M8 3v10M3 8h10"/>',
  gear: '<path d="M12.78 6.52 L14.50 6.88 L14.50 9.12 L12.78 9.48 L12.42 10.33 L13.39 11.81 L11.81 13.39 L10.33 12.42 L9.48 12.78 L9.12 14.50 L6.88 14.50 L6.52 12.78 L5.67 12.42 L4.19 13.39 L2.61 11.81 L3.58 10.33 L3.22 9.48 L1.50 9.12 L1.50 6.88 L3.22 6.52 L3.58 5.67 L2.61 4.19 L4.19 2.61 L5.67 3.58 L6.52 3.22 L6.88 1.50 L9.12 1.50 L9.48 3.22 L10.33 3.58 L11.81 2.61 L13.39 4.19 L12.42 5.67Z"/><circle cx="8" cy="8" r="2"/>',
  book: '<path d="M8 4.5C6.5 3.5 4.5 3.2 2.5 3.5v8.8c2-.3 4 0 5.5 1 1.5-1 3.5-1.3 5.5-1V3.5c-2-.3-4 0-5.5 1zM8 4.5v8.8"/>',
  help: '<circle cx="8" cy="8" r="6.25"/><path d="M6.3 6.4a1.75 1.75 0 1 1 2.45 1.6c-.45.2-.75.6-.75 1.1v.3M8 11.3v.2"/>',
  copy: '<rect x="5.5" y="5.5" width="8" height="8" rx="1.5"/><path d="M10.5 5.5V4A1.5 1.5 0 0 0 9 2.5H4A1.5 1.5 0 0 0 2.5 4v5A1.5 1.5 0 0 0 4 10.5h1.5"/>',
  folder: '<path d="M2.5 4.5A1.5 1.5 0 0 1 4 3h2.4l1.5 1.5H12A1.5 1.5 0 0 1 13.5 6v5.5A1.5 1.5 0 0 1 12 13H4a1.5 1.5 0 0 1-1.5-1.5z"/>',
  trash: '<path d="M3 4.5h10M6.5 4.5V3h3v1.5M4.5 4.5l.6 8a1 1 0 0 0 1 .9h3.8a1 1 0 0 0 1-.9l.6-8M6.8 7v4M9.2 7v4"/>',
  redo: '<path d="M12.5 8A4.5 4.5 0 1 1 11 4.6M11.5 2.2V5H8.7"/>',
  arrowLeft: '<path d="M13 8H3M7.5 3.5 3 8l4.5 4.5"/>',
  arrowRight: '<path d="M3 8h10M8.5 3.5 13 8l-4.5 4.5"/>',
  cross: '<path d="M4 4l8 8M12 4l-8 8"/>',
  chevron: '<path d="M4.5 6.5 8 10l3.5-3.5"/>',
  external: '<path d="M9.5 2.5h4v4M13.5 2.5 8 8M12 9.5v2.5a1.5 1.5 0 0 1-1.5 1.5h-6.5A1.5 1.5 0 0 1 2.5 12V5.5A1.5 1.5 0 0 1 4 4h2.5"/>',  // An arrow out of a box: opens a page in the browser
  mic: MIC, micOff: MIC + SLASH,
  speaker: SPEAKER, speakerOff: SPEAKER + SLASH,
  pause: '<path d="M6 3.5v9M10 3.5v9"/>',
  play: '<path d="M5 3.3v9.4L12.5 8z"/>',
  stop: '<rect x="4" y="4" width="8" height="8" rx="1"/>',
  check: '<path pathLength="1" d="M3.5 8.5l3 3 6-7"/>',
  chat: '<path d="M4 3h8A1.5 1.5 0 0 1 13.5 4.5v5A1.5 1.5 0 0 1 12 11H7.5L4.5 13.5V11H4A1.5 1.5 0 0 1 2.5 9.5v-5A1.5 1.5 0 0 1 4 3z"/>',
  more: '<circle cx="3.5" cy="8" r=".6"/><circle cx="8" cy="8" r=".6"/><circle cx="12.5" cy="8" r=".6"/>',  // Opens the menu of a row
  expand: '<path d="M9.5 2.5h4v4M13.5 2.5 9.5 6.5M6.5 13.5h-4v-4M2.5 13.5l4-4"/>',  // Gives the text the whole window
  collapse: '<path d="M13.5 6.5h-4v-4M9.5 6.5l4-4M2.5 9.5h4v4M6.5 9.5l-4 4"/>',
};
const icon = (name) => `<svg class="icon" viewBox="0 0 16 16" aria-hidden="true">${ICONS[name]}</svg>`;
for (const el of document.querySelectorAll("svg[data-icon]")) el.outerHTML = icon(el.dataset.icon);

let config = null;          // /api/config
let devices = null;         // /api/devices (asked again while the new-recording view is shown: devices come and go)
let sessions = [];          // The list
let current = null;         // The session on screen (/api/sessions/<id>)
let live = null;            // The live recording (recording in /api/state)
let model = null;           // The model (model in /api/state): the chosen one, the one in effect now, the ones out of quota, and the last switch
let heard = { session: null };  // The other side in the live recording: its loudest level, and for how long it was listened to (for the "not arriving" warning)
let hits = {};              // Sessions the search matched by an utterance (id -> the hit)

/* ---------- Common ---------- */
async function api(method, path, body) {
  const res = await fetch(path, {
    method, headers: body ? { "Content-Type": "application/json" } : {},
    body: body ? JSON.stringify(body) : undefined,
  }).catch(() => { throw new Error("アプリの内部と通信できませんでした。Verba を開き直してください"); });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || "処理に失敗しました。もう一度試してください");
  return data;
}
function esc(s) { return String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c])); }
function clock(sec) {
  const s = Math.max(0, Math.floor(sec)), h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), r = s % 60;
  const p = (n) => String(n).padStart(2, "0");
  return h ? `${h}:${p(m)}:${p(r)}` : `${p(m)}:${p(r)}`;
}
function durationLabel(sec) {
  const s = Math.floor(sec), h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60);
  if (s < 60) return `${s} 秒`;
  return h ? `${h} 時間${m ? ` ${m} 分` : ""}` : `${m} 分`;
}
const timeLabel = (d) => `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
function dateLabel(iso) {
  const d = new Date(iso);
  return `${d.getMonth() + 1}/${d.getDate()}(${WEEK[d.getDay()]}) ${timeLabel(d)}`;
}
/* The name of a model: one to choose, or one of the two streamed to as the words are spoken (the real-time transcription made the first version of a recording transcribed afterwards; the live translation, a translation made while recording). */
const modelName = (id) => [...config.models, config.realtime_model, config.live_translate_model].find((m) => m.id === id)?.name || id;
/* When an artifact was made, and by which model (HTML): the time, and apart from it the model that made most of it.
   ids holds the model of each part (a segment of a transcript, a request of a translation), in order; unit names the parts. When others made some parts, "ほか" follows, and hovering it lists the models with their counts. */
function madeLabel(iso, ids, unit = "区間") {
  const counts = new Map();
  for (const id of ids) counts.set(id, (counts.get(id) || 0) + 1);
  const ranked = [...counts].sort((a, b) => b[1] - a[1]);  // A stable sort: on a tie, the one used first leads.
  let by = "";
  if (ranked.length === 1) by = `<span>${esc(modelName(ranked[0][0]))}</span>`;
  else if (ranked.length > 1) {
    const list = ranked.map(([id, n]) => `<span class="nowrap">${esc(modelName(id))}　${n} ${unit}</span>`).join("<br>");
    by = `<span>${esc(modelName(ranked[0][0]))} <span class="why end"><span class="others" tabindex="0">ほか</span><span class="tip" role="tooltip">${list}</span></span></span>`;
  }
  return `<span>${dateLabel(iso)} 作成</span>${by}`;
}
/* When a model out of quota comes back: a time of day (with the day, when that is not today). */
function backLabel(iso) {
  const d = new Date(iso), days = Math.round((new Date(d).setHours(0, 0, 0, 0) - new Date().setHours(0, 0, 0, 0)) / 86400000);
  return `${days <= 0 ? "" : days === 1 ? "明日 " : `${d.getMonth() + 1}/${d.getDate()} `}${timeLabel(d)}`;
}
let toastTimer;
function toast(msg, error) {
  const t = $("toast");
  t.textContent = msg;  // A failure looks the same and stays longer. Its text says what happened and why, in one line.
  t.classList.remove("leaving"); t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.classList.add("leaving"); toastTimer = setTimeout(() => (t.hidden = true), FADE); }, error ? 6000 : 2600);
}
/* Only api() makes a plain Error, and its message is written for the user; any other (a bug here) is told in a fixed sentence, as the server does. */
function fail(e) {
  if (e?.constructor === Error) return toast(e.message, true);
  console.error(e);
  toast("処理に失敗しました。もう一度試してください", true);
}
/* Copy text to the clipboard. On success the button's icon turns into a check mark for a while, and done is told. */
function copyText(text, button, done) {
  return navigator.clipboard.writeText(text).then(() => {
    toast(done);
    const svg = button.querySelector("svg");
    if (!svg || svg.classList.contains("drawn")) return;
    svg.outerHTML = icon("check").replace('class="icon"', 'class="icon drawn"');
    setTimeout(() => { const now = button.querySelector("svg"); if (now) now.outerHTML = icon("copy"); }, 1600);
  }, () => toast("コピーできませんでした。ほかのアプリがクリップボードを使っています", true));
}
/* A length defined in style.css (:root), in pixels. */
const cssPx = (name) => parseFloat(getComputedStyle(document.documentElement).getPropertyValue(name));
/* A tip is kept inside the window as it is shown: it opens upwards if it would cross the bottom, and moves left if it would cross the right edge. A tip too tall for either side (a long one in a small window) moves over its label, down or up, until it is whole inside what scrolls it. */
function fitTip(tip) {
  if (tip.classList.contains("flipped")) tip.classList.remove("up", "flipped");
  tip.style.translate = "";
  const margin = cssPx("--s2");
  if (tip.getBoundingClientRect().bottom > innerHeight - margin && !tip.classList.contains("up")) tip.classList.add("up", "flipped");
  const rect = tip.getBoundingClientRect();
  const over = rect.right - (innerWidth - margin);
  let top = margin, bottom = innerHeight - margin;
  for (let box = tip.parentElement; box; box = box.parentElement) {
    if (getComputedStyle(box).overflowY === "visible") continue;
    const r = box.getBoundingClientRect();
    top = Math.max(top, r.top + margin); bottom = Math.min(bottom, r.bottom - margin);
    break;
  }
  const down = rect.top < top ? top - rect.top : rect.bottom > bottom ? Math.max(bottom - rect.bottom, top - rect.top) : 0;
  if (over > 0 || down) tip.style.translate = `${-Math.max(over, 0)}px ${down}px`;
}
for (const type of ["pointerover", "focusin"]) document.addEventListener(type, (e) => {
  const host = e.target.closest?.(".why, .help");
  const tip = host && (host.classList.contains("why") ? host.querySelector(":scope > .tip") : host.nextElementSibling);
  if (tip?.classList.contains("tip") && !tip.hidden) fitTip(tip);
});
/* A disabled button gets no pointer events, so the reason it tells is also fitted when it is written, and again when the window is resized. */
addEventListener("resize", () => { for (const tip of document.querySelectorAll(".why > .tip:not([hidden])")) fitTip(tip); });
/* A disabled button tells why (HTML) when its wrapper (.why) is hovered: a disabled control itself gets no mouse events. An empty reason enables it. */
function setWhy(button, reason) {
  const tip = button.closest(".why").querySelector(".tip");
  button.disabled = !!reason; tip.innerHTML = reason; tip.hidden = !reason;
  if (reason) requestAnimationFrame(() => fitTip(tip));
}
/* The same for a button drawn from a string. end: the button sits at the right end of its row, so the reason opens leftwards. */
const withWhy = (reason, button, end) => `<span class="why${end ? " end" : ""}">${reason ? button.replace("<button", "<button disabled") : button}<span class="tip" role="tooltip"${reason ? "" : " hidden"}>${reason}</span></span>`;
/* The form compared in a search (same as _fold in verba/store.py): full/half width and upper/lower case are not distinguished. */
const fold = (s) => s.normalize("NFKC").toLowerCase();
/* Whether a pane is scrolled to (near) its end: one that is keeps following the rows that arrive. */
const nearEnd = (pane) => pane.scrollHeight - pane.scrollTop - pane.clientHeight < 80;

/* ---------- Menus ---------- */
/* A menu opens from its button (which names it in aria-controls): under it, or, for a floating one (.float), wherever the window has room above or below it, clipped by no scrolling pane. The arrows move between its rows. A choice, Escape, and the focus leaving the menu and its button (a click elsewhere, Tab) close it. */
let menuOpen = null;    // The button of the open menu
let menuKept = false;   // The rows of an open menu are being redrawn: the focus they lose does not close it.
let menuPoint = null;   // Where the open menu was opened by a right click (placeMenu())
const menuOf = (button) => $(button.getAttribute("aria-controls"));
function showMenu(button, open, flush = true) {
  const box = menuOf(button);
  box.hidden = !open;
  button.setAttribute("aria-expanded", open);
  if (open) { menuOpen = button; placeMenu(); }
  else if (menuOpen === button) { menuOpen = menuPoint = null; if (flush) flushList(); }
}
/* Put the open floating menu at its button: its right edge at the button's, below it (or above it, where below is short of room and above has more), and inside the window.
   One opened by a right click (menuPoint) has its top left corner at the pointer instead. */
function placeMenu() {
  const box = menuOpen && menuOf(menuOpen);
  if (!box || !box.classList.contains("float")) return;
  const p = menuPoint, at = p ? { left: p.x, right: p.x, top: p.y, bottom: p.y } : menuOpen.getBoundingClientRect();
  const gap = cssPx("--s1");
  const w = box.offsetWidth, h = box.offsetHeight, below = innerHeight - at.bottom;
  const within = (v, size, room) => Math.max(gap, Math.min(v, room - size - gap));
  box.style.left = `${within(p ? at.left : at.right - w, w, innerWidth)}px`;
  box.style.top = `${within(below < h + 2 * gap && at.top > below ? at.top - gap - h : at.bottom + gap, h, innerHeight)}px`;
}
for (const ev of ["scroll", "resize"]) addEventListener(ev, placeMenu, true);
/* The arrows move the focus between the rows of a menu, round from the last to the first. */
function bindArrows(box) {
  box.addEventListener("keydown", (e) => {
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    e.preventDefault();
    const all = [...box.querySelectorAll("button")], i = all.indexOf(document.activeElement);
    all[(i + (e.key === "ArrowDown" ? 1 : all.length - 1)) % all.length].focus();
  });
}
/* Whether the focus is leaving a menu and its button for somewhere else, even another control of the same row: then the menu closes. */
const focusLeaves = (e, button) => !menuKept && !button.contains(e.relatedTarget) && !menuOf(button).contains(e.relatedTarget);
function bindMenu(button) {
  const box = menuOf(button);
  button.addEventListener("click", () => {
    const open = box.hidden;
    showMenu(button, open);
    if (open) (box.querySelector('[aria-checked="true"]') || box.querySelector("button")).focus();
  });
  bindArrows(box);
  for (const el of [button, box]) el.addEventListener("focusout", (e) => { if (focusLeaves(e, button)) showMenu(button, false); });
}

/* The confirmation dialog. Resolves to true or false by the button pressed. Closing it puts the focus back where it was: a row of the list, made again meanwhile, is found by its session. */
/* In every two-way choice the side that backs out is a plain button and the side that goes ahead is gold (the primary action there). */
function ask({ title, body, ok, cancel = "やめる" }) {
  const back = document.activeElement, place = listFocus(back);
  $("askHead").textContent = title; $("askBody").textContent = body;
  $("askOk").textContent = ok; $("askCancel").textContent = cancel;
  $("askOk").disabled = false;
  $("askModal").hidden = false;
  $("askCancel").focus();
  return new Promise((resolve) => {
    const done = (v) => {
      $("askModal").hidden = true; $("askOk").onclick = $("askCancel").onclick = null;
      (back?.isConnected ? back : listPart(place))?.focus({ preventScroll: true });
      resolve(v);
    };
    $("askOk").onclick = () => done(true);
    $("askCancel").onclick = () => done(false);
  });
}

/* ---------- List ---------- */
async function loadList() {
  sessions = await api("GET", "/api/sessions");
  renderList();
}
/* While a row's menu is open or its title is being renamed, the list is not redrawn (the row would be lost): the redraw is owed, and made when that ends. */
let listOwed = false;
let renaming = null;  // The id of the session whose title is being renamed in the list
const itemMenu = $("itemMenu");  // The menu of a row (openItemMenu())
let pressing = false;  // A pointer is down. A row it is pressing must survive until its click.
addEventListener("pointerdown", () => (pressing = true), true);
addEventListener("pointerup", () => (pressing = false), true);
/* The owed redraw is made once the focus has moved: the menu or the field ends as the focus leaves it (focusout, blur), when the focus is nowhere yet, so a redraw then would lose the row it is moving to. */
function flushList() {
  if (!listOwed) return;
  if (pressing) addEventListener("pointerup", () => setTimeout(flushList), { once: true });  // After the click it ends in
  else setTimeout(() => { if (pressing) flushList(); else if (listOwed) renderList(); });
}
/* Where the focus is in the list, so that it can be found again when the rows are made again: the row's session, and its "…" (if the focus is there or in its menu) or its button. */
function listFocus(el) {
  const row = el?.closest?.("#list .entry");
  return row && { id: row.dataset.id, part: el.closest(".more, #itemMenu") ? ".more" : ".item" };
}
const listPart = (place) => place?.id && $("list").querySelector(`.entry[data-id="${place.id}"] ${place.part}`);
function renderList() {
  if (renaming || menuOpen?.classList.contains("more")) { listOwed = true; return; }
  listOwed = false;
  const q = fold($("search").value.trim());
  const box = $("list");
  // The focus stays on the row that had it, though the rows are made again.
  const focused = listFocus(document.activeElement);
  box.after(itemMenu);  // Out of the row that held it last, before the rows go.
  box.innerHTML = "";
  showRecordingNew();
  const shown = sessions.filter((s) => !q || fold(s.title || UNTITLED).includes(q) || hits[s.id]);
  if (!shown.length) { box.innerHTML = `<div class="empty">${q ? "見つかりません" : "まだ記録がありません"}</div>`; return; }
  let lastMonth = "";
  for (const s of shown) {
    const d = new Date(s.created_at), month = `${d.getFullYear()}年${d.getMonth() + 1}月`;
    if (month !== lastMonth) { box.insertAdjacentHTML("beforeend", `<div class="group">${month}</div>`); lastMonth = month; }
    const rec = live && live.session === s.id, name = s.title || UNTITLED;
    // A row: the session's button, and the "…" over its right end, shown while the row is hovered or has focus, or is the open session.
    const row = document.createElement("div");
    row.className = "entry" + (current && current.id === s.id ? " on" : "");
    row.dataset.id = s.id;
    const state = rec ? `<span class="live">${live.paused ? "一時停止中" : "録音中"}</span>` : `<span>${durationLabel(s.duration)}</span>`;
    const hit = q && !fold(name).includes(q) ? hits[s.id] : null;
    row.innerHTML = `<button class="item" title="${esc(name)}">${icon("chat")}<span class="title"><span>${esc(name)}</span></span>
      <span class="sub"><span>${dateLabel(s.created_at)}</span>${state}${s.failed ? `<span class="failed">失敗 ${s.failed}</span>` : ""}</span>`
      + (hit ? `<span class="hit">${esc(hit.before)}<mark>${esc(hit.match)}</mark>${esc(hit.after)}</span>` : "")
      + `</button><button class="more" aria-label="「${esc(name)}」のメニュー" title="メニュー" aria-haspopup="menu" aria-expanded="false" aria-controls="itemMenu">${icon("more")}</button>`;
    row.querySelector(".item").addEventListener("click", () => openSession(s.id, hit ? hit.start : null));
    const more = row.querySelector(".more");
    more.addEventListener("click", () => (menuOpen === more ? showMenu(more, false) : openItemMenu(row, s)));
    row.addEventListener("contextmenu", (e) => {
      if (e.target.closest(".rename")) return;  // The field keeps its own menu (cut, copy, paste).
      e.preventDefault();
      if (!e.target.closest("#itemMenu")) openItemMenu(row, s, e.button === 2 ? { x: e.clientX, y: e.clientY } : null);
    });
    // The menu leaves with the focus (a click elsewhere, Tab, the row's own button): the row holds both the "…" and the open menu.
    row.addEventListener("focusout", (e) => { if (menuOpen === more && focusLeaves(e, more)) showMenu(more, false); });
    box.appendChild(row);
    if (focused && focused.id === s.id) row.querySelector(focused.part).focus({ preventScroll: true });
  }
}

/* The menu of a session in the list, opened by its "…", a right click (at the pointer) or the menu key (Shift+F10). */
const ITEM_ACTIONS = [
  { label: "名前を変える", run: (s, row) => startRename(s, row) },
  { label: "フォルダを開く", run: (s) => revealSession(s.id) },
  { label: "削除", run: (s) => deleteSession(s.id, s.title), held: (s) => (live && live.session === s.id ? "録音中は削除できません" : "") },
];
function openItemMenu(row, s, point = null) {
  const more = row.querySelector(".more"), box = itemMenu;
  if (menuOpen) showMenu(menuOpen, false, false);  // No redraw between the two menus: this row would be lost.
  row.appendChild(box);
  box.setAttribute("aria-label", `「${s.title || UNTITLED}」の操作`);
  // A row that cannot be chosen is dimmed and tells why, as a model out of quota does.
  box.innerHTML = ITEM_ACTIONS.map((a, i) => {
    const why = a.held ? a.held(s) : "";
    return `<span class="why"><button role="menuitem" data-i="${i}"${why ? ' aria-disabled="true"' : ""}>${a.label}</button>`
      + `<span class="tip" role="tooltip"${why ? "" : " hidden"}>${why}</span></span>`;
  }).join("");
  menuPoint = point;
  showMenu(more, true);
  box.querySelector("button").focus();
  box.onclick = (e) => {
    const b = e.target.closest("button");
    if (!b || b.hasAttribute("aria-disabled")) return;
    // The action runs before the menu closes: closing it makes the redraw the list owes, and renaming must have claimed the row by then.
    more.focus();
    ITEM_ACTIONS[+b.dataset.i].run(s, row);
    showMenu(more, false);
  };
}
bindArrows(itemMenu);
/* Renaming in the list: a field over the title of the row. Enter or leaving it saves; Escape gives up. The rows are not redrawn on saving, so that a row being clicked meanwhile survives: the new title is written into the row and the list it was drawn from. */
function startRename(s, row) {
  const field = document.createElement("input");
  field.className = "rename"; field.value = s.title; field.placeholder = UNTITLED; field.setAttribute("aria-label", "タイトル");
  row.classList.add("renaming"); row.appendChild(field);
  renaming = s.id;
  field.focus(); field.setSelectionRange(0, field.value.length, "backward");  // All chosen, its start in view
  let given = false, keyed = false;  // Given up (Escape); ended from the keyboard, so the focus goes back to the row.
  field.addEventListener("keydown", (e) => {
    if (e.key === "Enter") { keyed = true; field.blur(); }
    if (e.key === "Escape") { e.stopPropagation(); given = keyed = true; field.blur(); }
  });
  field.addEventListener("blur", () => {
    const title = field.value.trim(), changed = !given && title !== s.title;
    row.classList.remove("renaming"); field.remove();
    renaming = null;
    if (keyed) row.querySelector(".item").focus();
    if (changed) {
      // The list may have been loaded again meanwhile: the title goes into the session it holds now, too.
      for (const held of new Set([s, sessions.find((x) => x.id === s.id)])) if (held) held.title = title;
      row.querySelector(".item .title span").textContent = row.querySelector(".item").title = title || UNTITLED;
      if (current?.id === s.id) { current.title = title; $("title").value = $("title").title = title; }
      addSave(api("PATCH", `/api/sessions/${s.id}`, { title }).then(() => {}, (e) => { fail(e); listOwed = true; loadList().catch(() => {}); }));
    }
    flushList();
  });
}
/* The button above the list starts a recording or, while one runs, leads to it. The way back carries the recording mark; with that session on screen, the mark is in its recording bar and the button rests. */
function showRecordingNew() {
  const button = $("recordingNew"), here = !!(live && current && current.id === live.session), mode = !live ? "new" : here ? "here" : "away";
  setWhy(button, here ? "録音中の記録を、いま開いています" : "");
  button.classList.toggle("paused", !!(live && live.paused));
  if (button.dataset.mode === mode) return;
  button.dataset.mode = mode;
  button.innerHTML = `${{ new: icon("plus"), away: '<i class="dot"></i>', here: "" }[mode]}<span>${live ? "録音中の記録へ" : "新しく録音"}</span>`;
}
/* The search looks in titles and utterances. Titles are filtered on the spot; utterances are searched by the server and added when the answer arrives. */
let searchSeq = 0;
$("search").addEventListener("input", async () => {
  const q = $("search").value.trim(), seq = ++searchSeq;
  $("searchClear").hidden = !$("search").value;
  hits = {};  // The hits of the previous term do not apply to this one.
  renderList(); markFound();
  if (!q) return;
  try {
    const found = await api("GET", `/api/sessions?q=${encodeURIComponent(q)}`);
    if (seq !== searchSeq) return;
    hits = Object.fromEntries(found.filter((s) => s.hit).map((s) => [s.id, s.hit]));
    renderList();
  } catch (e) { /* The list is already filtered by title. */ }
});
function clearSearch() { $("search").value = ""; $("search").dispatchEvent(new Event("input")); }
$("searchClear").addEventListener("click", () => { clearSearch(); $("search").focus(); });
$("search").addEventListener("keydown", (e) => {
  if (e.key === "Enter") $("list").querySelector(".item")?.click();
  if (e.key === "Escape" && $("search").value) clearSearch();
});
/* Mark the search term in the open transcript (the text is left untouched; only ranges are highlighted). */
function markFound() {
  if (!CSS.highlights) return;
  const q = fold($("search").value.trim()), ranges = [];
  if (q) for (const el of document.querySelectorAll("#transcriptRows .text")) {
    const node = el.firstChild;
    if (!node || node.nodeType !== Node.TEXT_NODE) continue;
    const text = fold(node.data);
    if (text.length !== node.data.length) continue;  // Folding changed the length, so positions are off: no highlight.
    for (let i = text.indexOf(q); i >= 0; i = text.indexOf(q, i + q.length)) {
      const range = new Range(); range.setStart(node, i); range.setEnd(node, i + q.length); ranges.push(range);
    }
  }
  if (ranges.length) CSS.highlights.set("found", new Highlight(...ranges)); else CSS.highlights.delete("found");
}

/* ---------- Switching views ---------- */
function show(view) {
  for (const id of ["newView", "sessionView", "emptyView"]) $(id).hidden = id !== view;
  if (view !== "sessionView") setZoom(false);
}
/* Leave the session on screen (if any) for another view. */
function leaveSession(view) { opening++; current = null; releaseAudio(); renderList(); show(view); }
function showNew() {
  leaveSession("newView");
  fillDevices(); refreshDevices();
  $("liveOn").checked = config.settings.live; $("liveOff").checked = !config.settings.live;
  showNewStreams();
  showNewMute();
  $("recordingStart").disabled = !!live;
  $("newTitle").focus();
}
$("recordingNew").addEventListener("click", () => (live ? openSession(live.session) : showNew()));

let devicesShown = "";  // The device list the two selects were filled from
function fillDevices() {
  const { settings } = config;
  const fill = (sel, items, chosen, fallback) => {
    sel.innerHTML = `<option value="">Windows の既定（${esc(items.find((d) => d.id === fallback)?.name || "なし")}）</option>`
      + items.map((d) => `<option value="${esc(d.id)}">${esc(d.name)}</option>`).join("");
    sel.value = items.some((d) => d.id === chosen) ? chosen : "";
  };
  fill($("micSelect"), devices.mics, settings.mic, devices.default_mic);
  fill($("speakerSelect"), devices.speakers, settings.speaker, devices.default_speaker);
  $("echoCheck").setAttribute("aria-checked", switchShown("echo_removal"));
  devicesShown = JSON.stringify(devices);
}
/* Ask for the devices again, and refill the selects if they changed (not while one of them has focus: it may be open). */
async function refreshDevices() {
  try { devices = await api("GET", "/api/devices"); } catch (e) { return; }
  if (JSON.stringify(devices) !== devicesShown && !document.activeElement?.matches("#micSelect, #speakerSelect")) fillDevices();
}
for (const id of ["micSelect", "speakerSelect"]) $(id).addEventListener("blur", refreshDevices);
/* A switch of a setting shows its new state at once, and saves it. What is asked and not saved yet stands over the setting wherever the switch is drawn again (a poll redraws it), until every request of that setting is answered; then the switch shows what was saved, so a save that failed puts it back. */
const switchAsked = {}, switchOpen = {};
const switchShown = (key) => (key in switchAsked ? switchAsked[key] : config.settings[key]);
async function flipSwitch(id, key) {
  const b = $(id), on = b.getAttribute("aria-checked") !== "true";
  b.setAttribute("aria-checked", switchAsked[key] = on);
  switchOpen[key] = (switchOpen[key] || 0) + 1;
  await saveSettings({ [key]: on });
  if (--switchOpen[key]) return;
  delete switchAsked[key];
  b.setAttribute("aria-checked", config.settings[key]);
  showNewStreams();  // A stream's switch also shows off while its model is out of quota.
}
$("echoCheck").addEventListener("click", () => flipSwitch("echoCheck", "echo_removal"));
$("micSelect").addEventListener("change", () => saveSettings({ mic: $("micSelect").value || null }));
$("speakerSelect").addEventListener("change", () => saveSettings({ speaker: $("speakerSelect").value || null }));
for (const id of ["liveOn", "liveOff"]) $(id).addEventListener("change", () => saveSettings({ live: $("liveOn").checked }));
/* Each request waits for the one before it, so the answers (the whole settings) arrive in the order asked, and the last one holds. */
let settingsSent = Promise.resolve();
function saveSettings(changes) {
  return (settingsSent = settingsSent.then(() => api("POST", "/api/settings", changes)).then((s) => { config.settings = s; }, fail));
}

/* ---------- Theme ---------- */
/* A theme is a ground and a metal, worn by the screen and the icon together. Each choice in the settings is the icon in its theme; the name of the one pointed at, or else of the one worn, stands by the heading. */
function buildThemes() {
  $("themes").innerHTML = config.themes.map((t) =>
    `<button type="button" class="theme" data-theme="${t.id}" aria-label="${esc(t.name)}"><img src="icon.svg?theme=${t.id}" alt=""></button>`).join("");
}
const themeName = (id) => { $("themeName").textContent = config.themes.find((t) => t.id === id).name; };
function showTheme(id) {
  document.documentElement.dataset.theme = id;
  for (const img of document.querySelectorAll(".brand img")) img.src = `icon.svg?theme=${id}`;
  document.querySelector('link[rel="icon"]').href = `icon.svg?theme=${id}`;
  for (const b of $("themes").children) b.setAttribute("aria-pressed", b.dataset.theme === id);
  themeName(id);
}
let themeAsked = 0;  // Count of the choices made, so that only the answer to the last one is shown
$("themes").addEventListener("click", async (e) => {
  const b = e.target.closest(".theme");
  if (!b) return;
  const asked = ++themeAsked;
  showTheme(b.dataset.theme);  // At once; the title bar and the window's icon follow when the server has it.
  await saveSettings({ theme: b.dataset.theme });
  if (asked === themeAsked) showTheme(config.settings.theme);  // The one saved (the old one, if saving failed)
});
for (const type of ["mouseover", "focusin"]) $("themes").addEventListener(type, (e) => { const b = e.target.closest(".theme"); if (b) themeName(b.dataset.theme); });
for (const type of ["mouseleave", "focusout"]) $("themes").addEventListener(type, () => themeName(config.settings.theme));

/* ---------- Model ---------- */
/* The two fields (new recording, session) show the one setting, as the name of the model in effect: the chosen one, or the one that stands in for it while it is out of quota. Their menus list every model. One out of quota cannot be chosen, and tells why when hovered or focused. */
let noticeSeen;  // seq of the last switch of model told. Unset until the first poll, whose notice is old news.
function showModel(m) {
  const was = model && noModel() + noModel(true);
  model = m;
  const seq = m.notice ? m.notice.seq : null;
  if (noticeSeen !== undefined && m.notice && seq !== noticeSeen) toast(m.notice.text, true);
  noticeSeen = seq;
  fillModels();
  if (current && was !== null && noModel() + noModel(true) !== was) redrawSession();  // What asks Gemini can be pressed, or no longer.
}
const backSentence = (iso) => `<span class="nowrap">${backLabel(iso)} に回復します</span>`;
/* Why nothing can be asked of Gemini now (HTML): every model is out of today's quota. Empty while one can answer.
   careful: for the proper-noun fix, which only the models marked careful in MODELS (verba/config.py) may do. */
function noModel(careful = false) {
  const until = model ? config.models.filter((m) => !careful || m.careful).map((m) => model.blocked[m.id]) : [];
  const which = careful ? "固有名詞の直しに使えるモデルが、どれも" : "すべてのモデルが";
  return until.length && until.every(Boolean) ? `${which}今日の利用上限に達しました。${backSentence(until.sort()[0])}` : "";
}
function fillModels() {
  const shown = JSON.stringify([model.active, model.blocked]);
  for (const button of document.querySelectorAll("button[data-model]")) {
    if (button.dataset.shown === shown) continue;
    button.dataset.shown = shown;
    button.firstElementChild.textContent = modelName(model.active);
    button.setAttribute("aria-label", `モデル：${modelName(model.active)}`);
    const box = menuOf(button), focused = [...box.querySelectorAll("button")].indexOf(document.activeElement);
    menuKept = true;
    // The reason of the last row opens upwards: below it is the edge of the menu, and maybe of the window.
    box.innerHTML = config.models.map((m, i) => {
      const until = model.blocked[m.id];
      return `<span class="why"><button role="menuitemradio" aria-checked="${m.id === model.active}"${until ? ' aria-disabled="true"' : ""} data-id="${esc(m.id)}">${icon("check")}<span><b>${esc(m.name)}</b><small>${esc(m.note)}</small></span></button>`
        + `<span class="tip${i && i === config.models.length - 1 ? " up" : ""}" role="tooltip"${until ? "" : " hidden"}>${until ? `今日の利用上限に達しました。${backSentence(until)}` : ""}</span></span>`;
    }).join("");
    if (focused >= 0) box.querySelectorAll("button")[focused].focus();
    menuKept = false;
  }
  placeMenu();
}
for (const button of document.querySelectorAll("button[data-model]")) {
  bindMenu(button);
  menuOf(button).addEventListener("click", async (e) => {
    const row = e.target.closest("button");
    if (!row || row.hasAttribute("aria-disabled")) return;
    button.focus(); showMenu(button, false);
    await saveSettings({ model: row.dataset.id });
    pollState();
  });
}

/* ---------- Muting a track ---------- */
/* A muted track records silence. It can be muted before the recording starts (the new-recording view keeps the choice until the start) and at any moment while recording. */
const TRACK_NAMES = { me: "自分の声", other: "相手の声" };
/* A muted track's icon is struck through, and its button filled with pearl white (it lifts a hold when pressed). */
function showMute(button, muted) {
  if (button.dataset.muted === String(muted)) return;
  const track = button.dataset.track, glyph = track === "me" ? "mic" : "speaker";
  button.dataset.muted = muted;
  button.querySelector("svg").outerHTML = icon(muted ? `${glyph}Off` : glyph);
  button.classList.toggle("muted", muted);
  button.setAttribute("aria-pressed", muted);
  button.title = muted ? `${TRACK_NAMES[track]}のミュートを解除` : `${TRACK_NAMES[track]}をミュート`;
  button.setAttribute("aria-label", button.title);
}
const newMute = { me: false, other: false };
function showNewMute() { for (const b of [$("newMuteMe"), $("newMuteOther")]) showMute(b, newMute[b.dataset.track]); }
for (const b of [$("newMuteMe"), $("newMuteOther")]) b.addEventListener("click", () => { newMute[b.dataset.track] = !newMute[b.dataset.track]; showNewMute(); });
const muteAsked = {};  // Mutes asked of the server and not answered yet. Until then they stand over what a poll says.
const muteOpen = { me: 0, other: 0 };  // How many mute requests of each track are unanswered: the last one asked stands until all are answered.
const muteSent = { me: Promise.resolve(), other: Promise.resolve() };  // The last mute request of each track. The next waits for it, so the server ends with the last one asked.
for (const b of [$("muteMe"), $("muteOther")]) b.addEventListener("click", async () => {
  const track = b.dataset.track, muted = !live.muted[track];
  muteAsked[track] = live.muted[track] = muted; renderRecordingBar();
  muteOpen[track]++;
  muteSent[track] = muteSent[track].then(() => api("POST", "/api/recording/mute", { [track]: muted })).catch(fail);
  await muteSent[track];
  if (!--muteOpen[track]) delete muteAsked[track];
  pollState();
});

/* ---------- Real-time transcription and translation ---------- */
/* Each track not muted can also be streamed as it is recorded: to the real-time model, whose words appear in the transcript as they are spoken, and to the live translation model, whose translation appears in the translation tab. Each is turned on or off for the next recording (new-recording view) and at any moment while recording (the recording bar); both save the setting. While its model is out of its free quota, it cannot be turned on: its switch stays, dimmed, and tells why beside itself. */
const NO_STREAM = { on: false, status: {}, interim: {}, notice: null };
const STREAMS = {
  realtime: { button: "realtime", newButton: "newRealtime", path: "/api/recording/realtime", setting: "realtime", model: () => config.realtime_model, what: "文字起こし" },
  translation: { button: "liveTranslate", newButton: "newLiveTranslate", path: "/api/recording/live-translate", setting: "live_translate", model: () => config.live_translate_model, what: "翻訳" },
};
/* Why a stream cannot be turned on now (HTML), or "" when it can: short, as it stands beside the switch, and worded as the same state is in the settings. */
function streamBlocked(kind) {
  const until = model?.blocked[STREAMS[kind].model().id];
  return until ? `上限に到達<span class="nowrap">（${backLabel(until)} に回復）</span>` : "";
}
/* A switch that cannot be turned on stays in view, dimmed, and tells why in the small words on its left (which describe it). An empty reason enables it. */
function setReason(button, reason) {
  const note = $(button.getAttribute("aria-describedby"));
  button.disabled = !!reason;
  if (note.innerHTML !== reason) note.innerHTML = reason;
  note.hidden = !reason;
}
/* Out of quota, it does not start with the next recording (the setting is kept for when it comes back), so it shows off. */
function showNewStreams() {
  for (const [kind, st] of Object.entries(STREAMS)) {
    const button = $(st.newButton), why = streamBlocked(kind);
    setReason(button, why);
    button.setAttribute("aria-checked", !why && switchShown(st.setting));
  }
  showLanguage($("newLiveLanguage"), config.settings.live_language);
}
for (const st of Object.values(STREAMS)) $(st.newButton).addEventListener("click", () => flipSwitch(st.newButton, st.setting));
function showStream(kind) {
  const st = STREAMS[kind], b = $(st.button), s = live[kind], on = s.on;
  // While a stream connects (or connects again after losing its connection), a spinner takes the place of the switch's knob.
  const waiting = on ? Object.values(s.status).find((x) => x === "connecting" || x === "retrying") || "" : "";
  const why = on ? "" : streamBlocked(kind), shown = `${on} ${waiting} ${!!why}`;
  setReason(b, why);
  if (b.dataset.shown === shown) return;
  b.dataset.shown = shown;
  b.querySelector(".knob").innerHTML = waiting ? '<span class="spinner"></span>' : "";
  b.setAttribute("aria-checked", on);
  b.title = why ? "" : waiting === "retrying" ? "Gemini に接続し直しています" : waiting ? "Gemini に接続しています"
    : `リアルタイムの${st.what}を${on ? "止める" : "始める"}`;
}
/* What is asked of the server and not answered yet stands over what a poll says, until every request is answered (the last one asked stands); each request waits for the one before it, so the server ends with the last one asked. */
const streamAsked = {}, streamOpen = { realtime: 0, translation: 0 }, streamSent = { realtime: Promise.resolve(), translation: Promise.resolve() };
async function askStream(kind, change) {
  const st = STREAMS[kind];
  streamAsked[kind] = { ...streamAsked[kind], ...change }; Object.assign(live[kind], change); renderRecordingBar();
  if (change.language) { showLanguage($("newLiveLanguage"), change.language); if (current && current.id === live.session) renderTranslation(); }
  streamOpen[kind]++;
  // Only what changes is sent: a new language leaves the stream on or off as the server has it (off while out of quota, its setting kept).
  streamSent[kind] = streamSent[kind].then(() => api("POST", st.path, change)).then(() => {
    if ("on" in change) config.settings[st.setting] = change.on;
    if (change.language) config.settings.live_language = change.language;
  }, fail);
  await streamSent[kind];
  if (!--streamOpen[kind]) delete streamAsked[kind];
  pollState();
}
for (const kind of Object.keys(STREAMS)) $(STREAMS[kind].button).addEventListener("click", () => askStream(kind, { on: !live[kind].on }));
const streamNoticeSeen = {};  // seq of the last time each stream gave up, told. Unset until the first poll, whose notice is old news.
function tellStreamGaveUp(kind, s) {
  const notice = s?.notice;
  if (!(kind in streamNoticeSeen)) streamNoticeSeen[kind] = notice ? notice.seq : null;
  else if (notice && notice.seq !== streamNoticeSeen[kind]) { streamNoticeSeen[kind] = notice.seq; toast(notice.text, true); }
}

/* The language the live recording is translated into in real time: the one it was given, else the setting. */
const liveInto = () => live.translation.language || config.settings.live_language;
/* A button that names the language translated into, and its menu with a check mark at that language. The rows are drawn once and only their marks change after, so that a redraw (at each poll, as the transcript arrives) does not close the open menu. */
function showLanguage(button, code) {
  button.firstElementChild.textContent = intoLabel(code);
  button.setAttribute("aria-label", `訳す先：${config.languages[code]}`);
  const menu = menuOf(button);
  if (!menu.children.length) menu.innerHTML = Object.keys(config.languages).map((c) =>
    `<button role="menuitemradio" data-language="${c}">${icon("check")}<span>${intoLabel(c)}</span></button>`).join("");
  for (const row of menu.children) row.setAttribute("aria-checked", row.dataset.language === code);
}
/* The language translated into in real time: chosen after the name of the translation's row, in the new-recording view and in the recording bar alike. While recording, a new choice applies at once (the streams start again into it). */
for (const id of ["newLiveLanguage", "liveLanguage"]) {
  const button = $(id);
  bindMenu(button);
  menuOf(button).addEventListener("click", (e) => {
    const row = e.target.closest("button");
    if (!row) return;
    button.focus(); showMenu(button, false);
    const language = row.dataset.language;
    if (live) askStream("translation", { language });
    else { config.settings.live_language = language; showLanguage(button, language); saveSettings({ live_language: language }); }
  });
}

/* The words each track is in the middle of (not final yet) follow the last utterance, faint: in the transcript, the words being spoken; in the translation, the words being translated. They change twice a second, so only their rows are redrawn, without motion. */
const TRACK_OF = { [ME]: "me", [OTHER]: "other" }, SPEAKER_OF = { me: ME, other: OTHER };
const INTERIMS = [{ box: "interim", pane: "transcriptPane", kind: "realtime" }, { box: "translationInterim", pane: "translationPane", kind: "translation" }];
let interimRefresh = null;  // The session asked again when the words of a track ended: they have become an utterance.
function showInterim(settled = false) {
  for (const { box: id, pane: paneId, kind } of INTERIMS) {
    const box = $(id);
    if (!box || !current) continue;
    const s = live && live.session === current.id ? live[kind] : NO_STREAM, words = s.on ? s.interim : {};
    const rows = Object.fromEntries([...box.children].map((el) => [el.dataset.track, el]));
    // Ended words stay until the session that holds them as an utterance is drawn, so that they never blink out.
    if (!settled && !interimRefresh && Object.keys(rows).some((k) => !words[k])) {
      interimRefresh = refreshSession(false).finally(() => { interimRefresh = null; showInterim(true); });
    }
    const pane = $(paneId), nearBottom = nearEnd(pane);
    // The track that spoke last goes first: its words go on from its last utterance.
    let prev = box.dataset.after, i = 0;
    for (const k of TRACK_OF[prev] === "other" ? ["other", "me"] : ["me", "other"]) {
      let el = rows[k];
      const text = words[k] || (el && !settled ? el.lastChild.textContent : "");
      if (!text) { el?.remove(); continue; }
      if (!el) {
        el = document.createElement("div");
        el.dataset.track = k;
        el.innerHTML = `<span class="time"></span><span class="speaker ${k}">${SPEAKER_OF[k]}</span><div class="text"></div>`;
      }
      if (box.children[i] !== el) box.insertBefore(el, box.children[i] || null);
      el.className = "utterance interim" + (prev === SPEAKER_OF[k] ? " continued" : "");
      if (el.lastChild.textContent !== text) el.lastChild.textContent = text;
      prev = SPEAKER_OF[k]; i++;
    }
    if (nearBottom) pane.scrollTop = pane.scrollHeight;
  }
}

/* ---------- Recording ---------- */
/* Before the first recording, the user is told once that what is recorded goes to Gemini. Backing out asks again next time. */
async function toldOfSending() {
  if (config.settings.send_notice_seen) return true;
  const ok = await ask({
    title: "録音の内容を Gemini に送ってよいですか",
    body: "文字起こし・翻訳・要約のため、録音した音声と文字は Google の Gemini API に送られます。無料枠では、送った内容が Google のサービス改善に使われることがあります。会話の相手にも、録音の了承を得てください。",
    ok: "了承して録音",
  });
  if (ok) await saveSettings({ send_notice_seen: true });
  return ok;
}
$("recordingStart").addEventListener("click", async () => {
  if (!(await toldOfSending())) return;
  $("recordingStart").disabled = true;
  try {
    const s = await api("POST", "/api/recording/start", { title: $("newTitle").value, memo: $("newMemo").value, muted: newMute });
    $("newTitle").value = ""; $("newMemo").value = "";
    newMute.me = newMute.other = false;  // A mute is chosen for one recording: the next one starts with both tracks on.
    await pollState();
    await loadList();
    await openSession(s.id);
  } catch (e) { fail(e); $("recordingStart").disabled = false; }
});
$("recordingPause").addEventListener("click", () => api("POST", live && live.paused ? "/api/recording/resume" : "/api/recording/pause").then(pollState).catch(fail));
$("recordingStop").addEventListener("click", async () => {
  $("recordingStop").disabled = true;
  // A stop that fails has still ended the session, so the screen is brought up to date either way.
  const redraw = async () => { await pollState(); await loadList(); await refreshSession(true); };
  try { await api("POST", "/api/recording/stop"); await redraw(); toast("録音を保存しました"); }
  catch (e) { fail(e); redraw().catch(() => {}); }
  finally { $("recordingStop").disabled = false; }
});

function renderRecordingBar() {
  const mine = live && current && live.session === current.id;
  $("recordingBar").hidden = !mine;
  if (!mine) { $("recordingWarning").hidden = true; return; }
  $("recordingState").className = "recording-state" + (live.paused ? " paused" : "");
  $("recordingLabel").textContent = live.paused ? "一時停止中" : "録音中";
  $("recordingClock").textContent = clock(live.seconds);
  const pause = $("recordingPause");
  if (pause.dataset.paused !== String(live.paused)) {
    pause.dataset.paused = live.paused;
    pause.innerHTML = live.paused ? `${icon("play")}<span>再開</span>` : `${icon("pause")}<span>一時停止</span>`;
    pause.className = live.paused ? "pearl" : "";
  }
  showRecordingProgress();
  showInterim();
  showMute($("muteMe"), live.muted.me);
  showMute($("muteOther"), live.muted.other);
  showStream("realtime");
  showStream("translation");
  showTranslationProgress();
  showLanguage($("liveLanguage"), liveInto());
  const level = (v, muted) => `scaleX(${live.paused || muted ? 0 : Math.min(1, Math.sqrt(v) * 2.6)})`;
  $("levelMe").style.transform = level(live.levels.me, live.muted.me);
  $("levelOther").style.transform = level(live.levels.other, live.muted.other);
  // Each input records, waits for its device to answer, or has stopped (errors).
  const errs = live.levels.errors, waits = live.levels.waiting;
  const waiting = (k) => waits[k] && !errs[k];
  let warn = "";
  // Why an input stopped (the exception text) is in app.log. The UI says what happened and what is still being recorded.
  if ((errs.mic || waits.mic) && (errs.speaker || waits.speaker) && (waiting("mic") || waiting("speaker"))) warn = "録音がまだ始まっていません。Windows の音声のデバイスの応答を待っています";
  else if (errs.mic && errs.speaker) warn = "録音できなくなりました。マイクとパソコンの音声のどちらも使えません";
  else if (waiting("mic")) warn = "マイクからまだ録音できていません。デバイスの応答を待つ間、相手の声だけを<span class=\"nowrap\">録っています</span>";
  else if (waiting("speaker")) warn = "パソコンの音声をまだ録音できていません。デバイスの応答を待つ間、自分の声だけを<span class=\"nowrap\">録っています</span>";
  else if (errs.mic) warn = "マイクから録音できなくなりました。相手の声だけを録り続けています";
  else if (errs.speaker) warn = "パソコンの音声を録音できなくなりました。自分の声だけを録り続けています";
  else if (!live.muted.other && heard.seconds > 45 && heard.peak < 0.002) warn = `相手の声がまだ届いていません。通話の音が「${esc(live.devices.speaker)}」から出ているか<span class="nowrap">確かめてください</span>`;
  const box = $("recordingWarning"), appeared = box.hidden && !!warn;
  box.innerHTML = warn && `<p>${warn}</p>`; box.hidden = !warn;
  if (appeared) box.scrollIntoView({ block: "nearest" });  // In a short window it hides below the bar, so scroll it into view when it appears.
}

/* ---------- Showing a session ---------- */
/* at: the start (seconds) of the utterance a search hit. If given, the transcript scrolls to that row. */
let opening = 0;  // Counts the changes of view. An answer that arrives after a later change is dropped.
async function openSession(id, at = null) {
  const turn = ++opening;
  let s;
  try { s = await api("GET", `/api/sessions/${id}`); }
  catch (e) {
    if (turn !== opening) return;
    fail(e); await loadList();
    if (turn === opening) showEmpty();
    return;
  }
  if (turn !== opening) return;
  if (current?.id !== s.id) setZoom(false);  // A zoom is for the session it was asked on.
  current = s;
  show("sessionView"); renderList();
  if (at !== null) selectTab("transcript");
  moveTabLine(false);
  $("title").value = $("title").title = current.title; $("memo").value = current.memo;
  const audio = $("audio");
  const hasAudio = current.status === "done" && current.duration > 0;
  $("player").hidden = !hasAudio;
  // The query only makes the address new when the recording has grown (the server does not read it).
  releaseAudio();
  if (hasAudio) audio.src = `/api/sessions/${id}/audio?length=${current.duration}`;
  $("playerSeek").max = current.duration || 1; $("playerEnd").textContent = clock(current.duration);
  showPosition(0);
  renderSession(true);
  if (at !== null) [...document.querySelectorAll("#transcriptRows .utterance")].find((el) => +el.dataset.start === at)?.scrollIntoView({ block: "center" });
}
function showEmpty() { leaveSession("emptyView"); }

async function refreshSession(force) {
  if (!current) return;
  const id = current.id;
  try {
    const s = await api("GET", `/api/sessions/${id}`);
    if (!current || current.id !== id) return;  // Another session was opened meanwhile.
    // Nothing to redraw: neither the saved session (rev) nor the work running on it has changed.
    if (!force && ["rev", "pending", "preparing", "summarizing", "translating", "fixing_names", "can_move", "settling"].every((k) => s[k] === current[k])) return;
    const wasRecording = current.status === "recording";
    const retitled = s.title !== current.title;
    current = s;
    if (wasRecording && s.status === "done") return openSession(s.id);
    if (retitled && document.activeElement !== $("title")) { $("title").value = $("title").title = s.title; loadList(); }  // The summary gave the session a title.
    redrawSession();
  } catch (e) { /* Deleted, for example. The next list refresh reflects it. */ }
}

/* Redraw the session, unless an utterance is being edited: its text and caret would be lost. The redraw is then made when the editing ends. */
/* (Focus merely left on a pressed button does not hold a redraw back.) */
let redrawOwed = false;
function redrawSession() {
  if (document.activeElement?.matches("#transcriptRows .text")) redrawOwed = true;
  else renderSession(false);
}

let translationToEnd = false;  // Set by renderSession(), used by selectTab()
function renderSession(scrollTop) {
  const s = current;
  const recording = s.status === "recording";
  // Progress and failures of the transcription are told by rows inside the transcript pane.
  $("meta").innerHTML = `<span>${dateLabel(s.created_at)}</span>` + (recording ? "" : `<span>${durationLabel(s.duration)}</span>`);
  $("sessionDelete").hidden = recording;
  renderRecordingBar();
  renderTranscript(scrollTop);
  renderTranslation();
  renderSummary();
  // A pane is laid out only once shown: the translation of a session opened while it is recorded starts at its end when its tab is first chosen, as the transcript does.
  if (scrollTop) translationToEnd = s.status === "recording";
}

/* The utterances drawn last time. Only newly arrived ones get the entrance animation, but not those transcribed in real time: their words were on screen already, as they were spoken. */
let shownUtterances = { session: null, ids: new Set() };
let transcribing = { session: null, busy: false };  // Whether an ended recording was being transcribed at the last draw
function renderTranscript(scrollTop) {
  const pane = $("transcriptPane"), box = $("transcriptRows");
  redrawOwed = false;
  const known = shownUtterances.session === current.id ? shownUtterances.ids : null;
  shownUtterances = { session: current.id, ids: new Set(current.utterances.map((u) => u.id)) };
  const nearBottom = nearEnd(pane);
  const items = current.utterances.map((u) => ({ t: u.start, u }));
  // Only the segments that wait for the user (failed, called off) stand among the utterances, at their time. What is going on is told by one row at the end (progressRow()).
  let run = null;  // Consecutive stopped segments are merged into one row.
  for (const seg of current.segments) {
    if (run && run.status === seg.status && run.end === seg.start) { run.end = seg.end; run.count++; continue; }
    run = null;
    if (!["error", "stopped"].includes(seg.status)) continue;
    const row = { ...seg, count: 1 };
    if (seg.status === "stopped") run = row;
    items.push({ t: seg.start + 0.001, seg: row });
  }
  items.sort((a, b) => a.t - b.t);
  box.innerHTML = "";
  if (current.names_error) box.appendChild(namesRow());
  let prev = null;
  for (const it of items) {
    if (it.seg) { box.appendChild(segmentRow(it.seg)); prev = null; continue; }
    const u = it.u, el = document.createElement("div");
    // Words transcribed in real time that a segment has not replaced yet are a step fainter than the transcript.
    el.className = "utterance" + (u.quick && u.segment === null ? " quick" : "") + (prev === u.speaker ? " continued" : "") + (known && !known.has(u.id) && !u.quick ? " arrive" : "");
    el.dataset.start = u.start;
    el.innerHTML = `<button class="time" title="ここから再生">${clock(u.start)}</button>`
      + `<button class="speaker ${u.speaker === ME ? "me" : "other"}" title="話者を入れ替え">${u.speaker}</button>`
      + `<div class="text" contenteditable="plaintext-only" spellcheck="false"></div>`;
    const tx = el.querySelector(".text"); tx.textContent = u.text;
    el.querySelector(".time").addEventListener("click", () => seek(u.start));
    el.querySelector(".speaker").addEventListener("click", () => addSave(editUtterance({ id: u.id, speaker: u.speaker === ME ? OTHER : ME })));
    tx.addEventListener("blur", (e) => {
      const v = tx.textContent.trim();
      if (v !== u.text) addSave(editUtterance({ id: u.id, text: v }));
      else if (redrawOwed && !e.relatedTarget?.matches("#transcriptRows .text")) renderSession(false);
    });
    tx.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); tx.blur(); } if (e.key === "Escape") { tx.textContent = u.text; tx.blur(); } });
    box.appendChild(el);
    prev = u.speaker;
  }
  // While a finished recording is being transcribed, the place of "redo" holds "stop".
  const recording = current.status === "recording", busy = !recording && (current.pending > 0 || current.preparing);
  $("transcriptRedo").parentElement.hidden = busy; $("transcriptCancel").hidden = !busy;
  setWhy($("transcriptRedo"), recording ? "録音の停止後に作り直せます" : current.fixing_names ? "固有名詞を直している途中です" : current.segments.length ? noModel() : "録音がありません");
  setWhy($("transcriptCopy"), current.utterances.length ? "" : "発話がありません");
  if (!current.utterances.length) showMenu($("transcriptCopy"), false);
  renderVersions(busy);
  const models = current.segments.map((seg) => seg.model).filter(Boolean);
  $("transcriptMade").innerHTML = current.transcribed_at && !current.pending ? madeLabel(current.transcribed_at, models) : "";
  // The transcript of an ended recording has just become complete (not called off, nothing failed).
  const completed = transcribing.session === current.id && transcribing.busy && !busy && !current.segments.some((seg) => seg.status === "error" || seg.status === "stopped");
  transcribing = { session: current.id, busy };
  const rec = live && live.session === current.id;
  // The words being spoken follow the last utterance (showInterim()).
  if (rec) box.insertAdjacentHTML("beforeend", `<div id="interim" data-after="${esc(prev || "")}"></div>`);
  const progress = progressRow(rec);
  if (progress) box.appendChild(progress);
  if (rec) { showRecordingProgress(); showInterim(); }
  if (!box.children.length) box.innerHTML = `<p class="empty">発話がありません</p>`;
  if (scrollTop) pane.scrollTop = rec ? pane.scrollHeight : 0;
  else if (nearBottom) pane.scrollTop = completed ? 0 : pane.scrollHeight;  // A pane that followed the arriving rows shows the complete transcript from its start, with the buttons above it.
  markFound();
}

/* Every redo keeps the transcript it replaced as a version: the arrows step between them, once there are two. */
function renderVersions(busy) {
  const n = current.versions, at = current.version;
  $("transcriptVersions").hidden = n < 2;
  if (n < 2) return;
  const held = current.can_move && !busy ? "" : current.fixing_names ? "固有名詞を直している途中です" : "文字起こしの途中です";
  setStep($("versionPrev"), held || (at === 0 ? "これより前の版はありません" : ""));
  setStep($("versionNext"), held || (at === n - 1 ? "これが最新の版です" : ""));
  $("versionAt").textContent = `${at + 1} / ${n} 版`;
}
/* An arrow names itself on hover while it can be pressed; a disabled one tells why instead (only one of the two shows). */
function setStep(button, reason) {
  setWhy(button, reason);
  button.title = reason ? "" : button.getAttribute("aria-label");
}

/* Whether a translation or a summary can be made (or, made: redone) now. why: the reason it cannot (HTML), or "".
   It can be made of the part transcribed so far: its button stays enabled, and midway tells the state beside it. */
function readiness(s, made) {
  const recording = s.status === "recording";
  const midway = !made && (s.pending || s.preparing) ? "文字起こしの途中です" : "";
  const why = made ? (recording ? "録音の停止後に作り直せます" : noModel())
    : recording ? "録音の停止後に作成できます" : s.utterances.length ? noModel() : midway || "発話がありません";
  return { why, midway: why ? "" : midway };
}

/* The one row at the end of the transcript that tells what is going on, or null when nothing is: the cutting before a transcription, the segment being transcribed (with how many wait after it), the segments waiting, the proper-noun fix, or, while recording, the stretch since the last segment. The time is a range, so it says which words are still to come or to be replaced. */
function progressRow(rec) {
  const el = document.createElement("p");
  el.className = "progress";
  const range = (a, b) => `${clock(a)}–${clock(b)}`;
  const working = current.segments.filter((seg) => seg.status === "working"), queued = current.segments.filter((seg) => seg.status === "queued");
  // The spinner turns while the work runs, and stands still while it waits.
  let spinner = "spinner", text = "";
  if (current.preparing) text = `${current.redoing ? "作り直し" : "文字起こし"}を準備しています`;
  else if (working.length) {
    const rest = working.length - 1 + queued.length;
    text = `${range(working[0].start, working[working.length - 1].end)} を文字起こし中${rest ? `（ほかに ${rest} 区間が待機中）` : ""}`;
  } else if (queued.length) {
    spinner = "spinner idle";
    text = `${range(queued[0].start, queued[queued.length - 1].end)} の文字起こしを待っています${queued.length > 1 ? `（${queued.length} 区間）` : ""}`;
  } else if (current.fixing_names) text = "固有名詞を直しています";
  else if (rec) {
    // While recording, the row follows the clock (showRecordingProgress()). A recording transcribed afterwards has no segment in the making: the row says when its transcript comes.
    el.id = "recordingProgress";
    el.dataset.from = current.segments.length ? current.segments[current.segments.length - 1].end : 0;
    spinner = current.live ? "spinner idle" : "";
  } else return null;
  el.innerHTML = `${spinner && `<span class="${spinner}"></span>`}<span></span>`;
  el.lastChild.textContent = text;
  return el;
}
function showRecordingProgress() {
  const row = $("recordingProgress");
  if (!row || !live) return;
  // Words transcribed in real time are not the transcript made after the stop, but a quicker one before it.
  const quick = live.realtime.on || current.utterances.some((u) => u.quick);
  row.lastChild.textContent = current.live ? `${clock(+row.dataset.from)}–${clock(live.seconds)} ${live.paused ? "一時停止中" : "録音中"}`
    : `${quick ? "高精度の" : ""}文字起こしは録音の停止後に作ります`;
}

/* A segment that waits for the user: failed (retry), or called off (go on). */
function segmentRow(seg) {
  const el = document.createElement("div");
  const range = `${clock(seg.start)}–${clock(seg.end)}`, many = seg.count > 1 ? `（${seg.count} 区間）` : "";
  if (seg.status === "error") {
    el.className = "segment error";
    el.innerHTML = `<p><b>${range} 失敗</b><span>${esc(seg.error)}</span></p>${withWhy(noModel(), `<button>${icon("redo")}再試行</button>`, true)}`;
  } else {
    el.className = "segment";
    el.innerHTML = `<p>${range} 文字起こしを中止しました${many}</p>${withWhy(noModel(), `<button>${icon("play")}続ける</button>`, true)}`;
  }
  el.querySelector("button").addEventListener("click", retry);
  return el;
}

/* The proper-noun fix applies to the whole session, so when it was skipped, the row that says why and offers to redo just the fix goes at the top of the utterances. */
function namesRow() {
  const el = document.createElement("div");
  el.className = "segment error";
  el.innerHTML = `<p><b>固有名詞を直せませんでした</b><span>${esc(current.names_error)}</span></p>${withWhy(current.pending ? "文字起こしの途中です" : noModel(true), `<button>${icon("redo")}再試行</button>`, true)}`;
  el.querySelector("button").addEventListener("click", async () => {
    const s = current, error = s.names_error;
    s.fixing_names = true; s.names_error = null; renderTranscript(false);  // Switch to the in-progress row without waiting for the server.
    try { await saving; await api("POST", `/api/sessions/${s.id}/fix-names`); await refreshSession(true); }
    catch (e) { s.fixing_names = false; s.names_error = error; if (current === s) renderTranscript(false); fail(e); }
  });
  return el;
}

async function editUtterance(edit) {
  const id = current.id;
  try {
    const s = await api("PATCH", `/api/sessions/${id}`, { utterances: [edit] });
    if (!current || current.id !== id) return;  // Another session was opened meanwhile.
    current = s; redrawSession();
  } catch (e) { fail(e); }
}
async function retry() {
  // Failed and stopped segments are queued again alike.
  try { const r = await api("POST", `/api/sessions/${current.id}/retry`); toast(`${r.queued} 区間の文字起こしを続けます`); refreshSession(true); }
  catch (e) { fail(e); }
}

/* The title, the memo and an utterance are saved when the field loses focus, a speaker when it is switched. What works from the saved session (re-transcribing, translating, summarizing, fixing names), and quitting, wait for those saves to finish. */
let saving = Promise.resolve();
function addSave(save) { saving = Promise.all([saving, save]).then(() => {}, () => {}); }
function saveOnChange(key, el) {
  el.addEventListener("change", () => {
    if (!current) return;
    addSave(api("PATCH", `/api/sessions/${current.id}`, { [key]: el.value }).then((s) => { if (current && current.id === s.id) { current = s; redrawSession(); } loadList(); }, fail));
  });
}
let redoSent = Promise.resolve();  // The last request for a redo. A stop asked right after it waits for it to reach the server.
$("transcriptRedo").addEventListener("click", async () => {
  if (!await ask({ title: "文字起こしを作り直しますか", body: "いまのメモを前提に、録音の全体を書き起こし直します。いまの文字起こしは編集ごと版として残り、「←」「→」で戻せます。", ok: "作り直す" })) return;
  // Switch to the "preparing" row without waiting for the server.
  const s = current;
  s.preparing = s.redoing = true; renderTranscript(false);
  redoSent = saving.then(() => api("POST", `/api/sessions/${s.id}/retranscribe`));
  try { await redoSent; await refreshSession(true); }
  catch (e) { fail(e); }
  finally { s.preparing = s.redoing = false; if (current === s) renderTranscript(false); }
});
/* Stopping a redo shows again the version that was shown before it; stopping a first transcription leaves the rest as "stopped" rows that can be continued. */
$("transcriptCancel").addEventListener("click", async () => {
  const btn = $("transcriptCancel"), id = current.id;
  btn.disabled = true;
  try {
    await redoSent.catch(() => {});
    const r = await api("POST", `/api/sessions/${id}/cancel`);
    await refreshSession(true);
    if (r.restored) $("transcriptPane").scrollTop = 0;  // Another transcript is on screen: show it from its start.
    toast(r.restored ? "作り直しを中止しました。元の版に戻しました" : "文字起こしを中止しました");
  } catch (e) { fail(e); }
  finally { btn.disabled = false; }
});
/* Moving to another version loses nothing (the one left keeps its edits), so it asks no confirmation; the count between the arrows tells where it went. */
for (const [id, step] of [["versionPrev", -1], ["versionNext", 1]]) $(id).addEventListener("click", async () => {
  const sid = current.id, index = current.version + step;
  try {
    await saving;
    await api("POST", `/api/sessions/${sid}/version`, { index });
    await refreshSession(true);
    if (current?.id === sid) $("transcriptPane").scrollTop = 0;  // Another transcript is on screen: show it from its start.
  } catch (e) { fail(e); }
});
saveOnChange("title", $("title"));
saveOnChange("memo", $("memo"));
$("title").addEventListener("change", () => ($("title").title = $("title").value));
$("title").addEventListener("keydown", (e) => { if (e.key === "Enter") e.target.blur(); });

/* ---------- Tabs ---------- */
function selectTab(name) {
  for (const x of document.querySelectorAll(".tab")) { x.classList.toggle("on", x.dataset.tab === name); x.setAttribute("aria-selected", x.dataset.tab === name); }
  for (const pane of ["transcript", "translation", "summary"]) $(`${pane}Pane`).hidden = name !== pane;
  if (name === "translation" && translationToEnd) { translationToEnd = false; $("translationPane").scrollTop = $("translationPane").scrollHeight; }
  moveTabLine(true);
}
for (const b of document.querySelectorAll(".tab")) b.addEventListener("click", () => selectTab(b.dataset.tab));
/* Put the line under the selected tab. If slide is false it is placed without sliding (right after a view appears, and when the window is resized). */
function moveTabLine(slide) {
  const tabs = document.querySelector(".tabs"), on = tabs.querySelector(".tab.on");
  if (!on.offsetWidth) return;
  tabs.classList.toggle("still", !slide);
  tabs.style.setProperty("--tab-x", `${on.offsetLeft}px`);
  tabs.style.setProperty("--tab-w", `${on.offsetWidth}px`);
  if (!slide) { void tabs.offsetWidth; tabs.classList.remove("still"); }
}
addEventListener("resize", () => moveTabLine(false));

/* The zoom folds away the title, the player and the memo, and the sidebar, so that the text has the whole height. The recording bar stays (the stop is there). Pressing it again, Escape, or leaving the session puts them back. The player is only hidden by the style, so times, Space and the arrows still play. */
function setZoom(on) {
  document.body.classList.toggle("zoomed", on);
  const b = $("zoom");
  if (b.getAttribute("aria-pressed") === String(on)) return;
  b.setAttribute("aria-pressed", on);
  b.title = on ? "拡大を戻す（Esc）" : "拡大";
  b.setAttribute("aria-label", on ? "拡大を戻す" : "拡大");
  b.querySelector("svg").outerHTML = icon(on ? "collapse" : "expand");
}
$("zoom").addEventListener("click", () => setZoom($("zoom").getAttribute("aria-pressed") !== "true"));

/* ---------- Translation ---------- */
/* The language the next translation is made into: while the session is recorded, the one translated into in real time (one choice, shown by the recording bar, the new-recording view and this menu alike); after, the one picked from the menu, else that of the translation there is, else the other one than the transcript is mostly in.
   Until one is picked it follows the transcript, which is still arriving while the session is recorded or transcribed. */
let pickedInto = { session: null, language: null };
function translateInto(s) {
  if (live && live.session === s.id) return liveInto();
  if (pickedInto.session === s.id) return pickedInto.language;
  return s.translation ? s.translation.language : mainlyEnglish(s.utterances) ? "ja" : "en";
}
/* Whether more utterances are in English than in Japanese. An utterance with any kana or kanji counts as Japanese,
   so that a Japanese conversation full of English terms is not taken for English. */
function mainlyEnglish(utterances) {
  let english = 0, japanese = 0;
  for (const u of utterances) {
    if (/[\u3040-\u30ff\u4e00-\u9fff]/.test(u.text)) japanese++;
    else if (/[A-Za-z]/.test(u.text)) english++;
  }
  return english > japanese;
}
const intoLabel = (code) => `${config.languages[code]}へ`;
let translationWas = { session: null, translating: false };  // Whether it was being made at the last draw. A finished translation gets the entrance animation.
function renderTranslation() {
  const s = current, t = s.translation, has = !!t?.utterances.length;
  // A translation being made in real time counts as made from its start: its button is the redo, pressable after the stop.
  const made = has || !!(live && live.session === s.id && live.translation.on);
  const arrived = translationWas.session === s.id && translationWas.translating && !s.translating;
  translationWas = { session: s.id, translating: !!s.translating };
  $("translationActions").hidden = s.translating; $("translationBusy").hidden = !s.translating;
  const error = !s.translating && t?.error;
  $("translationError").hidden = !error;
  $("translationError").innerHTML = error ? `<b>失敗</b>${esc(error)}` : "";
  const box = $("translationRows"), pane = $("translationPane"), nearBottom = nearEnd(pane);
  const rec = live && live.session === s.id;
  if (s.translating) { box.innerHTML = $("translationInterim").innerHTML = ""; $("translationProgress").hidden = true; return; }
  const make = $("translationMake"), { why, midway } = readiness(s, made);
  make.className = made ? "redo" : "primary";
  make.innerHTML = made ? `${icon("redo")}作り直す` : "翻訳を作成";
  setWhy(make, why);
  const note = $("translationNote");  // Hidden when empty, so that it takes no gap in the row before the creation date.
  note.textContent = midway; note.hidden = !note.textContent;
  showLanguage($("translationLanguage"), translateInto(s));
  $("translationCopy").parentElement.hidden = !has;
  if (!has) showMenu($("translationCopy"), false);
  $("translationMade").innerHTML = has && t.created_at ? madeLabel(t.created_at, t.models, "回の利用") : "";
  box.className = arrived ? "arrive" : "";
  box.innerHTML = "";
  let prev = null;
  for (const u of has ? t.utterances : []) {
    const el = document.createElement("div");
    el.className = "utterance" + (prev === u.speaker ? " continued" : "");
    el.dataset.start = u.start;
    el.innerHTML = `<button class="time" title="ここから再生">${clock(u.start)}</button><span class="speaker ${u.speaker === ME ? "me" : "other"}">${u.speaker}</span><div class="text"></div>`;
    el.querySelector(".text").textContent = u.text;
    el.querySelector(".time").addEventListener("click", () => seek(u.start));
    box.appendChild(el);
    prev = u.speaker;
  }
  // While translated in real time, the words being translated follow the last utterance (showInterim()), and one row at the end tells into which language.
  const interim = $("translationInterim");
  interim.dataset.after = prev || "";
  if (!rec) interim.innerHTML = "";
  showTranslationProgress();
  if (rec) { showInterim(); if (nearBottom) pane.scrollTop = pane.scrollHeight; }
}
function showTranslationProgress() {
  const row = $("translationProgress"), s = current && live && live.session === current.id ? live.translation : NO_STREAM;
  row.hidden = !s.on || !!current.translating;
  if (row.hidden) return;
  row.lastChild.textContent = live.paused ? "一時停止中" : `${config.languages[liveInto()]}に訳しています`;
}
bindMenu($("translationLanguage"));
$("translationLanguageMenu").addEventListener("click", (e) => {
  const row = e.target.closest("button");
  if (!row) return;
  $("translationLanguage").focus(); showMenu($("translationLanguage"), false);
  if (live && live.session === current.id) return askStream("translation", { language: row.dataset.language });
  pickedInto = { session: current.id, language: row.dataset.language };
  renderTranslation();
});
$("translationMake").addEventListener("click", async () => {
  const s = current, into = translateInto(s);
  if (s.translation?.utterances.length && !await ask({ title: "翻訳を作り直しますか", body: `いまの文字起こしとメモを前提に、${config.languages[into]}に訳し直します。いまの翻訳は置き換わります。`, ok: "作り直す" })) return;
  s.translating = true; renderTranslation();  // Switch to the in-progress view without waiting for the server.
  try { await saving; await api("POST", `/api/sessions/${s.id}/translate`, { language: into }); await refreshSession(true); }
  catch (e) { if (current && current.id === s.id) { current.translating = false; renderTranslation(); } fail(e); }
});

/* ---------- Summary ---------- */
let summaryWas = { session: null, summarizing: false };  // Whether it was being made at the last draw. A finished summary gets the entrance animation.
function renderSummary() {
  const box = $("summary"), s = current, summary = s.summary;
  const arrived = summaryWas.session === s.id && summaryWas.summarizing && !s.summarizing;
  summaryWas = { session: s.id, summarizing: !!s.summarizing };
  if (s.summarizing) {
    box.innerHTML = `<div class="actions"><span class="spinner"></span><span>要約を作成中</span></div>`;
    return;
  }
  const err = summary && summary.error ? `<p class="error"><b>失敗</b>${esc(summary.error)}</p>` : "";
  const made = !!summary?.text, { why, midway } = readiness(s, made);
  if (!made) {
    box.innerHTML = `<div class="actions">${withWhy(why, `<button class="primary" id="summaryMake">要約を作成</button>`)}
      <span class="sub">${midway}</span></div>${err}`;
  } else {
    box.innerHTML = `<div class="actions">${withWhy(why, `<button class="redo" id="summaryMake">${icon("redo")}作り直す</button>`)}<button id="summaryCopy">${icon("copy")}Markdown でコピー</button>
      <span class="sub made">${summary.created_at ? madeLabel(summary.created_at, summary.model ? [summary.model] : []) : ""}</span></div>${err}<div class="markdown${arrived ? " arrive" : ""}">${markdown(summary.text)}</div>`;
    $("summaryCopy").addEventListener("click", () => copyText(summary.text, $("summaryCopy"), "要約を Markdown でコピーしました"));
  }
  $("summaryMake").addEventListener("click", async () => {
    if (made && !await ask({ title: "要約を作り直しますか", body: "いまのメモを前提に、要約を作り直します。いまの要約は置き換わります。", ok: "作り直す" })) return;
    current.summarizing = true; renderSummary();  // Switch to the in-progress view without waiting for the server.
    try { await saving; await api("POST", `/api/sessions/${s.id}/summarize`); await refreshSession(true); }
    catch (e) { if (current && current.id === s.id) { current.summarizing = false; renderSummary(); } fail(e); }
  });
}
/* The minimal Markdown a summary needs (headings, lists, bold, paragraphs). */
function markdown(src) {
  const inline = (t) => esc(t).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>");
  const out = [], indents = []; let para = [];
  const flushPara = () => { if (para.length) { out.push(`<p>${para.map(inline).join("<br>")}</p>`); para = []; } };
  const closeLists = (indent) => { while (indents.length && indents[indents.length - 1] > indent) { indents.pop(); out.push("</ul>"); } };
  for (const line of src.split(/\r?\n/)) {
    const h = line.match(/^(#{1,4})\s+(.*)$/), li = line.match(/^(\s*)[-*]\s+(.*)$/);
    if (h) { flushPara(); closeLists(-1); const n = Math.min(4, Math.max(2, h[1].length)); out.push(`<h${n}>${inline(h[2])}</h${n}>`); }
    else if (li) {
      flushPara();
      const indent = li[1].replace(/\t/g, "    ").length;  // Whatever the indent width, a deeper item nests one level.
      closeLists(indent);
      if (!indents.length || indents[indents.length - 1] < indent) { indents.push(indent); out.push("<ul>"); }
      out.push(`<li>${inline(li[2])}</li>`);
    }
    else if (!line.trim()) { flushPara(); }
    else { closeLists(-1); para.push(line.trim()); }
  }
  flushPara(); closeLists(-1);
  return out.join("");
}

/* ---------- Playback (the stereo me/other tracks are mixed to mono, so both are heard in both ears) ---------- */
let audioCtx = null;
function ensureMono() {
  if (audioCtx) return;
  try {
    audioCtx = new AudioContext();
    const src = audioCtx.createMediaElementSource($("audio"));
    const mono = audioCtx.createGain();
    mono.channelCount = 1; mono.channelCountMode = "explicit"; mono.channelInterpretation = "speakers";
    mono.gain.value = 1.4;
    src.connect(mono).connect(audioCtx.destination);
  } catch (e) { audioCtx = null; }
}
$("audio").addEventListener("play", () => { ensureMono(); if (audioCtx && audioCtx.state === "suspended") audioCtx.resume(); });
/* Start playing. A failure is told in the app's own words (the browser gives its reason in English). Being interrupted by a pause is not a failure. */
function play() {
  $("audio").play().catch((e) => { if (e.name !== "AbortError") toast("再生できませんでした。録音のファイルが見つからないか、読めません", true); });
}
/* Stop playing and let go of the recording. Leaving a session must not leave its sound playing with nothing on screen to stop it. */
function releaseAudio() {
  const audio = $("audio");
  audio.pause(); audio.removeAttribute("src"); audio.load();
  showPlaying();  // Unloading drops the pause event.
}
function seek(t) {
  if ($("player").hidden) return;
  $("audio").currentTime = Math.max(0, t - 0.5); play();
}
function showPosition(t) {
  const bar = $("playerSeek");
  bar.value = t; bar.style.setProperty("--p", `${Math.min(100, t / bar.max * 100)}%`);
  $("playerNow").textContent = clock(t);
}
$("playerPlay").addEventListener("click", () => { if ($("audio").paused) play(); else $("audio").pause(); });
function showPlaying() {
  const playing = !$("audio").paused;
  $("player").classList.toggle("playing", playing);
  $("playerPlay").setAttribute("aria-label", playing ? "一時停止" : "再生");
  $("playerPlay").title = playing ? "一時停止（Space）" : "再生（Space）";
}
for (const ev of ["play", "pause"]) $("audio").addEventListener(ev, showPlaying);
$("playerSeek").addEventListener("input", () => { $("audio").currentTime = +$("playerSeek").value; showPosition(+$("playerSeek").value); });
const calm = matchMedia("(prefers-reduced-motion: reduce)");  // The PC asks for less motion.
$("audio").addEventListener("timeupdate", () => {
  const t = $("audio").currentTime;
  showPosition(t);
  // The playing utterance is marked in the transcript and in the translation alike. Only the pane in view scrolls to it.
  for (const rows of ["transcriptRows", "translationRows"]) {
    let hit = null;
    for (const el of document.querySelectorAll(`#${rows} .utterance`)) { if (+el.dataset.start <= t + 0.3) hit = el; else break; }
    for (const el of document.querySelectorAll(`#${rows} .utterance.now`)) if (el !== hit) el.classList.remove("now");
    if (hit && !hit.classList.contains("now")) { hit.classList.add("now"); if (!$("audio").paused && hit.offsetParent) hit.scrollIntoView({ block: "nearest", behavior: calm.matches ? "auto" : "smooth" }); }
  }
});

/* ---------- Actions on a session ---------- */
/* The transcript and the translation are copied in one of two forms, chosen from a menu that opens under the button. */
const COPY_FORMS = {
  labelled: { line: (u) => `[${clock(u.start)}] ${u.speaker}: ${u.text}`, done: (what) => `${what}を、時刻と話者を付けてコピーしました` },
  plain: { line: (u) => u.text, done: (what) => `${what}の本文だけをコピーしました` },
};
for (const [button, what, utterances] of [["transcriptCopy", "文字起こし", () => current.utterances], ["translationCopy", "翻訳", () => current.translation.utterances]]) {
  bindMenu($(button));
  for (const item of menuOf($(button)).children) item.addEventListener("click", () => {
    const form = COPY_FORMS[item.dataset.form];
    $(button).focus(); showMenu($(button), false);
    copyText(utterances().map(form.line).join("\n"), $(button), form.done(what));
  });
}
$("sessionReveal").addEventListener("click", () => revealSession(current.id));
$("sessionDelete").addEventListener("click", () => deleteSession(current.id, current.title));
/* Open the folder of a session, from its view or from its menu in the list. */
function revealSession(id) { api("POST", `/api/sessions/${id}/reveal`).catch(fail); }
/* Delete a session, from its view or from its menu in the list. */
async function deleteSession(id, title) {
  if (!await ask({ title: "この記録を削除しますか", body: `「${title || UNTITLED}」の録音・文字起こし・翻訳・要約をすべて削除します。元に戻せません。`, ok: "削除する" })) return;
  const here = () => current && current.id === id;
  if (here()) releaseAudio();  // Let go of the recording opened for playback before deleting.
  // The row after the one deleted (before it, at the end of the list).
  const rows = [...$("list").querySelectorAll(".entry")], i = rows.findIndex((r) => r.dataset.id === id);
  const near = i < 0 ? null : (rows[i + 1] || rows[i - 1])?.dataset.id;
  // If another view was opened while the deletion ran, it is left as it is.
  try { await api("DELETE", `/api/sessions/${id}`); toast("削除しました"); await loadList(); if (here()) showEmpty(); }
  catch (e) { fail(e); await loadList(); if (here()) { if (sessions.some((s) => s.id === id)) openSession(id); else showEmpty(); } }
  // A focus left on the deleted row, or in its view, goes to its row (if the deletion failed), the row next to it, or else above the list.
  const at = document.activeElement;
  if (at && at !== document.body && at.checkVisibility()) return;
  const to = listPart({ id, part: ".item" }) || listPart({ id: near, part: ".item" }) || [$("recordingNew"), $("search")].find((el) => !el.disabled);
  to.focus({ preventScroll: true });
}

/* ---------- Sidebar width ---------- */
/* The line between the sidebar and the main pane can be dragged, or moved with the arrow keys while it has focus; a double click puts the default back. The width is kept in settings.json; CSS keeps it within its range for the window (--side-w). */
const SIDE_STEP = 16;  // Pixels an arrow key moves the line
const grip = $("sideGrip");
const sideWidth = () => document.querySelector(".side").getBoundingClientRect().width;
function setSideWidth(px) {
  if (px == null) document.documentElement.style.removeProperty("--side-w-user");
  else document.documentElement.style.setProperty("--side-w-user", `${Math.round(px)}px`);
  grip.setAttribute("aria-valuenow", Math.round(sideWidth() / innerWidth * 100));
}
/* What is kept is the width shown, so a drag past the end of the range leaves the line where it stopped. */
function keepSideWidth() {
  const width = Math.round(sideWidth());
  setSideWidth(width);
  if (width !== config.settings.side_width) saveSettings({ side_width: width });
}
grip.addEventListener("pointerdown", (e) => {
  if (e.button !== 0) return;
  e.preventDefault();
  const from = e.clientX, start = sideWidth();
  let moved = false;
  grip.setPointerCapture(e.pointerId);
  document.body.classList.add("resizing");
  const move = (ev) => { moved = true; setSideWidth(start + ev.clientX - from); };
  const end = () => {
    grip.removeEventListener("pointermove", move);
    grip.removeEventListener("lostpointercapture", end);
    document.body.classList.remove("resizing");
    if (moved) keepSideWidth();
  };
  grip.addEventListener("pointermove", move);
  grip.addEventListener("lostpointercapture", end);
});
/* The share of the window the separator tells changes with the window. */
addEventListener("resize", () => { if (config) setSideWidth(config.settings.side_width); });
grip.addEventListener("dblclick", () => { setSideWidth(null); saveSettings({ side_width: null }); });
grip.addEventListener("keydown", (e) => {
  if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
  e.preventDefault();
  setSideWidth(sideWidth() + (e.key === "ArrowLeft" ? -SIDE_STEP : SIDE_STEP));
  keepSideWidth();
});

/* ---------- Updating to a new release ---------- */
/* A new release is offered on its own once, when it is first found (the check runs at startup, in the exe only), and from the settings any time after. The app downloads it, puts it in place of its own exe and starts again. */
let update = { latest: null, phase: "idle", progress: 0 };  // update in /api/state
let updateSent = false;  // The request to start the download is not answered yet.
function renderUpdate() {
  const u = update, busy = u.phase !== "idle";
  $("updateOpen").hidden = !u.latest;
  if (u.latest) $("updateOpen").textContent = `${u.latest.version} に更新`;
  if ($("updateModal").hidden || !u.latest) return;
  $("updateHead").textContent = `Verba ${u.latest.version} に更新しますか`;
  $("updateBody").textContent = `${u.latest.title ? `新しい版「${u.latest.title}」が公開されています。` : "新しい版が公開されています。"}記録と設定は、そのまま引き継がれます。`;
  $("updateNotes").href = u.latest.url;
  // While downloading, the way back is to call the download off; once the new exe is being put in place, there is none.
  $("updateLater").textContent = busy ? "中止" : "あとで";
  $("updateLater").hidden = busy && u.phase !== "downloading";
  const ok = $("updateOk");
  ok.textContent = u.phase === "downloading" ? `ダウンロード中 ${Math.floor(u.progress * 100)}%` : busy ? "再起動しています" : "更新して再起動";
  // While it is under way the button says so in its own words, so it gives no reason for being disabled.
  const underWay = busy || updateSent;
  setWhy(ok, live && !underWay ? "録音中は更新できません" : "");
  if (underWay) ok.disabled = true;
}
function openUpdate() {
  $("updateModal").hidden = false;
  renderUpdate();
  $("updateLater").focus();
}
function closeUpdate() {
  $("updateModal").hidden = true;
  if (!$("settingsModal").hidden) $("updateOpen").focus();
}
/* A release is offered on its own only once, and not over a recording or another dialog. */
function offerUpdate() {
  const version = update.latest?.version;
  if ($("shell").hidden || !version || version === config.settings.update_seen || live
      || !$("askModal").hidden || !$("settingsModal").hidden || !$("updateModal").hidden) return;
  config.settings.update_seen = version;  // At once, so that the next poll does not offer it again before the save is answered
  saveSettings({ update_seen: version });
  openUpdate();
}
$("updateOpen").addEventListener("click", openUpdate);
$("updateLater").addEventListener("click", async () => {
  if (update.phase === "idle") return closeUpdate();
  try { update = await api("POST", "/api/update/cancel"); if (update.error) toast(update.error, true); } catch (e) { fail(e); }
  renderUpdate();
});
$("updateOk").addEventListener("click", async () => {
  updateSent = true; renderUpdate();
  try { update = await api("POST", "/api/update"); if (update.error) toast(update.error, true); } catch (e) { fail(e); }
  updateSent = false; renderUpdate();
});

/* ---------- Settings ---------- */
function openSettings() {
  $("segmentSeconds").value = config.settings.segment_seconds;
  showTheme(config.settings.theme);
  // The rows are laid out at once and the counts filled in when they arrive, so the dialog does not grow after it has appeared.
  // The models to choose count requests; the two streamed to, last, count the minutes of sound sent to them.
  const streamed = [config.realtime_model, config.live_translate_model];
  const usageRows = (count) => [...config.models, ...streamed].map((m) => `<span>${esc(m.name)}</span>${count(m)}`).join("");
  $("usage").innerHTML = usageRows(() => "<span></span>");
  // The limit is known only once Google has reported it; until then the count stands alone.
  api("GET", "/api/usage").then(({ used, streamed: sent, limits, blocked }) => {
    $("usage").innerHTML = usageRows((m) => {
      if (blocked[m.id]) return `<span class="full">上限に到達（${backLabel(blocked[m.id])} に回復）</span>`;
      if (streamed.includes(m)) {
        const seconds = sent[m.id] || 0;
        return `<span>${seconds ? Math.max(1, Math.round(seconds / 60)) : 0} 分</span>`;  // A few seconds count as a minute, not as none.
      }
      const count = `${used[m.id] || 0} 回`, max = limits[m.id];
      return `<span>${max ? `${count} ／ 上限 ${max} 回` : count}</span>`;
    });
  }).catch(fail);
  $("sessionsDir").innerHTML = `<bdi>${esc(config.sessions_dir)}</bdi>`; $("sessionsDir").title = config.sessions_dir;
  $("appVersion").textContent = `Verba ${config.version}`;
  renderUpdate();
  $("apiKey").value = ""; showKeySave();
  $("settingsModal").hidden = false;
  $("apiKey").focus();
}
$("settingsOpen").addEventListener("click", openSettings);
/* The key is replaced only by a new one: the button waits for it, and tells so. While a key is being checked, the button rests without a reason. */
let keySending = false;
/* What is told when a key is saved (here and at the first run): whether it could be checked with Gemini. */
const keySavedMessage = (r) => (r.checked ? "API キーを保存しました" : "API キーを保存しました（通信できず、使えるかは未確認です）");
function showKeySave() {
  if (keySending) $("apiKeySave").disabled = true;
  else setWhy($("apiKeySave"), $("apiKey").value.trim() ? "" : "新しいキーを入れると押せます");
}
$("apiKeySave").addEventListener("click", async () => {
  keySending = true; showKeySave();
  try {
    const r = await api("POST", "/api/key", { key: $("apiKey").value });
    $("apiKey").value = "";
    toast(keySavedMessage(r));
  } catch (e) { fail(e); $("apiKey").focus(); }  // The field, so that the key can be mended and sent with Enter
  keySending = false; showKeySave();
});
$("apiKey").addEventListener("input", showKeySave);
$("apiKey").addEventListener("keydown", (e) => { if (e.key === "Enter" && !$("apiKeySave").disabled) $("apiKeySave").click(); });
$("segmentSeconds").addEventListener("change", async () => {
  const el = $("segmentSeconds");
  if (el.value) await saveSettings({ segment_seconds: +el.value });
  el.value = config.settings.segment_seconds;  // The server keeps the value within its range: show what was saved.
});
const closeSettings = () => { $("settingsModal").hidden = true; $("settingsOpen").focus(); };
$("settingsClose").addEventListener("click", closeSettings);
$("settingsModal").addEventListener("click", (e) => { if (e.target.id === "settingsModal") closeSettings(); });
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  if (!$("updateModal").hidden) { if (!$("updateLater").hidden) $("updateLater").click(); }
  else if (!$("askModal").hidden) $("askCancel").click();
  else if (!$("settingsModal").hidden) closeSettings();
  else if (menuOpen) { const button = menuOpen; showMenu(button, false); button.focus(); }
  // Escape in a field (an utterance, the memo) is the field's own; elsewhere it puts the zoom back.
  else if (document.body.classList.contains("zoomed") && !e.target.closest("input, textarea, select, [contenteditable]")) setZoom(false);
});

/* ---------- Keyboard ---------- */
/* Ctrl+F: search, Ctrl+N: new recording. Space and the arrows control playback; while a text field or a control has focus, the keys keep their own meaning there. */
const SKIP = 5;  // Seconds the arrow keys skip
document.addEventListener("keydown", (e) => {
  if (!$("askModal").hidden || !$("settingsModal").hidden || !$("updateModal").hidden || $("shell").hidden || e.altKey) return;
  const key = e.key.toLowerCase();
  if (e.ctrlKey && key === "f") { e.preventDefault(); $("search").focus(); $("search").select(); return; }
  // Leaving the field first saves an edit in progress while its session is still the one on screen.
  if (e.ctrlKey && key === "n") { e.preventDefault(); document.activeElement?.blur(); $("recordingNew").click(); return; }
  if (e.ctrlKey || e.metaKey || $("sessionView").hidden || $("player").hidden) return;
  if (e.target.closest("input, textarea, select, button, a, [contenteditable], [role=separator]")) return;
  const audio = $("audio");
  if (e.key === " ") { e.preventDefault(); $("playerPlay").click(); }
  else if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
    e.preventDefault();
    audio.currentTime = Math.min(current.duration, Math.max(0, audio.currentTime + (e.key === "ArrowLeft" ? -SKIP : SKIP)));
    showPosition(audio.currentTime);
  }
});

/* ---------- First run: registering the API key ---------- */
$("keyForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const btn = $("firstKeySave"), err = $("firstKeyError");
  btn.disabled = true; err.hidden = true;
  try {
    const r = await api("POST", "/api/key", { key: $("firstKey").value });
    $("firstKey").value = "";
    $("keyView").hidden = true;
    if (!r.checked) toast(keySavedMessage(r));
    await startApp("new");
  } catch (e) { err.textContent = e.message; err.hidden = false; $("firstKey").focus(); }
  finally { btn.disabled = false; }
});

/* ---------- Closing the window (called from app.py) ---------- */
/* Leaving the field saves an edit in progress; the app is told to quit only after the saves have reached it. */
window.saveAndQuit = async () => {
  document.activeElement?.blur();
  await saving;
  api("POST", "/api/quit").catch(fail);
};
/* While recording, closing asks first. A question already on screen is answered before a second one is asked. */
window.confirmQuit = async () => {
  if (!$("askModal").hidden) return;
  const ok = await ask({ title: "録音を停止して終了しますか", body: "ここまでの録音と文字起こしは保存されます。", ok: "停止して終了", cancel: "録音を続ける" });
  if (ok) saveAndQuit();
};

/* ---------- Polling ---------- */
async function pollState() {
  try {
    const st = await api("GET", "/api/state");
    const was = live && `${live.session}${live.paused}`;
    live = st.recording;
    if (live) {
      Object.assign(live.muted, muteAsked);
      for (const kind of Object.keys(STREAMS)) live[kind] = { ...NO_STREAM, ...live[kind], ...streamAsked[kind] };
      // On first sight of a recording (the app may have been reopened in its middle), the other side counts as listened to all along. Muted time, and time the input waits for its device, is not listening.
      if (heard.session !== live.session) heard = { session: live.session, peak: 0, seconds: live.seconds, at: live.seconds };
      else if (!live.muted.other && !live.levels.waiting.speaker) heard.seconds += live.seconds - heard.at;
      heard.at = live.seconds;
      heard.peak = Math.max(heard.peak, live.levels.other);
    }
    for (const kind of Object.keys(STREAMS)) tellStreamGaveUp(kind, live?.[kind]);
    showModel(st.model);
    if (!$("newView").hidden) showNewStreams();  // A model may have run out of quota, or come back.
    update = st.update;
    if (update.error) toast(update.error, true);  // Told once: the server forgets it once it has been read.
    renderUpdate();
    offerUpdate();
    if ((live && `${live.session}${live.paused}`) !== was) { renderList(); if (current) renderTranscript(false); }
    if (current) renderRecordingBar();
  } catch (e) { /* The server is down. */ }
}
let tick = 0;
setInterval(async () => {
  await pollState();
  tick++;
  if (current && tick % 3 === 0 && (live?.session === current.id || current.pending || current.preparing || current.summarizing || current.translating || current.fixing_names || current.settling || current.status === "recording")) refreshSession(false);
  if (tick % 6 === 0 && !$("newView").hidden) refreshDevices();
  if (tick % 20 === 0) loadList().catch(() => {});
}, 500);

/* ---------- Startup ---------- */
(async function init() {
  let hasKey;
  try {
    config = await api("GET", "/api/config");
    buildThemes();
    setSideWidth(config.settings.side_width);
    devices = await api("GET", "/api/devices");
    hasKey = (await api("GET", "/api/state")).has_key;
  } catch (e) { document.body.innerHTML = `<p class="fatal">${esc(e.message)}</p>`; return; }
  // A session id after "#" in the address opens that session at startup, and "new" opens the new-recording view.
  if (hasKey) return startApp(decodeURIComponent(location.hash.slice(1)));
  $("keyView").hidden = false;
  $("firstKey").focus();
})();

async function startApp(linked) {
  $("shell").hidden = false;
  setSideWidth(config.settings.side_width);  // Again, to tell the separator's place now that the sidebar is laid out
  await pollState();
  await loadList();
  if (config.updated_from) toast(`Verba ${config.version} に更新しました`);
  // Sessions written by a later Verba are left out of the list; this says why they are missing.
  if (config.newer) toast(`${config.newer} 件の記録を開けませんでした。新しい版の Verba で作られています`, true);
  if (live) openSession(live.session);
  else if (sessions.some((s) => s.id === linked)) openSession(linked);
  else if (sessions.length && linked !== "new") showEmpty();
  else showNew();
}
