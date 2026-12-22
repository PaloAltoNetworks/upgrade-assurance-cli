/* PAN-OS Upgrade Assurance: web interface.
 *
 * Plain JavaScript, no build step and no external resources, so it works offline.
 * Everything that comes from a device or an inventory is put on the page as text, never as HTML.
 */
(() => {
"use strict";

/* ====================================================================================================
 * Small DOM toolkit
 * ==================================================================================================== */

function append(el, kids) {
  for (const k of kids.flat(Infinity)) {
    if (k === null || k === undefined || k === false) continue;
    el.append(k instanceof Node ? k : document.createTextNode(String(k)));
  }
}
function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  if (props) {
    for (const [k, v] of Object.entries(props)) {
      if (v === null || v === undefined || v === false) continue;
      if (k === "class") el.className = v;
      else if (k === "style" && typeof v === "object") { for (const [name, value] of Object.entries(v)) { if (name.startsWith("--")) el.style.setProperty(name, value); else el.style[name] = value; } }
      else if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2).toLowerCase(), v);
      else if (k === "value") el.value = v;
      else if (k === "checked" || k === "disabled" || k === "selected") el[k] = true;
      else if (v === true) el.setAttribute(k, "");
      else el.setAttribute(k, String(v));
    }
  }
  append(el, kids);
  return el;
}
function clear(el) { while (el.firstChild) el.removeChild(el.firstChild); return el; }
/* Replaces what is inside `el`. For something already on the page the scroll position and the height are held for a
 * moment, so that redrawing a part of the page (ticking a check, filtering a list, a job's progress) never makes the page
 * shrink for an instant and jump. This is how every part of the page is redrawn. */
function setChildren(el, ...kids) {
  if (!el.isConnected) { clear(el); append(el, kids); return el; }
  const px = el.offsetHeight, y = window.scrollY, was = el.style.minHeight;
  if (px) el.style.minHeight = px + "px";
  clear(el); append(el, kids);
  if (window.scrollY !== y && Date.now() > SCROLL.until) window.scrollTo(0, y);
  if (px) setTimeout(() => { el.style.minHeight = was; }, 0);
  return el;
}
const $ = (sel, root = document) => root.querySelector(sel);

const ICONS = {
  home: '<path d="m3 9 9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><path d="M9 22V12h6v10"/>',
  layers: '<path d="m12 2 10 5-10 5L2 7z"/><path d="m2 17 10 5 10-5M2 12l10 5 10-5"/>',
  compass: '<circle cx="12" cy="12" r="10"/><path d="m16.2 7.8-2.1 6.3-6.3 2.1 2.1-6.3z"/>',
  archive: '<rect x="2" y="3" width="20" height="5" rx="1"/><path d="M4 8v11a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8M10 12h4"/>',
  database: '<ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M21 12c0 1.7-4 3-9 3s-9-1.3-9-3M3 5v14c0 1.7 4 3 9 3s9-1.3 9-3V5"/>',
  "file-text": '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M16 13H8M16 17H8M10 9H8"/>',
  "list-check": '<path d="m3 7 2 2 4-4M3 17l2 2 4-4M13 6h8M13 12h8M13 18h8"/>',
  camera: '<path d="M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2z"/><circle cx="12" cy="13" r="4"/>',
  compare: '<circle cx="18" cy="18" r="3"/><circle cx="6" cy="6" r="3"/><path d="M13 6h3a2 2 0 0 1 2 2v7M6 9v12"/>',
  activity: '<path d="M22 12h-4l-3 9L9 3l-3 9H2"/>',
  wifi: '<path d="M5 12.55a11 11 0 0 1 14.08 0M1.42 9a16 16 0 0 1 21.16 0M8.53 16.11a6 6 0 0 1 6.95 0M12 20h.01"/>',
  "bar-chart": '<path d="M12 20V10M18 20V4M6 20v-4"/>',
  folder: '<path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/>',
  search: '<circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/>',
  copy: '<rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>',
  check: '<path d="M20 6 9 17l-5-5"/>',
  x: '<path d="M18 6 6 18M6 6l12 12"/>',
  clock: '<circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/>',
  play: '<path d="m5 3 14 9-14 9z"/>',
  moon: '<path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
  alert: '<path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/><path d="M12 9v4M12 17h.01"/>',
  info: '<circle cx="12" cy="12" r="10"/><path d="M12 16v-4M12 8h.01"/>',
  chevron: '<path d="m9 18 6-6-6-6"/>',
  menu: '<path d="M3 6h18M3 12h18M3 18h18"/>',
  shield: '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><path d="m9 12 2 2 4-4"/>',
  upload: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="m17 8-5-5-5 5"/><path d="M12 3v12"/>',
  download: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="m7 10 5 5 5-5"/><path d="M12 15V3"/>',
  refresh: '<path d="M23 4v6h-6"/><path d="M1 20v-6h6"/><path d="M3.5 9a9 9 0 0 1 14.9-3.4L23 10M1 14l4.6 4.4A9 9 0 0 0 20.5 15"/>',
  arrow: '<path d="M5 12h14M12 5l7 7-7 7"/>',
  calendar: '<rect x="3" y="4" width="18" height="18" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/>',
  edit: '<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  trash: '<path d="M3 6h18M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6M10 11v6M14 11v6"/>',
  stop: '<rect x="6" y="6" width="12" height="12" rx="2"/>',
  book: '<path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/><path d="M9 7h7M9 11h7"/>',
  "arrow-up": '<path d="M12 19V5M5 12l7-7 7 7"/>',
  server: '<rect x="2" y="2" width="20" height="8" rx="2"/><rect x="2" y="14" width="20" height="8" rx="2"/><path d="M6 6h.01M6 18h.01"/>',
};
function icon(name) {
  const wrap = document.createElement("span");
  // The icon markup is a constant from this file, never data.
  wrap.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" ' +
    'stroke-linejoin="round" aria-hidden="true">' + (ICONS[name] || "") + "</svg>";
  return wrap.firstChild;
}

/* ====================================================================================================
 * Formatting, notifications and the API
 * ==================================================================================================== */

function fmtBytes(n) {
  if (n < 1024) return n + " B";
  const units = ["KB", "MB", "GB", "TB"];
  let v = n / 1024, i = 0;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
  return v.toFixed(v < 10 ? 1 : 0) + " " + units[i];
}
function fmtDur(seconds) {
  const s = Math.max(0, Math.round(seconds));
  const m = Math.floor(s / 60);
  return m ? m + "m " + String(s % 60).padStart(2, "0") + "s" : s + "s";
}
function fmtWhen(iso) {
  const d = new Date(iso);
  return isNaN(d) ? iso : d.toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
}
function baseName(path) { return String(path || "").split(/[\\/]/).pop(); }
function plural(n, one, many) { return n + " " + (n === 1 ? one : many || one + "s"); }

function toast(kind, text, ms = 5200) {
  const t = h("div", { class: "toast " + kind }, icon(kind === "ok" ? "check" : kind === "bad" ? "alert" : "info"), h("div", null, text));
  $("#toasts").append(t);
  setTimeout(() => t.remove(), ms);
}
async function copyText(text) {
  try { await navigator.clipboard.writeText(text); toast("ok", "Copied to the clipboard"); }
  catch (e) {
    const ta = h("textarea", { style: { position: "fixed", opacity: "0" } });
    ta.value = text; document.body.append(ta); ta.select();
    try { document.execCommand("copy"); toast("ok", "Copied to the clipboard"); } catch (e2) { toast("bad", "Could not copy"); }
    ta.remove();
  }
}
async function api(path, body) {
  const options = { credentials: "same-origin" };
  if (body !== undefined) {
    options.method = "POST";
    options.headers = { "Content-Type": "application/json" };
    options.body = JSON.stringify(body);
  }
  const response = await fetch(path, options);
  let data = null;
  try { data = await response.json(); } catch (e) { /* not JSON */ }
  if (!response.ok) throw new Error((data && data.error) || "The request failed (" + response.status + ")");
  return data;
}
function debounce(fn, ms) { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; }
function shellQuote(s) { return /^[A-Za-z0-9_@%+=:,./-]+$/.test(s) ? s : "'" + s.replace(/'/g, "'\\''") + "'"; }

/* ====================================================================================================
 * Shared state
 * ==================================================================================================== */

const S = { state: null, inv: null };
async function loadState() { S.state = await api("/api/state"); renderTopbarBits(); return S.state; }
async function loadInventory() { S.inv = await api("/api/inventory"); return S.inv; }

const ACTIONS = {
  tsf: { title: "Export tech support files", icon: "archive", tone: "violet", group: "Collect", panorama: true, opts: ["timeout", "folder"],
    blurb: "Have each firewall build a tech support file and download it.",
    cli: ["backup", "--export-type", "tech-support"], done: "files" },
  device_state: { title: "Export device states", icon: "database", tone: "blue", group: "Collect", opts: ["folder"],
    blurb: "Download each firewall's device state, the full backup you would restore from.", cli: ["backup", "--export-type", "device-state"], done: "files" },
  configuration: { title: "Export running configurations", icon: "file-text", tone: "cyan", group: "Collect", panorama: true, opts: ["folder"],
    blurb: "Download each firewall's running configuration as XML.", cli: ["backup", "--export-type", "configuration"], done: "files" },
  readiness: { title: "Pre-upgrade readiness checks", icon: "list-check", tone: "green", group: "Verify upgrades", panorama: true, opts: [],
    blurb: "Check that each firewall or Panorama is ready to upgrade: HA, licenses, disk space, certificates, cloud connections, jobs and more. Every check has a priority.", cli: ["readiness"], done: "results" },
  snapshot: { title: "Snapshot (pre-upgrade baseline)", icon: "camera", tone: "amber", group: "Verify upgrades", panorama: true, opts: [],
    blurb: "Record each firewall's routes, ARP table, sessions and licenses, or a Panorama's managed firewalls, log collectors, HA and licenses, to compare with after the upgrade.", cli: ["snapshot"], done: "files" },
  post_upgrade: { title: "Post-upgrade check", icon: "compare", tone: "rose", group: "Verify upgrades", panorama: true, opts: [],
    blurb: "Take a new snapshot and compare it with each firewall's baseline, to show what changed.", cli: ["snapshot"], done: "results" },
  capacity: { title: "Capacity report", icon: "activity", tone: "cyan", group: "Verify upgrades", panorama: true, opts: ["timeout"],
    blurb: "Compares each firewall's usage with its model's limits, from a new or existing tech support file. For a Panorama it shows the management plane's CPU and memory over the last 3 days.", cli: ["capacity"], done: "results" },
  commands: { title: "Run commands", icon: "server", tone: "slate", group: "Collect", panorama: true, opts: [],
    blurb: "Run CLI commands on firewalls or Panoramas and get one report of what each returned.", cli: ["commands"], done: null },
  window_steps: { title: "Upgrade workflow, steps 1 to 6", icon: "play", tone: "green", group: "Maintenance window", panorama: true, opts: [],
    blurb: "Runs the first six steps of a window's workflow one after the other.", cli: null, done: null },
  connectivity: { title: "Check connectivity and logins", icon: "wifi", tone: "slate", group: "Inventory", panorama: true, opts: [],
    blurb: "Log in to each firewall and read its hostname, model and version. A quick way to find wrong addresses and logins.", cli: null, done: null },
};

/* ====================================================================================================
 * Shell: sidebar, top bar, theme, routing
 * ==================================================================================================== */

const NAV = [
  { group: null, items: [["#/", "Home", "home"]] },
  { group: "Upgrade", items: [["#/windows", "Maintenance windows", "calendar"]] },
  { group: "Inventory", items: [["#/inventory", "Inventory", "layers"], ["#/discover", "Discover firewalls", "compass"], ["#/run/connectivity", "Connectivity", "wifi"]] },
  { group: "Collect", items: [["#/run/tsf", "Tech support files", "archive"], ["#/run/device_state", "Device states", "database"], ["#/run/configuration", "Configurations", "file-text"],
    ["#/run/commands", "Run commands", "server"]] },
  { group: "Verify upgrades", items: [["#/run/capacity", "Capacity", "activity"], ["#/run/readiness", "Readiness checks", "list-check"],
    ["#/run/snapshot", "Snapshot baseline", "camera"], ["#/run/post_upgrade", "Post-upgrade check", "compare"]] },
  { group: "Review", items: [["#/results", "Results", "bar-chart"], ["#/files", "Files", "folder"]] },
  { group: "Help", items: [["#/readme", "Readme", "book"]] },
];

function applyTheme(theme) {
  document.documentElement.setAttribute("data-theme", theme);
  try { localStorage.setItem("ua-theme", theme); } catch (e) { /* private mode */ }
}
function initialTheme() {
  try { const saved = localStorage.getItem("ua-theme"); if (saved) return saved; } catch (e) { /* ignore */ }
  return window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark";
}

function buildShell() {
  const nav = h("nav", { class: "nav" });
  for (const section of NAV) {
    if (section.group) nav.append(h("div", { class: "nav-group" }, section.group));
    for (const [href, label, ic] of section.items) nav.append(h("a", { href, "data-href": href }, icon(ic), label));
  }
  const sidebar = h("aside", { class: "sidebar", id: "sidebar" },
    h("div", { class: "brand" }, h("div", { class: "brand-mark" }, icon("shield")),
      h("div", null, h("div", { class: "brand-name" }, "Upgrade Assurance"), h("div", { class: "brand-sub" }, "PAN-OS toolkit"))),
    nav,
    h("div", { class: "sidebar-foot" }, h("span", { id: "verline" }), h("br"), "Runs on this computer only", h("div", { class: "built-by" }, "Built by Customer Success Engineering")));

  const topbar = h("header", { class: "topbar" },
    h("button", { class: "btn icon-btn ghost menu-toggle", "aria-label": "Menu", onclick: () => $("#sidebar").classList.toggle("open") }, icon("menu")),
    h("a", { class: "chip-path", id: "invchip", href: "#/inventory", title: "Inventory file" }),
    h("div", { class: "spacer" }),
    h("span", { id: "jobslot" }),
    h("button", { class: "btn icon-btn ghost", id: "themebtn", "aria-label": "Switch between dark and light", onclick: toggleTheme }));

  setChildren($("#app"),
    S.state.demo ? h("div", { class: "demo-banner" }, "DEMO MODE: demo firewalls and a temporary inventory. Nothing real is touched.") : null,
    h("div", { class: "app" }, sidebar, h("div", { class: "main" }, topbar, h("main", { id: "page", class: "page" }))));
  renderTopbarBits();
}
/* Next to the version in the menu: that it is the latest, or that a newer one exists (a link to how to update it). */
function updateBadge() {
  const u = (S.state && S.state.update) || {};
  if (u.available) {
    return h("a", { class: "ver-badge new", href: "#/readme", title: "Version " + u.latest + " is available. Click to see how to update." },
      icon("arrow-up"), u.latest + " available");
  }
  return u.checked ? h("span", { class: "ver-badge ok", title: "You are running the latest version" }, icon("check"), "Latest") : null;
}
function toggleTheme() {
  applyTheme(document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark");
  renderTopbarBits();
}
function renderTopbarBits() {
  const chip = $("#invchip"), slot = $("#jobslot"), themeBtn = $("#themebtn");
  if (!chip || !S.state) return;
  const ver = $("#verline");
  if (ver) setChildren(ver, "Version " + S.state.version, updateBadge());
  const u = S.state.update;  // the answer from PyPI comes a moment after the page opens: ask again a few times
  if (u && u.enabled && !u.checked && !S.updateTimer && (S.updateTries = (S.updateTries || 0) + 1) <= 6) {
    S.updateTimer = setTimeout(() => { S.updateTimer = null; loadState().catch(() => {}); }, 4000);
  }
  const inv = S.state.inventory;
  setChildren(chip, icon("layers"), inv.path ? baseName(inv.path) : "No inventory yet");
  chip.title = inv.path || "No inventory file chosen";
  clear(slot);
  if (S.state.job) {
    slot.append(h("a", { class: "pill-job", href: "#/job/" + S.state.job.id }, h("span", { class: "pulse-dot" }), "Running: " + S.state.job.title));
  }
  setChildren(themeBtn, icon(document.documentElement.getAttribute("data-theme") === "dark" ? "sun" : "moon"));
}

/* ====================================================================================================
 * Readme: how the upgrade workflow goes, where to start, and how to keep the tool up to date
 * ==================================================================================================== */

const WORKFLOW_PHASES = { backup: "Back up", check: "Check", record: "Record", upgrade: "Upgrade", prove: "Prove" };
const WORKFLOW = [
  { n: 1, title: "Tech support file", text: "A full diagnostic file of the device", out: ".tgz file", icon: "archive", phase: "backup", href: "#/run/tsf" },
  { n: 2, title: "Device state", text: "The backup you would restore from", out: ".tgz file", icon: "database", phase: "backup", href: "#/run/device_state" },
  { n: 3, title: "XML configuration", text: "The running configuration, as XML", out: ".xml file", icon: "file-text", phase: "backup", href: "#/run/configuration" },
  { n: 4, title: "Capacity analysis", text: "What the device uses, against what its model supports", out: "PDF or HTML", icon: "activity", phase: "check", href: "#/run/capacity" },
  { n: 5, title: "Readiness checks", text: "Finds anything in the way of the upgrade, with advice", out: "CSV or PDF", icon: "list-check", phase: "check", href: "#/run/readiness" },
  { n: 6, title: "Snapshot", text: "Routes, ARP, sessions and licenses, as they are before", out: ".json file", icon: "camera", phase: "record", href: "#/run/snapshot" },
  { n: 7, title: "Upgrade", text: "You upgrade the device, then confirm it here", out: "outside the tool", icon: "arrow-up", phase: "upgrade", href: "#/windows", outside: true },
  { n: 8, title: "Post-upgrade comparison", text: "Snapshot again and compare with the one from before", out: "pass or check", icon: "compare", phase: "prove", href: "#/run/post_upgrade" },
];

function workflowStrip() {
  const bands = [];
  for (const step of WORKFLOW) {
    const last = bands[bands.length - 1];
    if (last && last.phase === step.phase) last.span += 1; else bands.push({ phase: step.phase, span: 1 });
  }
  return h("div", { class: "flow", role: "list" },
    ...bands.map((b) => h("div", { class: "flow-band ph-" + b.phase, style: { gridColumn: "span " + b.span } }, WORKFLOW_PHASES[b.phase])),
    ...WORKFLOW.map((step) => h("a", { class: "flow-step ph-" + step.phase + (step.outside ? " outside" : ""), href: step.href, role: "listitem",
      title: "Open: " + step.title },
      h("div", { class: "flow-dot" }, icon(step.icon), h("span", { class: "flow-num" }, String(step.n))),
      h("div", { class: "flow-phase-tag" }, WORKFLOW_PHASES[step.phase]),
      h("h3", null, step.title), h("p", null, step.text), h("span", { class: "flow-out" }, step.out))));
}

function updateStatus() {
  const u = S.state.update || {}, v = S.state.version;
  if (u.available) {
    return alertBox("info", h("strong", null, "Version " + u.latest + " is available. "), "You are running " + v + ". ",
      h("a", { href: "https://github.com/PaloAltoNetworks/upgrade-assurance-cli/releases", target: "_blank", rel: "noopener" }, "See what is new"), ".");
  }
  if (u.checked) return h("p", null, badge("ok", "You are running the latest version", "check"), " " + v);
  return h("p", { class: "muted" }, "You are running version " + v + ". " + (u.enabled
    ? "The latest release could not be checked from here (no internet access?)."
    : "This tool is not checking for new releases."));
}

async function ReadmePage(root) {
  await loadState();
  const docs = "https://github.com/PaloAltoNetworks/upgrade-assurance-cli/tree/master/docs";
  root.append(h("section", { class: "hero" },
    h("div", { class: "eyebrow" }, "Readme"),
    h("h1", null, "From the first backup to a proven upgrade"),
    h("p", null, "Every firewall and Panorama goes through the same eight steps. The tool does the work and keeps the proof. Click a step to open it.")));

  root.append(h("div", { class: "card flow-card" }, workflowStrip(),
    h("p", { class: "flow-note" }, icon("calendar"),
      h("span", null, h("strong", null, "A maintenance window"), " follows every device through all eight steps: what is done, what is next, and what blocks the upgrade. ",
        h("a", { href: "#/windows" }, "Open maintenance windows")))));

  root.append(h("div", { class: "section-title" }, "Start here"), h("div", { class: "grid tiles" }, [
    { href: "#/inventory", title: "1. Add your devices", icon: "layers", tone: "blue", text: "Add a Panorama and discover its firewalls, or list the devices by hand, with their logins." },
    { href: "#/windows", title: "2. Plan the upgrade", icon: "calendar", tone: "violet", text: "Create a maintenance window for the devices you are upgrading together, and run each step from there." },
    { href: "#/results", title: "3. Read the results", icon: "bar-chart", tone: "green", text: "Readiness, capacity and post-upgrade results, with every check explained and ready to export." },
  ].map(featureTile)));

  root.append(h("div", { class: "section-title" }, "Good to know"), h("div", { class: "card" }, h("ul", { class: "readme-list" },
    h("li", null, icon("shield"), h("span", null, h("strong", null, "Everything runs on this computer. "), "Your devices are contacted only through their XML API. The only other request is the check for a newer release, which sends nothing about you or your devices.")),
    h("li", null, icon("list-check"), h("span", null, h("strong", null, "Only the checks that matter stop an upgrade. "), "A failed P1 check blocks it. P2 and P3 findings show as warnings with advice, and never hold the workflow back.")),
    h("li", null, icon("arrow"), h("span", null, h("strong", null, "Steps can be skipped. "), "A skipped step counts as done, and the skip can be undone. Step 7 is confirmed by hand, or seen as done when the device runs the target version.")),
    h("li", null, icon("folder"), h("span", null, h("strong", null, "Every saved file is named the same way: "), h("code", null, "type_hostname_address_model_serial_time"), ", with the time in UTC. Find them all on the ", h("a", { href: "#/files" }, "Files page"), ".")))));

  root.append(h("div", { class: "section-title" }, "Keep the tool up to date"), h("div", { class: "card stack" },
    updateStatus(),
    h("p", { class: "muted" }, "To move to the latest release, run this in a terminal, then start the tool again:"),
    codeBox("pipx upgrade upgrade-assurance-cli"),
    h("p", { class: "muted" }, "Your inventory and the files the tool saved are not touched. If the assurance-cli command is not found after the first installation, run this once and open a new terminal (on Windows, use py -m pipx ensurepath if pipx itself is not found):"),
    codeBox("pipx ensurepath")));

  root.append(h("p", { class: "readme-foot" }, "Every step, check and option is described in the ",
    h("a", { href: docs, target: "_blank", rel: "noopener" }, "full documentation"), "."));
}

const ROUTES = [
  [/^#?\/?$/, Home],
  [/^#\/inventory$/, InventoryPage],
  [/^#\/inventory\/import$/, ImportPage],
  [/^#\/discover$/, DiscoverPage],
  [/^#\/run\/(\w+)$/, RunPage],
  [/^#\/job\/(\w+)$/, JobPage],
  [/^#\/windows$/, WindowsPage],
  [/^#\/window\/([^?]+)$/, WindowPage],
  [/^#\/device\/([^?]+)$/, DevicePage],
  [/^#\/results$/, ResultsPage],
  [/^#\/files$/, FilesPage],
  [/^#\/readme$/, ReadmePage],
];
let cleanup = null;
/* `keep` is for refreshing the page where it stands (new results arrived, something was edited): the scroll position,
 * the sections that were open, and the filters stay as they were. Going to another page starts at the top. */
S.ui = { query: "", haSel: new Set() };
async function route(keep = false) {
  keep = keep === true;
  if (!keep) S.ui = { query: "", haSel: new Set() };
  const y = window.scrollY, openState = new Map([...document.querySelectorAll("details.group")].map((d) => [d.dataset.key, d.open]));
  if (cleanup) { try { cleanup(); } catch (e) { /* ignore */ } cleanup = null; }
  const [path, query = ""] = (location.hash || "#/").split("?");
  const params = Object.fromEntries(new URLSearchParams(query));
  $("#sidebar") && $("#sidebar").classList.remove("open");
  for (const link of document.querySelectorAll(".nav a")) link.classList.toggle("active", link.dataset.href === path || (path === "" && link.dataset.href === "#/"));
  for (const [pattern, page] of ROUTES) {
    const match = path.match(pattern);
    if (!match) continue;
    const root = $("#page");
    if (keep) root.style.minHeight = root.offsetHeight + "px";  // an emptied page would otherwise throw the scroll to the top
    clear(root);
    if (!keep) { root.style.animation = "none"; void root.offsetWidth; root.style.animation = ""; window.scrollTo(0, 0); }
    try { cleanup = (await page(root, match.slice(1), params)) || null; }
    catch (e) { root.append(errorCard(e)); }
    if (keep) {
      for (const d of document.querySelectorAll("details.group")) if (openState.has(d.dataset.key)) d.open = openState.get(d.dataset.key);
      root.style.minHeight = "";
      window.scrollTo(0, y);
    }
    return;
  }
  location.hash = "#/";
}
function errorCard(e) {
  return h("div", { class: "alert bad" }, icon("alert"), h("div", { class: "alert-body" }, h("strong", null, "Something went wrong. "), e.message || String(e)));
}

/* ====================================================================================================
 * Reusable pieces
 * ==================================================================================================== */

/* Text with web addresses in it, the addresses as links that open in a new tab. */
function linkify(text) {
  const out = [], value = String(text || "");
  let last = 0;
  for (const m of value.matchAll(/https:\/\/[^\s<>"')]+/g)) {
    const url = m[0].replace(/[.,;:]+$/, "");
    out.push(value.slice(last, m.index));
    out.push(h("a", { href: url, target: "_blank", rel: "noopener noreferrer" }, /customer-advisories/.test(url) ? "Palo Alto Networks advisory" : url));
    last = m.index + url.length;
  }
  out.push(value.slice(last));
  return out;
}
/* A button that opens a short list of ways to take something away: an Export menu. `items`: [text, link, hint]. */
function exportMenu(items, label = "Export") {
  const box = h("details", { class: "menu" },
    h("summary", { class: "btn small" }, icon("download"), label, icon("chevron")),
    h("div", { class: "menu-list" }, items.map(([text, href, hint]) =>
      h("a", { href, download: "", onclick: () => { box.open = false; } }, h("strong", null, text), hint ? h("span", { class: "small muted" }, hint) : null))));
  return box;
}
/* a button that opens a short list of actions: [title, hint, what to do] */
function actionMenu(label, ic, items) {
  const box = h("details", { class: "menu" },
    h("summary", { class: "btn small ghost" }, icon(ic), label, icon("chevron")),
    h("div", { class: "menu-list" }, items.map(([text, hint, go]) =>
      h("a", { href: "#", onclick: (e) => { e.preventDefault(); box.open = false; go(); } }, h("strong", null, text), hint ? h("span", { class: "small muted" }, hint) : null))));
  return box;
}
document.addEventListener("click", (e) => { for (const m of document.querySelectorAll("details.menu[open]")) if (!m.contains(e.target)) m.open = false; });

function badge(kind, text, ic) { return h("span", { class: "badge " + (kind || "") }, ic ? icon(ic) : null, text); }
function loginBadge(login, source) {
  if (login === "set") return badge("ok", source === "own" ? "Own login" : source === "standalone" ? "Standalone login" : "Login set", "check");
  if (login === "partial") return badge("warn", "Partly set: the rest is asked");
  return badge("warn", "Asked when run", "alert");
}
const HA_LABEL = { active: "Active", passive: "Passive", standalone: "Standalone", attention: "Needs attention", unknown: "Not checked" };
const HA_ORDER = ["active", "passive", "standalone", "attention", "unknown"];
const HA_DOT = { active: "ok", passive: "info", standalone: "", attention: "bad", unknown: "" };
function haRole(f) { return (f && f.role) || "unknown"; }
/* What a device's HA state looks like in a table: a badge, then who its peer is. Read from the device itself. */
/* Peers share a color: a dot on the badge and a stripe on the row, so a pair is easy to spot with no extra text. */
const PAIR_COLORS = ["#6c8cff", "#a78bfa", "#38bdf8", "#c084fc", "#818cf8", "#7dd3fc", "#d8b4fe", "#94a3b8"];
function colourPairs(inv) {
  const byHost = {};  // every copy of a device (it can be in several batches)
  for (const list of [inv.panoramas, inv.firewalls, ...inv.batches.map((b) => b.devices)]) for (const d of list || []) (byHost[d.host] = byHost[d.host] || []).push(d);
  const colours = new Map();
  for (const d of inv.devices) {
    const peer = d.facts && d.facts.peer;
    if (!peer || !peer.host) continue;
    const key = [d.host, peer.host].sort().join("|");
    if (!colours.has(key)) colours.set(key, PAIR_COLORS[colours.size % PAIR_COLORS.length]);
    for (const dev of byHost[d.host] || []) dev.facts.pairColor = colours.get(key);
  }
}
/* Within one list, a firewall's HA peer goes right after it (the active one first), so the pair reads as one tile. */
function orderPairs(devices) {
  const placed = new Set(), out = [];
  const peerOf = (d) => d.facts && d.facts.peer && d.facts.peer.host ? devices.find((x) => x.host === d.facts.peer.host && x !== d) : null;
  for (const d of devices) {
    if (placed.has(d)) continue;
    const peer = peerOf(d);
    if (peer && !placed.has(peer)) {
      const pair = [d, peer].sort((a, b) => (haRole(b.facts) === "active") - (haRole(a.facts) === "active"));
      pair.forEach((x) => placed.add(x));
      out.push(...pair);
    } else { placed.add(d); out.push(d); }
  }
  out.forEach((d, i) => {
    const next = out[i + 1], prev = out[i - 1];
    d._pairPos = d.facts && d.facts.pairColor ? (next && peerOf(d) === next ? "top" : prev && peerOf(d) === prev ? "bottom" : "single") : null;
  });
  return out;
}
function tint(hex, alpha) {
  const n = parseInt(hex.slice(1), 16);
  return "rgba(" + (n >> 16) + "," + ((n >> 8) & 255) + "," + (n & 255) + "," + alpha + ")";
}
function haCell(f) {
  const role = haRole(f), ha = f && f.ha;
  if (role === "unknown") return h("span", { class: "faint small" }, "Not checked");
  const dot = f.pairColor ? h("span", { class: "pair-dot", style: { background: f.pairColor } }) : null;
  const el = h("div", null, h("span", { class: "badge " + (role === "active" ? "ok" : role === "passive" ? "info" : role === "attention" ? "bad" : "") },
    dot, role === "attention" ? icon("alert") : null, role === "attention" ? "Attention" : HA_LABEL[role]));
  if (ha && ha.enabled && ha.sync && ha.sync !== "unknown" && (role === "active" || role === "passive")) {
    const ok = ha.sync === "synchronized";
    el.append(h("div", { class: "small", style: { marginTop: "4px", color: ok ? "var(--ok)" : "var(--warn)" } }, ok ? "In sync" : "Not in sync"));
  }
  const peer = f.peer;
  el.title = [ha && ha.mode ? ha.mode : "", peer ? "Peer: " + (peer.host ? (peer.name ? peer.name + " (" + peer.host + ")" : peer.host) : (peer.mgmt_ip || peer.serial || "not in the inventory")) : "",
    role === "attention" && ha ? ha.state : "", f.checked_at ? "Read from the device on " + fmtWhen(f.checked_at) : ""].filter(Boolean).join(" · ");
  return el;
}
/* The standard for any panel that opens on a page: it is brought into view when it opens, and the place where its result
 * shows (a step of the workflow) is brought into view, with a short pulse, when it is done. */
/* A tooltip for anything with `data-tip`: it shows at once (a title attribute waits a second) and is not clipped by a
 * scrolling table. Set up once. */
(function tooltips() {
  let tip = null;
  const hide = () => { if (tip) tip.style.display = "none"; };
  const show = (el) => {
    if (!tip) { tip = h("div", { class: "tip", role: "tooltip" }); document.body.append(tip); }
    tip.textContent = el.getAttribute("data-tip");
    tip.classList.toggle("wide", el.hasAttribute("data-tip-wide"));  // a longer text: a wider box
    tip.style.display = "block";
    const r = el.getBoundingClientRect(), w = tip.offsetWidth, hh = tip.offsetHeight;
    const above = r.top > hh + 12;
    tip.style.left = Math.max(8, Math.min(window.innerWidth - w - 8, r.left + r.width / 2 - w / 2)) + "px";
    tip.style.top = (above ? r.top - hh - 8 : r.bottom + 8) + "px";
  };
  document.addEventListener("mouseover", (e) => { const el = e.target.closest && e.target.closest("[data-tip]"); if (el) show(el); else hide(); });
  document.addEventListener("focusin", (e) => { const el = e.target.closest && e.target.closest("[data-tip]"); if (el) show(el); });
  document.addEventListener("focusout", hide);
  window.addEventListener("scroll", hide, { passive: true });
})();

const SCROLL = { until: 0 };  // while the page is being moved on purpose, redrawing a part of it must not pull it back
function scrollToEl(el, pulse) {
  if (!el) return;
  const target = () => Math.max(0, el.getBoundingClientRect().top + window.scrollY - 84);
  SCROLL.until = Date.now() + 1400;
  window.scrollTo({ top: target(), behavior: "smooth" });
  // the page may still be growing or shrinking as the panel or the results are drawn: aim again once it has settled
  setTimeout(() => { if (el.isConnected && Math.abs(el.getBoundingClientRect().top - 84) > 16) window.scrollTo({ top: target(), behavior: "smooth" }); }, 650);
  setTimeout(() => { if (el.isConnected && Math.abs(el.getBoundingClientRect().top - 84) > 16) window.scrollTo({ top: target(), behavior: "auto" }); }, 1300);
  if (pulse) { el.classList.remove("reveal"); void el.offsetWidth; el.classList.add("reveal"); setTimeout(() => el.classList.remove("reveal"), 2600); }
}
const ACTION_STEP = { tsf: "tsf", device_state: "device_state", configuration: "configuration", capacity: "capacity", readiness: "readiness", snapshot: "snapshot", post_upgrade: "compare" };
function revealStep(action, tries = 0) {
  const id = ACTION_STEP[action];
  if (!id) return;
  const el = document.getElementById("step-" + id);
  if (el) requestAnimationFrame(() => scrollToEl(el, true));
  else if (tries < 12) setTimeout(() => revealStep(action, tries + 1), 120);  // the page is still being redrawn
}

/* "1 active · 2 passive": the HA states in a set of devices (a list of roles) */
function haMix(roles) {
  const counts = {};
  for (const r of roles) counts[r || "unknown"] = (counts[r || "unknown"] || 0) + 1;
  const shown = HA_ORDER.filter((r) => counts[r]);
  if (!shown.length) return null;
  return h("span", { class: "ha-mix" }, shown.map((r) => h("span", { class: "ha-mix-item" }, h("span", { class: "dot " + HA_DOT[r] }), counts[r] + " " + HA_LABEL[r].toLowerCase())));
}
/* Chips to limit a list to some HA states. Nothing chosen means every state. */
function haFilterBar(devices, selected, onChange) {
  // `devices` is a list, or a function giving the list to count (so the counts follow what is selected)
  const bar = h("div", { class: "chips ha-filter", role: "group", "aria-label": "Filter by HA state" });
  const draw = () => {
    const counts = {};
    for (const d of typeof devices === "function" ? devices() : devices) { const r = haRole(d.facts); counts[r] = (counts[r] || 0) + 1; }
    setChildren(bar,
    h("button", { class: "chip-btn" + (selected.size ? "" : " active"), "aria-pressed": String(!selected.size), onclick: () => { selected.clear(); draw(); onChange(); } }, "Any HA state"),
    HA_ORDER.filter((r) => r !== "attention" && (counts[r] || selected.has(r))).map((r) => h("button", { class: "chip-btn" + (selected.has(r) ? " active" : ""), "aria-pressed": String(selected.has(r)),
      onclick: () => { if (selected.has(r)) selected.delete(r); else selected.add(r); draw(); onChange(); } },
      h("span", { class: "dot " + HA_DOT[r] }), HA_LABEL[r], h("span", { class: "n" }, String(counts[r] || 0)))));
  };
  draw();
  bar.refresh = draw;
  return bar;
}
function batchBadge(batch) {
  const n = batch.devices.length, set = batch.devices.filter((d) => d.login === "set").length;
  if (!n || set === 0) return badge("warn", "Asked when run", "alert");
  if (set === n) return badge("ok", "All have a login", "check");
  return badge("warn", set + " of " + n + " have a login", "alert");
}
function alertBox(kind, ...kids) {
  const ic = kind === "ok" ? "check" : kind === "info" ? "info" : "alert";
  return h("div", { class: "alert " + kind }, icon(ic), h("div", { class: "alert-body" }, ...kids));
}
function emptyState(ic, title, text, ...actions) {
  return h("div", { class: "empty" }, h("div", { class: "empty-icon" }, icon(ic)), h("h3", null, title), h("p", null, text),
    actions.length ? h("div", { class: "row", style: { justifyContent: "center", marginTop: "16px" } }, ...actions) : null);
}
function searchBox(placeholder, onInput, initial = "") {
  const input = h("input", { type: "search", placeholder, value: initial, "aria-label": placeholder, oninput: () => onInput(input.value.trim().toLowerCase()) });
  return h("div", { class: "search" }, icon("search"), input);
}
function codeBox(text) {
  return h("div", { class: "codebox" }, text, h("button", { class: "btn small ghost icon-btn copy", title: "Copy", "aria-label": "Copy", onclick: () => copyText(text) }, icon("copy")));
}
function table(columns, rows, opts = {}) {
  const tbody = h("tbody");
  for (const row of rows) {
    const tr = h("tr", opts.rowProps ? opts.rowProps(row) : null);
    for (const col of columns) {
      const value = col.render ? col.render(row) : row[col.key];
      tr.append(h("td", { class: col.cls || "" }, value === null || value === undefined ? h("span", { class: "faint" }, "-") : value));
    }
    tbody.append(tr);
  }
  // With widths given, the layout is fixed: the columns stay put whatever the cells later hold (results arriving...)
  const fixed = columns.some((c) => c.w);
  return h("div", { class: "table-wrap" }, h("table", fixed ? { class: "fixed" + (opts.fluid ? " fluid" : ""), style: opts.minWidth ? { minWidth: opts.minWidth } : null } : null,
    fixed ? h("colgroup", null, columns.map((c) => h("col", c.w ? { style: { width: c.w } } : null))) : null,
    h("thead", null, h("tr", null, columns.map((c) => h("th", { class: c.cls || "" }, c.label)))), tbody));
}
function deviceCell(d) {
  return h("div", null, devLink(d.host, d.host, "mono"), d.name ? h("span", { class: "sub" }, d.name) : null);
}
function openDrawer(title, ...content) {
  const close = () => { back.remove(); drawer.remove(); document.removeEventListener("keydown", onKey); };
  const onKey = (e) => { if (e.key === "Escape") close(); };
  const back = h("div", { class: "drawer-back", onclick: close });
  const drawer = h("aside", { class: "drawer", role: "dialog", "aria-label": title },
    h("div", { class: "row", style: { marginBottom: "16px" } }, h("h2", { class: "grow" }, title),
      h("button", { class: "btn icon-btn ghost", "aria-label": "Close", onclick: close }, icon("x"))), ...content);
  document.body.append(back, drawer);
  document.addEventListener("keydown", onKey);
  return close;
}

/* ====================================================================================================
 * Home
 * ==================================================================================================== */

const FEATURE_SECTIONS = [
  { title: "Your firewalls", items: [
    { href: "#/discover", title: "Discover firewalls", icon: "compass", tone: "blue",
      text: "Read the firewalls a Panorama manages, with hostnames and serials, and add them to your inventory." },
    { href: "#/inventory", title: "Inventory", icon: "layers", tone: "slate",
      text: "See every Panorama, batch and firewall, who has a login, and anything worth fixing." },
    actionTile("connectivity") ] },
  { title: "Collect", items: ["tsf", "device_state", "configuration"].map(actionTile) },
  { title: "Verify upgrades", items: ["readiness", "snapshot", "post_upgrade", "capacity"].map(actionTile) },
  { title: "Review", items: [
    { href: "#/results", title: "Results", icon: "bar-chart", tone: "green", text: "Readiness, snapshot and capacity results, with every check explained." },
    { href: "#/files", title: "Files", icon: "folder", tone: "amber", text: "The tech support files, device states, configurations and snapshots you have saved." } ] },
];
function actionTile(key) {
  const a = ACTIONS[key];
  return { href: "#/run/" + key, title: a.title, icon: a.icon, tone: a.tone, text: a.blurb };
}
function featureTile(f) {
  return h("a", { class: "tile", href: f.href },
    h("div", { class: "tile-icon tone-" + f.tone }, icon(f.icon)), h("h3", null, f.title), h("p", null, f.text),
    h("span", { class: "go" }, "Open", icon("chevron")));
}

async function Home(root) {
  await loadState();
  const inv = S.state.inventory;
  root.append(h("section", { class: "hero" },
    h("div", { class: "eyebrow" }, "Upgrade Assurance"),
    h("h1", null, "Get your firewalls ready, and prove they came back healthy"),
    h("p", null, "Collect tech support files and device states in bulk, run readiness checks before an upgrade, and compare " +
      "against a baseline afterwards. Everything here is also available on the command line.")));

  if (inv.error) {
    root.append(alertBox("bad", h("strong", null, "The inventory file has a problem. "), inv.error, " ", h("a", { href: "#/inventory" }, "Open the inventory page.")));
  } else if (!inv.exists || !inv.devices) {
    root.append(alertBox("info", h("strong", null, "Your inventory is empty. "),
      "Add a Panorama and discover its firewalls, or add them by hand. ", h("a", { href: "#/inventory" }, "Open the inventory →"), "  ", h("a", { href: "#/discover" }, "Discover firewalls →")));
  } else {
    root.append(h("div", { class: "grid stats" },
      stat(inv.panoramas, "Panoramas" + inBatches(inv.panorama_batches)), stat(inv.firewalls, "Firewalls" + inBatches(inv.firewall_batches))));
  }

  for (const section of FEATURE_SECTIONS) {
    root.append(h("div", { class: "section-title" }, section.title), h("div", { class: "grid tiles" }, section.items.map(featureTile)));
  }

  if (S.state.recent_jobs.length) {
    root.append(h("div", { class: "section-title" }, "Recent activity"),
      h("div", { class: "card" }, table([
        { label: "Task", render: (j) => h("a", { href: "#/job/" + j.id }, j.title) },
        { label: "Status", render: (j) => j.status === "running" ? badge("info", "Running") : j.status === "done" ? badge("ok", "Finished", "check") : badge("bad", "Failed", "x") },
        { label: "Started", render: (j) => fmtWhen(j.started * 1000) },
      ], S.state.recent_jobs)));
  }
}
function inBatches(n) { return " · " + (n ? plural(n, "batch", "batches") : "no batches"); }
function stat(value, label) { return h("div", { class: "stat" }, h("div", { class: "value" }, String(value)), h("div", { class: "label muted" }, label)); }

/* ====================================================================================================
 * Inventory
 * ==================================================================================================== */

async function InventoryPage(root) {
  const inv = await loadInventory();
  await loadState();

  const pathInput = h("input", { type: "text", value: inv.path || "", placeholder: "/path/to/inventory.yaml", "aria-label": "Inventory file path" });
  const open = async (create) => {
    try {
      await api("/api/inventory/open", { path: pathInput.value.trim(), create });
      toast("ok", create ? "Inventory file selected. It is created when you add firewalls." : "Inventory opened");
      route();
    } catch (e) { toast("bad", e.message); }
  };
  root.append(
    h("div", { class: "page-head" }, h("div", { class: "grow" }, h("div", { class: "eyebrow" }, "Inventory"), h("h1", null, "Your firewalls"),
      h("p", null, "The inventory lists your Panoramas and firewalls, grouped into batches you can run things against. Logins can be stored here, or asked for when you run.")),
      h("div", { class: "row" }, h("a", { class: "btn", href: "#/inventory/import" }, icon("upload"), "Import from CSV"),
        h("a", { class: "btn primary", href: "#/discover" }, icon("compass"), "Discover firewalls"))),
    h("div", { class: "card" },
      h("div", { class: "card-head" }, h("div", { class: "grow" }, h("h2", null, "Inventory file"), h("p", null, "A YAML file on this computer. Open another one, or choose a new path to start fresh."))),
      h("div", { class: "row" }, h("div", { class: "grow", style: { minWidth: "260px" } }, pathInput),
        h("button", { class: "btn", onclick: () => open(false) }, "Open"),
        h("button", { class: "btn ghost", onclick: () => open(true), title: "Use a path that doesn't exist yet" }, "Use as new file"))));

  if (inv.error) { root.append(h("div", { style: { marginTop: "16px" } }, alertBox("bad", h("strong", null, "This file can't be used. "), inv.error))); return; }
  if (!inv.exists) {
    root.append(h("div", { class: "card", style: { marginTop: "16px" } }, emptyState("layers", "No inventory yet",
      "Discover the firewalls a Panorama manages, or import your devices from a CSV file, and they are saved here.",
      h("a", { class: "btn primary", href: "#/discover" }, icon("compass"), "Discover firewalls"),
      h("a", { class: "btn", href: "#/inventory/import" }, icon("upload"), "Import from CSV"))));
    return;
  }

  const stack = h("div", { class: "stack", style: { marginTop: "16px" } });
  root.append(stack);
  if (!inv.devices.length && !inv.panoramas.length && !inv.firewalls.length && !inv.batches.length) {
    stack.append(h("div", { class: "card" }, emptyState("layers", "Your inventory is empty",
      "It was created for you in " + baseName(inv.path) + ". Add a Panorama and discover the firewalls it manages, or add firewalls to a batch.",
      h("button", { class: "btn primary", onclick: () => addPanorama() }, icon("plus"), "Add Panorama"),
      h("a", { class: "btn", href: "#/inventory/import" }, icon("upload"), "Import from CSV"),
      h("a", { class: "btn", href: "#/discover" }, icon("compass"), "Discover firewalls"))));
  }
  if (inv.problems.length) {  // only a problem is said: nothing is shown when there is none
    stack.append(alertBox("warn", h("strong", null, "Worth fixing"), h("ul", null, inv.problems.map((p) => h("li", null, p)))));
  }

  /* ---- connectivity results shown next to each device ---- */
  S.conn = S.conn || {};            // address -> { status: "queued"|"running"|"ok"|"failed", stage, message }
  const connCells = {};             // address -> the cells showing it
  let es = null;
  const paintConn = (el, st) => {
    if (!st) return setChildren(el, h("span", { class: "faint small" }, "Not checked"));
    if (st.status === "queued") return setChildren(el, h("span", { class: "muted small" }, "Waiting..."));
    if (st.status === "running") return setChildren(el, h("div", { class: "row", style: { gap: "8px" } }, h("span", { class: "spinner" }), h("span", { class: "muted small" }, st.stage || "Connecting")));
    if (st.status === "ok") {
      // hostname, model, version and HA have their own columns: what is left is how long it has been up
      const up = (st.message || "").split(" · ").filter((part) => /^up /.test(part)).join("");
      return setChildren(el, badge("ok", "Reachable", "check"), up ? h("div", { class: "small muted", style: { marginTop: "4px" } }, up) : null);
    }
    return setChildren(el, badge("bad", "Failed", "alert"), h("div", { class: "small", style: { marginTop: "4px", color: "var(--bad)" } }, st.message || ""));
  };
  const setConn = (host, st) => { S.conn[host] = st; for (const el of connCells[host] || []) paintConn(el, st); };
  const connCell = (d) => { const el = h("div", { class: "conn" }); (connCells[d.host] = connCells[d.host] || []).push(el); paintConn(el, S.conn[d.host]); return el; };

  async function checkConnectivity(targets, only) {
    if (S.state.job) { toast("bad", "Another job is running. Wait for it to finish."); return; }
    let prepared;
    try { prepared = await api("/api/prepare", { targets, only, action: "connectivity" }); }
    catch (e) { toast("bad", e.message); return; }
    const begin = async (logins) => {
      try {
        const { job } = await api("/api/jobs", { action: "connectivity", targets, only, logins });
        for (const d of prepared.devices) setConn(d.host, { status: "queued" });
        await loadState().catch(() => {});
        follow(job);
      } catch (e) { toast("bad", e.message); }
    };
    if (!Object.keys(prepared.needs).length) return begin(undefined);
    const hosts = Object.values(prepared.needs).flat();
    const user = h("input", { type: "text", autocomplete: "off", "aria-label": "Username" });
    const pass = h("input", { type: "password", autocomplete: "new-password", "aria-label": "Password" });
    const close = openDrawer("Login needed",
      alertBox("info", plural(hosts.length, "device") + " ", hosts.length === 1 ? "has" : "have", " no login in the inventory. Enter one to use for ", hosts.length === 1 ? "it" : "them", ". It is used once and not saved."),
      h("div", { class: "grid cols-2", style: { margin: "16px 0" } },
        h("label", { class: "field" }, h("span", { class: "label" }, "Username"), user),
        h("label", { class: "field" }, h("span", { class: "label" }, "Password"), pass)),
      h("button", { class: "btn primary", onclick: () => {
        if (!user.value || !pass.value) { toast("bad", "Enter both the username and the password"); return; }
        close(); begin({ mode: "all", username: user.value, password: pass.value });
      } }, icon("wifi"), "Check connectivity"));
    user.focus();
  }

  function follow(id) {
    if (es) es.close();
    const apply = (list) => { for (const d of list) setConn(d.host, { status: d.status, stage: d.stage, message: d.message }); };
    const done = async () => {
      if (es) { es.close(); es = null; }
      let snap = null;
      try { snap = await api("/api/jobs/" + id); } catch (e) { return; }
      apply(snap.devices || []);
      const ok = (snap.devices || []).filter((d) => d.status === "ok").length, bad = (snap.devices || []).filter((d) => d.status === "failed").length;
      toast(bad ? "bad" : "ok", bad ? ok + " reachable, " + bad + " failed" : "All " + plural(ok, "device") + " reachable");
      const changed = (snap.extra && snap.extra.inventory_changes) || [];
      if (changed.length) toast("ok", "Updated the inventory from what the devices reported: " + changed.map((c) => c.host + " (" + c.changes.map((x) => x.field).join(", ") + ")").join("; "));
      if (snap.extra && snap.extra.inventory_changes_error) toast("bad", snap.extra.inventory_changes_error);
      if (ok) route(true);  // shows the HA states that were just read, without moving the page
      loadState().catch(() => {});
    };
    es = new EventSource("/api/jobs/" + id + "/events");
    es.addEventListener("snapshot", (e) => { const snap = JSON.parse(e.data); apply(snap.devices || []); if (snap.status !== "running") done(); });
    es.onmessage = (e) => {
      const ev = JSON.parse(e.data);
      if (ev.type === "device") setConn(ev.host, { status: ev.status, stage: ev.stage, message: ev.message });
      if (ev.type === "finished") done();
    };
    es.onerror = () => { if (es && es.readyState === 2) done(); };
  }

  /* ---- editing ---- */
  const ownText = (own) => !own.user && !own.password ? "No login of its own" :
    "Username " + (own.user || "(asked)") + ", password " + (own.password || "(asked)");
  async function edit(payload, close, extraNote) {
    try {
      const r = await api("/api/inventory/edit", payload);
      toast("ok", r.message + (extraNote || ""));
      if (close) close();
      route(true);
    } catch (e) { toast("bad", e.message); }
  }
  function loginFields(own, who) {
    const user = h("input", { type: "text", autocomplete: "off", value: own.user || "", "aria-label": "Username" });
    const pass = h("input", { type: "password", autocomplete: "new-password", placeholder: own.password && !own.password_env ? "Leave blank to keep the current password" : "", "aria-label": "Password" });
    const env = h("input", { type: "text", autocomplete: "off", value: own.password_env || "", placeholder: "e.g. FW_PASSWORD", "aria-label": "Environment variable" });
    const node = h("div", null,
      h("p", { class: "muted small", style: { margin: "0 0 12px" } }, ownText(own) + ". " + who),
      h("div", { class: "grid cols-2" },
        h("label", { class: "field" }, h("span", { class: "label" }, "Username"), user),
        h("label", { class: "field" }, h("span", { class: "label" }, "Password"), pass)),
      h("label", { class: "field", style: { marginTop: "12px" } }, h("span", { class: "label" }, "Or read the password from an environment variable"), env,
        h("div", { class: "hint" }, "Keeps the password out of the file. Filling this in replaces a stored password.")));
    return { node, values: () => ({ user: user.value.trim(), password: pass.value, password_env: env.value.trim() }), hasOwn: !!(own.user || own.password) };
  }
  function danger(label, ic, onConfirm) {
    const btn = h("button", { class: "btn", style: { color: "var(--bad)" } }, icon(ic), label);
    let armed = false;
    btn.onclick = () => {
      if (!armed) { armed = true; setChildren(btn, icon("alert"), "Click again to confirm"); setTimeout(() => { armed = false; setChildren(btn, icon(ic), label); }, 4000); return; }
      onConfirm();
    };
    return btn;
  }
  const section = (title, ...kids) => h("section", { class: "card", style: { marginBottom: "14px" } }, h("h3", { style: { margin: "0 0 12px" } }, title), ...kids);

  function editBatch(batch) {
    const nameIn = h("input", { type: "text", value: batch.name, "aria-label": "Batch name" });
    const lf = loginFields({}, "Replaces the login of every firewall in this batch. You can still change any one of them afterwards. Leave the password blank to keep each firewall's current password.");
    const base = { batch: batch.name };
    const close = openDrawer("Batch: " + batch.name,
      section("Name", h("label", { class: "field" }, nameIn),
        h("div", { class: "row", style: { marginTop: "12px" } }, h("button", { class: "btn primary", onclick: () => {
          if (nameIn.value.trim() === batch.name) { toast("info", "That is already its name"); return; }
          edit({ op: "rename_batch", ...base, new_name: nameIn.value.trim() }, close);
        } }, "Rename batch"))),
      section("Set one login for every firewall", lf.node,
        h("div", { class: "row", style: { marginTop: "12px" } },
          h("button", { class: "btn primary", onclick: () => edit({ op: "batch_login", ...base, ...lf.values() }, close) }, icon("check"), "Apply to all " + plural(batch.devices.length, "firewall")),
          danger("Remove all logins", "trash", () => edit({ op: "batch_login", ...base, clear: true }, close)))),
      section(batch.type === "panoramas" ? "Add a Panorama" : "Add a firewall", h("p", { class: "muted small", style: { margin: "0 0 12px" } }, "Put one more " + (batch.type === "panoramas" ? "Panorama" : "firewall") + " into this batch."),
        h("button", { class: "btn", onclick: () => { close(); addDevice(batch); } }, icon("plus"), batch.type === "panoramas" ? "Add a Panorama" : "Add a firewall")),
      section("Remove batch", h("p", { class: "muted small", style: { margin: "0 0 12px" } }, "Takes the batch out of the inventory file, with its " + plural(batch.devices.length, "firewall") + ". A copy of the file is kept as .bak."),
        danger("Delete batch", "trash", () => edit({ op: "remove_batch", ...base }, close))));
  }

  function addDevice(batch) {
    const pano = batch.type === "panoramas", noun = pano ? "Panorama" : "firewall";
    const f = {}; for (const k of ["host", "name", "serial", "model"]) f[k] = h("input", { type: "text", autocomplete: "off", "aria-label": k });
    const lf = loginFields({}, "Leave empty to use the batch's login.");
    const close = openDrawer("Add a " + noun + " to " + batch.name,
      h("div", { class: "grid cols-2", style: { marginBottom: "16px" } },
        h("label", { class: "field" }, h("span", { class: "label" }, "Address"), f.host),
        h("label", { class: "field" }, h("span", { class: "label" }, "Hostname (optional)"), f.name),
        h("label", { class: "field" }, h("span", { class: "label" }, "Serial (optional)"), f.serial),
        h("label", { class: "field" }, h("span", { class: "label" }, "Model (optional)"), f.model)),
      section("Its own login (optional)", lf.node),
      h("button", { class: "btn primary", onclick: () => edit({ op: "add_device", batch: batch.name, host: f.host.value.trim(),
        details: { name: f.name.value.trim(), serial: f.serial.value.trim(), model: f.model.value.trim() }, batch_type: batch.type, ...lf.values() }, close) }, icon("plus"), "Add " + noun));
    f.host.focus();
  }

  function editDevice(d, where) {
    // where: { batch } for a device in a batch, { section } for a Panorama or standalone firewall
    const base = { ...where, host: d.host };
    const f = {};
    for (const [k, v] of [["host", d.host], ["name", d.name], ["serial", d.serial], ["model", d.model]]) f[k] = h("input", { type: "text", autocomplete: "off", value: v || "", "aria-label": k });
    const lf = loginFields(d.own, d.source === "batch" ? "It currently uses the login of batch '" + where.batch + "'. Saving or removing a login here changes this firewall only." : "");
    const close = openDrawer(d.name ? d.name + " (" + d.host + ")" : d.host,
      section("Details",
        h("div", { class: "grid cols-2" },
          h("label", { class: "field" }, h("span", { class: "label" }, "Address"), f.host),
          h("label", { class: "field" }, h("span", { class: "label" }, "Hostname"), f.name),
          h("label", { class: "field" }, h("span", { class: "label" }, "Serial"), f.serial),
          h("label", { class: "field" }, h("span", { class: "label" }, "Model"), f.model)),
        h("div", { class: "row", style: { marginTop: "12px" } }, h("button", { class: "btn primary", onclick: () => edit({ op: "device_details", ...base,
          details: { host: f.host.value.trim(), name: f.name.value.trim(), serial: f.serial.value.trim(), model: f.model.value.trim() } }, close) }, icon("check"), "Save details"))),
      section("Login for this firewall",
        lf.node,
        h("div", { class: "row", style: { marginTop: "12px" } },
          h("button", { class: "btn primary", onclick: () => edit({ op: "device_login", ...base, ...lf.values() }, close) }, icon("check"), "Save login"),
          lf.hasOwn ? danger("Remove login", "trash", () => edit({ op: "device_login", ...base, clear: true }, close)) : null)),
      section("Check it now", h("button", { class: "btn", onclick: () => { close(); checkConnectivity(where.batch ? [where.batch] : [d.host], where.batch ? [d.host] : undefined); } }, icon("wifi"), "Check connectivity")),
      section(where.batch ? "Remove from batch" : "Remove from the inventory",
        danger(where.batch ? "Remove from batch '" + where.batch + "'" : "Remove", "trash", () => edit({ op: "remove_device", ...base }, close))));
  }

  function addPanorama() {
    const groups = inv.batches.filter((b) => b.type === "panoramas").map((b) => b.name);
    const f = {}; for (const k of ["host", "name"]) f[k] = h("input", { type: "text", autocomplete: "off", "aria-label": k });
    const group = h("select", { "aria-label": "Panorama batch" }, ...groups.map((g) => h("option", { value: g }, g)), h("option", { value: "" }, "A new batch..."));
    const fresh = h("input", { type: "text", value: "panoramas", autocomplete: "off", "aria-label": "New batch name" });
    const freshWrap = h("label", { class: "field", style: { marginTop: "10px" } }, h("span", { class: "label" }, "Name of the new batch"), fresh);
    const sync = () => { freshWrap.style.display = group.value === "" ? "" : "none"; };
    group.onchange = sync; sync();
    const lf = loginFields({}, "Stored on this Panorama's own entry. Leave empty to be asked when you use it.");
    const close = openDrawer("Add a Panorama",
      alertBox("info", "Panoramas are kept in batches, like firewalls, so you can group them, check them together and read firewalls from any of them in Discover."),
      h("div", { class: "grid cols-2", style: { margin: "16px 0" } },
        h("label", { class: "field" }, h("span", { class: "label" }, "Address"), f.host),
        h("label", { class: "field" }, h("span", { class: "label" }, "Name (optional)"), f.name)),
      section("Which batch", h("label", { class: "field" }, group), freshWrap),
      section("Login (optional)", lf.node),
      h("button", { class: "btn primary", onclick: () => {
        const batchName = group.value || fresh.value.trim();
        if (!batchName) { toast("bad", "Give the batch a name"); return; }
        edit({ op: "add_device", batch: batchName, create: !group.value, batch_type: "panoramas", host: f.host.value.trim(),
          details: { name: f.name.value.trim() }, ...lf.values() }, close);
      } }, icon("plus"), "Add Panorama"));
    f.host.focus();
  }

  const actionButtons = (d, where) => h("div", { class: "row", style: { gap: "6px", flexWrap: "nowrap" } },
    h("button", { class: "btn small icon-btn", title: "Check connectivity", "aria-label": "Check connectivity to " + d.host,
      onclick: () => checkConnectivity(where.batch ? [where.batch] : [d.host], where.batch ? [d.host] : undefined) }, icon("wifi")),
    h("button", { class: "btn small icon-btn", title: "Edit details and login", "aria-label": "Edit " + d.host, onclick: () => editDevice(d, where) }, icon("edit")));

  const deviceColumns = (withSource, whereOf) => [
    { label: "Device", render: deviceCell, w: "190px" },
    { label: "Serial", render: (d) => d.serial ? h("span", { class: "mono" }, d.serial) : null, w: "165px", cls: "nowrap" },
    { label: "Model", key: "model", w: "95px", cls: "nowrap" },
    { label: "PAN-OS", render: (d) => d.facts && d.facts.sw_version ? h("span", { class: "mono" }, d.facts.sw_version) : null, w: "115px", cls: "nowrap" },
    { label: "HA", render: (d) => haCell(d.facts), w: "125px" },
    { label: "Login", render: (d) => h("div", null, loginBadge(d.login, withSource ? d.source : null), d.own && d.own.user ? h("div", { class: "small muted", style: { marginTop: "4px" } }, d.own.user) : null), w: "150px" },
    { label: "Connectivity", render: connCell },
    { label: "", render: (d) => actionButtons(d, whereOf(d)), w: "112px" },
  ];
  const rowProps = (d) => ({ "data-text": [d.host, d.name, d.serial, d.model].join(" ").toLowerCase(), "data-ha": haRole(d.facts), "data-pair": d.facts && d.facts.pairColor ? (d._pairPos || "single") : null, style: d.facts && d.facts.pairColor ? { "--pair": d.facts.pairColor, "--pair-tint": tint(d.facts.pairColor, 0.1) } : null });

  colourPairs(inv);
  const sections = [];
  const haSel = S.ui.haSel;
  let query = S.ui.query;
  const addSection = (title, subtitle, devices, withSource, whereOf, extra, startOpen, kind, head) => {
    devices = orderPairs(devices);
    const body = h("div", { class: "body" }, table(deviceColumns(withSource, whereOf), devices, { rowProps }));
    const chevron = icon("chevron");
    chevron.classList.add("chev");
    const details = h("details", { class: "group", "data-key": title, open: false },  // everything starts collapsed, opened by hand
      h("summary", { class: "gh" },
        h("div", { class: "gh-row" }, chevron, h("span", { class: "gh-name", title }, title), kind ? h("span", { class: "gh-kind" }, kind) : null,
          h("span", { class: "gh-count" }, subtitle), h("span", { class: "grow" }), head || null),
        extra || null), body);
    sections.push({ details, body });
    stack.append(details);
  };

  const allTargets = [...inv.batches.map((b) => b.name), ...inv.firewalls.map((f) => f.host), ...inv.panoramas.map((p) => p.host)];
  stack.append(h("div", { class: "row" }, h("div", { class: "grow", style: { maxWidth: "420px" } }, searchBox("Search by address, hostname, serial or model", (q) => { query = q; S.ui.query = q; filter(); }, query)),
    h("button", { class: "btn", onclick: () => addPanorama() }, icon("plus"), "Add Panorama"),
    h("button", { class: "btn", onclick: () => checkConnectivity(allTargets) }, icon("wifi"), "Check all connectivity")));
  stack.append(h("div", { class: "row", style: { gap: "10px" } }, h("span", { class: "muted small" }, "HA state"), haFilterBar(inv.devices, haSel, () => filter())));

  const groupHeading = (title, subtitle) => stack.append(h("div", { class: "section-title", style: { margin: "18px 0 2px" } }, title, h("span", { class: "muted small", style: { fontWeight: "400", marginLeft: "10px" } }, subtitle)));
  const batchSection = (batch, open) => {
    const pano = batch.type === "panoramas";
    const links = h("div", { class: "gh-actions", onclick: (e) => e.stopPropagation() },
      h("button", { class: "btn small", onclick: () => checkConnectivity([batch.name]) }, icon("wifi"), "Check connectivity"),
      h("button", { class: "btn small", onclick: () => editBatch(batch) }, icon("edit"), "Edit batch"),
      pano ? h("a", { class: "btn small", href: "#/discover" }, icon("compass"), "Discover firewalls") : null);
    addSection(batch.name, plural(batch.devices.length, pano ? "Panorama" : "device"), batch.devices, true, () => ({ batch: batch.name }), links, open,
      pano ? "Panorama batch" : "Batch", batchBadge(batch));
  };
  const panoBatches = inv.batches.filter((b) => b.type === "panoramas"), fwBatches = inv.batches.filter((b) => b.type !== "panoramas");

  /* Panoramas come first, in their own batches, apart from the firewalls */
  if (inv.panoramas.length || panoBatches.length) {
    groupHeading("Panoramas", plural(inv.panoramas.length + panoBatches.reduce((n, b) => n + b.devices.length, 0), "Panorama") + (panoBatches.length ? " in " + plural(panoBatches.length, "batch", "batches") : ""));
    if (inv.panoramas.length) addSection("Panoramas", plural(inv.panoramas.length, "Panorama"), inv.panoramas, false, () => ({ section: "panoramas" }), null, true);
    for (const batch of panoBatches) batchSection(batch, true);
  }
  if (inv.firewalls.length || fwBatches.length) {
    groupHeading("Firewalls", plural(inv.devices.length - inv.panoramas.length - panoBatches.reduce((n, b) => n + b.devices.length, 0), "firewall") + (fwBatches.length ? " in " + plural(fwBatches.length, "batch", "batches") : ""));
    if (inv.firewalls.length) addSection("Standalone firewalls", plural(inv.firewalls.length, "firewall"), inv.firewalls, false, () => ({ section: "firewalls" }), null, true);
    for (const batch of fwBatches) batchSection(batch, fwBatches.length <= 3);
  }

  function filter() {
    for (const s of sections) {
      let shown = 0;
      for (const tr of s.body.querySelectorAll("tbody tr")) {
        const hit = (!query || tr.dataset.text.includes(query)) && (!haSel.size || haSel.has(tr.dataset.ha));
        tr.style.display = hit ? "" : "none";
        if (hit) shown++;
      }
      const filtering = query || haSel.size;
      s.details.style.display = filtering && !shown ? "none" : "";
      if (filtering && shown) s.details.open = true;
    }
  }
  if (query || haSel.size) filter();  // a refresh keeps the search and the HA filter
  return () => { if (es) es.close(); };
}

/* ====================================================================================================
 * Run: choose devices, logins and options, then start
 * ==================================================================================================== */

/* ---- readiness: the checks to choose from, with their settings, the target version and saved profiles ---- */
async function loadReadiness() {
  const info = await api("/api/readiness");
  const rd = { info, target: "", profile: "", sel: {}, open: false, name: "", only: 0 };
  applyReadinessSelection(rd, info.standard);
  return rd;
}
function applyReadinessSelection(rd, checks) {
  rd.sel = {};
  for (const c of rd.info.checks) rd.sel[c.name] = { on: false, params: {} };
  for (const item of checks) if (rd.sel[item.name]) { rd.sel[item.name].on = true; rd.sel[item.name].params = { ...(item.params || {}) }; }
}
const filled = (params) => Object.fromEntries(Object.entries(params || {}).filter(([, v]) => v !== "" && v !== null && v !== undefined));
/* A check that takes several rows keeps them as params.rows; one saved before that keeps its single row as params. */
const rowsOf = (state) => (Array.isArray(state.params.rows) ? state.params.rows : [state.params]);
const rowUsed = (row) => Object.values(row || {}).some((v) => v !== "" && v !== null && v !== undefined && v !== false);
function readinessChecks(rd) {
  return rd.info.checks.filter((c) => rd.sel[c.name].on && !(["target_image"].includes(c.name) && !rd.target.trim()))
    .map((c) => ({ name: c.name, params: c.repeat ? { rows: rowsOf(rd.sel[c.name]).filter(rowUsed).map(filled) } : filled(rd.sel[c.name].params) }));
}
function readinessMissing(rd) {
  for (const c of rd.info.checks) {
    if (!rd.sel[c.name].on) continue;
    const rows = c.repeat ? rowsOf(rd.sel[c.name]).filter(rowUsed) : [rd.sel[c.name].params];
    if (c.repeat && !rows.length) rows.push({});
    for (const row of rows)
      for (const p of c.params) if (p.required && p.type !== "bool" && !String(row[p.key] ?? "").trim()) return "Fill in '" + p.label + "' for " + c.label;
  }
  return "";
}

/* The readiness choices: the version, the profile, and every check with its settings. Used on the run page, and in the
 * panel that runs the checks from a device or a window page. `onChange` says a choice changed; `onProfile` that a profile
 * was picked, saved or deleted. */
function readinessOptions(rd, onChange, onProfile) {
    const box = h("div", { class: "rd" });
    const redraw = () => { setChildren(box, ...parts()); onChange(); };
    const field = (spec, state) => {
      const have = state.params[spec.key];
      if (spec.type === "bool") {
        const cb = h("input", { type: "checkbox", checked: have === undefined ? !!spec.default : !!have, onchange: () => { state.params[spec.key] = cb.checked; onChange(); } });
        return h("label", { class: "rd-param rd-bool" }, cb, spec.label);
      }
      const input = h("input", { type: spec.type === "int" ? "number" : "text", value: have === undefined || have === null ? "" : Array.isArray(have) ? have.join(", ") : String(have),
        placeholder: spec.from_target ? (rd.target || "target version") : spec.default !== null && spec.default !== undefined && !Array.isArray(spec.default) ? String(spec.default) : spec.required ? "required" : "",
        "aria-label": spec.label, oninput: () => { state.params[spec.key] = input.value; onChange(); } });
      if (spec.min !== undefined) input.min = spec.min;
      if (spec.max !== undefined) input.max = spec.max;
      return h("label", { class: "rd-param" }, h("span", null, spec.label), input);
    };
    const row = (c) => {
      const state = rd.sel[c.name];
      const cb = h("input", { type: "checkbox", checked: state.on, onchange: () => { state.on = cb.checked; redraw(); } });
      const settings = state.on ? c.params.filter((p) => !p.from_target) : [];
      const needsTarget = ["target_image"].includes(c.name);
      let body = settings.length ? h("div", { class: "rd-params" }, settings.map((p) => field(p, state))) : null;
      if (settings.length && c.repeat) {  // as many rows as needed, each with its own settings
        if (!Array.isArray(state.params.rows)) state.params = { rows: [{ ...state.params }] };
        const rows = state.params.rows;
        body = h("div", { class: "rd-rows" },
          rows.map((r, i) => h("div", { class: "rd-repeat" }, h("div", { class: "rd-params" }, settings.map((p) => field(p, { params: r }))),
            rows.length > 1 ? h("button", { class: "btn small ghost", title: "Remove this row", "aria-label": "Remove this row", onclick: () => { rows.splice(i, 1); redraw(); } }, icon("trash")) : null)),
          h("button", { class: "btn small", onclick: () => { rows.push({}); redraw(); } }, icon("plus"), "Add another"));
      }
      // what clears the check is in the (i): hover it, or tab to it. A link in the text stays reachable beside the title.
      const advisory = String(c.description || "").match(/https:\/\/[^\s<>"')]+/);
      const plain = String(c.description || "").replace(/\s*https:\/\/[^\s<>"')]+/g, "").replace(/\s+([.,;:])/g, "$1").trim();
      const prio = c.priority || 2;
      return h("div", { class: "rd-row p" + prio + (state.on ? " on" : "") },
        h("label", { class: "rd-main" }, cb, h("div", { class: "rd-head" },
          h("span", { class: "rd-name" }, c.label),
          h("button", { type: "button", class: "info-tip", "data-tip": PRIORITY_HINT[prio] + "\n\n" + plain, "data-tip-wide": "1",
            "aria-label": "About " + c.label + " (" + PRIORITY_HINT[prio] + "): " + plain, onclick: (e) => e.preventDefault() }, icon("info")),
          advisory ? h("a", { class: "rd-link", href: advisory[0].replace(/[.,;:]+$/, ""), target: "_blank", rel: "noopener noreferrer", onclick: (e) => e.stopPropagation() }, "Advisory") : null,
          needsTarget && state.on && !rd.target.trim() ? h("span", { class: "rd-own warn" }, "needs a target version") : null)),
        body);
    };
    const parts = () => {
      const on = rd.info.checks.filter((c) => rd.sel[c.name].on).length;
      const perPrio = { 1: 0, 2: 0, 3: 0 };
      for (const c of rd.info.checks) perPrio[c.priority || 2] += 1;
      const profileNames = Object.keys(rd.info.profiles);
      const select = h("select", { "aria-label": "Profile", onchange: () => {
        rd.profile = select.value;
        if (rd.profile) { const p = rd.info.profiles[rd.profile]; applyReadinessSelection(rd, p.checks); rd.target = p.target_version || ""; }
        else { applyReadinessSelection(rd, rd.info.standard); }
        redraw(); onProfile();
      } }, h("option", { value: "" }, "Standard checks"), profileNames.map((n) => h("option", { value: n, selected: n === rd.profile }, n)));
      const nameIn = h("input", { type: "text", placeholder: "Save these choices as...", value: rd.name, "aria-label": "Profile name", oninput: () => { rd.name = nameIn.value; } });
      const save = async () => {
        const name = rd.name.trim() || rd.profile;
        if (!name) { toast("bad", "Give the profile a name"); return; }
        try {
          const r = await api("/api/readiness/profile", { name, target_version: rd.target.trim(), checks: readinessChecks(rd) });
          rd.info.profiles = r.profiles; rd.profile = name; rd.name = ""; toast("ok", "Saved '" + name + "'"); onProfile(); onChange();
        } catch (e) { toast("bad", e.message); }
      };
      const remove = async () => {
        try { const r = await api("/api/readiness/profile/delete", { name: rd.profile }); rd.info.profiles = r.profiles; rd.profile = ""; applyReadinessSelection(rd, rd.info.standard); toast("ok", "Profile deleted"); onProfile(); onChange(); }
        catch (e) { toast("bad", e.message); }
      };
      const targetIn = h("input", { type: "text", placeholder: "e.g. 11.1.4 (optional)", value: rd.target, "aria-label": "Target version",
        oninput: () => { rd.target = targetIn.value; onChange(); } });
      targetIn.addEventListener("change", () => redraw());
      const groups = rd.info.categories.map((cat) => {
        const list = rd.info.checks.filter((c) => c.category === cat && (!rd.only || (c.priority || 2) === rd.only));
        return list.length ? h("div", { class: "rd-group" }, h("div", { class: "rd-cat" }, cat), list.map(row)) : null;
      });
      return [
        h("div", { class: "rd-top" },
          h("label", { class: "field" }, h("span", { class: "label" }, "Version you are upgrading to"), targetIn)),
        h("div", { class: "rd-profile" }, select, nameIn, h("button", { class: "btn small", onclick: save }, "Save"),
          rd.profile ? h("button", { class: "btn small ghost", onclick: remove }, "Delete") : null),
        h("div", { class: "rd-list" },
          h("div", { class: "rd-bar" },
            h("div", { class: "label grow" }, "Checks"),
            h("span", { class: "muted small" }, on + " of " + rd.info.checks.length + " on")),
          h("div", { class: "chips rd-filter", role: "group", "aria-label": "Show checks by priority" },
            h("button", { type: "button", class: "chip-btn" + (rd.only ? "" : " active"), "aria-pressed": String(!rd.only), onclick: () => { rd.only = 0; redraw(); } },
              "All", h("span", { class: "n" }, rd.info.checks.length)),
            [[1, "Blockers", "bad"], [2, "Warnings", "warn"], [3, "Notes", "info"]].map(([p, word, tone]) =>
              h("button", { type: "button", class: "chip-btn" + (rd.only === p ? " active" : ""), "aria-pressed": String(rd.only === p), "data-tip": PRIORITY_HINT[p],
                onclick: () => { rd.only = rd.only === p ? 0 : p; redraw(); } },
                h("span", { class: "dot " + tone }), "P" + p + " " + word, h("span", { class: "n" }, perPrio[p])))),
          ...groups),
      ];
    };
    setChildren(box, ...parts());
    return box;
  }

async function RunPage(root, [key], query) {
  const A = ACTIONS[key];
  if (!A) { root.append(errorCard(new Error("Unknown action"))); return; }
  const full = await loadInventory();
  // Panoramas are offered for the exports and the connectivity check. The other checks are about firewalls.
  const panoHosts = new Set([...full.panoramas.map((p) => p.host), ...full.batches.filter((b) => b.type === "panoramas").flatMap((b) => b.devices.map((d) => d.host))]);
  const inv = A.panorama ? full : { ...full, batches: full.batches.filter((b) => b.type !== "panoramas"), devices: full.devices.filter((d) => !panoHosts.has(d.host)) };
  await loadState();

  const R = {
    batches: new Set(), devices: new Set(), typed: "",
    tab: inv.batches.length ? "batches" : inv.devices.length ? "devices" : "typed",
    prepared: null, prepareError: null, seq: 0,
    mode: "all", ha: new Set(), logins: { all: {}, batches: {}, devices: {} },
    timeout: 15, folder: "", commands: [""],
  };
  if (key === "readiness") R.rd = await loadReadiness();
  if (key === "snapshot" || key === "post_upgrade") R.snapForm = snapshotForm(await api("/api/snapshot"), key, {});
  if (key === "capacity") R.cap = { info: await api("/api/capacity"), files: new Set(), search: "", window: "", stat: "average", warning: 70, critical: 90 };
  const known = new Set(inv.devices.map((d) => d.host));
  const factsOf = Object.fromEntries(inv.devices.map((d) => [d.host, d.facts]));
  const typedFromQuery = [];
  for (const t of (query.targets || "").split(",").filter(Boolean)) {
    if (inv.batches.some((b) => b.name === t)) R.batches.add(t);
    else if (known.has(t)) R.devices.add(t);
    else typedFromQuery.push(t);
  }
  R.typed = typedFromQuery.join(", ");
  if (R.typed && !R.batches.size && !R.devices.size) R.tab = "typed";
  if (query.from) await refillFrom(query.from);  // "Change and run again": the same choices, ready to edit

  async function refillFrom(jobId) {
    let request;
    try { request = ((await api("/api/jobs/" + encodeURIComponent(jobId))).info || {}).request; } catch (e) { return; }
    if (!request || request.action !== key) return;
    R.batches.clear(); R.devices.clear(); R.ha.clear();
    const typed = [];
    for (const t of request.targets || []) {
      if (inv.batches.some((b) => b.name === t)) R.batches.add(t); else if (known.has(t)) R.devices.add(t); else typed.push(t);
    }
    R.typed = typed.join(", ");
    R.tab = R.batches.size ? "batches" : R.devices.size ? "devices" : "typed";
    const options = request.options || {};
    if (options.timeout_minutes) R.timeout = options.timeout_minutes;
    if (options.folder) R.folder = options.folder;
    if (Array.isArray(request.commands) && request.commands.length) R.commands = request.commands.map(String);
    (request.ha || []).forEach((x) => R.ha.add(x));
    const cap = request.capacity;
    if (cap && R.cap) {
      R.cap.files = new Set((cap.files || []).filter((n) => R.cap.info.files.some((f) => f.name === n)));
      R.cap.window = ""; R.cap.stat = "average";
      R.cap.warning = cap.warning || 70; R.cap.critical = cap.critical || 90;
    }
    const rd = request.readiness;
    if (rd && R.rd) {
      R.rd.target = rd.target_version || "";
      if (Array.isArray(rd.checks)) applyReadinessSelection(R.rd, rd.checks);
    }
  }

  const typedList = () => R.typed.split(/[\s,]+/).filter(Boolean);
  /* The devices the HA chips count: what is picked, or every firewall that could be picked if nothing is yet */
  const pickedDevices = () => {
    const hosts = new Set([...R.devices, ...typedList()]);
    for (const b of inv.batches) if (R.batches.has(b.name)) b.devices.forEach((d) => hosts.add(d.host));
    if (!hosts.size) { inv.batches.forEach((b) => b.devices.forEach((d) => hosts.add(d.host))); (inv.firewalls || []).forEach((f) => hosts.add(f.host)); }
    return [...hosts].map((host) => ({ host, facts: factsOf[host] }));
  };
  const allTargets = () => [...new Set([...R.batches, ...R.devices, ...typedList()])];

  /* ---- section 1: which devices ---- */
  const tabsEl = h("div"), contentEl = h("div"), devicesCard = h("section", { class: "card" });
  const loginsCard = h("section", { class: "card", style: { display: "none" } });
  const optionsCard = h("section", { class: "card" });
  const summaryEl = h("div");

  function renderTabs() {
    const defs = [];
    if (inv.batches.length) defs.push(["batches", "Batches", R.batches.size]);
    if (inv.devices.length) defs.push(["devices", "Individual devices", R.devices.size]);
    defs.push(["typed", "Type addresses", typedList().length]);
    if (!defs.some(([id]) => id === R.tab)) R.tab = defs[0][0];
    setChildren(tabsEl, h("div", { class: "tabs", role: "tablist" }, defs.map(([id, label, n]) =>
      h("button", { class: "tab" + (R.tab === id ? " active" : ""), role: "tab", onclick: () => { R.tab = id; renderTabs(); renderContent(); } },
        label, n ? h("span", { class: "count" }, String(n)) : null))));
  }
  function onSelection() { renderTabs(); schedulePrepare(); if (haBar) haBar.refresh(); }

  function renderContent() {
    if (R.tab === "batches") {
      const cards = inv.batches.map((b) => {
        const box = h("input", { type: "checkbox", checked: R.batches.has(b.name), onchange: () => {
          if (box.checked) R.batches.add(b.name); else R.batches.delete(b.name);
          card.classList.toggle("selected", box.checked); onSelection();
        } });
        const card = h("label", { class: "batch-card" + (R.batches.has(b.name) ? " selected" : "") }, box,
          h("div", null, h("div", { class: "t" }, b.name), h("div", { class: "small muted" }, b.type === "panoramas" ? plural(b.devices.length, "Panorama") : plural(b.devices.length, "device")),
            h("div", { style: { marginTop: "6px" } }, batchBadge(b)),
            h("div", { style: { marginTop: "6px" } }, haMix(b.devices.map((d) => haRole(d.facts))))));
        return card;
      });
      setChildren(contentEl,
        h("div", { class: "row", style: { marginBottom: "12px" } },
          h("button", { class: "btn small", onclick: () => { inv.batches.forEach((b) => R.batches.add(b.name)); renderContent(); onSelection(); } }, "Select all"),
          h("button", { class: "btn small ghost", onclick: () => { R.batches.clear(); renderContent(); onSelection(); } }, "Clear")),
        h("div", { class: "batch-cards" }, cards));
    } else if (R.tab === "devices") {
      const rows = inv.devices.map((d) => {
        const box = h("input", { type: "checkbox", checked: R.devices.has(d.host), onchange: () => {
          if (box.checked) R.devices.add(d.host); else R.devices.delete(d.host);
          onSelection();
        } });
        const row = h("label", { class: "pick", "data-text": [d.host, d.name, d.groups.join(" ")].join(" ").toLowerCase() }, box,
          h("div", { class: "pick-main" }, h("div", { class: "pick-title" }, h("span", { class: "mono" }, d.host), d.name ? "  " + d.name : ""),
            h("div", { class: "pick-sub" }, d.groups.join(", "))));
        row.box = box;
        row.host = d.host;
        return row;
      });
      const list = h("div", { class: "pick-list" }, rows);
      const visible = () => rows.filter((r) => r.style.display !== "none");
      setChildren(contentEl,
        h("div", { class: "row", style: { marginBottom: "12px" } },
          h("div", { class: "grow", style: { minWidth: "220px" } }, searchBox("Search by address, hostname or batch", (q) => {
            for (const r of rows) r.style.display = !q || r.dataset.text.includes(q) ? "" : "none";
          })),
          h("button", { class: "btn small", onclick: () => { visible().forEach((r) => { r.box.checked = true; R.devices.add(r.host); }); onSelection(); } }, "Select shown"),
          h("button", { class: "btn small ghost", onclick: () => { R.devices.clear(); rows.forEach((r) => (r.box.checked = false)); onSelection(); } }, "Clear")),
        list);
    } else {
      const area = h("textarea", { placeholder: "10.1.1.5, fw-edge-01.local\n10.1.1.9\npanorama1.local:0123456789", "aria-label": "Addresses",
        oninput: () => { R.typed = area.value; onSelection(); } });
      area.value = R.typed;
      setChildren(contentEl, area,
        h("p", { class: "hint" }, "Separate addresses with spaces, commas or new lines."));
    }
  }
  const haBar = key === "connectivity" ? null : haFilterBar(pickedDevices, R.ha, () => schedulePrepare());
  setChildren(devicesCard,
    h("div", { class: "card-head" }, h("div", { class: "step-no" }, "1"), h("div", { class: "grow" }, h("h2", null, "Which devices?"),
      h("p", null, "Pick whole batches, individual firewalls, or type addresses. You can mix them."),
      key === "capacity" ? h("p", { class: "hint" }, "A new tech support file is exported from each firewall you pick, and then analyzed. To analyze files exported earlier instead, choose them under Options and pick no firewall here.") : null)),
    tabsEl, contentEl,
    key === "connectivity" ? null : h("div", { style: { marginTop: "16px", paddingTop: "14px", borderTop: "1px solid var(--border)" } },
      h("div", { class: "label" }, "Only devices in this HA state"),
      haBar));

  /* ---- preparing: what would run, who needs a login ---- */
  const schedulePrepare = debounce(doPrepare, 250);
  async function doPrepare() {
    const targets = allTargets();
    const seq = ++R.seq;
    if (!targets.length) { R.prepared = null; R.prepareError = null; renderLogins(); renderSummary(); return; }
    try {
      const prepared = await api("/api/prepare", { targets, action: key, ha: [...R.ha] });
      if (seq !== R.seq) return;
      R.prepared = prepared; R.prepareError = null;
      if (R.snapForm) {  // the kind of devices decides the items, and for the post-upgrade check what their baselines hold decides what can be compared
        try { R.snapForm.update(await api("/api/snapshot?devices=" + prepared.devices.map((d) => encodeURIComponent(d.host)).join(","))); } catch (e) { /* the form still works */ }
      }
    } catch (e) {
      if (seq !== R.seq) return;
      R.prepared = null; R.prepareError = e.message;
    }
    renderLogins(); renderSummary();
  }

  /* ---- section 2: logins, only when some device lacks one ---- */
  const needing = () => (R.prepared ? R.prepared.devices.filter((d) => d.missing.length) : []);
  const fieldsOf = (devs) => ["username", "password"].filter((f) => devs.some((d) => d.missing.includes(f)));
  const groupsOf = (devs) => { const g = {}; for (const d of devs) { if (!g[d.group]) g[d.group] = []; g[d.group].push(d); } return g; };

  function loginInputs(fields, store) {
    return h("div", { class: "grid cols-2" }, fields.map((f) => h("label", { class: "field" },
      h("span", { class: "label" }, f === "username" ? "Username" : "Password"),
      h("input", { type: f === "password" ? "password" : "text", autocomplete: f === "password" ? "new-password" : "off", value: store[f] || "",
        oninput: (e) => { store[f] = e.target.value; renderSummary(); } }))));
  }
  function renderLogins() {
    const devs = needing();
    loginsCard.style.display = devs.length ? "" : "none";
    if (R.optionsStep) R.optionsStep.textContent = stepNo();
    if (!devs.length) return;
    const groups = groupsOf(devs);
    const groupNames = Object.keys(groups);
    if (R.mode === "batch" && groupNames.length < 2) R.mode = "all";
    const choice = (id, title, desc) => h("label", { class: "choice" + (R.mode === id ? " selected" : ""), onclick: () => { R.mode = id; renderLogins(); renderSummary(); } },
      h("input", { type: "radio", name: "mode", checked: R.mode === id }), h("div", null, h("div", { class: "choice-title" }, title), h("div", { class: "choice-desc" }, desc)));

    let forms;
    if (R.mode === "all") {
      forms = h("div", { style: { marginTop: "14px" } }, loginInputs(fieldsOf(devs), R.logins.all));
    } else if (R.mode === "batch") {
      forms = h("div", { style: { marginTop: "14px" } }, groupNames.map((g) => {
        if (!R.logins.batches[g]) R.logins.batches[g] = {};
        return h("div", { style: { marginBottom: "14px" } }, h("div", { class: "label" }, g === "typed addresses" ? "The addresses you typed" : "Batch: " + g + " (" + plural(groups[g].length, "device") + ")"),
          loginInputs(fieldsOf(groups[g]), R.logins.batches[g]));
      }));
    } else {
      forms = h("div", { style: { marginTop: "14px" } }, devs.map((d) => {
        if (!R.logins.devices[d.host]) R.logins.devices[d.host] = {};
        return h("div", { style: { marginBottom: "12px" } }, h("div", { class: "label" }, h("span", { class: "mono" }, d.host), d.name ? "  " + d.name : ""),
          loginInputs(d.missing, R.logins.devices[d.host]));
      }));
    }
    setChildren(loginsCard,
      h("div", { class: "card-head" }, h("div", { class: "step-no" }, "2"), h("div", { class: "grow" }, h("h2", null, "Logins"),
        h("p", null, plural(devs.length, "device") + " " + (devs.length === 1 ? "has" : "have") + " no " + fieldsOf(devs).join(" or ") + " in the inventory. A device that has its own login, or whose batch has one, keeps it."))),
      devs.length > 1 ? h("div", null,
        choice("all", "One login for all " + devs.length + " devices", "The same username and password is used for each of them."),
        groupNames.length > 1 ? choice("batch", "One login for each batch (" + groupNames.length + " logins)", "Each batch gets its own username and password.") : null,
        choice("each", "A different login for each device (" + devs.length + " logins)", "Enter a username and password for every device.")) : null,
      forms,
      h("p", { class: "hint" }, "Logins are used for this run only. They are never saved."));
  }
  function loginsComplete() {
    const devs = needing();
    if (!devs.length) return true;
    const filled = (store, fields) => fields.every((f) => store && (store[f] || "").length);
    if (R.mode === "all") return filled(R.logins.all, fieldsOf(devs));
    if (R.mode === "batch") return Object.entries(groupsOf(devs)).every(([g, ds]) => filled(R.logins.batches[g], fieldsOf(ds)));
    return devs.every((d) => filled(R.logins.devices[d.host], d.missing));
  }
  function loginsPayload() {
    const devs = needing();
    if (!devs.length) return undefined;
    if (R.mode === "all") return Object.assign({ mode: "all" }, R.logins.all);
    if (R.mode === "batch") return { mode: "batch", batches: R.logins.batches };
    return { mode: "each", devices: R.logins.devices };
  }

  /* ---- section 3: options ---- */
  const stepNo = () => (loginsCard.style.display === "none" ? "2" : "3");
  function renderOptions() {
    const fields = [];
    if (A.opts.includes("timeout")) {  // only where a tech support file is exported: the other exports do not wait for one
      fields.push(h("div", null, h("label", { class: "field" }, h("span", { class: "label" }, "Minutes each firewall may take"),
        h("input", { type: "number", min: 1, max: 240, value: String(R.timeout), oninput: (e) => { R.timeout = Math.max(1, parseInt(e.target.value || "1", 10) || 1); renderSummary(); } })),
        h("p", { class: "hint" }, "How long to wait for one firewall to build its tech support file before giving up on it. Large or busy firewalls can need 10-15 minutes. Download time is extra.")));
    }
    if (A.opts.includes("folder")) {
      fields.push(h("div", null, h("label", { class: "field" }, h("span", { class: "label" }, "Save into this folder"),
        h("input", { type: "text", placeholder: S.state.folders.backups, value: R.folder, oninput: (e) => { R.folder = e.target.value; renderSummary(); } })),
        h("p", { class: "hint" }, "Files go into a sub-folder for the type (tech-support-files, device-states or configurations). Leave empty for the default.")));
    }
    // a page whose only option was how many devices at a time has nothing left to ask
    optionsCard.style.display = fields.length || ["readiness", "capacity", "commands"].includes(key) || R.snapForm ? "" : "none";
    R.optionsStep = h("div", { class: "step-no" }, stepNo());
    setChildren(optionsCard,
      h("div", { class: "card-head" }, R.optionsStep, h("div", { class: "grow" }, h("h2", null, "Options"))),
      fields.length ? h("div", { class: "grid cols-2" }, fields) : null,
      key === "readiness" ? readinessBlock() : null,
      key === "capacity" ? capacityBlock() : null,
      key === "commands" ? commandsBlock() : null,
      R.snapForm ? snapshotBlock() : null);
  }

  /* ---- run commands: the operational commands to run, as many as needed ---- */
  const commandsList = () => R.commands.map((c) => c.trim()).filter(Boolean);
  function commandsBlock() {
    const box = h("div", { class: "rd" }), caution = h("div");
    const changing = () => commandsList().filter((c) => c.split(/[\s>]+/)[0].replace("<", "") !== "show");
    const warn = () => setChildren(caution, changing().length
      ? alertBox("warn", h("strong", null, "Not every command is a show command. "), "Commands such as request, clear, debug and test can change a device or its traffic, and request restart system restarts it. Check them before you start.")
      : null);
    const draw = () => { setChildren(box,
      h("h3", null, "Commands"),
      h("p", { class: "hint" }, "Any command of the operational (normal) mode can be run: show, request, test, debug, clear and others. Configuration mode, and commands that need an interactive terminal such as less, tail or ping, cannot be run through the API. Put a value in double quotes, for example show interface \"ethernet1/1\". A few commands, such as show arp, need the XML form: <show><arp><entry name='all'/></arp></show>. Every device runs every command, and the report shows what each returned."),
      h("div", { class: "rd-rows", style: { marginLeft: "0" } },
        R.commands.map((c, i) => h("div", { class: "rd-repeat" },
          h("label", { class: "field", style: { flex: "1", margin: "0" } }, h("input", { type: "text", value: c, placeholder: "show system info", "aria-label": "Command " + (i + 1), class: "mono",
            oninput: (e) => { R.commands[i] = e.target.value; warn(); renderSummary(); } })),
          R.commands.length > 1 ? h("button", { class: "btn small ghost", title: "Remove this command", "aria-label": "Remove this command", onclick: () => { R.commands.splice(i, 1); draw(); renderSummary(); } }, icon("trash")) : null)),
        R.commands.length < 20 ? h("button", { class: "btn small", onclick: () => { R.commands.push(""); draw(); } }, icon("plus"), "Add another") : null),
      caution); warn(); };
    draw();
    return box;
  }

  /* ---- capacity: the tech support files to read, the time frame and the thresholds ---- */
  const capacityOk = () => { const c = R.cap; return c.warning > 0 && c.warning < c.critical && c.critical <= 100; };
  function capacityBlock() {
    const c = R.cap, box = h("div", { class: "rd" });
    const redraw = () => { setChildren(box, ...parts()); renderSummary(); };
    const visible = () => c.info.files.filter((f) => !c.search || (f.name + " " + (f.serial || "")).toLowerCase().includes(c.search.toLowerCase()));
    const when = (x) => x.replace("T", " ");
    const parts = () => {
      const files = visible();
      return [
        h("h3", null, "Tech support files exported earlier"),
        h("p", { class: "hint" }, "Analyze these as well as, or instead of, new files from the firewalls chosen above. Nothing is connected to for them, and the report says when each was taken."),
        c.info.files.length ? [
          h("div", { class: "row", style: { margin: "8px 0" } },
            h("input", { type: "search", placeholder: "Search the files", value: c.search, "aria-label": "Search tech support files", oninput: (e) => { c.search = e.target.value; const pos = e.target.selectionStart; redraw(); const el = box.querySelector("input[type=search]"); el.focus(); el.setSelectionRange(pos, pos); } }),
            h("button", { class: "btn small", onclick: () => { c.files = new Set(c.info.files.filter((f) => f.latest).map((f) => f.name)); redraw(); } }, "Newest of each firewall"),
            h("button", { class: "btn small", onclick: () => { c.files = new Set(); redraw(); } }, "None")),
          h("div", { class: "pick-list", style: { maxHeight: "240px", overflow: "auto" } }, files.slice(0, 200).map((f) =>
            h("label", { class: "check-row" },
              h("input", { type: "checkbox", checked: c.files.has(f.name), onchange: (e) => { e.target.checked ? c.files.add(f.name) : c.files.delete(f.name); renderSummary(); } }),
              h("span", { class: "mono" }, f.host || f.name), f.serial ? h("span", { class: "muted" }, "  " + f.serial) : null,
              h("span", { class: "muted" }, "  " + when(f.taken) + (f.latest ? " · newest" : ""))))),
          files.length > 200 ? h("p", { class: "hint" }, "Showing 200 of " + files.length + ". Search to narrow it.") : null,
        ] : h("p", { class: "muted" }, "No tech support files have been exported yet. Pick firewalls above and a new one is exported from each."),
        capacityJudgement(c, renderSummary),
      ];
    };
    setChildren(box, ...parts());
    return box;
  }

  function snapshotBlock() {
    for (const type of ["input", "change", "click"]) R.snapForm.el.addEventListener(type, () => setTimeout(renderSummary, 0));
    return h("div", { style: { marginTop: "18px", paddingTop: "14px", borderTop: "1px solid var(--border)" } }, R.snapForm.el);
  }
  function readinessBlock() {
    return readinessOptions(R.rd, renderSummary, renderOptions);
  }

  /* ---- summary and start ---- */
  function cliCommand() {
    if (!A.cli) return null;
    const parts = ["assurance-cli", A.cli[0], ...allTargets().map(shellQuote)];
    if (S.state.inventory.path) parts.push("--inventory", shellQuote(S.state.inventory.path));
    parts.push(...A.cli.slice(1));
    if (A.opts.includes("timeout")) parts.push("--tech-support-generation-timeout", String(R.timeout * 60));
    for (const role of R.ha) parts.push("--ha", role);
    if (key === "readiness") {
      if (R.rd.profile) parts.push("--profile", shellQuote(R.rd.profile));
      else if (R.rd.target.trim()) parts.push("--target-version", shellQuote(R.rd.target.trim()));
    }
    if (key === "capacity") {
      const c = R.cap;
      for (const name of c.files) parts.push("--from-tsf", shellQuote(c.info.folder + "/" + name));
      if (c.window) parts.push("--window", c.window, "--stat", c.stat);
      if (c.warning !== 70) parts.push("--warning", String(c.warning));
      if (c.critical !== 90) parts.push("--critical", String(c.critical));
    }
    if (key === "commands") for (const c of commandsList()) parts.push("-c", shellQuote(c));
    if (A.opts.includes("folder") && R.folder.trim()) parts.push("--backup-path", shellQuote(R.folder.trim()));
    return parts.join(" ");
  }
  async function start() {
    const payload = { action: key, targets: allTargets(), ha: [...R.ha], options: { timeout_minutes: R.timeout }, logins: loginsPayload() };
    if (A.opts.includes("folder") && R.folder.trim()) payload.options.folder = R.folder.trim();
    if (key === "capacity") payload.capacity = { files: [...R.cap.files], window: R.cap.window, stat: R.cap.stat, warning: R.cap.warning, critical: R.cap.critical };
    if (key === "readiness") payload.readiness = { target_version: R.rd.target.trim(), checks: readinessChecks(R.rd) };
    if (key === "commands") payload.commands = commandsList();
    if (R.snapForm) payload.snapshot = R.snapForm.get();
    try {
      const { job } = await api("/api/jobs", payload);
      await loadState().catch(() => {});
      location.hash = "#/job/" + job;
    } catch (e) { toast("bad", e.message); }
  }
  function renderSummary() {
    const p = R.prepared;
    const blockers = [];
    const filesChosen = key === "capacity" ? R.cap.files.size : 0;
    if (!allTargets().length && !filesChosen) blockers.push(key === "capacity" ? "Choose a device or a tech support file" : "Choose at least one device");
    else if (!allTargets().length) { /* only files: nothing to look up */ }
    else if (R.prepareError) blockers.push(R.prepareError);
    else if (!p) blockers.push("Checking the selection...");
    else if (!loginsComplete()) blockers.push("Fill in the missing logins");
    if (p && !p.total && allTargets().length) blockers.push(p.excluded_by_ha ? "None of the devices you picked is in the chosen HA state. Run Check connectivity first so it is known." : "No devices");
    if (key === "capacity" && !capacityOk()) blockers.push("The warning level must be above 0 and below the critical level, which is 100 at most");
    if (key === "readiness" && !readinessChecks(R.rd).length) blockers.push("Turn on at least one check");
    if (key === "commands" && !commandsList().length) blockers.push("Enter at least one command");
    if (R.snapForm && R.snapForm.valid()) blockers.push(R.snapForm.valid());
    if (key === "readiness" && readinessMissing(R.rd)) blockers.push(readinessMissing(R.rd));
    if (S.state.job) blockers.push("Another job is running");

    const noBaseline = p && p.without_baseline ? p.without_baseline.length : 0;
    const cmd = cliCommand();

    setChildren(summaryEl, h("section", { class: "card" },
      h("h2", { style: { marginBottom: "12px" } }, "Ready to run"),
      h("dl", { class: "kv" },
        h("dt", null, "Task"), h("dd", null, A.title),
        h("dt", null, key === "capacity" ? "New tech support files" : "Devices"), h("dd", null, p ? String(p.total) : allTargets().length ? "..." : "0"),
        A.opts.includes("timeout") ? [h("dt", null, "Time per firewall"), h("dd", null, R.timeout + " min")] : null,
        key === "capacity" ? [h("dt", null, "Files exported earlier"), h("dd", null, String(R.cap.files.size))] : null,
        key === "commands" ? [h("dt", null, "Commands"), h("dd", null, String(commandsList().length))] : null,
        key === "readiness" ? [h("dt", null, "Checks"), h("dd", null, readinessChecks(R.rd).length + (R.rd.target.trim() ? " · for " + R.rd.target.trim() : ""))] : null,
        p && p.total ? [h("dt", null, "HA states"), h("dd", null, haMix(p.devices.map((d) => d.ha)))] : null,
        p && p.excluded_by_ha ? [h("dt", null, "Left out"), h("dd", null, plural(p.excluded_by_ha, "device") + " not in the chosen HA state")] : null,
        null),
      p && p.devices.length ? h("div", { style: { marginTop: "14px" } }, h("div", { class: "label" }, "Includes"),
        h("div", { class: "small" }, p.devices.slice(0, 6).map((d) => h("div", null, devLink(d.host, d.host, "mono"), d.name ? "  " + d.name : "")),
          p.devices.length > 6 ? h("div", { class: "muted" }, "and " + (p.devices.length - 6) + " more") : null)) : null,
      key === "post_upgrade" && p ? h("div", { style: { marginTop: "12px" } }, alertBox(noBaseline ? "warn" : "info",
        noBaseline ? plural(noBaseline, "device") + " " + (noBaseline === 1 ? "has" : "have") + " no earlier snapshot, so " + (noBaseline === 1 ? "it" : "they") + " will be snapshotted but not compared. Take a baseline before the upgrade."
          : "A new snapshot is taken and compared with each device's latest earlier one.")) : null,
      cmd ? h("div", { style: { marginTop: "14px" } }, h("div", { class: "label" }, "The same thing on the command line"), codeBox(cmd)) : null,
      h("button", { class: "btn primary big block", style: { marginTop: "16px" }, disabled: blockers.length > 0, onclick: start }, icon("play"), "Start"),
      blockers.length ? h("p", { class: "hint", style: { textAlign: "center" } }, blockers[0], S.state.job ? [" ", h("a", { href: "#/job/" + S.state.job.id }, "View it")] : null) : null));
  }

  root.append(
    h("div", { class: "page-head" }, h("div", { class: "grow" }, h("div", { class: "eyebrow" }, A.group),
      h("h1", null, A.title), h("p", null, A.blurb))),
    h("div", { class: "layout-2" }, h("div", { class: "stack" }, devicesCard, loginsCard, optionsCard), h("div", { class: "sticky" }, summaryEl)));

  if (!inv.exists && !allTargets().length) {
    devicesCard.insertAdjacentElement("beforebegin", alertBox("info", h("strong", null, "No inventory yet. "),
      "You can still type addresses below, or ", h("a", { href: "#/discover" }, "discover firewalls from a Panorama"), " to build an inventory."));
  }
  renderTabs(); renderContent(); renderOptions(); renderLogins(); renderSummary();
  if (allTargets().length) doPrepare();
  const stateTimer = setInterval(() => loadState().then(renderSummary).catch(() => {}), 6000);
  return () => clearInterval(stateTimer);
}

/* ====================================================================================================
 * Job: live progress
 * ==================================================================================================== */

async function JobPage(root, [id]) {
  let snap;
  try { snap = await api("/api/jobs/" + id); } catch (e) { root.append(errorCard(e)); return; }
  return mountJob(root, snap, {});
}

/* The live progress of one job, drawn into `root`. On its own page by default; with `inline` it sits inside another
 * page: no links away, a new job (a retry) replaces this one through `onJob`, and `onFinish` runs when it ends. */
function mountJob(root, snap, opts = {}) {
  const id = snap.id, inline = !!opts.inline;
  const single = () => inline && (snap.total === 1 || snap.devices.length === 1);  // one device: the counts and filters say nothing
  const goTo = (job) => (opts.onJob ? opts.onJob(job) : (location.hash = "#/job/" + job));
  const A = ACTIONS[snap.action] || {};
  let offset = Date.now() / 1000 - snap.now;
  const serverNow = () => Date.now() / 1000 - offset;
  let filter = "all", es = null, poll = null, tick = null;
  const rows = {};

  const headEl = h("div"), overallEl = h("div"), chipsEl = h("div", { class: "chips" });
  // The parts of the header that must survive a redraw (it is redrawn every second and on every progress event).
  const eyebrowEl = h("div", { class: "eyebrow" }), titleEl = h("h1"), noteEl = h("p");
  const statusSlot = h("span"), elapsedEl = h("span", { class: "muted" }), stopSlot = h("span");
  headEl.append(h("div", { class: "page-head" }, h("div", { class: "grow" }, eyebrowEl, titleEl, noteEl), h("div", { class: "row" }, statusSlot, elapsedEl, stopSlot)));
  const chipBtns = {};
  let stopArmed = false, stopTimer = null;
  const stopBtn = h("button", { class: "btn small" });
  const paintStopBtn = () => setChildren(stopBtn, stopArmed ? [icon("alert"), "Click again to stop it all"] : [icon("stop"), "Stop"]);
  stopBtn.onclick = () => {  // two clicks, so one stray click does not stop everything
    if (!stopArmed) {
      stopArmed = true; paintStopBtn();
      stopTimer = setTimeout(() => { stopArmed = false; paintStopBtn(); }, 6000);
      return;
    }
    clearTimeout(stopTimer); stopArmed = false; paintStopBtn(); stopHosts(null);
  };
  paintStopBtn();
  const listEl = h("div", { class: "device-list" }), afterEl = h("div", { class: "stack", style: { marginTop: "18px" } });

  function stateIcon(d) {
    if (d.status === "running") return h("div", { class: "spinner" });
    if (d.status === "ok") return icon("check");
    if (d.status === "failed") return icon("x");
    if (d.status === "cancelled") return icon("stop");
    return icon("clock");
  }
  function makeRow(d) {
    const stateEl = h("div", { class: "state" }), nameEl = h("div", { class: "name" });
    const textEl = h("div", { class: "text" }), fill = h("span"), bar = h("div", { class: "bar" }, fill), timeEl = h("div", { class: "time" });
    // The buttons are made once and never rebuilt: the row's text is redrawn on every progress report, and a button
    // that is replaced under the pointer loses the click.
    const actionEl = h("span", { class: "dr-action" });
    const stopBtn = h("button", { class: "btn small ghost" }), againBtn = h("button", { class: "btn small ghost" });
    const el = h("div", { class: "device-row" }, stateEl, nameEl, h("div", { class: "detail" }, h("div", { class: "dr-top" }, textEl, actionEl), bar), timeEl);
    const row = { el, stateEl, nameEl, textEl, actionEl, stopBtn, againBtn, fill, bar, timeEl, d, action: "" };
    stopBtn.onclick = () => stopHosts([row.d.host]);
    againBtn.onclick = () => retry([row.d.host], null);
    paintRow(row);
    return row;
  }
  function paintRow(row) {
    const d = row.d;
    setChildren(row.stateEl, stateIcon(d));
    row.stateEl.className = "state " + (d.status === "ok" ? "ok" : d.status === "failed" ? "bad" : d.status === "cancelled" ? "stopped" : d.status === "queued" ? "queued" : "");
    setChildren(row.nameEl, devLink(d.host, d.label));
    row.textEl.className = "text" + (d.status === "failed" ? " bad" : d.status === "cancelled" ? " stopped" : "");
    if (d.status === "queued") setChildren(row.textEl, "Waiting for a free slot");
    else if (d.status === "running") setChildren(row.textEl, (d.stage || "Starting") + (d.percent !== null && d.percent !== undefined ? " · " + d.percent + "%" : ""));
    else if (d.status === "ok") setChildren(row.textEl, d.output_file ? "Saved " + baseName(d.output_file) : d.message || "Done", d.output_file && d.message ? " · " + d.message : "");
    else setChildren(row.textEl, d.message || (d.status === "cancelled" ? "Cancelled" : "Failed"));

    // the one action this row offers now; the slot is only touched when that changes
    const live = snap.status === "running" && (d.status === "queued" || d.status === "running");
    const want = live ? (single() ? "" : snap.stopped || stopping.has(d.host) ? "stopping" : d.status === "queued" ? "skip" : "stop")
      : snap.status !== "running" && d.status === "failed" ? "again" : snap.status !== "running" && d.status === "cancelled" ? "run" : "";
    if (want !== row.action) {
      row.action = want;
      if (want === "stop" || want === "skip") { setChildren(row.stopBtn, icon("stop"), want === "skip" ? "Skip" : "Stop"); row.stopBtn.title = want === "skip" ? "Do not start this one" : "Stop this one"; setChildren(row.actionEl, row.stopBtn); }
      else if (want === "again" || want === "run") { setChildren(row.againBtn, want === "run" ? "Run it" : "Try again"); setChildren(row.actionEl, row.againBtn); }
      else if (want === "stopping") setChildren(row.actionEl, h("span", { class: "muted small" }, "stopping..."));
      else clear(row.actionEl);
    }
    row.bar.style.display = d.status === "queued" || d.status === "failed" || d.status === "cancelled" ? "none" : "";
    row.bar.className = "bar" + (d.status === "ok" ? " ok" : d.status === "running" && (d.percent === null || d.percent === undefined) ? " pulse" : "");
    row.fill.style.width = (d.status === "ok" ? 100 : d.percent || 0) + "%";
    paintTime(row);
    row.el.style.display = filter === "all" || filter === d.status ? "" : "none";
  }
  function paintTime(row) {
    const d = row.d;
    let text = "";
    if (d.status === "running" && d.started) text = fmtDur(serverNow() - d.started);
    else if ((d.status === "ok" || d.status === "failed") && d.started && d.finished) text = fmtDur(d.finished - d.started);
    row.timeEl.textContent = text;
  }

  function counts() {
    const c = { all: snap.devices.length, queued: 0, running: 0, ok: 0, failed: 0, cancelled: 0 };
    for (const d of snap.devices) c[d.status]++;
    return c;
  }
  function paintHead() {
    const c = counts();
    const finished = snap.status !== "running";
    const elapsed = fmtDur(((snap.finished || serverNow()) - snap.started));
    const statusBadge = snap.status === "running" ? (snap.stopped ? badge("warn", "Stopping...", "stop") : badge("info", "Running"))
      : snap.status === "failed" ? badge("bad", "Failed", "x") : snap.stopped ? badge("warn", "Stopped", "stop") : c.failed ? badge("warn", "Finished with failures", "alert") : c.cancelled ? badge("warn", "Finished, some stopped", "stop") : badge("ok", "Finished", "check")
    const done = c.ok + c.failed + c.cancelled;;
    setChildren(eyebrowEl, A.group || "Job");
    titleEl.textContent = snap.title;
    const step = (snap.extra || {}).step;
    noteEl.textContent = step && snap.status === "running" ? "Step " + step.n + " of " + step.of + ": " + step.label : snap.note || "";
    setChildren(statusSlot, statusBadge);
    elapsedEl.textContent = elapsed;
    const stoppable = snap.status === "running" && !snap.stopped;
    if (stoppable && !stopSlot.firstChild) stopSlot.append(stopBtn);  // the same button every time, never a new one
    if (!stoppable && stopSlot.firstChild) clear(stopSlot);
    const pct = c.all ? Math.round((done / c.all) * 100) : 0;
    if (single()) { clear(overallEl); clear(chipsEl); return; }
    setChildren(overallEl, h("div", { class: "card" },
      h("div", { class: "row", style: { marginBottom: "10px" } }, h("strong", { class: "grow" }, done + " of " + c.all + " devices done"),
        h("span", { class: "muted" }, pct + "%")),
      h("div", { class: "bar big" + (finished && !c.failed ? " ok" : "") }, h("span", { style: { width: pct + "%" } }))));
    const chipDefs = [["all", "All"], ["running", "Running"], ["queued", "Waiting"], ["ok", "Done"], ["failed", "Failed"], ["cancelled", "Stopped"]];
    for (const [id, label] of chipDefs) {  // the same buttons every time, only their text changes
      if (!chipBtns[id]) chipBtns[id] = h("button", { class: "chip-btn", onclick: () => { filter = id; paintHead(); for (const r of Object.values(rows)) paintRow(r); } });
      chipBtns[id].className = "chip-btn" + (filter === id ? " active" : "");
      chipBtns[id].textContent = label + " " + c[id];
    }
    setChildren(chipsEl, chipDefs.filter(([id]) => id !== "cancelled" || c.cancelled).map(([id]) => chipBtns[id]));
  }
  function renderAll() {
    for (const k of Object.keys(rows)) delete rows[k];
    const made = [];
    for (const d of snap.devices) { const row = makeRow(d); rows[d.host] = row; made.push(row.el); }
    if (!snap.devices.length) made.push(h("div", { class: "empty" }, h("div", { class: "spinner", style: { margin: "0 auto 10px" } }), "Starting..."));
    setChildren(listEl, ...made);
    paintHead();
    if (snap.status !== "running") paintAfter();
  }

  function onEvent(ev) {
    if (ev.type === "start") { snap = ev.snapshot; offset = Date.now() / 1000 - snap.now; renderAll(); if (opts.onProgress) opts.onProgress(); return; }
    if (ev.type === "device") {
      const row = rows[ev.host];
      if (!row) return;
      Object.assign(row.d, { status: ev.status, started: ev.started || row.d.started });
      if (ev.stage !== undefined) { row.d.stage = ev.stage; row.d.percent = ev.percent; }
      if (ev.status !== "running") Object.assign(row.d, { message: ev.message || "", output_file: ev.output_file, finished: ev.finished });
      paintRow(row); paintHead();
      if (ev.status !== "running" && opts.onProgress) opts.onProgress();  // a device finished a step: what it saved can be shown
      return;
    }
    if (ev.type === "step") {  // the workflow moved to another step
      snap.extra = Object.assign({}, snap.extra, { step: ev.step });
      if (!ev.step) delete snap.extra.step;
      paintHead(); if (opts.onProgress) opts.onProgress();
      return;
    }
    if (ev.type === "finished") finish();
  }
  const stopping = new Set();  // asked to stop, not stopped yet
  async function stopHosts(hosts) {  // hosts = null stops the whole job
    try {
      await api("/api/jobs/cancel", hosts ? { job: id, hosts } : { job: id });
      if (hosts) hosts.forEach((x) => stopping.add(x)); else snap.stopped = true;
      paintHead(); for (const r of Object.values(rows)) paintRow(r);
    } catch (e) { toast("bad", e.message); }
  }
  /* run the devices that failed again (all of them, or the ones named), optionally with more minutes each */
  async function retry(hosts, minutes) {
    try {
      const body = { job: id };
      if (hosts) body.hosts = hosts;
      if (minutes) body.options = { timeout_minutes: minutes };
      const r = await api("/api/jobs/retry", body);
      await loadState().catch(() => {});
      goTo(r.job);
    } catch (e) { toast("bad", e.message); }
  }
  async function finish() {
    if (es) { es.close(); es = null; }
    if (poll) { clearInterval(poll); poll = null; }
    try { snap = await api("/api/jobs/" + id); } catch (e) { /* keep what we have */ }
    renderAll();
    loadState().catch(() => {});
    if (opts.onFinish) opts.onFinish(snap);
  }
  function startPolling() {
    if (poll) return;
    poll = setInterval(async () => {
      try {
        snap = await api("/api/jobs/" + id);
        offset = Date.now() / 1000 - snap.now;
        renderAll();
        if (snap.status !== "running") finish();
      } catch (e) { /* try again next time */ }
    }, 2000);
  }

  function paintAfter() {
    const c = counts();
    const failed = snap.devices.filter((d) => d.status === "failed");
    const kids = [];
    const flow = (snap.extra || {}).workflow;
    if (snap.status === "failed") kids.push(alertBox("bad", h("strong", null, "The task stopped. "), snap.error || "Unexpected error."));
    else if (flow) kids.push(workflowSummary(flow, snap.stopped));
    else if (!c.failed && !c.cancelled) kids.push(alertBox("ok", h("strong", null, "All " + plural(c.ok, "device") + " succeeded.")));
    else kids.push(alertBox("warn", h("strong", null, plural(c.ok, "device") + " succeeded" + (c.failed ? ", " + c.failed + " failed" : "") + (c.cancelled ? ", " + c.cancelled + " stopped" : "") + ". "),
      c.cancelled ? "Nothing is kept for the ones that were stopped. What the others saved is still there." : "The ones that worked are done; only the failed ones need another look."));
    if (failed.some((d) => /login rejected/i.test(d.message))) {
      kids.push(alertBox("info", h("strong", null, "Login rejected. "), "Check the username and password for those devices, in the inventory or in the form, then run it again for just them."));
    }
    const extra = snap.extra || {};
    const deviceReports = extra.reports || [];
    if (deviceReports.length && !flow) {  // a capacity report for each device, opened on its own
      kids.push(h("div", { class: "card" }, h("h2", { style: { marginBottom: "4px" } }, deviceReports.length > 1 ? "Capacity reports" : "Capacity report"),
        h("p", { class: "hint", style: { marginBottom: "12px" } }, "One report for each device. Open it, or print it to PDF from the browser."),
        table([
          { label: "Device", render: (r) => deviceName({ host: r.host, name: r.name }) },
          { label: "Report", w: "170px", render: (r) => h("a", { class: "btn small", href: "/api/reports/" + encodeURIComponent(r.report), target: "_blank", rel: "noopener" }, icon("file-text"), "Open the report") },
        ], deviceReports)));
    } else if (extra.report && !flow) {  // the steps 1 to 6 workflow has no report of its own to show: the results are on the window page
      kids.push(h("div", { class: "card" }, h("div", { class: "row" },
        h("div", { class: "grow" }, h("h2", null, snap.action === "commands" ? "Command output report" : "Capacity report"),
          h("p", { class: "hint" }, (snap.action === "commands" ? "What every device returned for every command, in one page." : "The report of this device.") + " Print it to PDF from the browser. Saved as " + extra.report + ".")),
        h("a", { class: "btn primary", href: "/api/reports/" + encodeURIComponent(extra.report), target: "_blank", rel: "noopener" }, icon(snap.action === "commands" ? "server" : "activity"), "Open the report"))));
    }
    if (extra.comparisons) {
      kids.push(h("div", { class: "card" }, h("h2", { style: { marginBottom: "12px" } }, "Post-upgrade comparison"),
        extra.comparisons.length ? table([
          { label: "Device", render: (r) => devLink(r.host || r.label, r.label, "mono") },
          { label: "Compared with baseline from", render: (r) => fmtWhen(r.baseline_taken) },
          { label: "Passed", cls: "num", render: (r) => r.passed === null ? null : String(r.passed) },
          { label: "Failed", cls: "num", render: (r) => r.failed === null ? null : String(r.failed) },
          { label: "Verdict", render: (r) => r.verdict === "pass" ? badge("ok", "PASS", "check") : r.verdict === "check" ? badge("bad", "CHECK", "alert") : badge("warn", "No data") },
        ], extra.comparisons) : h("p", { class: "muted" }, "Nothing was compared: no device had an earlier snapshot to compare with."),
        extra.without_baseline && extra.without_baseline.length ? h("p", { class: "hint" }, plural(extra.without_baseline.length, "device") + " had no earlier snapshot and were not compared: " + extra.without_baseline.join(", ")) : null,
        extra.items && extra.items.length ? h("p", { class: "hint" }, "Compared, the same for every firewall: " + extra.items.join(", ") + ".") : null,
        extra.dropped && extra.dropped.length ? h("p", { class: "hint" }, "Left out because a baseline lacked them: " + extra.dropped.join(", ") + ".") : null,
        extra.baselines_differ ? h("p", { class: "hint" }, "The baselines were not all taken with the same items, so only the items they share were compared.") : null));
    }
    const changed = extra.inventory_changes || [];
    if (changed.length) {
      const FIELD = { name: "Hostname", serial: "Serial number", model: "Model" };
      const rows = changed.flatMap((c) => c.changes.map((x) => ({ host: c.host, ...x })));
      kids.push(h("div", { class: "card" }, h("h2", null, "Inventory brought up to date"),
        h("p", { class: "muted", style: { margin: "4px 0 12px" } }, "What the devices reported differs from the inventory, so the inventory was updated. The previous file was saved as a .bak."),
        table([{ label: "Device", render: (r) => devLink(r.host, r.host, "mono") }, { label: "What", render: (r) => FIELD[r.field] || r.field },
          { label: "Was", render: (r) => r.before ? h("span", { class: "mono" }, r.before) : h("span", { class: "faint" }, "blank") }, { label: "Now", render: (r) => h("span", { class: "mono" }, r.now) }], rows)));
    }
    if (extra.inventory_changes_error) kids.push(alertBox("warn", "The inventory could not be updated: " + extra.inventory_changes_error));
    const unfinished = snap.devices.filter((d) => d.status === "failed" || d.status === "cancelled");
    if (unfinished.length && snap.status !== "running" && !single()) {
      // a tech support file that ran out of time usually just needs longer
      const slow = snap.action === "tsf" && failed.some((d) => /still building|more minutes/i.test(d.message || ""));
      const before = snap.info && snap.info.timeout_minutes ? snap.info.timeout_minutes : 15;
      kids.push(h("div", { class: "row" },
        h("button", { class: "btn primary", onclick: () => retry(null, slow ? Math.min(240, before * 2) : null) }, icon("refresh"),
          "Run the " + plural(unfinished.length, "device") + " that did not finish again" + (slow ? ", allowing more time" : ""))));
    }
    if (!inline) kids.push(h("div", { class: "row" },
      snap.info && snap.info.request ? h("a", { class: "btn", href: "#/run/" + snap.action + "?from=" + encodeURIComponent(id), title: "Open the form with these choices filled in, to change something" }, icon("edit"), "Change and run again") : null,
      h("a", { class: "btn" + (unfinished.length ? "" : " primary"), href: "#/run/" + snap.action }, icon("refresh"), "Start fresh"),
      A.done === "files" ? h("a", { class: "btn", href: "#/files" }, icon("folder"), "See the files") : null,
      A.done === "results" ? (snap.devices.length === 1
        ? h("a", { class: "btn", href: "#/device/" + encodeURIComponent(snap.devices[0].host) }, icon("layers"), "See this device's results")
        : h("a", { class: "btn", href: "#/results?devices=" + snap.devices.map((d) => encodeURIComponent(d.host)).join(",") }, icon("bar-chart"), "See the results of this run")) : null,
      h("a", { class: "btn ghost", href: "#/" }, "Home")));
    setChildren(afterEl, kids);
  }

  root.append(headEl, overallEl, h("div", { style: { margin: "16px 0 12px" } }, chipsEl), listEl, afterEl);
  renderAll();
  if (inline && snap.status !== "running" && opts.onFinish) opts.onFinish(snap);  // already over when it was opened

  if (snap.status === "running") {
    es = new EventSource("/api/jobs/" + id + "/events");
    es.addEventListener("snapshot", (e) => {
      snap = JSON.parse(e.data); offset = Date.now() / 1000 - snap.now; renderAll();
      if (snap.status !== "running") finish();
    });
    es.onmessage = (e) => onEvent(JSON.parse(e.data));
    es.onerror = () => { if (snap.status === "running") startPolling(); };
  }
  tick = setInterval(() => { for (const r of Object.values(rows)) if (r.d.status === "running") paintTime(r); if (snap.status === "running") elapsedEl.textContent = fmtDur(serverNow() - snap.started); }, 1000);
  return () => { if (es) es.close(); if (poll) clearInterval(poll); clearInterval(tick); };
}

/* ====================================================================================================
 * Discover firewalls from a Panorama
 * ==================================================================================================== */

async function DiscoverPage(root) {
  let inv = await loadInventory();
  await loadState();
  const D = { picked: new Set(), useOther: false, other: { host: "", user: "", password: "" }, logins: {}, fetched: null, loading: false,
    sel: {}, cfg: {}, applied: {} };
  const sources = inv.panorama_sources || inv.panoramas;
  if (sources.length === 1) D.picked.add(sources[0].host);
  if (!sources.length) D.useOther = true;

  const fileCard = h("div"), pickCard = h("section", { class: "card" }), resultsEl = h("div", { class: "stack", style: { marginTop: "16px" } });

  /* ---- the inventory file, when there is none yet ---- */
  function renderFileCard() {
    if (inv.exists) { clear(fileCard); return; }
    const input = h("input", { type: "text", value: inv.path || "inventory.yaml", "aria-label": "Inventory file path" });
    setChildren(fileCard, h("section", { class: "card", style: { marginBottom: "16px" } },
      h("div", { class: "card-head" }, h("div", { class: "grow" }, h("h2", null, "Where should the inventory be saved?"),
        h("p", null, "There is no inventory file yet. This one is created when you add firewalls. A copy of any existing file is kept as .bak before it changes."))),
      h("div", { class: "row" }, h("div", { class: "grow", style: { minWidth: "260px" } }, input),
        h("button", { class: "btn", onclick: async () => {
          try { await api("/api/inventory/open", { path: input.value.trim(), create: true }); inv = await loadInventory(); await loadState(); toast("ok", "Using " + baseName(input.value)); renderFileCard(); }
          catch (e) { toast("bad", e.message); }
        } }, "Use this file"))));
  }

  /* ---- step 1: which Panorama ---- */
  function renderPick() {
    const items = (inv.panorama_sources || inv.panoramas).map((p) => {
      const box = h("input", { type: "checkbox", checked: D.picked.has(p.host), onchange: () => { if (box.checked) D.picked.add(p.host); else D.picked.delete(p.host); renderPick(); } });
      return h("label", { class: "choice" + (D.picked.has(p.host) ? " selected" : "") }, box,
        h("div", null, h("div", { class: "choice-title" }, h("span", { class: "mono" }, p.host), p.name ? "  " + p.name : ""),
          h("div", { style: { marginTop: "4px" } }, loginBadge(p.login))));
    });
    const otherBox = h("input", { type: "checkbox", checked: D.useOther, onchange: () => { D.useOther = otherBox.checked; renderPick(); } });
    const field = (label, key, type) => h("label", { class: "field" }, h("span", { class: "label" }, label),
      h("input", { type: type || "text", autocomplete: type === "password" ? "new-password" : "off", value: D.other[key], oninput: (e) => { D.other[key] = e.target.value; } }));
    const canRead = (D.picked.size > 0 || (D.useOther && D.other.host.trim())) && !D.loading;
    setChildren(pickCard,
      h("div", { class: "card-head" }, h("div", { class: "step-no" }, "1"), h("div", { class: "grow" }, h("h2", null, "Which Panorama?"),
        h("p", null, "The firewalls it manages are read with a read-only request. Nothing on the Panorama changes."))),
      items,
      h("label", { class: "choice" + (D.useOther ? " selected" : "") }, otherBox, h("div", { style: { flex: "1" } },
        h("div", { class: "choice-title" }, "Another Panorama"), h("div", { class: "choice-desc" }, "One that isn't in the inventory. Its login is used once and not saved."),
        D.useOther ? h("div", { class: "grid cols-2", style: { marginTop: "12px" } }, field("Address", "host"), h("span"), field("Username", "user"), field("Password", "password", "password")) : null)),
      h("div", { style: { marginTop: "16px" } }, h("button", { class: "btn primary", disabled: !canRead, onclick: read },
        D.loading ? [h("span", { class: "spinner" }), "Reading..."] : [icon("compass"), "Read firewalls"])));
  }

  async function read() {
    D.loading = true; renderPick(); clear(resultsEl);
    try {
      const body = { panoramas: [...D.picked], logins: D.logins };
      if (D.useOther && D.other.host.trim()) body.other = { host: D.other.host.trim(), user: D.other.user, password: D.other.password };
      D.fetched = (await api("/api/discover/fetch", body)).panoramas;
      for (const p of D.fetched) {
        if (!p.firewalls.length) continue;
        D.sel[p.host] = new Set(p.firewalls.map((f, i) => (f.preselect ? i : -1)).filter((i) => i >= 0));
        if (!D.cfg[p.host]) D.cfg[p.host] = { batch: p.host + "_firewalls", existing: "update", login: "ask", scope: "all", each: {}, user: "", password: "", env: "" };
      }
    } catch (e) { toast("bad", e.message); D.fetched = null; }
    D.loading = false; renderPick(); renderResults();
  }

  /* ---- step 2: choose and add ---- */
  function renderResults() {
    setChildren(resultsEl, ...(D.fetched ? D.fetched.map((p) => panoramaCard(p)) : []));
    if (!D.fetched) return;
  }

  function statusOf(f) {
    if (!f.selectable) return badge("bad", "No management IP", "x");
    if (f.existing.length) {
      const where = [...new Set(f.existing.map((e) => e.where + (e.matched_by === "serial" ? " as " + e.host + " (same serial)" : "")))].join(", ");
      return h("span", null, badge("info", "Already in " + where), f.missing.length ? h("span", { class: "sub" }, "will fill in " + f.missing.join(", ")) : h("span", { class: "sub" }, "nothing new to add"));
    }
    return f.connected ? badge("ok", "New", "check") : badge("warn", "New, not connected", "alert");
  }

  function panoramaCard(p) {
    const card = h("section", { class: "card" });
    const head = (extra) => h("div", { class: "card-head" }, h("div", { class: "step-no" }, "2"), h("div", { class: "grow" }, h("h2", null, p.host), extra));
    if (p.error) { setChildren(card, head(), alertBox("bad", h("strong", null, "Could not read from " + p.host + ". "), p.error)); return card; }
    if (p.needs_login) {
      const store = D.logins[p.host] || (D.logins[p.host] = {});
      const isOther = D.useOther && D.other.host.trim() === p.host;
      setChildren(card, head(), alertBox("warn", h("strong", null, p.host + " has no login in the inventory. "), isOther ? "Fill in the username and password above." : "Enter one to read from it (used once, not saved)."),
        isOther ? null : h("div", { class: "grid cols-2", style: { marginTop: "12px" } },
          h("label", { class: "field" }, h("span", { class: "label" }, "Username"), h("input", { type: "text", autocomplete: "off", oninput: (e) => { store.user = e.target.value; } })),
          h("label", { class: "field" }, h("span", { class: "label" }, "Password"), h("input", { type: "password", autocomplete: "new-password", oninput: (e) => { store.password = e.target.value; } }))),
        h("div", { style: { marginTop: "12px" } }, h("button", { class: "btn primary", onclick: read }, "Try again")));
      return card;
    }
    if (!p.firewalls.length) { setChildren(card, head(), alertBox("info", p.host + " does not manage any firewalls.")); return card; }

    const sel = D.sel[p.host];
    const existingCount = p.firewalls.filter((f) => f.existing.length).length;
    const applyEl = h("div", { style: { marginTop: "18px" } });
    const rows = p.firewalls.map((f, i) => {
      const box = h("input", { type: "checkbox", checked: sel.has(i), disabled: !f.selectable, "aria-label": "Select " + (f.hostname || f.ip),
        onchange: () => { if (box.checked) sel.add(i); else sel.delete(i); renderApply(); } });
      const tr = h("tr", { class: f.selectable ? "" : "disabled", "data-text": [f.hostname, f.ip, f.serial, f.model].join(" ").toLowerCase() },
        h("td", null, box),
        h("td", null, h("strong", null, f.hostname || "-")),
        h("td", null, h("span", { class: "mono" }, f.ip || "-")),
        h("td", null, h("span", { class: "mono" }, f.serial || "-")),
        h("td", null, f.model || "-"),
        h("td", null, f.sw_version || "-"),
        h("td", null, h("span", { class: "dot " + (f.connected ? "ok" : "bad") }), "  ", f.ha_state ? h("span", { class: "muted small" }, f.ha_state) : null),
        h("td", null, statusOf(f)));
      tr.box = box; tr.index = i;
      return tr;
    });
    const setSelection = (pick) => { sel.clear(); rows.forEach((tr, i) => { const on = p.firewalls[i].selectable && pick(p.firewalls[i]); tr.box.checked = on; if (on) sel.add(i); }); renderApply(); };

    setChildren(card,
      head(h("p", null, plural(p.firewalls.length, "firewall") + " managed, " + existingCount + " already in the inventory.")),
      h("div", { class: "row", style: { marginBottom: "12px" } },
        h("div", { class: "grow", style: { minWidth: "220px", maxWidth: "380px" } }, searchBox("Search hostname, address, serial or model", (q) => { for (const tr of rows) tr.style.display = !q || tr.dataset.text.includes(q) ? "" : "none"; })),
        h("button", { class: "btn small", onclick: () => setSelection((f) => !f.existing.length && f.connected) }, "New and connected"),
        h("button", { class: "btn small", onclick: () => setSelection(() => true) }, "All"),
        h("button", { class: "btn small ghost", onclick: () => setSelection(() => false) }, "None")),
      h("div", { class: "table-wrap" }, h("table", null,
        h("thead", null, h("tr", null, ["", "Hostname", "Address", "Serial", "Model", "PAN-OS", "State", "In the inventory"].map((t) => h("th", null, t)))),
        h("tbody", null, rows))),
      applyEl);

    function plan() {
      const cfg = D.cfg[p.host];
      const chosen = [...sel].sort((a, b) => a - b).map((i) => p.firewalls[i]);
      const existing = chosen.filter((f) => f.existing.length);
      const fresh = chosen.filter((f) => !f.existing.length);
      const batch = cfg.batch.trim();
      const inTarget = (f) => f.existing.some((e) => e.batch === batch && e.matched_by === "address");
      const also = cfg.existing === "also_add" ? existing.filter((f) => !inTarget(f)) : [];
      const fills = cfg.existing !== "skip" ? existing.filter((f) => f.missing.length) : [];
      return { cfg, chosen, existing, fresh, also, fills, adding: fresh.concat(also), batch, batchExists: inv.batches.some((b) => b.name === batch) };
    }

    function renderApply() {
      const done = D.applied[p.host];
      if (done) { renderDone(done); return; }
      // The page is rebuilt while typing in the batch name: put the cursor back where it was.
      const focused = document.activeElement && applyEl.contains(document.activeElement) ? document.activeElement : null;
      const keep = focused && focused.dataset ? focused.dataset.keep : null, caret = keep ? [focused.selectionStart, focused.selectionEnd] : null;
      const pl = plan(), cfg = pl.cfg;
      const panoramaEntry = (inv.panorama_sources || inv.panoramas).find((x) => x.host === p.host);
      const canSame = panoramaEntry && panoramaEntry.login === "set";
      const policy = (id, title, desc) => h("label", { class: "choice" + (cfg.existing === id ? " selected" : ""), onclick: () => { cfg.existing = id; renderApply(); } },
        h("input", { type: "radio", name: "policy-" + p.host, checked: cfg.existing === id }), h("div", null, h("div", { class: "choice-title" }, title), h("div", { class: "choice-desc" }, desc)));
      const stop = (e) => e.stopPropagation();
      const scopeChoice = (id, title, desc) => h("label", { class: "choice" + (cfg.scope === id ? " selected" : ""), style: { marginTop: "8px" }, onclick: (e) => { e.stopPropagation(); cfg.scope = id; renderApply(); } },
        h("input", { type: "radio", name: "scope-" + p.host, checked: cfg.scope === id }), h("div", null, h("div", { class: "choice-title" }, title), h("div", { class: "choice-desc" }, desc)));
      const enterLogin = () => {
        const one = h("div", { class: "grid cols-2", style: { marginTop: "10px" } },
          h("input", { type: "text", placeholder: "Username", autocomplete: "off", value: cfg.user, onclick: stop, oninput: (e) => { cfg.user = e.target.value; renderBlocker(); } }),
          h("input", { type: "password", placeholder: "Password", autocomplete: "new-password", value: cfg.password, onclick: stop, oninput: (e) => { cfg.password = e.target.value; renderBlocker(); } }));
        const rows = pl.adding.map((f) => {
          const key = f.ip, cur = cfg.each[key] || (cfg.each[key] = { user: "", password: "" });
          return h("div", { style: { marginTop: "8px" } }, h("div", { class: "small", style: { marginBottom: "4px" } }, h("span", { class: "mono" }, f.ip), f.hostname ? "  " + f.hostname : ""),
            h("div", { class: "grid cols-2" },
              h("input", { type: "text", placeholder: "Username", autocomplete: "off", value: cur.user, onclick: stop, oninput: (e) => { cur.user = e.target.value; renderBlocker(); } }),
              h("input", { type: "password", placeholder: "Password", autocomplete: "new-password", value: cur.password, onclick: stop, oninput: (e) => { cur.password = e.target.value; renderBlocker(); } })));
        });
        return h("div", { onclick: stop },
          scopeChoice("all", "One login for all of them", "The same username and password is saved on each new firewall."), cfg.scope === "all" ? one : null,
          scopeChoice("each", "A different login for each firewall, one by one", "Leave both empty to be asked for that firewall when you run it."),
          cfg.scope === "each" ? h("div", null, ...rows) : null);
      };
      const loginChoice = (id, title, desc) => h("label", { class: "choice" + (cfg.login === id ? " selected" : ""), onclick: () => { cfg.login = id; renderApply(); } },
        h("input", { type: "radio", name: "login-" + p.host, checked: cfg.login === id }), h("div", { style: { flex: "1" } }, h("div", { class: "choice-title" }, title), h("div", { class: "choice-desc" }, desc),
          cfg.login === id && id === "enter" ? enterLogin() : null,
          cfg.login === id && id === "env" ? h("div", { class: "grid cols-2", style: { marginTop: "10px" } },
            h("input", { type: "text", placeholder: "Username", autocomplete: "off", value: cfg.user, onclick: (e) => e.stopPropagation(), oninput: (e) => { cfg.user = e.target.value; } }),
            h("input", { type: "text", placeholder: "Environment variable, e.g. FW_PASSWORD", autocomplete: "off", value: cfg.env, onclick: (e) => e.stopPropagation(), oninput: (e) => { cfg.env = e.target.value; } })) : null));

      const lines = [];
      if (pl.fresh.length) lines.push(h("li", null, plural(pl.fresh.length, "new firewall") + " will be added to " + (pl.batchExists ? "the existing batch " : "a new batch ") + "'" + pl.batch + "'."));
      for (const f of pl.fills) lines.push(h("li", null, f.hostname || f.ip, " is already in ", [...new Set(f.existing.map((e) => e.where))].join(", "), ": its ", f.missing.join(", "), " will be filled in there."));
      if (pl.also.length) lines.push(h("li", null, plural(pl.also.length, "already-listed firewall"), " will also be added to '" + pl.batch + "'. A firewall can be in several batches; the batch you run decides which login is used."));
      const leftAlone = pl.existing.filter((f) => !pl.fills.includes(f) && !pl.also.includes(f));
      if (leftAlone.length) lines.push(h("li", null, plural(leftAlone.length, "already-listed firewall"), cfg.existing === "skip" ? " will be left alone." : " already has everything: left as it is."));
      if (!pl.adding.length) lines.push(h("li", null, "No new batch is created: nothing is being added to one."));

      const needsLogin = pl.adding.length > 0;
      const nothing = !pl.adding.length && !pl.fills.length;
      const eachMode = pl.adding.length && cfg.login === "enter" && cfg.scope === "each";
      const blockerText = () => {
        if (!pl.chosen.length) return "Choose at least one firewall";
        if (!pl.batch) return "Give the batch a name";
        if (nothing) return "Nothing to change with this selection";
        if (needsLogin && cfg.login === "enter" && !eachMode && !(cfg.user && cfg.password)) return "Enter the username and password";
        if (needsLogin && cfg.login === "env" && !(cfg.user && cfg.env)) return "Enter the username and variable name";
        if (eachMode) for (const f of pl.adding) { const c = cfg.each[f.ip]; if (c && !!c.user !== !!c.password) return "Enter both the username and the password for " + f.ip; }
        return "";
      };
      const applyBtn = h("button", { class: "btn primary", onclick: apply }, icon("check"), "Write to the inventory");
      const blockerEl = h("span", { class: "muted small" });
      const renderBlocker = () => { const b = blockerText(); applyBtn.disabled = !!b; blockerEl.textContent = b || "A .bak copy of the file is kept."; };

      setChildren(applyEl,
        h("div", { class: "label" }, "Add to which batch?"),
        h("div", { class: "grid cols-2" }, h("label", { class: "field" }, h("input", { type: "text", value: cfg.batch, "aria-label": "Batch name", "data-keep": "batch", oninput: (e) => { cfg.batch = e.target.value; debouncedApply(); } })),
          h("p", { class: "hint", style: { margin: "8px 0 0" } }, "An existing batch name adds to that batch. A new name creates the batch at the end of the file.")),
        pl.existing.length ? h("div", { style: { margin: "18px 0 6px" } },
          alertBox("info", h("strong", null, plural(pl.existing.length, "selected firewall") + (pl.existing.length === 1 ? " is" : " are") + " already in the inventory. "),
            [...new Set(pl.existing.flatMap((f) => f.existing.map((e) => e.where)))].join(", ") + ". What should happen to " + (pl.existing.length === 1 ? "it" : "them") + "?"),
          h("div", { style: { marginTop: "10px" } },
            policy("update", "Update them where they already are (recommended)", "Fill in the missing hostname, serial and model. Nothing is duplicated."),
            policy("also_add",
              (pl.batchExists ? "Also add them to the batch '" : "Create the new batch '") + (pl.batch || "the batch") + (pl.batchExists ? "'" : "' with them in it"),
              "They stay where they are too, so they end up in both batches. Nothing is removed from the current one."))) : null,
        needsLogin ? h("div", { style: { margin: "18px 0 6px" } }, h("div", { class: "label" }, "What login do the firewalls being added use?"),
          loginChoice("ask", "Ask me when I run it", "Nothing is stored in the file."),
          canSame ? loginChoice("same", "The same login as this Panorama", "Copied onto each firewall being added.") : null,
          loginChoice("enter", "Enter a login now", "Stored in the inventory file, on each firewall. Choose one login for all, or one by one."),
          loginChoice("env", "A username, with the password read from an environment variable", "The password itself stays out of the file.")) : null,
        h("div", { class: "alert", style: { marginTop: "16px" } }, icon("info"), h("div", { class: "alert-body" }, h("strong", null, "What will happen"), h("ul", null, lines))),
        h("div", { class: "row", style: { marginTop: "14px" } },
          applyBtn, blockerEl));
      renderBlocker();
      if (keep) {
        const again = applyEl.querySelector('[data-keep="' + keep + '"]');
        if (again) { again.focus(); try { again.setSelectionRange(caret[0], caret[1]); } catch (e) { /* not a text box */ } }
      }
    }
    const debouncedApply = debounce(renderApply, 350);

    async function apply() {
      const pl = plan(), cfg = pl.cfg;
      const each = pl.adding.length && cfg.login === "enter" && cfg.scope === "each";
      const login = { mode: each ? "each" : pl.adding.length ? cfg.login : "ask", user: cfg.user, password: cfg.password, password_env: cfg.env };
      if (each) login.devices = Object.fromEntries(pl.adding.filter((f) => cfg.each[f.ip] && cfg.each[f.ip].user).map((f) => [f.ip, cfg.each[f.ip]]));
      try {
        const result = await api("/api/discover/apply", {
          panorama: p.host, batch: pl.batch, existing: cfg.existing, login,
          firewalls: pl.chosen.map((f) => ({ serial: f.serial, ip: f.ip, hostname: f.hostname, model: f.model, sw_version: f.sw_version, connected: f.connected, ha_state: f.ha_state })),
        });
        D.applied[p.host] = result;
        inv = await loadInventory(); await loadState();
        toast("ok", "Inventory updated");
        renderApply(); renderFileCard();
      } catch (e) { toast("bad", e.message); }
    }
    function renderDone(r) {
      setChildren(applyEl, alertBox("ok", h("strong", null, "Inventory updated. "),
        plural(r.added.length, "firewall") + " added to '" + r.batch + "'" + (r.also_added.length ? " (" + r.also_added.length + " of them were already in other batches)" : "") + ", " +
        plural(r.updated.length, "entry", "entries") + " updated, " + r.skipped.length + " left as they were." + (r.backup ? " The previous file is kept as " + baseName(r.backup) + "." : "")),
        r.updated.length ? h("ul", { class: "small muted" }, r.updated.map((u) => h("li", null, u.label + " updated in " + (u.where.join(", ") || "the inventory")))) : null);
    }
    renderApply();
    return card;
  }

  root.append(
    h("div", { class: "page-head" }, h("div", { class: "grow" }, h("div", { class: "eyebrow" }, "Inventory"), h("h1", null, "Discover firewalls from a Panorama"),
      h("p", null, "Read the firewalls a Panorama manages (hostname, address, serial, model, version) and add them to your inventory as a batch. Hostnames are filled in for you, including for firewalls you already had."))),
    fileCard, pickCard, resultsEl);
  renderFileCard(); renderPick();
}

/* ====================================================================================================
 * Devices, maintenance windows and running things in place
 * ==================================================================================================== */

/* Where a device stands in each stage, and how the page says so. */
const STAGE_KIND = { ok: "ok", warning: "warn", stale: "warn", attention: "bad", pending: "info", missing: "" };
const STAGE_ICON = { ok: "check", warning: "alert", stale: "clock", attention: "alert", pending: "clock", missing: null };
const STAGE_WORD = { ok: "Done", warning: "Warnings", stale: "Out of date", attention: "Blocked", pending: "Waiting", missing: "Not done" };
const PRIORITY_HINT = { 1: "P1 blocker: fix before the upgrade", 2: "P2 warning: fix, or accept it knowingly", 3: "P3 note: good to know" };
/* what each action can run on, and what it is called where space is short */
const RUN_ON = { tsf: ["firewall", "panorama"], device_state: ["firewall"], configuration: ["firewall", "panorama"], readiness: ["firewall", "panorama"],
  snapshot: ["firewall", "panorama"], post_upgrade: ["firewall", "panorama"], capacity: ["firewall", "panorama"] };
const SHORT = { tsf: "Tech support file", device_state: "Device state", configuration: "Configuration", readiness: "Readiness", snapshot: "Snapshot", post_upgrade: "Post-upgrade", capacity: "Capacity" };
/* the stage of the table and the action that does it */
const STAGE_ACTION = { backup: (r) => (r.kind === "panorama" ? "configuration" : "device_state"), readiness: () => "readiness", snapshot: () => "snapshot", post_upgrade: () => "post_upgrade" };
const UPGRADE = { age: 24, type: "firewall", tab: "batches", batches: new Set(), sel: new Set(), q: "" };

function priorityTag(p) { return h("span", { class: "prio p" + p, title: PRIORITY_HINT[p] }, "P" + p); }
function stagePill(stage) { return badge(STAGE_KIND[stage.state], STAGE_WORD[stage.state], STAGE_ICON[stage.state]); }
function stamp(seconds) { return fmtWhen(new Date(seconds * 1000).toISOString()); }
/* A device's name or address, as a link to its page. Used wherever a device is named. */
function devLink(host, text, cls) { return h("a", { class: "devlink " + (cls || ""), href: "#/device/" + encodeURIComponent(host), title: "Open the page of " + host }, text || host); }
function deviceName(r) {
  return h("div", null, devLink(r.host, r.host, "mono"), r.name ? h("span", { class: "sub" }, r.name) : null);
}
function ageChoices(current, onChange) {
  const options = [[6, "6 hours"], [24, "24 hours"], [72, "3 days"], [168, "7 days"], [720, "30 days"]];
  const select = h("select", { "aria-label": "How recent a backup, check or snapshot must be", onchange: () => { UPGRADE.age = Number(select.value); onChange(); } },
    options.map(([v, l]) => h("option", { value: v, selected: v === current }, l)));
  return h("label", { class: "field-inline" }, h("span", { class: "small muted" }, "Counts as recent within"), select);
}
/* ---- the four load figures: a chart over time, and now and the average (with the peak) over every time frame ----- */

const RESOURCE_KEYS = ["dp_cpu", "dp_buffer", "mp_cpu", "mp_memory"];
const RESOURCE_FRAMES = [["hour", "Last hour", 1], ["day", "24 hours", 24], ["3d", "3 days", 72]];
/* The chart is drawn by the server from numbers only. It is read as an SVG document and its nodes are added to the page,
 * never put in as HTML. */
function svgFrom(markup) {
  const root = new DOMParser().parseFromString(markup, "image/svg+xml").documentElement;
  return root && root.nodeName === "svg" ? document.importNode(root, true) : null;
}
/* Latest, and the average (with the peak) over each period: one row, or one per resource when a figure has several. */
function resourceTable(u, pct) {
  const cells = (latest, frames) => [h("td", null, h("strong", null, pct(latest))),
    ...RESOURCE_FRAMES.map(([k, , hours]) => { const f = (frames || {})[k]; return f ? h("td", null, pct(f.average), h("small", null, "peak " + pct(f.peak)),
      f.hours && f.hours < hours - 1 ? h("small", null, "covers " + (f.hours >= 48 ? (f.hours / 24).toFixed(1) + " days" : f.hours + " h")) : null) : h("td", null, "–"); })];
  const several = (u.parts || []).length > 0;
  return h("table", { class: "res-frames" },
    h("thead", null, h("tr", null, several ? h("th", null, "") : null, ["Latest", ...RESOURCE_FRAMES.map((f) => f[1])].map((t) => h("th", null, t)))),
    h("tbody", null, several
      ? u.parts.map((p) => h("tr", null, h("th", { class: "res-name" }, p.name), ...cells(p.latest, p.frames)))
      : h("tr", null, ...cells(u.now, u.frames))));
}
function resourceCard(u) {
  const pct = (v) => v === null || v === undefined ? "–" : u.whole && v < 1 ? "<1%" : (v < 10 ? v.toFixed(1) : Math.round(v)) + "%";
  const chart = h("div", { class: "res-chart" });
  const svg = u.chart ? svgFrom(u.chart) : null;
  if (svg) chart.append(svg);
  else chart.append(h("p", { class: "muted small" }, "The tech support file holds no readings over time for this figure."));
  const st = CAP_STATUS[u.status] || CAP_STATUS.unknown;
  return h("div", { class: "res-card" },
    h("div", { class: "row" }, h("strong", null, u.title), h("span", { class: "grow" }), badge(st[0], st[1])),
    chart,
    resourceTable(u, pct),
    u.period ? h("p", { class: "muted small" }, u.period) : null,
    u.advice ? h("p", { class: "muted small" }, u.advice) : null);
}

/* ---- the capacity options: the same wherever a capacity report is started ------------------------------------------ */


/* The warning and critical levels. Every figure is judged on its current reading; CPU and memory also show their
 * average and peak over every time frame the source holds. `c` holds warning and critical; `onChange` says something
 * changed. */
function capacityJudgement(c, onChange) {
  const box = h("div", { class: "cap-judge" });
  box.append(
    h("h3", { style: { marginTop: "18px" } }, "Warning and critical levels"),
    h("p", { class: "hint" }, "Each row is judged against these levels. The CPU and memory figures also show their average and peak over every time frame the source holds."),
    h("div", { class: "grid cols-2", style: { marginTop: "10px" } },
      h("label", { class: "field" }, h("span", { class: "label" }, "Warning from (% of the limit)"),
        h("input", { type: "number", min: 1, max: 99, value: String(c.warning), oninput: (e) => { c.warning = parseFloat(e.target.value) || 0; onChange(); } })),
      h("label", { class: "field" }, h("span", { class: "label" }, "Critical from (% of the limit)"),
        h("input", { type: "number", min: 2, max: 100, value: String(c.critical), oninput: (e) => { c.critical = parseFloat(e.target.value) || 0; onChange(); } }))));
  return box;
}
const loadFleet = () => api("/api/fleet?max_age=" + UPGRADE.age);

/* ---- running an action right where you are ------------------------------------------------------------------- */

/* ---- the snapshot items and how they are compared -------------------------------------------------------------- */

/* The choices for a snapshot (which items to take) or for a post-upgrade check (how much change is accepted). A
 * post-upgrade check always repeats what the baseline captured, so it has no items to choose: the same items are
 * taken and compared for every firewall of a run or window. `info` is what /api/snapshot gives: the items, and what
 * the baselines of the devices hold. */
function snapshotForm(info, mode, initial = {}) {
  const post = mode === "post_upgrade";
  // a Panorama has items of its own: when only Panoramas are chosen the form shows those, and not a firewall's
  let pano, items, defaults, order, mixed;
  const applyKind = (i) => {  // what the devices are decides the items; it changes when the choice of devices does
    pano = i.kind === "panorama"; mixed = i.kind === "mixed";
    items = pano ? i.panorama_items : i.items;
    defaults = pano ? i.panorama_items.map((x) => x.name) : i.default_items;
    order = items.map((x) => x.name);
  };
  applyKind(info);
  const named = (list) => (list || []).map((i) => (typeof i === "string" ? i : i.name));
  const S = { picked: new Set(named(initial.items)), mtu: false, cmp: {} };
  if (!S.picked.size || (pano && ![...S.picked].some((n) => order.includes(n)))) S.picked = new Set(defaults);
  for (const i of initial.items || []) if (i && i.name === "mtu" && i.params && i.params.include_subinterfaces) S.mtu = true;
  const asText = (o) => ({ properties: (o.properties || []).join(", "), count: o.count_change_threshold === undefined ? "" : String(o.count_change_threshold),
    thresholds: (o.thresholds || []).map((t) => Object.entries(t).map(([k, v]) => k + "=" + v).join("")).join(", ") });
  // a Panorama's own items (managed firewalls, log collectors, ...) are compared too, with their own defaults
  const catalog = [...info.items, ...(info.panorama_items || []).filter((p) => !info.items.some((i) => i.name === p.name))];
  for (const item of catalog) S.cmp[item.name] = asText((initial.compare && initial.compare[item.name]) || item.compare);
  let baseline = info.baseline;
  const compared = () => (baseline && baseline.count ? baseline.shared : defaults);
  const box = h("div", { class: "snapform" });
  const labelOf = (n) => (catalog.find((i) => i.name === n) || { label: n }).label;
  function draw() {
    const height = box.offsetHeight, y = window.scrollY;
    if (height) box.style.minHeight = height + "px";  // the page must not shrink for a moment and jump
    const kids = [];
    if (!post) {
      const mtuRow = h("label", { class: "row small", style: { marginTop: "8px", display: S.picked.has("mtu") ? "" : "none" } },
        h("input", { type: "checkbox", checked: S.mtu, onchange: (e) => { S.mtu = e.target.checked; } }), "Interface MTU: include subinterfaces");
      kids.push(h("div", { class: "label" }, "What to take"),
        h("div", { class: "snap-items" }, items.map((item) => {
          const cb = h("input", { type: "checkbox", checked: S.picked.has(item.name), onchange: () => { if (cb.checked) S.picked.add(item.name); else S.picked.delete(item.name); if (item.name === "mtu") mtuRow.style.display = cb.checked ? "" : "none"; } });
          return h("label", { class: "snap-item", title: "Reads: " + item.reads }, cb, h("div", null, h("div", { class: "snap-title" }, item.label), h("div", { class: "small muted" }, item.description)));
        })), mtuRow,
        mixed && info.panorama_items && info.panorama_items.length ? h("p", { class: "hint", style: { marginTop: "10px" } },
          "A Panorama in the selection is always snapshotted with its own items: " + info.panorama_items.map((i) => i.label).join(", ") + ".") : null);
    } else {
      const note = !baseline || !baseline.count ? "Whatever each " + (pano ? "Panorama" : "firewall") + "'s baseline holds is taken again and compared."
        : "The " + plural(baseline.count, "baseline") + (baseline.count === 1 ? " holds" : " share") + ": " + (baseline.shared.map(labelOf).join(", ") || "nothing in common") + ". These are taken again and compared, for every firewall.";
      kids.push(h("div", { class: "label" }, "What is compared"), h("p", { class: "muted", style: { margin: "0 0 8px" } }, note));
      if (baseline && baseline.differ) kids.push(alertBox("warn", "The baselines were not all taken with the same items, so only the items they share are compared. Take new baselines with the same items to compare more."));
      if (baseline && baseline.without && baseline.without.length) kids.push(alertBox("info", plural(baseline.without.length, "device") + " " + (baseline.without.length === 1 ? "has" : "have") + " no baseline: " + (baseline.without.length === 1 ? "it is" : "they are") + " snapshotted but not compared."));
      const names = compared();
      kids.push(h("div", { class: "label", style: { marginTop: "14px" } }, "How much change is accepted"),
        h("p", { class: "hint" }, "Fields to compare: leave empty for all, or list them; put ! in front of one to leave it out (for example !ttl). Accepted change in count: the % the number of entries may move before the item fails. Counters (session statistics): the % each counter may move, like num-max=10."),
        names.length ? h("div", { class: "snap-cmp" }, names.map((name) => {
          const c = S.cmp[name];
          const text = (key, placeholder) => h("input", { type: "text", value: c[key], placeholder, oninput: (e) => { c[key] = e.target.value; } });
          return h("div", { class: "snap-cmp-row" }, h("div", { class: "snap-title" }, labelOf(name)),
            name === "session_stats" ? h("label", { class: "field" }, h("span", { class: "label" }, "Accepted change per counter (%)"), text("thresholds", "num-max=10, num-tcp=10"))
              : [h("label", { class: "field" }, h("span", { class: "label" }, "Fields to compare"), text("properties", "all fields")),
                h("label", { class: "field" }, h("span", { class: "label" }, "Accepted change in count (%)"), (() => { const n = text("count", "any"); n.type = "number"; n.min = 0; n.max = 100; return n; })())]);
        })) : h("p", { class: "muted" }, "Nothing to compare yet."));
    }
    setChildren(box, ...kids);
    if (window.scrollY !== y) window.scrollTo(0, y);
    setTimeout(() => { box.style.minHeight = ""; }, 0);
  }
  draw();
  function get() {
    const take = (names) => names.map((n) => (n === "mtu" ? { name: n, params: { include_subinterfaces: S.mtu } } : { name: n }));
    if (!post) return { items: take(order.filter((n) => S.picked.has(n))) };
    const out = { compare: {} };
    for (const name of compared()) {
      const c = S.cmp[name], o = {};
      if (name === "session_stats") {
        const list = c.thresholds.split(",").map((x) => x.trim()).filter(Boolean).map((x) => { const [k, v] = x.split("="); return { [(k || "").trim()]: Number(v) }; });
        if (list.length) o.thresholds = list;
      } else {
        const props = c.properties.split(",").map((x) => x.trim()).filter(Boolean);
        if (props.length) o.properties = props;
        if (c.count !== "") o.count_change_threshold = Number(c.count);
      }
      out.compare[name] = o;
    }
    return out;
  }
  function valid() {
    if (!post) return S.picked.size ? "" : "Choose at least one item to take";
    for (const name of compared()) {
      const c = S.cmp[name];
      if (c.count !== "" && !(Number(c.count) >= 0 && Number(c.count) <= 100)) return "The accepted change in count must be between 0 and 100";
      if (name === "session_stats" && c.thresholds.split(",").map((x) => x.trim()).filter(Boolean).some((x) => !/^[^=\s]+=\d+(\.\d+)?$/.test(x))) return "Session counters are written like num-max=10";
    }
    return "";
  }
  const update = (fresh) => {  // the devices chosen changed: what kind they are, and what their baselines hold
    const before = pano;
    baseline = fresh.baseline; applyKind(fresh);
    if (before !== pano) S.picked = new Set(defaults);
    draw();
  };
  return { el: box, get, valid, update };
}

/* A panel that runs one action on some devices without leaving the page: it offers the same options as the run page,
 * asks for the logins that are missing, starts the job and shows its progress. The panel stays until it is closed,
 * also when the page is left and opened again (`restore`). `scope` names the page, `onFinish` tells it to refresh. */
const LASTRUN = {};
function inlineRunner(slot, scope, onFinish, onProgress) {
  let modal = null;
  const onKey = (e) => { if (e.key === "Escape") closePanel(); };
  const show = () => {};  // the popup is already in view
  function useSlot() {  // a run is set up and followed in a popup
    if (!modal) {
      modal = h("div", { class: "modal-back" }, h("div", { class: "modal", role: "dialog", "aria-modal": "true" }));
      document.body.append(modal);
      document.addEventListener("keydown", onKey);
    }
    slot = modal.firstChild;
  }
  const toEnd = () => {  // when a run ends, the popup shows what it found: down to the end
    const box = slot && slot.querySelector ? slot.querySelector(".run-body") : null;
    if (box) box.scrollTo({ top: box.scrollHeight, behavior: "smooth" });
  };
  let stop = null;
  const stopWatching = () => { if (stop) { try { stop(); } catch (e) { /* ignore */ } stop = null; } };
  const dispose = () => {
    stopWatching(); clear(slot);
    if (modal) { modal.remove(); modal = null; document.removeEventListener("keydown", onKey); }
  };  // leaving the page: the job goes on, and is picked up again
  const closePanel = () => { delete LASTRUN[scope]; dispose(); };
  function shell(title, sub) {
    const body = h("div");
    slot.append(h("section", { class: "card run-panel modal-card" }, h("div", { class: "card-head" }, h("div", { class: "grow" }, h("h2", null, title), sub ? h("p", null, sub) : null),
      h("button", { class: "btn small ghost", onclick: closePanel }, icon("x"), "Close")), body));
    body.className = "run-body";
    return body;
  }
  function mount(body, snap, fresh) {
    stopWatching();
    LASTRUN[scope] = { job: snap.id };
    const box = h("div", { class: "inline-job" });
    setChildren(body, box);
    // a run started here moves the page to its result when it ends, even one that ends at once; a job that finished
    // while the page was elsewhere (coming back to it) does not
    stop = mountJob(box, snap, { inline: true, onProgress, onJob: async (j) => mount(body, await api("/api/jobs/" + j), true),
      onFinish: async () => { if (onFinish) await onFinish(snap.action); if (fresh) revealStep(snap.action); setTimeout(toEnd, 250); setTimeout(toEnd, 900); } });
  }
  async function restore() {
    let last = LASTRUN[scope];
    if (!last) {  // the page was reloaded or opened afresh: a workflow of this window that is still running is shown again
      const running = await loadState().then((st) => st.job).catch(() => null);
      if (running && running.action === "window_steps" && scope === "window:" + running.window) last = LASTRUN[scope] = { job: running.id };
    }
    if (!last) return;
    let snap;
    try { snap = await api("/api/jobs/" + last.job); } catch (e) { delete LASTRUN[scope]; return; }
    dispose(); useSlot();
    mount(shell((ACTIONS[snap.action] || {}).title || snap.title, plural(snap.devices.length, "device")), snap);
  }
  async function run(o) {
    await loadState().catch(() => {});
    if (S.state.job) {  // one job at a time: keep the one that is running on screen, and say so
      toast("warn", "Another job is running. Wait for it to finish, or stop it, then start this one.");
      if (!slot.firstChild) {
        useSlot();
        if (LASTRUN[scope]) await restore();
        else setChildren(shell("A job is running", null), alertBox("info", h("a", { href: "#/job/" + S.state.job.id }, "Open " + S.state.job.title)));
      }
      show();
      return;
    }
    dispose(); useSlot();
    const A = ACTIONS[o.action];
    const hosts = [...new Set(o.hosts)];
    const count = hosts.length + (o.extraCount || 0), noun = o.noun || "device";
    const body = shell(A.title, plural(count, noun) + (o.note ? " · " + o.note : ""));
    requestAnimationFrame(show);  // the panel opens where it can be seen
    setChildren(body, h("div", { class: "row muted" }, h("div", { class: "spinner" }), "Checking the logins..."));
    let prepared = { total: count, devices: [] };  // only files: nothing to look up, no login to ask
    if (hosts.length) {
      try { prepared = await api("/api/prepare", { targets: hosts, action: o.action, ha: [] }); }
      catch (e) { setChildren(body, alertBox("bad", e.message)); return; }
      prepared.total += o.extraCount || 0;
    }
    if (!prepared.total) { setChildren(body, alertBox("warn", "None of these devices can be used for this.")); return; }
    const needing = prepared.devices.filter((d) => d.missing.length);
    const fields = ["username", "password"].filter((f) => needing.some((d) => d.missing.includes(f)));
    const login = {};
    let rd = null;  // the readiness checks, their settings and the version
    if (o.action === "readiness" || o.action === "window_steps") {
      try { rd = await loadReadiness(); rd.target = o.target || ""; }
      catch (e) { setChildren(body, alertBox("bad", e.message)); return; }
    }
    let snapForm = null;  // what to take, or what to compare and how
    if (o.action === "snapshot" || o.action === "post_upgrade" || o.action === "window_steps") {
      try { snapForm = snapshotForm(await api("/api/snapshot" + (hosts.length ? "?devices=" + hosts.map(encodeURIComponent).join(",") : "")), o.action === "window_steps" ? "snapshot" : o.action, o.snapshotSettings || {}); }
      catch (e) { setChildren(body, alertBox("bad", e.message)); return; }
    }
    let capInfo = null;  // the tech support files, for a capacity report
    if (o.action === "capacity") { try { capInfo = await api("/api/capacity"); } catch (e) { capInfo = null; } }
    const opt = { timeout: 15, folder: "", target: o.target || "", window: "", stat: "average", warning: 70, critical: 90, source: "export" };
    const newestFile = (host) => (capInfo ? capInfo.files.find((f) => f.host === host && f.latest) : null);
    const tsfFiles = () => hosts.map(newestFile).filter(Boolean);
    const fromFile = () => o.action === "capacity" && opt.source === "tsf";
    const go = h("button", { class: "btn primary", onclick: () => start() }, icon("play"), "Run on " + plural(prepared.total, noun));
    const hint = h("p", { class: "hint" });
    const valid = () => {
      if (fromFile() && !tsfFiles().length) return "None of these devices has an exported tech support file yet: choose Export a new tech support file";
      if (!fromFile() && !fields.every((f) => (login[f] || "").length)) return "Fill in the missing logins";
      if (snapForm && snapForm.valid()) return snapForm.valid();
      if (rd && !readinessChecks(rd).length) return "Turn on at least one check";
      if (rd && readinessMissing(rd)) return readinessMissing(rd);
      if (o.action === "capacity" && !(opt.warning > 0 && opt.warning < opt.critical && opt.critical <= 100)) return "The warning level must be above 0 and below the critical level, which is 100 at most";
      return "";
    };
    const check = () => { const why = valid(); go.disabled = !!why; setChildren(hint, why); };
    async function start() {
      const payload = { action: o.action, ha: [], options: { timeout_minutes: opt.timeout }, ...(o.extra || {}) };
      if (hosts.length && !fromFile()) payload.targets = hosts;
      if (needing.length && !fromFile()) payload.logins = Object.assign({ mode: "all" }, login);
      if (["tsf", "device_state", "configuration"].includes(o.action) && opt.folder.trim()) payload.options.folder = opt.folder.trim();
      if (o.action === "capacity") payload.capacity = { files: fromFile() ? tsfFiles().map((f) => f.name) : [], window: opt.window, stat: opt.stat, warning: opt.warning, critical: opt.critical };
      if (rd) payload.readiness = { target_version: rd.target.trim(), checks: readinessChecks(rd) };
      if (snapForm) payload.snapshot = snapForm.get();
      try {
        const { job } = await api("/api/jobs", payload);
        if (snapForm && o.onSnapshotSettings) o.onSnapshotSettings(payload.snapshot);  // kept for the next step of the same window
        await loadState().catch(() => {});
        mount(body, await api("/api/jobs/" + job), true);
        requestAnimationFrame(show);  // the progress, from its top
      } catch (e) { toast("bad", e.message); }
    }
    const num = (label, key, min, max, help) => h("label", { class: "field" }, h("span", { class: "label" }, label),
      h("input", { type: "number", min, max, value: String(opt[key]), oninput: (e) => { opt[key] = Math.max(min, parseInt(e.target.value || String(min), 10) || min); check(); } }), help ? h("span", { class: "hint" }, help) : null);
    const parts = [];
    const minutesField = ["tsf", "capacity", "window_steps"].includes(o.action) ? num("Minutes each firewall may take", "timeout", 1, 240, "How long to wait for one firewall to build its tech support file before giving up on it. Large or busy firewalls can need 10-15 minutes. Download time is extra.") : null;
    if (minutesField) parts.push(minutesField);
    if (["tsf", "device_state", "configuration"].includes(o.action)) parts.push(h("label", { class: "field" }, h("span", { class: "label" }, "Save into this folder"),
      h("input", { type: "text", placeholder: S.state.folders.backups, oninput: (e) => { opt.folder = e.target.value; } }), h("span", { class: "hint" }, "Leave empty for the default folder.")));
    const rdEl = rd ? h("div", { class: "grow-all" }, readinessOptions(rd, check, () => check())) : null;  // every check, with its settings
    if (rdEl) parts.push(rdEl);
    let loginBox = null;
    if (o.action === "capacity") {
      const sourceBox = h("div", { class: "grow-all" });
      const drawSource = () => {
        const have = tsfFiles(), without = hosts.filter((x) => !newestFile(x));
        setChildren(sourceBox, h("div", { class: "label" }, "Tech support file to analyze"),
          h("div", { class: "row" }, [["export", "Export a new tech support file"], ["tsf", "Use its newest exported one"]].map(([v, label]) =>
            h("button", { class: "chip-btn" + (opt.source === v ? " active" : ""), onclick: () => { opt.source = v; drawSource(); check(); } }, label))),
          h("p", { class: "hint" }, opt.source === "tsf"
            ? "Nothing is connected to. " + have.length + " of " + plural(hosts.length, "device") + " " + (have.length === 1 ? "has" : "have") + " an exported tech support file" + (without.length ? "; without one: " + without.join(", ") : "") + ". The report says when each file was taken."
            : "A tech support file is exported from each firewall and then analyzed. Building one takes a few minutes; the new file is also kept with the other exported files."));
        if (loginBox) loginBox.style.display = opt.source === "tsf" ? "none" : "";
        if (minutesField) minutesField.style.display = opt.source === "tsf" ? "none" : "";
      };
      parts.push(sourceBox, h("div", { class: "grow-all" }, capacityJudgement(opt, check)));
      Promise.resolve().then(drawSource);
    }
    const snapEl = snapForm ? h("div", { class: "grow-all" }, snapForm.el) : null;
    if (snapForm) {
      parts.push(snapEl);
      for (const type of ["input", "change", "click"]) snapForm.el.addEventListener(type, () => setTimeout(check, 0));
    }
    if (fields.length) parts.push(loginBox = h("div", { class: "grow-all" }, h("p", { class: "muted" }, plural(needing.length, "device") + " " + (needing.length === 1 ? "has" : "have") + " no " + fields.join(" or ") +
      " in the inventory. The login is used for this run only and is never saved."),
      h("div", { class: "grid cols-2" }, fields.map((f) => h("label", { class: "field" }, h("span", { class: "label" }, f === "username" ? "Username" : "Password"),
        h("input", { type: f === "password" ? "password" : "text", autocomplete: f === "password" ? "new-password" : "off", oninput: (e) => { login[f] = e.target.value; check(); } }))))));
    if (o.action === "window_steps") {  // the questions grouped by the step they are for
      setChildren(body, workflowSetup(o.plan || [], { logins: loginBox, minutes: minutesField, readiness: rdEl, snapshot: snapEl }, go, hint));
    } else setChildren(body, h("div", { class: "grid cols-2" }, parts), h("div", { class: "row run-foot", style: { marginTop: "14px" } }, go, hint));
    check();
  }
  return { run, dispose, restore };
}

/* Before steps 1 to 6 run: what each step is for and how many devices it will run for, then what to set, grouped
   by the step it is for. */
function workflowSetup(plan, el, go, hint) {
  const status = (st) => !st.total || st.na === st.total ? h("span", { class: "wf-state muted" }, "Does not apply")
    : st.todo ? h("span", { class: "wf-state" }, "Runs for " + plural(st.todo, "device"))
    : h("span", { class: "wf-state ok" }, icon("check"), "Already done");
  const section = (tag, title, text, body) => h("section", { class: "wf-sec" },
    h("div", { class: "wf-sec-head" }, h("span", { class: "wf-tag" }, tag), h("div", null, h("h3", null, title), h("p", { class: "hint" }, text))),
    body ? h("div", { class: "wf-sec-body" }, body) : null);
  const intro = h("div", { class: "wf-intro" },
    h("h3", null, "What will run"),
    h("p", { class: "hint" }, "The steps run one after the other, each only for the devices that still need it. Everything is asked for here, once, so the run needs nothing more from you."),
    h("ol", { class: "wf-plan" }, plan.map((st) => h("li", null, h("span", { class: "wf-num" }, String(st.n)),
      h("div", { class: "grow" }, h("strong", null, st.label), h("div", { class: "small muted" }, st.short)), status(st)))));
  const logins = el.logins ? section("Logins", "Logins for these devices", "Used by every step. Kept for this run only and never saved.", el.logins) : null;
  const time = el.minutes ? section("Step 1", "Tech support file generation", "Each firewall builds its own tech support file in step 1; the capacity analysis in step 4 reads the same file.", el.minutes) : null;
  const readiness = el.readiness ? section("Step 5", "Readiness checks", "The version you plan to install and the checks to run. Findings are listed in the readiness step and do not stop the run.", el.readiness) : null;
  const snapshot = el.snapshot ? section("Step 6", "Snapshot", "What to record now, to compare with after the upgrade in the post-upgrade step.", el.snapshot) : null;
  const notes = h("div", { class: "wf-notes" }, h("h3", null, "While it runs"),
    h("ul", { class: "plain small" },
      h("li", null, "A device whose step does not succeed stops there with the reason; the others carry on."),
      h("li", null, "It keeps running if you close this page, and you can stop it at any time."),
      h("li", null, "When it ends you see each step's result and any device that needs attention.")));
  /* in a popup: one page at a time, with the steps along the top */
  const pages = [
    { label: "Overview", body: [intro, time, notes] },
    logins ? { label: "Logins", body: [logins] } : null,
    readiness ? { label: "Readiness", body: [readiness] } : null,
    snapshot ? { label: "Snapshot", body: [snapshot] } : null,
  ].filter(Boolean);
  let at = 0;
  const bar = h("ol", { class: "wiz-steps" }), view = h("div", { class: "wf wiz-page" }), foot = h("div", { class: "row wf-go run-foot" });
  const draw = () => {
    setChildren(bar, pages.map((pg, i) => h("li", { class: i === at ? "cur" : i < at ? "past" : "" },
      h("button", { class: "wiz-dot", onclick: () => { at = i; draw(); } }, h("span", { class: "wiz-n" }, i < at ? icon("check") : String(i + 1)), h("span", { class: "wiz-label" }, pg.label)))));
    setChildren(view, pages[at].body);
    // the one main button moves the wizard on, and on the last page it starts the run
    setChildren(foot, at ? h("button", { class: "btn ghost", onclick: () => { at--; draw(); } }, "Back") : null,
      at < pages.length - 1 ? [h("span", { class: "small muted" }, (at + 1) + " of " + pages.length),
        h("span", { class: "grow" }), h("button", { class: "btn primary", onclick: () => { at++; draw(); } }, "Next")]
        : [h("span", { class: "grow" }), hint, go]);
    view.scrollTop = 0;
  };
  draw();
  return h("div", { class: "wiz" }, bar, view, foot);
}

/* What a run of the workflow's steps did: each step, and the devices that stopped at one. */
function workflowSummary(flow, stopped) {
  const held = Object.entries(flow.held || {});
  return h("div", null,
    alertBox(held.length || stopped ? "warn" : "ok", h("strong", null, stopped ? "Stopped. " : held.length ? plural(held.length, "device") + " stopped at a step. " : "Every step finished. "),
      held.length ? "The others went on to the end. Fix what stopped them, then run the steps again: only what is still to do runs." : "Each step's results are on the maintenance window page."),
    h("div", { class: "card" }, h("h2", { style: { marginBottom: "12px" } }, "Steps"),
      table([
        { label: "Step", render: (r) => r.n + ". " + r.label },
        { label: "Ran for", cls: "num", render: (r) => r.ran ? plural(r.ran, "device") : "Nothing to do" },
        { label: "Succeeded", cls: "num", render: (r) => r.ran ? String(r.ok) : null },
        { label: "Did not", cls: "num", render: (r) => r.failed ? String(r.failed) : null },
      ], flow.steps || []),
      held.length ? h("div", { style: { marginTop: "14px" } }, h("h3", null, "Stopped at a step"),
        table([
          { label: "Device", render: ([host]) => devLink(host, host, "mono") },
          { label: "Step", render: ([, x]) => x.n + ". " + x.step },
          { label: "Why", render: ([, x]) => x.reason },
        ], held)) : null));
}

/* The buttons that run an action on a set of devices. `rows()` says which devices, `go(action, rows)` runs it. */
function actionBar(rows, go, label) {
  const bar = h("div", { class: "row" });
  const draw = () => {
    const list = rows();
    setChildren(bar, h("span", { class: "small muted", style: { marginRight: "4px" } }, label()), ...Object.keys(RUN_ON).map((a) => {
      const fit = list.filter((r) => RUN_ON[a].includes(r.kind));
      return h("button", { class: "btn small", disabled: !fit.length, title: fit.length ? plural(fit.length, "device") : "Does not apply to these devices",
        onclick: () => go(a, fit) }, icon(ACTIONS[a].icon), SHORT[a]);
    }));
  };
  draw();
  bar.refresh = draw;
  return bar;
}

/* A stage of one device: where it stands, and a button to do it (or do it again) right there. */
function stageCell(row, stage, run) {
  const action = STAGE_ACTION[stage.id] ? STAGE_ACTION[stage.id](row) : null;
  const can = run && action && RUN_ON[action].includes(row.kind) && (stage.id !== "post_upgrade" || stage.state !== "missing");
  return h("div", { class: "stage-cell", title: stage.when ? "Last: " + fmtWhen(stage.when) : "" }, stagePill(stage), h("div", { class: "small muted" }, stage.detail),
    can ? h("button", { class: "btn small ghost cell-run", onclick: () => run(action, [row]) }, icon(stage.state === "ok" ? "refresh" : "play"), stage.state === "ok" ? "Again" : "Run") : null);
}

/* The columns the inventory shows for a device, then the stages. */
function deviceColumns(data, run, extra) {
  return [
    { label: "Device", render: deviceName, w: "175px" },
    { label: "Serial", render: (r) => r.serial ? h("span", { class: "mono" }, r.serial) : null, w: "130px", cls: "nowrap" },
    { label: "Model", render: (r) => r.model, w: "85px", cls: "nowrap" },
    { label: "PAN-OS", render: (r) => r.sw_version ? h("span", { class: "mono" }, r.sw_version) : null, w: "100px", cls: "nowrap" },
    { label: "HA", render: (r) => r.kind === "panorama" && !(r.facts && r.facts.ha && r.facts.ha.enabled) ? badge("", "Panorama") : haCell(r.facts), w: "110px" },
    ...data.stages.map((st) => ({ label: st.label === "Post-upgrade check" ? "Post-upgrade" : st.label, w: "170px", render: (r) => r.missing ? h("span", { class: "faint small" }, "Not in the inventory") : stageCell(r, r.stages.find((s) => s.id === st.id), run) })),
    ...(extra || []),
  ];
}
const DEVICE_TABLE = { minWidth: "1340px" };

function blockersCard(list) {
  const by = new Map();
  for (const r of list) for (const b of r.blockers || []) {
    if (!by.has(b.name)) by.set(b.name, { ...b, devices: [] });
    by.get(b.name).devices.push(r);
  }
  const items = [...by.values()].sort((a, b) => a.priority - b.priority || b.devices.length - a.devices.length);
  if (!items.length) return null;
  const block = items.filter((i) => i.priority === 1), warn = items.filter((i) => i.priority !== 1);
  const grid = (rows) => table([
    { label: "Priority", w: "80px", render: (i) => priorityTag(i.priority) },
    { label: "Check", w: "28%", render: (i) => h("div", null, i.label, h("span", { class: "sub" }, i.category)) },
    { label: "Devices", w: "90px", cls: "num", render: (i) => i.devices.length + " of " + list.length },
    { label: "Which", render: (i) => h("div", { class: "chips" }, i.devices.slice(0, 12).map((r) => devLink(r.host, r.name || r.host, "chip-link")),
      i.devices.length > 12 ? h("span", { class: "small muted" }, "and " + (i.devices.length - 12) + " more") : null) },
  ], rows);
  const section = (kind, title, text, rows) => rows.length ? h("div", { class: "issue-group " + kind }, h("div", { class: "issue-head" }, badge(kind === "blockers" ? "bad" : "warn", plural(rows.length, kind === "blockers" ? "blocker" : "warning"), "alert"),
    h("strong", null, title), h("span", { class: "muted small" }, text)), grid(rows)) : null;
  return h("details", { class: "card group", "data-key": "blockers", open: block.length > 0, style: { marginTop: "16px" } },
    h("summary", null, h("strong", null, "What is holding the window back"), h("span", { class: "muted small" }, " " + plural(block.length, "blocker") + ", " + plural(warn.length, "warning"))),
    section("blockers", "Blockers", "P1: fix before the upgrade", block), section("warnings", "Warnings", "P2 and P3: weigh them, or accept them knowingly", warn));
}
function summaryStats(list) {
  const needs = (id) => list.filter((r) => r.stages.find((s) => s.id === id).state !== "ok" && r.stages.find((s) => s.id === id).state !== "warning").length;
  const count = (key) => list.filter((r) => r.readiness && r.readiness[key]).length;
  return h("div", { class: "grid stats", style: { margin: "16px 0" } }, stat(list.length, "Devices"), stat(list.filter((r) => r.ready).length, "Ready to upgrade"),
    stat(count("blockers"), "With blockers"), stat(count("warnings"), "With warnings"), stat(needs("backup"), "Need a backup"), stat(needs("readiness"), "Need readiness"), stat(needs("snapshot"), "Need a snapshot"));
}


/* What a firewall uses against what its model supports, read from its latest capacity result and shown here. */
const CAP_STATUS = { ok: ["ok", "Within limits"], warning: ["warn", "Approaching"], critical: ["bad", "Critical"], over: ["bad", "Over the limit"], unknown: ["", "Not known"] };
function capNumber(v) { return v === null || v === undefined ? "-" : typeof v === "number" ? v.toLocaleString() : String(v); }
function readinessChecksView(rs, checks, exportLinks) {
      if (!rs) return h("p", { class: "muted" }, "No readiness result for this workflow yet.");
      const bp = rs.by_priority || {};
      let all = false;
      const holder = h("div");
      const redraw = () => {
        const shown = all ? checks : checks.filter((c) => c.status === "FAIL" || c.status === "ERROR" || c.status === "WARNING");
        setChildren(holder, shown.length ? table([
          { label: "Priority", w: "80px", render: (c) => priorityTag(c.priority) },
          { label: "Check", w: "24%", render: (c) => h("div", null, c.label, h("span", { class: "sub" }, c.category)) },
          { label: "Result", w: "120px", render: (c) => h("span", { class: "rg-status s-" + c.status }, MARK[c.status] + " " + c.status.toLowerCase()) },
          { label: "Why", render: (c) => c.reason ? linkify(c.reason) : null },
          { label: "What to do", render: (c) => c.remediation ? linkify(c.remediation) : null },
        ], shown) : h("p", { class: "muted" }, "Nothing to fix."),
        h("button", { class: "btn small ghost", style: { marginTop: "10px" }, onclick: () => { all = !all; redraw(); } }, all ? "Show only the problems" : "Show all " + checks.length + " checks"));
      };
      redraw();
      return h("div", null, h("div", { class: "row", style: { marginBottom: "10px" } }, badge(...VERDICT[rs.verdict]),
        ...[["P1", "blocker"], ["P2", "warning"], ["P3", "note"]].map(([pr, word]) => h("span", { class: "prio-count " + (bp[pr] ? "open" : "") }, priorityTag(Number(pr[1])), bp[pr] ? plural(bp[pr], word) : "no " + word + "s")),
        h("span", { class: "small muted" }, rs.counts.SUCCESS + " passed" + (rs.counts.SKIPPED ? ", " + rs.counts.SKIPPED + " skipped" : "")), h("span", { class: "grow" }),
        h("span", { class: "small muted" }, "Report with the advice:"), ...exportLinks()), holder);
    }

function capacityBody(cap, exportScope) {
  const box = h("div");
  const c = cap.counts || {};
  const verdictKind = cap.verdict === "healthy" ? "ok" : cap.verdict === "warning" ? "warn" : cap.verdict ? "bad" : "";
  box.append(h("div", { class: "row", style: { marginBottom: "10px" } }, badge(verdictKind, String(cap.verdict || "").replace(/^./, (x) => x.toUpperCase())),
    cap.basis ? h("span", { class: "small muted" }, cap.basis) : null, cap.taken_at ? h("span", { class: "small muted" }, "read " + fmtWhen(cap.taken_at)) : null,
    ...["over", "critical", "warning"].filter((k) => c[k]).map((k) => badge("bad", c[k] + " " + k)), h("span", { class: "small muted" }, (c.ok || 0) + " within limits"),
    h("span", { class: "grow" }), cap.report ? h("a", { class: "btn small", href: cap.report, target: "_blank", rel: "noopener" }, icon("file-text"), "Open the full report") : null,
    exportScope ? exportMenu([["HTML", "/api/export/capacity?" + exportScope + "&format=html", "The report page of this device"], ["PDF", "/api/export/capacity?" + exportScope + "&format=pdf", "To hand over"]]) : null));
  if ((cap.utilization || []).length) {
    // what the firewall does and how busy its processors are: now, on average, the level it stayed under 95% of the time, and the peak
    const amount = (u, v) => v === null || v === undefined ? "-" : u.unit === "Mbps" ? (v >= 1000 ? (v / 1000).toFixed(2) + " Gbps" : v.toFixed(1) + " Mbps")
      : u.unit === "%" ? (v < 10 ? v.toFixed(1) : Math.round(v)) + "%" : Math.round(v).toLocaleString() + " " + u.unit;
    const bad = cap.utilization.filter((u) => u.status !== "ok" && u.status !== "unknown").length;
    const isCard = (u) => RESOURCE_KEYS.includes(u.key) && u.frames;
    const plain = cap.utilization.filter((u) => !isCard(u)), cards = cap.utilization.filter(isCard);
    box.append(h("details", { class: "group cap-group", open: true, "data-key": "cap-utilization" },
      h("summary", null, h("strong", null, "Utilization"), h("span", { class: "muted small" }, " " + plural(cap.utilization.length, "figure") + (bad ? ", " + bad + " to look at" : ""))),
      cards.length ? h("div", { class: "res-grid" }, cards.map(resourceCard)) : null,
      !plain.length ? null : table([
        { label: "Figure", render: (u) => h("div", null, u.title, u.period ? h("span", { class: "sub", title: u.period }, u.period) : null,
          u.advice ? h("span", { class: "sub" }, u.advice) : null) },
        { label: "Now", cls: "num", w: "110px", render: (u) => amount(u, u.now) },
        { label: "Average", cls: "num", w: "110px", render: (u) => amount(u, u.average) },
        { label: "95% under", cls: "num", w: "110px", render: (u) => amount(u, u.p95) },
        { label: "Peak", cls: "num", w: "110px", render: (u) => amount(u, u.peak) },
        { label: "Status", w: "130px", render: (u) => { const st = CAP_STATUS[u.status] || CAP_STATUS.unknown; return badge(st[0], st[1]); } },
      ], plain, { fluid: true })));
  }
  const by = new Map();
  for (const f of cap.findings || []) { if (!by.has(f.category)) by.set(f.category, []); by.get(f.category).push(f); }
  const t = cap.thresholds || {};
  for (const [category, list] of by) {
    const bad = list.filter((f) => f.status !== "ok" && f.status !== "unknown").length;
    box.append(h("details", { class: "group cap-group", open: bad > 0, "data-key": "cap-" + category },
      h("summary", null, h("strong", null, category), h("span", { class: "muted small" }, " " + plural(list.length, "figure") + (bad ? ", " + bad + " to look at" : ""))),
      table([
        { label: "Field", render: (f) => h("div", null, f.label, f.notes && f.notes.length ? h("span", { class: "sub", title: f.notes.join(" ") }, f.notes[0]) : null) },
        { label: "Maximum", cls: "num", w: "120px", render: (f) => capNumber(f.limit) },
        { label: "Now", cls: "num", w: "120px", render: (f) => capNumber(f.current) },
        { label: "Usage", w: "240px", render: (f) => {
          const pct = f.basis_percent === null || f.basis_percent === undefined ? null : f.basis_percent;
          const st = CAP_STATUS[f.status] || CAP_STATUS.unknown;
          return h("div", { class: "cap-use" }, h("div", { class: "cap-bar " + f.status }, h("span", { style: { width: Math.min(100, pct || 0) + "%" } })),
            h("span", { class: "small" }, pct === null ? "-" : (pct < 1 && pct > 0 ? "<1" : Math.round(pct)) + "%"), badge(st[0], st[1]));
        } },
      ], list)));
  }
  if (t.warning) box.append(h("p", { class: "hint", style: { marginTop: "10px" } }, "Approaching from " + t.warning + "% of the maximum, critical from " + t.critical + "%."));
  return box;
}

/* The values of one snapshot item before and after the upgrade: what changed, what is gone or new, and the numbers. */
/* Whether an item has anything to show beyond "matches": changes, missing or new entries, counters or states. */
function hasValues(i) {
  if (i.no_data) return false;
  if (i.has_values !== undefined) return i.has_values;
  return !!((i.changes && i.changes.length) || i.missing_count || i.added_count || (i.stats && i.stats.length) || i.states);
}

function snapshotItemDrawer(item, onBack) {
  const list = (title, keys, total) => keys.length ? h("div", { style: { marginBottom: "16px" } }, h("h3", { style: { marginBottom: "6px" } }, title + " (" + total + ")"),
    h("ul", { class: "plain mono small" }, ...keys.map((k) => h("li", null, k)), total > keys.length ? h("li", { class: "muted" }, "and " + (total - keys.length) + " more") : null)) : null;
  const before = (c) => h("span", { class: "mono small" }, c.before === "" ? "-" : c.before), after = (c) => h("span", { class: "mono small" }, c.after === "" ? "-" : c.after);
  const parts = [];
  if (item.before_count !== undefined) parts.push(h("p", null, "Entries: ", h("strong", null, item.before_count + " before, " + item.after_count + " now"),
    item.count_change !== null && item.count_change !== undefined ? " (" + item.count_change + "% change" + (item.threshold ? ", up to " + item.threshold + "% accepted" : "") + ")" : ""));
  if (item.states) parts.push(h("div", { class: "chips", style: { marginBottom: "14px" } }, Object.entries(item.states).map(([k, v]) => badge(v[1] < v[0] ? "bad" : "", k + ": " + v[0] + " before, " + v[1] + " now"))));
  if (item.changes.length) parts.push(h("h3", { style: { marginBottom: "6px" } }, "What changed"), table([
    { label: item.name === "session_stats" ? "Counter" : "Entry", w: "30%", render: (c) => h("span", { class: "mono small" }, c.entry || c.property) },
    ...(item.name === "session_stats" ? [] : [{ label: "Property", w: "20%", render: (c) => c.property }]),
    { label: "Before", render: before }, { label: "Now", render: after }], item.changes));
  if (item.stats && item.stats.length) parts.push(h("h3", { style: { margin: "16px 0 6px" } }, item.name === "session_stats" ? "Counters" : "Numbers and state"), table([
    ...(item.name === "session_stats" ? [] : [{ label: "Entry", w: "26%", render: (c) => h("span", { class: "mono small" }, c.entry) }]),
    { label: item.name === "session_stats" ? "Counter" : "Property", render: (c) => h("span", { class: c.differs ? "" : "muted" }, c.property) },
    { label: "Before", render: before }, { label: "Now", render: (c) => h("span", { class: "mono small" + (c.differs ? " diff" : "") }, c.after === "" ? "-" : c.after) },
    { label: "Change", w: "90px", cls: "num", render: (c) => c.change === null || c.change === undefined ? null : c.change + "%" }], item.stats));
  parts.push(h("div", { style: { marginTop: "16px" } }, list("In the baseline, gone now", item.missing, item.missing_count), list("New since the baseline", item.added, item.added_count)));
  if (!item.changes.length && !(item.stats && item.stats.length) && !item.missing_count && !item.added_count) parts.push(h("p", { class: "muted" }, "Everything matches the baseline: nothing is missing, new or changed."));
  const close = openDrawer(item.label + ": before and after", onBack ? h("div", { class: "row", style: { marginBottom: "12px" } }, h("button", { class: "btn small", onclick: () => { close(); onBack(); } }, "Back to the comparison")) : null, ...parts);
}

/* ---- the page of one device ---------------------------------------------------------------------------------- */

const DEVICE_WINDOW = {}, DEVICE_OPEN = {};
async function DevicePage(root, [raw]) {
  const host = decodeURIComponent(raw);
  const head = h("div"), slot = h("div", { class: "run-slot" }), body = h("div");
  const runner = inlineRunner(slot, "device:" + host, async (action) => {
    if (ACTION_STEP[action]) DEVICE_OPEN[host + ":" + ACTION_STEP[action]] = true;  // the step opens to show what it found
    await refresh();
  });
  root.append(head, slot, body);
  let d;
  async function load() { d = await api("/api/device/" + encodeURIComponent(host) + "?max_age=" + UPGRADE.age + (DEVICE_WINDOW[host] ? "&window=" + encodeURIComponent(DEVICE_WINDOW[host]) : "")); }
  async function mark(step, how, note) {
    try { await api("/api/windows/mark", { name: d.path_window, step, devices: [d.host], mark: how, note: note || "" }); await refresh(); } catch (e) { toast("bad", e.message); }
  }
  function run(action, rows) {
    runner.run({ action, hosts: rows.map((r) => r.host), target: ((d.window_info || [])[0] || {}).target_version });
  }
  function draw() {
    const title = d.name || d.host;
    const spec = (label, value) => value ? h("div", { class: "spec" }, h("div", { class: "spec-k" }, label), h("div", { class: "spec-v" }, value)) : null;
    setChildren(head, h("div", { class: "page-head" }, h("div", { class: "grow" },
      h("div", { class: "eyebrow" }, h("a", { href: "#/windows" }, "Maintenance windows"), " / ", d.kind === "panorama" ? "Panorama" : "Firewall"),
      h("h1", null, title), h("p", { class: "mono" }, d.host))),
      h("section", { class: "card device-card" }, h("div", { class: "specs" },
        spec("Serial", d.serial ? h("span", { class: "mono" }, d.serial) : null), spec("Model", d.model),
        spec("PAN-OS", d.sw_version ? h("span", { class: "mono" }, d.sw_version) : null),
        spec("HA", d.kind === "panorama" && !(d.facts && d.facts.ha && d.facts.ha.enabled) ? badge("", "Panorama") : haCell(d.facts)),
        d.peer ? spec("HA peer", devLink(d.peer, d.peer_name || d.peer)) : null,
        spec("In", d.groups.length ? h("div", { class: "chips" }, d.groups.map((g) => badge("", g))) : null),
        spec("Windows", d.windows.length ? h("div", { class: "chips" }, d.windows.map((w) => h("a", { href: "#/window/" + encodeURIComponent(w) }, badge("info", w, "calendar")))) : null),
        spec("Read from the device", d.checked_at ? fmtWhen(d.checked_at) : null))));
  }
  function drawBody() {
    const kids = [];
    const path = d.path || [], wname = d.path_window, nextStep = d.path_next;
    const canMark = !!wname;
    // what to do next
    const finished = !nextStep;
    const bannerKind = finished ? "ok" : d.path_ready ? "ok" : nextStep.state === "attention" ? "bad" : "warn";
    kids.push(h("div", { class: "alert " + bannerKind, style: { margin: "16px 0" } }, icon(bannerKind === "ok" ? "check" : "alert"),
      h("div", { class: "alert-body row" }, h("div", { class: "grow" },
        finished ? h("strong", null, "The upgrade workflow is complete.") : [h("strong", null, d.path_ready ? "Ready for the upgrade. Next: " : "Next: "), nextStep.label + ". " + nextStep.short]),
        nextStep && nextStep.manual && canMark ? h("button", { class: "btn small primary", onclick: () => mark("upgrade", "done") }, icon("check"), "Confirm upgraded") : null,
        nextStep && nextStep.action ? h("button", { class: "btn small primary", onclick: () => run(nextStep.action, [d]) }, icon("play"), "Do it now") : null)));

    // the steps of the upgrade path, one after the other, each with what it found inside it
    const FILE_STEP = { tsf: "tech_support", device_state: "device_state", configuration: "configuration", snapshot: "snapshot" };
    const filesOf = (kind) => (d.file_groups.find((g) => g.kind === kind) || { files: [], total: 0 });

    const scope = "device=" + encodeURIComponent(d.host) + (wname ? "&window=" + encodeURIComponent(wname) : "");
    const exportLinks = () => [exportMenu([["CSV", "/api/export/readiness?" + scope + "&format=csv", "For a spreadsheet"], ["PDF", "/api/export/readiness?" + scope + "&format=pdf", "To hand over"]])];

    const readinessDetail = () => readinessChecksView(d.readiness, d.readiness_checks || [], exportLinks);

    function stepDetail(st) {
      if (st.state === "na") return null;
      if (st.id === "readiness") return st.state === "todo" ? null : readinessDetail();
      if (st.id === "capacity") return st.state === "todo" || !d.capacity ? null : capacityBody(d.capacity, scope);
      if (st.id === "compare") {
        const post = d.post_upgrade;
        if (st.state === "todo" || !post) return null;
        const items = post.items || [];
        const states = (i) => i.states ? Object.entries(i.states).map(([k, v]) => k + " " + v[0] + " to " + v[1]).join(" · ") : "";
        return h("div", null, h("div", { class: "row", style: { marginBottom: "10px" } }, h("span", { class: "grow" }, post.passed + " of " + items.length + " items match the baseline" + (post.failed.length ? ", " + post.failed.length + " differ" : "") + "."),
          h("a", { class: "btn small", href: "/api/export/post-upgrade?device=" + encodeURIComponent(d.host), download: "" }, icon("download"), "CSV with the values")),
          items.length ? table([
            { label: "Item", render: (i) => h("div", null, i.label, states(i) ? h("span", { class: "sub" }, states(i)) : null) },
            { label: "Result", w: "110px", render: (i) => i.no_data ? badge("warn", "No data") : i.passed ? badge("ok", "Matches", "check") : badge("bad", "Differs", "alert") },
            { label: "Entries", w: "120px", cls: "nowrap", render: (i) => i.before_count === undefined ? null : i.before_count + " to " + i.after_count },
            { label: "Missing", w: "80px", cls: "num", render: (i) => i.no_data ? null : String(i.missing_count) },
            { label: "Added", w: "80px", cls: "num", render: (i) => i.no_data ? null : String(i.added_count) },
            { label: "Changed", w: "90px", cls: "num", render: (i) => i.no_data ? null : String(i.changed_count) },
            { label: "Count change", w: "150px", render: (i) => i.count_change === null || i.count_change === undefined ? null : i.count_change + "%" + (i.threshold ? " (up to " + i.threshold + "%)" : "") },
            { label: "", w: "90px", render: (i) => hasValues(i) ? h("button", { class: "btn small", onclick: () => snapshotItemDrawer(i) }, "Values") : "" },
          ], items) : post.failed.length ? h("ul", { class: "plain" }, ...post.failed.map((c) => h("li", null, c.replace(/_/g, " ")))) : null);
      }
      const g = FILE_STEP[st.id] ? filesOf(FILE_STEP[st.id]) : null;
      if (!g || !g.files.length) return null;
      return h("div", null, h("div", { class: "small muted" }, "Saved " + (g.total === 1 ? "file" : plural(g.total, "file") + ", newest first") + ":"),
        h("ul", { class: "plain files" }, ...g.files.slice(0, 5).map((f) => h("li", null, h("a", { href: f.url, download: f.name, title: f.name }, icon("download"), stamp(f.timestamp)), h("span", { class: "small faint" }, " " + fmtBytes(f.size))))),
        g.total > 5 ? h("a", { class: "small", href: "#/files" }, "and " + (g.total - 5) + " older on the Files page") : null);
    }

    const list = h("div", { class: "path" });
    path.forEach((st, i) => {
      const buttons = [];
      if (st.action && st.state !== "na") buttons.push(h("button", { class: "btn small" + (st.current ? " primary" : " ghost"), onclick: () => run(st.action, [d]) }, icon(st.state === "done" || st.state === "warning" ? "refresh" : "play"), st.state === "done" || st.state === "warning" ? "Run again" : "Run"));
      if (st.manual && st.state !== "done" && canMark) buttons.push(h("button", { class: "btn small" + (st.current ? " primary" : ""), onclick: () => mark(st.id, "done") }, icon("check"), "Confirm upgraded"));
      if (st.manual && st.state === "done" && st.detail === "Confirmed") buttons.push(h("button", { class: "btn small ghost", onclick: () => mark(st.id, null) }, "Undo"));
      if (!st.manual && canMark && (st.state === "todo" || st.state === "attention")) buttons.push(h("button", { class: "btn small ghost", onclick: () => mark(st.id, "skipped") }, "Skip"));
      if (st.state === "skipped") buttons.push(h("button", { class: "btn small ghost", onclick: () => mark(st.id, null) }, "Undo skip"));
      if (["readiness", "compare"].includes(st.id) && canMark && ["attention", "warning"].includes(st.state)) buttons.push(h("button", { class: "btn small ghost", title: "Accept what was found, so the step no longer shows as pending", onclick: () => askNote("Accept the findings of " + st.label.toLowerCase(), "The findings are accepted as they are, so the step stops showing as pending. A newer run has to be looked at again.", (note) => mark(st.id, "accepted", note)) }, icon("check"), "Accept"));
      if (st.state === "accepted") buttons.push(h("button", { class: "btn small ghost", onclick: () => mark(st.id, null) }, "Undo accept"));
      const detail = stepDetail(st);
      const key = host + ":" + st.id;
      if (!(key in DEVICE_OPEN)) DEVICE_OPEN[key] = !!detail && (st.current || st.state === "attention" || st.state === "warning");
      const bodyEl = detail ? h("div", { class: "step-body" }, detail) : null;
      const chev = detail ? icon("chevron") : null;
      if (chev) chev.classList.add("chev");
      const toggle = () => { DEVICE_OPEN[key] = !DEVICE_OPEN[key]; bodyEl.style.display = DEVICE_OPEN[key] ? "" : "none"; stepEl.classList.toggle("open", DEVICE_OPEN[key]); };
      if (bodyEl) bodyEl.style.display = DEVICE_OPEN[key] ? "" : "none";
      const stepEl = h("div", { id: "step-" + st.id, class: "path-step s-" + st.state + (st.current ? " cur" : "") + (detail ? " collapsible" : "") + (detail && DEVICE_OPEN[key] ? " open" : "") },
        h("div", { class: "path-n" }, String(i + 1), stepMark(st.state)),
        h("div", { class: "path-main" },
          h("div", { class: "row" }, h("div", { class: "grow step-title" + (detail ? " clickable" : ""), onclick: detail ? toggle : null }, chev, h("strong", null, st.label),
            h("div", { class: "small muted" }, st.short)), pathBadge(st), ...buttons),
          h("div", { class: "small" }, st.detail, st.when ? h("span", { class: "faint" }, " · " + fmtWhen(st.when)) : null), bodyEl));
      list.append(stepEl);
    });
    const windowPick = d.windows.length > 1 ? h("label", { class: "field-inline" }, h("span", { class: "small muted" }, "Upgrade workflow"),
      (() => { const sel = h("select", { onchange: async () => { DEVICE_WINDOW[host] = sel.value; await refresh(); } }, d.windows.map((w) => h("option", { value: w, selected: w === wname }, w))); return sel; })()) : null;
    kids.push(h("section", { class: "card" }, h("div", { class: "card-head" }, h("div", { class: "grow" }, h("h2", null, "Upgrade workflow"),
      h("p", null, wname ? "Synced with the active window " + wname + ": counted from " + fmtWhen(d.path_started) + ", and earlier work does not count. What you do here shows in the window, and what is done in the window shows here. Steps can be skipped or accepted. Click a step to open what it found."
        : "This device is not in an active maintenance window, so a step counts as done when it happened within " + d.max_age_hours + " hours. Put it in a window to skip steps and count from a start time."
          + ((d.closed_windows || []).length ? " " + d.closed_windows.map((w) => w.name + " is " + w.status).join(", ") + ", so this is a fresh workflow." : ""))),
      windowPick, h("div", { class: "row" }, wname ? null : ageChoices(d.max_age_hours, async () => { await refresh(); }),
        h("button", { class: "btn small ghost", title: wname ? "Start this device's steps again, here and in the window " + wname : "Earlier work stops counting; start again from now", onclick: async () => {
          const text = wname ? "Start the workflow of this device again from now? Its steps in the window " + wname + " start again too (skipped and accepted steps are cleared). Other devices, and windows that are complete or deactive, are not touched. The saved files stay."
            : "Start the workflow of this device again from now? Earlier work stops counting. The saved files stay.";
          if (!confirm(text)) return;
          try { await api("/api/device/restart", { host }); await refresh(); toast("ok", "The workflow of this device starts again"); } catch (e) { toast("bad", e.message); } } }, icon("refresh"), "Restart the workflow"))), list));

    // the actions on their own, for any of them at any time, whatever the path says
    kids.push(h("section", { class: "card", style: { marginTop: "16px" } }, h("div", { class: "card-head" }, h("div", { class: "grow" }, h("h2", null, "Device actions"),
      h("p", null, "Run any of these on this device. The progress shows on this page."))),
      actionBar(() => [d], (a, rows) => run(a, rows), () => "")));

    // everything saved for the device, by kind, newest first
    const grid = h("div", { class: "grid tiles", style: { marginTop: "12px" } });
    for (const g of d.file_groups) {
      grid.append(h("div", { class: "file-group" }, h("div", { class: "row" }, h("strong", { class: "grow" }, g.label), h("span", { class: "small muted" }, g.total ? g.total + " saved" : "none")),
        g.files.length ? h("ul", { class: "plain files" }, ...g.files.slice(0, 5).map((f) => h("li", null,
          f.view ? h("a", { href: f.view, target: "_blank", rel: "noopener", title: "Open the report" }, icon("file-text"), stamp(f.timestamp)) : h("a", { href: f.url, download: f.name, title: f.name }, icon("download"), stamp(f.timestamp)),
          h("span", { class: "small faint" }, " " + fmtBytes(f.size)), f.view ? h("a", { class: "small faint", href: f.url, download: f.name, title: "The raw data" }, " data") : null))) : null,
        g.total > 5 ? h("a", { class: "small", href: "#/files" }, "and " + (g.total - 5) + " older on the Files page") : null));
    }
    const filesKey = host + ":files";
    if (!(filesKey in DEVICE_OPEN)) DEVICE_OPEN[filesKey] = true;
    kids.push(h("details", { class: "card group", style: { marginTop: "16px" }, open: DEVICE_OPEN[filesKey], ontoggle: (e) => { DEVICE_OPEN[filesKey] = e.target.open; } },
      h("summary", null, h("strong", null, "Everything saved for this device"), h("span", { class: "muted small" }, " Newest first. Backups and results can be downloaded from here.")), grid));
    setChildren(body, ...kids);
  }
  async function refresh() { try { await load(); draw(); drawBody(); } catch (e) { toast("bad", e.message); } }
  await load();
  try { d.window_info = (await api("/api/fleet?max_age=" + UPGRADE.age)).windows.filter((w) => (d.windows || []).includes(w.name)); } catch (e) { d.window_info = []; }
  draw(); drawBody();
  runner.restore();
  return () => runner.dispose();
}

/* ---- maintenance windows: the list, and making a new one ------------------------------------------------------ */

async function WindowsPage(root) {
  const [data, inv] = await Promise.all([loadFleet(), loadInventory()]);
  const byHost = Object.fromEntries(data.rows.map((r) => [r.host, r]));
  root.append(h("div", { class: "page-head" }, h("div", { class: "grow" }, h("div", { class: "eyebrow" }, "Upgrade"), h("h1", null, "Maintenance windows"),
    h("p", null, "A maintenance window is the group of devices you plan to upgrade in one slot of time."))));

  // the windows that exist
  const existing = h("section", { class: "card" });
  const listBody = h("div");
  let wfilter = "active";
  const statusOf = (w) => w.status || "active";
  const drawExisting = () => {
    const shownWindows = data.windows.filter((w) => wfilter === "all" || statusOf(w) === wfilter);
    const chip = (id, label) => h("button", { class: "chip-btn" + (wfilter === id ? " active" : ""), onclick: () => { wfilter = id; drawExisting(); } }, label,
      h("span", { class: "n" }, String(id === "all" ? data.windows.length : data.windows.filter((w) => statusOf(w) === id).length)));
    setChildren(existing, h("div", { class: "card-head" }, h("div", { class: "grow" }, h("h2", null, "Your windows")),
      data.windows.length ? h("div", { class: "chips" }, chip("active", "Active"), chip("complete", "Complete"), chip("disabled", "Deactive"), chip("all", "All")) : null),
      !data.windows.length ? h("p", { class: "muted" }, "None yet. Choose devices below to make the first one.")
        : !shownWindows.length ? h("p", { class: "muted" }, "No " + (wfilter === "all" ? "" : WINDOW_STATUS[wfilter][1].toLowerCase() + " ") + "windows.") : windowCards(shownWindows));
  };
  const changeStatus = async (w, next) => {
    try { await api("/api/windows/status", { name: w.name, status: next }); w.status = next; toast("ok", w.name + " is " + WINDOW_STATUS[next][1].toLowerCase()); drawExisting(); }
    catch (e) { toast("bad", e.message); drawExisting(); }
  };
  const statusSelect = (w) => {
    const sel = h("select", { "aria-label": "Status of " + w.name, class: "mini-select", onchange: () => changeStatus(w, sel.value) },
      ["active", "complete", "disabled"].map((s) => h("option", { value: s, selected: statusOf(w) === s }, WINDOW_STATUS[s][1])));
    return h("label", { class: "row small win-status", style: { gap: "6px" }, onclick: (e) => { e.preventDefault(); e.stopPropagation(); } }, h("span", { class: "muted" }, "Status"), sel);
  };
  const windowCards = (list) => h("div", { class: "batch-cards" }, list.map((w) => {
    const rows = (w.devices || []).map((x) => byHost[x]).filter(Boolean);
    const ready = (w.summary || {}).ready || 0, blocked = (w.summary || {}).blocked || 0;
    return h("a", { class: "batch-card window-card", href: "#/window/" + encodeURIComponent(w.name) },
      h("div", null, h("div", { class: "t" }, icon("calendar"), " " + w.name), h("div", { class: "small muted" }, plural((w.devices || []).length, "device") + (w.when ? " · " + w.when : "")),
        w.target_version ? h("div", { class: "small muted" }, "To " + w.target_version) : null,
        h("div", { class: "row", style: { marginTop: "8px", gap: "6px" } }, badge(...WINDOW_STATUS[statusOf(w)]), badge(ready === (w.devices || []).length && ready ? "ok" : "", ready + " ready"), blocked ? badge("bad", plural(blocked, "device") + " blocked") : null), statusSelect(w)));
  }));
  drawExisting();
  root.append(existing);

  // making a new one: type, then batches or devices, then the devices, then a name
  const U = UPGRADE;
  const inInventory = (r) => !(r.groups.length === 1 && r.groups[0] === "Not in the inventory");
  const typeCount = (kind) => data.rows.filter((r) => r.kind === kind && inInventory(r)).length;
  const picker = h("section", { class: "card", style: { marginTop: "16px" } }), tableHolder = h("div"), makeBar = h("div", { class: "selbar" });
  // only the inventory's devices: one that is only known from saved results has no login, so no work can run on it
  const rowsOfType = () => data.rows.filter((r) => r.kind === U.type && inInventory(r));
  const batchesOfType = () => inv.batches.filter((b) => (b.type === "panoramas" ? "panorama" : "firewall") === U.type);
  const scope = () => {
    const rows = rowsOfType();
    if (U.tab === "batches") {
      const hosts = new Set();
      batchesOfType().filter((b) => U.batches.has(b.name)).forEach((b) => b.devices.forEach((d) => hosts.add(d.host)));
      return hosts.size ? rows.filter((r) => hosts.has(r.host)) : [];
    }
    return rows.filter((r) => !U.q || (r.host + " " + (r.name || "") + " " + (r.serial || "") + " " + (r.model || "")).toLowerCase().includes(U.q));
  };
  const setType = (t) => { U.type = t; U.batches.clear(); U.sel.clear(); drawPicker(); };
  function drawPicker() {
    const tabs = h("div", { class: "tabs" }, [["firewall", "Firewalls"], ["panorama", "Panorama"]].map(([id, label]) =>
      h("button", { class: "tab" + (U.type === id ? " active" : ""), onclick: () => setType(id) }, label, h("span", { class: "count" }, String(typeCount(id))))));
    const modeTabs = h("div", { class: "tabs" }, [["batches", "Batches"], ["devices", "Pick devices"]].map(([id, label]) =>
      h("button", { class: "tab" + (U.tab === id ? " active" : ""), onclick: () => { U.tab = id; U.sel.clear(); drawPicker(); } }, label)));
    let content;
    if (U.tab === "batches") {
      const list = batchesOfType();
      content = list.length ? h("div", { class: "batch-cards" }, list.map((b) => {
        const box = h("input", { type: "checkbox", checked: U.batches.has(b.name), onchange: () => {
          if (box.checked) U.batches.add(b.name); else U.batches.delete(b.name);
          U.sel = new Set(scope().map((r) => r.host)); drawPicker();
        } });
        return h("label", { class: "batch-card" + (U.batches.has(b.name) ? " selected" : "") }, box,
          h("div", null, h("div", { class: "t" }, b.name), h("div", { class: "small muted" }, plural(b.devices.length, b.type === "panoramas" ? "Panorama" : "device")),
            h("div", { style: { marginTop: "6px" } }, haMix(b.devices.map((d) => haRole(d.facts))))));
      })) : h("p", { class: "muted" }, "There are no batches of " + (U.type === "panorama" ? "Panoramas" : "firewalls") + " in the inventory. Use Pick devices.");
    } else {
      content = h("div", { class: "row" }, h("div", { class: "grow", style: { minWidth: "220px" } }, searchBox("Search address, name, serial or model", (v) => { U.q = v; drawTable(); }, U.q)));
    }
    setChildren(picker, h("div", { class: "card-head" }, h("div", { class: "step-no" }, "1"), h("div", { class: "grow" }, h("h2", null, "New window: which devices?"),
      h("p", null, "First firewalls or Panorama, then the batches, or pick devices one by one."))),
      tabs, modeTabs, content);
    drawTable();
  }
  function drawTable() {
    const list = scope();
    const picked = () => list.filter((r) => U.sel.has(r.host));
    const all = h("input", { type: "checkbox", "aria-label": "Pick everything shown", checked: list.length && list.every((r) => U.sel.has(r.host)),
      onchange: () => { list.forEach((r) => (all.checked ? U.sel.add(r.host) : U.sel.delete(r.host))); drawTable(); } });
    const toggle = (r, on) => (on ? U.sel.add(r.host) : U.sel.delete(r.host));
    const cols = [{ label: all, w: "40px", render: (r) => h("input", { type: "checkbox", "aria-label": "Pick " + r.host, checked: U.sel.has(r.host), onchange: (e) => { toggle(r, e.target.checked); drawTable(); } }) },
      ...deviceColumns(data, null)];
    setChildren(tableHolder, h("div", { style: { marginTop: "16px" } },
      h("div", { class: "row", style: { marginBottom: "10px" } }, h("div", { class: "grow small muted" }, U.tab === "batches" && !list.length ? "Choose a batch to see its devices." : plural(list.length, "device") + " shown, " + picked().length + " picked")),
      list.length ? table(cols, list, { minWidth: DEVICE_TABLE.minWidth, rowProps: (r) => ({ class: U.sel.has(r.host) ? "picked" : "" }) }) : null));
    drawMake(picked());
  }
  function drawMake(picked) {
    makeBar.classList.toggle("show", picked.length > 0);
    const name = h("input", { type: "text", placeholder: "Name, for example Saturday night, wave 1", maxlength: "60", "aria-label": "Window name", value: U.name || "", oninput: () => { U.name = name.value; create.disabled = !name.value.trim(); } });
    const create = h("button", { class: "btn primary", disabled: !(U.name || "").trim(), onclick: async () => {
      try {
        await api("/api/windows", { name: name.value.trim(), devices: picked.map((r) => r.host) });
        const made = name.value.trim(); U.name = ""; U.sel.clear();
        location.hash = "#/window/" + encodeURIComponent(made);
      } catch (e) { toast("bad", e.message); }
    } }, "Create the window and continue", icon("arrow"));
    setChildren(makeBar, h("div", { class: "row" }, h("strong", null, plural(picked.length, "device") + " picked"), h("div", { class: "grow" }, name), create));
  }
  drawPicker();
  root.append(picker, tableHolder, makeBar);
}

/* ---- the page of one maintenance window ------------------------------------------------------------------------ */


/* The readiness results of the devices of a window, as the same grid the Results page has: a row per device, a column per check. */
function readinessGridOf(rows, order) {
  const have = rows.filter((r) => r.readiness_checks && r.readiness);
  const known = new Map();
  for (const r of have) for (const c of r.readiness_checks) if (!known.has(c.name)) known.set(c.name, { name: c.name, label: c.label, category: c.category, priority: c.priority });
  const checks = [...known.values()].sort((a, b) => (order[a.name] ?? 999) - (order[b.name] ?? 999));
  const devices = have.map((r) => ({ device: r.host, name: r.name, timestamp: (r.path.find((s) => s.id === "readiness") || {}).when || "", verdict: r.readiness.verdict, counts: r.readiness.counts,
    role: r.role, peer: r.peer, accepted: (() => { const s = r.path.find((x) => x.id === "readiness"); return s && s.state === "accepted" ? { note: s.note || "", when: s.when } : null; })(),
    checks: Object.fromEntries(r.readiness_checks.map((c) => [c.name, { status: c.status, reason: c.reason, remediation: c.remediation }])) }));
  return { checks, devices };
}
/* The capacity of the devices of a window at a glance: the worst state of each category, and the report. */
const CAP_MARK = { ok: "SUCCESS", warning: "ERROR", critical: "FAIL", over: "FAIL", unknown: "SKIPPED" };
function capacityGridOf(rows) {
  const have = rows.filter((r) => r.capacity_brief);
  const cats = [];
  for (const r of have) for (const c of Object.keys(r.capacity_brief.categories)) if (!cats.includes(c)) cats.push(c);
  const head = h("tr", null, h("th", { class: "rg-dev" }, "Device"), h("th", null, "Verdict"), cats.map((c) => h("th", { class: "rg-col", title: c }, h("span", null, c))), h("th", null, "Report"));
  const body = have.map((r) => {
    const b = r.capacity_brief, kind = b.verdict === "healthy" ? "ok" : b.verdict === "warning" ? "warn" : "bad";
    return h("tr", { class: "rg-row-plain" },
      h("td", { class: "rg-dev" }, h("div", null, devLink(r.host, r.host, "mono")), r.name ? h("div", { class: "small muted" }, r.name) : null),
      h("td", null, badge(kind, String(b.verdict || "").replace(/^./, (x) => x.toUpperCase())), b.basis ? h("div", { class: "small muted", style: { marginTop: "4px" } }, b.basis) : null),
      cats.map((c) => { const st = b.categories[c]; return h("td", { class: "rg-cell" }, st ? h("span", { class: "rg-mark s-" + CAP_MARK[st], title: c + ": " + (CAP_STATUS[st] || CAP_STATUS.unknown)[1] }, MARK[CAP_MARK[st]]) : h("span", { class: "faint" }, "")); }),
      h("td", null, b.report ? h("a", { class: "btn small", href: b.report, target: "_blank", rel: "noopener", title: "The capacity report of " + r.host }, icon("file-text"), "Open") : h("span", { class: "faint" }, "")),
    );
  });
  return h("div", { class: "table-wrap" }, h("table", { class: "rg" }, h("thead", null, head), h("tbody", null, body)));
}

/* The post-upgrade comparison of the devices of a window: a row per device, a column per item, as the readiness grid. */
function postGridOf(rows, onOpen) {
  const have = rows.filter((r) => r.post_upgrade);
  const labels = [];
  for (const r of have) for (const i of r.post_upgrade.items) if (!labels.some((l) => l.name === i.name)) labels.push({ name: i.name, label: i.label });
  const head = h("tr", null, h("th", { class: "rg-dev" }, "Device"), h("th", null, "Result"), labels.map((l) => h("th", { class: "rg-col", title: l.label }, h("span", null, l.label))), h("th", null, ""));
  const mark = (i) => (!i ? "SKIPPED" : i.no_data ? "ERROR" : i.passed ? "SUCCESS" : "FAIL");
  const body = have.map((r) => {
    const differing = r.post_upgrade.failed.length;
    const tr = h("tr", { class: "rg-row", title: "Open the details", onclick: () => onOpen(r) },
      h("td", { class: "rg-dev" }, h("div", null, devLink(r.host, r.host, "mono")), r.name ? h("div", { class: "small muted" }, r.name) : null),
      h("td", null, differing ? badge("bad", differing + " differ", "alert") : badge("ok", "All match", "check"), h("div", { class: "small muted", style: { marginTop: "4px" } }, (r.post_upgrade.items.length - differing) + " of " + r.post_upgrade.items.length + " match")),
      labels.map((l) => { const i = r.post_upgrade.items.find((x) => x.name === l.name); return h("td", { class: "rg-cell" }, i ? h("span", { class: "rg-mark s-" + mark(i), title: l.label + ": " + (i.no_data ? "no data" : i.passed ? "matches" : "differs") }, MARK[mark(i)]) : h("span", { class: "faint" }, "")); }),
      h("td", { class: "nowrap" }, h("button", { class: "btn small", onclick: (e) => { e.stopPropagation(); onOpen(r); } }, "Details")));
    return tr;
  });
  return h("div", { class: "table-wrap" }, h("table", { class: "rg" }, h("thead", null, head), h("tbody", null, body)));
}

/* One device's post-upgrade comparison in the drawer at the right, item by item, with the numbers. */
function openPostDrawer(r, windowName) {
  const post = r.post_upgrade, items = [...post.items].sort((a, b) => (a.passed === b.passed ? 0 : a.passed ? 1 : -1));
  let close = () => {};
  const values = async (name) => {
    if (r.full) {  // the Results tab already holds every value
      const it = items.find((i) => i.name === name);
      if (it) { close(); snapshotItemDrawer(it, () => openPostDrawer(r, windowName)); }
      return;
    }
    try {
      const d = await api("/api/device/" + encodeURIComponent(r.host) + "?max_age=" + UPGRADE.age + (windowName ? "&window=" + encodeURIComponent(windowName) : ""));
      const full = ((d.post_upgrade || {}).items || []).find((i) => i.name === name);
      if (full) { close(); snapshotItemDrawer(full, () => openPostDrawer(r, windowName)); }
    } catch (e) { toast("bad", e.message); }
  };
  close = openDrawer((r.name ? r.name + " (" + r.host + ")" : r.host) + " · post-upgrade comparison",
    h("div", { class: "row", style: { marginBottom: "14px" } }, post.failed.length ? badge("bad", post.failed.length + " differ", "alert") : badge("ok", "All match", "check"),
      h("span", { class: "muted" }, (items.length - post.failed.length) + " of " + items.length + " items match the baseline"), h("span", { class: "grow" }),
      h("a", { class: "btn small", href: "/api/export/post-upgrade?device=" + encodeURIComponent(r.host) + (r.when ? "&timestamp=" + encodeURIComponent(r.when) : ""), download: "" }, icon("download"), "CSV"),
      h("a", { class: "btn small", href: "#/device/" + encodeURIComponent(r.host) }, icon("layers"), "Open the device page")),
    table([
      { label: "Item", render: (i) => h("div", null, i.label, i.states ? h("span", { class: "sub" }, Object.entries(i.states).map(([k, v]) => k + " " + v[0] + " to " + v[1]).join(" · ")) : null) },
      { label: "Result", w: "100px", render: (i) => i.no_data ? badge("warn", "No data") : i.passed ? badge("ok", "Matches", "check") : badge("bad", "Differs", "alert") },
      { label: "Entries", w: "100px", cls: "nowrap", render: (i) => i.before_count === undefined ? null : i.before_count + " to " + i.after_count },
      { label: "Missing", w: "70px", cls: "num", render: (i) => i.no_data ? null : String(i.missing_count) },
      { label: "Added", w: "70px", cls: "num", render: (i) => i.no_data ? null : String(i.added_count) },
      { label: "Changed", w: "80px", cls: "num", render: (i) => i.no_data ? null : String(i.changed_count) },
      { label: "Count change", w: "130px", render: (i) => i.count_change === null || i.count_change === undefined ? null : i.count_change + "%" + (i.threshold ? " (up to " + i.threshold + "%)" : "") },
      { label: "", w: "80px", render: (i) => hasValues(i) ? h("button", { class: "btn small", onclick: () => values(i.name) }, "Values") : "" },
    ], items, { fluid: true }));
}

const WINDOW_SEL = {};
/* A device whose readiness findings an administrator accepted no longer counts as blocked or with warnings. */
const readinessAccepted = (r) => ((r.path || []).find((s) => s.id === "readiness") || {}).state === "accepted";
/* ---- the upgrade path: the steps of an upgrade, in order ------------------------------------------------------- */

const PATH_STATE = { done: ["ok", "Done", "check"], warning: ["warn", "Warnings", "alert"], attention: ["bad", "Needs attention", "alert"],
  skipped: ["", "Skipped", "arrow"], accepted: ["info", "Accepted", "check"], todo: ["", "To do", null], na: ["", "Not applicable", null] };
const WINDOW_STATUS = { active: ["ok", "Active"], complete: ["info", "Complete"], disabled: ["", "Deactive"] };
function pathBadge(st) { const [kind, word, ic] = PATH_STATE[st.state]; return badge(kind, word, ic); }
/* the eight steps as small numbered dots: done, skipped, to do, and the one to do next */
/* The small mark on the corner of a step's number: the number always stays, the mark says how the step stands. */
function stepMark(state) {
  const marks = { done: ["ok", "check"], warning: ["warn", "alert"], accepted: ["info", "check"], skipped: ["skip", "arrow"] };
  const m = marks[state];
  return m ? h("span", { class: "path-mark " + m[0], "aria-hidden": "true" }, icon(m[1])) : null;
}
function pathDots(steps, onPick) {
  return h("div", { class: "pdots" }, steps.map((st, i) => {
    const tip = (i + 1) + ". " + st.label + "\n" + (PATH_STATE[st.state] ? PATH_STATE[st.state][1] : st.state) + (st.detail && st.state !== "todo" && st.state !== "na" ? ": " + st.detail : "");
    return h(onPick ? "button" : "span", { class: "pd s-" + st.state + (st.current ? " cur" : "") + (onPick ? " pick" : ""), "data-tip": tip, "aria-label": (i + 1) + ". " + st.label,
      type: onPick ? "button" : null, onclick: onPick ? (e) => { e.stopPropagation(); onPick(st); } : null }, String(i + 1));
  }));
}
const doneLike = (st) => st.state === "done" || st.state === "warning" || st.state === "skipped" || st.state === "accepted" || st.state === "na";

/* Asks for an optional note, then accepts: used where an administrator accepts what a step found. */
function askNote(title, text, onOk) {
  const note = h("textarea", { rows: 3, maxlength: 300, placeholder: "Reason (optional), for example: change approved by ...", "aria-label": "Note" });
  const close = openDrawer(title, h("p", { class: "muted" }, text), h("label", { class: "field" }, h("span", { class: "label" }, "Note"), note),
    h("div", { class: "row" }, h("button", { class: "btn primary", onclick: () => { close(); onOk(note.value.trim()); } }, icon("check"), "Accept"), h("button", { class: "btn ghost", onclick: () => close() }, "Cancel")));
  note.focus();
}

async function WindowPage(root, [raw]) {
  const name = decodeURIComponent(raw);
  let q = "", f = "";
  const haSel = new Set();
  const filterBar = h("div", { class: "device-filters", style: { margin: "4px 0 14px" } });
  const head = h("div"), stats = h("div"), pathHolder = h("section", { class: "card" }), slot = h("div", { class: "run-slot" }), blockers = h("div"),
    devHead = h("div"), devBody = h("div"), tableHolder = h("section", { class: "card", style: { marginBottom: "16px" } });
  setChildren(tableHolder, devHead, filterBar, devBody);
  const setDev = (a, b) => { setChildren(devHead, a); setChildren(devBody, b); };
  let progressTimer = null;  // the steps of the table follow a running workflow: refreshed as devices and steps finish, not more than every 3 seconds
  const onProgress = () => { if (progressTimer) return; progressTimer = setTimeout(() => { progressTimer = null; refresh(); }, 3000); };
  const runner = inlineRunner(slot, "window:" + name, () => refresh(), onProgress);
  let data, win, rows, steps, order = {};
  api("/api/readiness").then((info) => { order = Object.fromEntries(info.checks.map((c, i) => [c.name, i])); }).catch(() => {});
  const sel = (WINDOW_SEL[name] = WINDOW_SEL[name] || new Set());
  async function load() {
    try { data = await api("/api/window/" + encodeURIComponent(name) + "?max_age=" + UPGRADE.age); }
    catch (e) { throw new Error("There is no maintenance window called " + name); }
    win = data.window; rows = data.rows; steps = data.steps;
  }
  const live = () => rows.filter((r) => !r.missing);
  const ticked = () => live().filter((r) => sel.has(r.host));
  const FILTERS = [["", "All"], ["blocked", "Blocked"], ["warnings", "Warnings"], ["ready", "Ready"]];
  const shown = () => rows.filter((r) => {
    if (f === "blocked" && !(r.readiness && r.readiness.blockers && !readinessAccepted(r))) return false;
    if (f === "warnings" && !(r.readiness && r.readiness.warnings && !readinessAccepted(r))) return false;
    if (f === "ready" && !r.path_ready) return false;
    if (haSel.size && !haSel.has(haRole(r.facts))) return false;
    return !q || (r.host + " " + (r.name || "") + " " + (r.serial || "") + " " + (r.model || "")).toLowerCase().includes(q);
  });
  function drawFilters() {
    const chips = h("div", { class: "chips" });
    const paint = () => setChildren(chips, FILTERS.map(([v, l]) => h("button", { class: "chip-btn" + (f === v ? " active" : ""), onclick: () => { f = v; paint(); drawTable(); } }, l)));
    paint();
    setChildren(filterBar, h("div", { class: "row" }, h("div", { class: "grow", style: { minWidth: "240px" } }, searchBox("Search the devices of this window by address, name, serial or model", (v) => { q = v; drawTable(); }, q)), chips),
      h("div", { class: "row", style: { gap: "10px", marginTop: "10px" } }, h("span", { class: "muted small" }, "HA state"), haFilterBar(() => rows, haSel, () => drawTable())));
  }
  function run(action, list) {
    const plan = action === "window_steps" ? steps.slice(0, 6).map((st, i) => ({ n: i + 1, label: st.label, short: st.short, total: list.length,
      todo: list.filter((r) => ["todo", "attention"].includes(r.path[i].state)).length, na: list.filter((r) => r.path[i].state === "na").length })) : undefined;
    runner.run({ action, hosts: list.map((r) => r.host), target: win.target_version, extra: action === "window_steps" ? { window: name } : undefined, plan, note: win.target_version ? "for " + win.target_version : "",
      snapshotSettings: win.snapshot,
      onSnapshotSettings: (chosen) => save({ snapshot: { items: chosen.items || (win.snapshot || {}).items, compare: chosen.compare || (win.snapshot || {}).compare } }) });
  }
  async function mark(step, list, how, note) {
    try { await api("/api/windows/mark", { name, step, devices: list.map((r) => r.host), mark: how, note: note || "" }); await refresh(); }
    catch (e) { toast("bad", e.message); }
  }
  async function save(body) {
    try { await api("/api/windows", { name, devices: win.devices, when: win.when, target_version: win.target_version, note: win.note, ...body }); await refresh(); }
    catch (e) { toast("bad", e.message); }
  }
  async function restart() {
    if (!confirm('Start the workflow of "' + name + '" again from now? Work done so far no longer counts, and skipped steps are cleared. The saved files are not touched.')) return;
    try { await api("/api/windows/restart", { name }); await refresh(); } catch (e) { toast("bad", e.message); }
  }
  function editDetails() {
    const newName = h("input", { type: "text", value: name, maxlength: "60", "aria-label": "Window name" });
    const when = h("input", { type: "text", value: win.when || "", placeholder: "Sat 5 Dec, 22:00 to 02:00", maxlength: "60" });
    const target = h("input", { type: "text", value: win.target_version || "", placeholder: "11.1.4-h7 (optional)", maxlength: "40" });
    const note = h("textarea", { rows: "3", maxlength: "300", placeholder: "Anything the team should know" }, win.note || "");
    const field = (label, el) => h("label", { class: "field" }, h("span", null, label), el);
    const close = openDrawer("Details of " + name, field("Name", newName), field("When", when), field("Version you are upgrading to", target), field("Note", note),
      h("p", { class: "muted small" }, "The version is used by the readiness checks, and the upgrade step is done when a device runs it."),
      h("button", { class: "btn primary", onclick: async () => {
        const to = newName.value.trim();
        if (to && to !== name) {
          try { await api("/api/windows/rename", { name, new_name: to }); } catch (e) { toast("bad", e.message); return; }
          close(); delete WINDOW_SEL[name];
          try { await api("/api/windows", { name: to, devices: win.devices, when: when.value.trim(), target_version: target.value.trim(), note: note.value.trim() }); } catch (e) { toast("bad", e.message); }
          location.hash = "#/window/" + encodeURIComponent(to); toast("ok", "Renamed to " + to); return;
        }
        close(); save({ when: when.value.trim(), target_version: target.value.trim(), note: note.value.trim() }); } }, icon("check"), "Save"));
  }
  function addDevices() {
    const have = new Set(win.devices || []), chosenNew = new Set();
    api("/api/fleet?max_age=" + UPGRADE.age).then((fleet) => {
      const list = h("div", { class: "pick-list" }, fleet.rows.filter((r) => !have.has(r.host)).map((r) => {
        const box = h("input", { type: "checkbox", onchange: () => { if (box.checked) chosenNew.add(r.host); else chosenNew.delete(r.host); } });
        return h("label", { class: "pick", "data-text": [r.host, r.name, r.serial, r.model, r.groups.join(" ")].join(" ").toLowerCase() }, box,
          h("div", { class: "pick-main" }, h("div", { class: "pick-title" }, h("span", { class: "mono" }, r.host), r.name ? "  " + r.name : ""), h("div", { class: "pick-sub" }, [r.kind === "panorama" ? "Panorama" : "Firewall", r.model, r.groups.join(", ")].filter(Boolean).join(" · "))));
      }));
      const close = openDrawer("Add devices to " + name, searchBox("Search", (qq) => { for (const l of list.children) l.style.display = !qq || l.dataset.text.includes(qq) ? "" : "none"; }),
        list.children.length ? list : h("p", { class: "muted" }, "Every device is already in this window."),
        h("button", { class: "btn primary", style: { marginTop: "12px" }, onclick: () => { close(); if (chosenNew.size) save({ devices: [...win.devices, ...chosenNew] }); } }, icon("plus"), "Add"));
    }).catch((e) => toast("bad", e.message));
  }
  async function remove() {
    if (!confirm('Delete the window "' + name + '"? The devices and their results are not touched.')) return;
    try { await api("/api/windows/delete", { name }); delete WINDOW_SEL[name]; location.hash = "#/windows"; } catch (e) { toast("bad", e.message); }
  }

  async function setStatus(next) {
    const words = { complete: "complete: its devices start a fresh workflow on their own pages", disabled: "deactive: its devices start a fresh workflow on their own pages", active: "active again" };
    if (next !== "active" && !confirm('Mark "' + name + '" as ' + words[next] + "? The window and its results stay here, and you can reactivate it.")) return;
    try { await api("/api/windows/status", { name, status: next }); await refresh(); toast("ok", "The window is " + WINDOW_STATUS[next][1].toLowerCase()); } catch (e) { toast("bad", e.message); }
  }
  function drawHead() {
    const status = win.status || "active";
    setChildren(head, h("div", { class: "page-head" }, h("div", { class: "grow" }, h("div", { class: "eyebrow" }, h("a", { href: "#/windows" }, "Maintenance windows")), h("h1", null, name),
      h("p", { class: "row" }, badge(...WINDOW_STATUS[win.status || "active"]), badge("ok", "Workflow started " + fmtWhen(data.started), "clock"), ...(win.when ? [badge("", win.when, "calendar")] : []), ...(win.target_version ? [badge("info", "To " + win.target_version)] : []), win.note ? h("span", { class: "muted" }, win.note) : null,
        null)),
      h("div", { class: "row" }, h("button", { class: "btn small", onclick: editDetails }, icon("edit"), "Details"), h("button", { class: "btn small", onclick: addDevices }, icon("plus"), "Add devices"),
        h("button", { class: "btn small ghost", onclick: remove }, icon("trash"), "Delete"))),
      h("section", { class: "card status-bar" }, h("div", { class: "row" }, h("div", { class: "grow" }, h("strong", null, "Status of this window"),
        h("div", { class: "small muted" }, status === "active" ? "Active: the pages of its devices follow this window's workflow. Mark it complete when the upgrade is done, or disable it to put it aside."
          : "This window is " + WINDOW_STATUS[status][1].toLowerCase() + ". Its devices follow their own workflow on their device pages, which started fresh when it was closed. Reactivate it to work on it again.")),
        h("div", { class: "chips", role: "group", "aria-label": "Status of the window" }, ["active", "complete", "disabled"].map((s) =>
          h("button", { class: "chip-btn" + (status === s ? " active" : ""), "aria-pressed": String(status === s), onclick: () => { if (status !== s) setStatus(s); } }, WINDOW_STATUS[s][1]))))));
  }

  /* one block per step of the path: what it is, how far along, and what to do for the devices that still need it */
  function drawPath() {
    const list = live();
    const scope = ticked().length ? ticked() : list;
    const which = ticked().length ? "the " + ticked().length + " ticked" : "";
    const blocks = steps.map((step, i) => {
      const c = { done: 0, warning: 0, attention: 0, skipped: 0, accepted: 0, todo: 0, na: 0 };
      list.forEach((r) => c[r.path[i].state]++);
      const applicable = list.length - c.na;
      const finished = c.done + c.warning + c.accepted;
      const remaining = scope.filter((r) => r.path[i].state === "todo" || r.path[i].state === "attention");
      const skippable = scope.filter((r) => r.path[i].state === "todo" || r.path[i].state === "attention");
      const skipped = scope.filter((r) => r.path[i].state === "skipped");
      const allDone = applicable > 0 && finished + c.skipped === applicable;
      const kind = !applicable ? "na" : c.attention ? "attention" : allDone ? (c.warning ? "warning" : "done") : "todo";
      const current = !allDone && applicable > 0 && steps.slice(0, i).every((s, j) => list.every((r) => doneLike(r.path[j])) );
      // what this step found, shown where the step is
      let results = null;
      if (step.id === "readiness" && rows.some((r) => r.readiness_checks)) {
        results = h("details", { class: "step-results", open: true }, h("summary", { class: "small" }, "Results of the readiness checks (click a row for the details)"),
          readinessGrid(readinessGridOf(list, order), { embedded: true, windowName: name,
            onAccept: (host, note) => mark("readiness", [{ host }], "accepted", note), onUndo: (host) => mark("readiness", [{ host }], null) }));
      } else if (step.id === "compare" && rows.some((r) => r.post_upgrade)) {
        results = h("details", { class: "step-results", open: true }, h("summary", { class: "small" }, "Post-upgrade comparison (click a row for the details)"),
          postGridOf(list, (r) => openPostDrawer(r, name)));
      } else if (step.id === "capacity" && rows.some((r) => r.capacity_brief)) {
        results = h("details", { class: "step-results", open: true }, h("summary", { class: "small" }, "Capacity of the devices"), capacityGridOf(list));
      }
      const noted = list.filter((r) => r.path[i].state === "accepted");
      const detail = h("details", { class: "step-devices" }, h("summary", { class: "small" }, "Devices" + (noted.length ? " · " + noted.length + " accepted" : "")),
        noted.length ? h("ul", { class: "plain small accepted-list" }, noted.map((r) => h("li", null, devLink(r.host, r.name || r.host), " accepted", r.path[i].note ? ": " + r.path[i].note : "", r.path[i].when ? h("span", { class: "muted" }, " · " + fmtWhen(r.path[i].when)) : null,
          h("button", { class: "btn small ghost", style: { marginLeft: "8px" }, onclick: () => mark(step.id, [r], null) }, "Undo")))) : null,
        h("div", { class: "chips" }, list.map((r) => { const st = r.path[i]; return h("a", { class: "chip-link devlink step-chip s-" + st.state, href: "#/device/" + encodeURIComponent(r.host), title: st.label + ": " + st.detail }, r.name || r.host); })));
      const buttons = [];
      if (step.manual) {
        if (remaining.length) buttons.push(h("button", { class: "btn small" + (current ? " primary" : ""), onclick: () => mark(step.id, remaining, "done") }, icon("check"), "Confirm upgraded: " + remaining.length));
      } else {
        // what is still to do, and also everything again: done, accepted or skipped devices can be run once more
        const every = scope.filter((r) => RUN_ON[step.action].includes(r.kind) && r.path[i].state !== "na");
        const todo = remaining.filter((r) => RUN_ON[step.action].includes(r.kind));
        const ticks = which ? " ticked" : "";  // the buttons act on the ticked devices when there are any
        if (todo.length) buttons.push(h("button", { class: "btn small" + (current ? " primary" : ""), onclick: () => run(step.action, todo) }, icon("play"),
          "Run for " + todo.length + (every.length > todo.length ? " still to do" : "") + ticks));
        const open = every.filter((r) => ["attention", "warning"].includes(r.path[i].state));
        const found = step.id === "compare" ? "differences" : "findings";
        if (every.length > todo.length) {
          if (open.length && open.length < every.length) buttons.push(actionMenu("Re-run" + ticks, "refresh", [
            ["With " + found + ": " + open.length, "Only the devices where something was found", () => run(step.action, open)],
            ["Everything: " + every.length, "Every device again, also those that were fine", () => run(step.action, every)]]));
          else buttons.push(h("button", { class: "btn small ghost", onclick: () => run(step.action, every) }, icon("refresh"), "Re-run for " + every.length + ticks));
        }
      }
      if (["readiness", "compare"].includes(step.id)) {
        const open = scope.filter((r) => ["attention", "warning"].includes(r.path[i].state));
        const accepted = scope.filter((r) => r.path[i].state === "accepted");
        if (open.length) buttons.push(h("button", { class: "btn small ghost", title: "Accept what was found, so the step no longer shows as pending", onclick: () => askNote("Accept for " + plural(open.length, "device"), "The findings are accepted as they are, so the step stops showing as pending. A newer run has to be looked at again.", (note) => mark(step.id, open, "accepted", note)) }, icon("check"), "Accept for " + open.length));
        if (accepted.length) buttons.push(h("button", { class: "btn small ghost", onclick: () => mark(step.id, accepted, null) }, "Undo accept (" + accepted.length + ")"));
      }
      if (skippable.length && !step.manual) buttons.push(h("button", { class: "btn small ghost", onclick: () => mark(step.id, skippable, "skipped") }, "Skip for " + skippable.length));
      if (skipped.length) buttons.push(h("button", { class: "btn small ghost", onclick: () => mark(step.id, skipped, null) }, "Undo skip (" + skipped.length + ")"));
      // every device has its own capacity report, opened from its row; the readiness report can be taken away as a spreadsheet or a PDF
      if (step.id === "capacity" && (data.reports || []).length === 1) buttons.push(h("a", { class: "btn small", href: data.reports[0].url, target: "_blank", rel: "noopener" }, icon("file-text"), "Open the capacity report"));
      if (step.id === "readiness" && rows.some((r) => r.readiness_checks)) buttons.push(exportMenu([["CSV", "/api/export/readiness?window=" + encodeURIComponent(name) + "&format=csv", "Every device, with the advice, for a spreadsheet"], ["PDF", "/api/export/readiness?window=" + encodeURIComponent(name) + "&format=pdf", "Every device, with the advice, to hand over"]]));
      if (step.id === "capacity" && rows.some((r) => r.capacity_brief)) buttons.push(exportMenu([["PDF", "/api/export/capacity?window=" + encodeURIComponent(name) + "&format=pdf", "One document with every device"], ["HTML", "/api/export/capacity?window=" + encodeURIComponent(name) + "&format=html", "The report page of each device, in one zip"]]));
      const counts = [finished ? finished + " done" + (c.accepted ? " (" + c.accepted + " accepted)" : "") : null, c.attention ? c.attention + " need attention" : null, c.skipped ? c.skipped + " skipped" : null,
        applicable - finished - c.skipped - c.attention ? (applicable - finished - c.skipped - c.attention) + " to do" : null, c.na ? c.na + " not applicable" : null].filter(Boolean).join(" · ");
      return h("div", { class: "path-step s-" + kind + (current ? " cur" : ""), id: "step-" + step.id },
        h("div", { class: "path-n" }, String(i + 1), stepMark(kind)),
        h("div", { class: "path-main" }, h("div", { class: "row" }, h("strong", { class: "grow" }, step.label), h("span", { class: "small muted" }, counts), ...buttons),
          h("div", { class: "small muted" }, step.short),
          applicable ? h("div", { class: "bar", style: { marginTop: "8px" } }, h("span", { style: { width: Math.round(((finished + c.skipped) / applicable) * 100) + "%" } })) : null,
          results, detail));
    });
    setChildren(pathHolder, h("div", { class: "card-head" }, h("div", { class: "grow" }, h("h2", null, "Upgrade workflow"),
      h("p", null, "Counted from when this workflow started, " + fmtWhen(data.started) + ": earlier work does not count. Tick devices in the table to act on just those.")),
      h("div", { class: "row" }, h("button", { class: "btn small primary", onclick: () => run("window_steps", scope), title: "Run steps 1 to 6 one after the other for " + (which || "all the devices") }, icon("play"), "Run steps 1–6" + (which ? " for " + which : "")),
        h("button", { class: "btn small ghost", onclick: restart, title: "Start counting from now" }, icon("refresh"), "Restart the workflow"))),
      h("div", { class: "path" }, blocks));
  }

  function drawTable() {
    const list = shown();
    const all = h("input", { type: "checkbox", "aria-label": "Tick everything shown", checked: list.length && list.every((r) => sel.has(r.host)),
      onchange: () => { list.forEach((r) => (all.checked ? sel.add(r.host) : sel.delete(r.host))); drawPath(); drawTable(); } });
    const toggle = (r, on) => (on ? sel.add(r.host) : sel.delete(r.host));  // each device on its own, HA peers too
    const next = (r) => {
      const st = r.path_next;
      if (!st) return h("span", { class: "small muted" }, r.path.every((s) => s.id === "compare" ? doneLike(s) : doneLike(s)) ? "Complete" : "-");
      if (st.manual) return h("button", { class: "btn small", onclick: () => mark("upgrade", [r], "done") }, icon("check"), "Confirm upgraded");
      return h("button", { class: "btn small", onclick: () => run(st.action, [r]) }, icon("play"), st.label);
    };
    const cols = [{ label: all, w: "40px", render: (r) => h("input", { type: "checkbox", "aria-label": "Tick " + r.host, checked: sel.has(r.host), onchange: (e) => { toggle(r, e.target.checked); drawPath(); drawTable(); } }) },
      { label: "Device", render: deviceName, w: "170px" },
      { label: "Model", render: (r) => r.model, w: "80px", cls: "nowrap" },
      { label: "PAN-OS", render: (r) => r.sw_version ? h("span", { class: "mono" }, r.sw_version) : null, w: "100px", cls: "nowrap" },
      { label: "HA", render: (r) => r.kind === "panorama" && !(r.facts && r.facts.ha && r.facts.ha.enabled) ? badge("", "Panorama") : haCell(r.facts), w: "105px" },
      { label: "Upgrade workflow", render: (r) => r.missing ? h("span", { class: "faint small" }, "Not in the inventory") : h("div", null, pathDots(r.path, (st) => scrollToEl(document.getElementById("step-" + st.id), true)), r.path_next ? h("div", { class: "small muted", style: { marginTop: "4px" } }, "Next: " + r.path_next.label + " · " + r.path_next.detail) : null) },
      { label: "Next step", w: "215px", cls: "nowrap", render: (r) => r.missing ? null : next(r) },
      { label: "", w: "48px", render: (r) => h("button", { class: "btn small ghost icon-btn", title: "Take it out of this window", "aria-label": "Remove " + r.host, onclick: () => save({ devices: win.devices.filter((x) => x !== r.host) }) }, icon("x")) }];
    setDev(h("div", { class: "card-head" }, h("div", { class: "grow" }, h("h2", null, "Devices"),
      h("p", null, (list.length === rows.length ? plural(rows.length, "device") : list.length + " of " + plural(rows.length, "device")) + (sel.size ? ", " + rows.filter((r) => sel.has(r.host)).length + " ticked" : "") + ".")),
      ),
      list.length ? table(cols, list, { fluid: true, rowProps: (r) => ({ class: sel.has(r.host) ? "picked" : "" }) }) : rows.length ? h("p", { class: "muted" }, "No device of this window matches.") : emptyState("layers", "No devices in this window", "Add devices to it.", h("button", { class: "btn primary", onclick: addDevices }, icon("plus"), "Add devices")));
  }
  function drawStats() {
    const list = live();
    const upgraded = list.filter((r) => r.path.find((s) => s.id === "upgrade").state === "done").length;
    const verified = list.filter((r) => ["done", "na"].includes(r.path.find((s) => s.id === "compare").state) && r.path.find((s) => s.id === "upgrade").state === "done").length;
    setChildren(stats, h("div", { class: "grid stats", style: { margin: "16px 0" } }, stat(list.length, "Devices"), stat(list.filter((r) => r.path_ready).length, "Ready for the upgrade"),
      stat(list.filter((r) => r.readiness && r.readiness.blockers && !readinessAccepted(r)).length, "With blockers"), stat(list.filter((r) => r.readiness && r.readiness.warnings && !readinessAccepted(r)).length, "With warnings"),
      stat(upgraded, "Upgraded"), stat(verified, "Verified after")));
  }
  function drawAll() {
    drawHead();
    if (!filterBar.firstChild) drawFilters();
    drawStats(); drawPath();
    setChildren(blockers, blockersCard(live().filter((r) => !readinessAccepted(r))));
    drawTable();
  }
  async function refresh() { try { await load(); drawAll(); } catch (e) { toast("bad", e.message); } }
  try { await load(); } catch (e) { root.append(errorCard(e), h("a", { class: "btn", href: "#/windows" }, "Back to the windows")); return; }
  root.append(head, stats, tableHolder, slot, pathHolder, blockers);
  drawAll();
  runner.restore();
  return () => { clearTimeout(progressTimer); progressTimer = null; runner.dispose(); };
}

/* ====================================================================================================
 * Results and files
 * ==================================================================================================== */

/* Readiness at a glance: a row per device, a column per check. HA peers sit together in one tinted tile. */
const VERDICT = { ready: ["ok", "Ready", "check"], review: ["warn", "Review", "alert"], not_ready: ["bad", "Not ready", "x"] };
const MARK = { SUCCESS: "✓", FAIL: "✕", ERROR: "!", SKIPPED: "–", WARNING: "!" };
function readinessGrid(grid, opts = {}) {
  const byHost = Object.fromEntries(grid.devices.map((d) => [d.device, d]));
  const colours = new Map(), placed = new Set(), ordered = [];
  for (const d of grid.devices) {
    if (placed.has(d.device)) continue;
    const peer = d.peer && byHost[d.peer] && byHost[d.peer].peer === d.device ? byHost[d.peer] : null;
    if (peer && !placed.has(peer.device)) {
      const key = [d.device, peer.device].sort().join("|");
      colours.set(key, PAIR_COLORS[colours.size % PAIR_COLORS.length]);
      const pair = [d, peer].sort((a, b) => (b.role === "passive") - (a.role === "passive"));  // the passive one is listed first
      pair.forEach((x, i) => { x._tile = i === 0 ? "top" : "bottom"; x._colour = colours.get(key); placed.add(x.device); ordered.push(x); });
    } else { d._tile = null; placed.add(d.device); ordered.push(d); }
  }
  const show = (d) => {
    const rows = grid.checks.filter((c) => d.checks[c.name]).map((c) => ({ ...c, ...d.checks[c.name] }))
      .sort((a, b) => (["FAIL", "ERROR", "WARNING"].includes(a.status) ? 0 : 1) - (["FAIL", "ERROR", "WARNING"].includes(b.status) ? 0 : 1) || a.priority - b.priority);
    const close = openDrawer((d.name ? d.name + " (" + d.device + ")" : d.device),
      h("div", { class: "row", style: { marginBottom: "14px" } }, badge(...VERDICT[d.verdict]), h("span", { class: "muted" }, "Checked " + fmtWhen(d.timestamp)),
        h("span", { class: "grow" }),
        ...[["csv", "CSV"], ["pdf", "PDF"]].map(([fmt, label]) => h("a", { class: "btn small", href: "/api/export/readiness?device=" + encodeURIComponent(d.device) + (opts.windowName ? "&window=" + encodeURIComponent(opts.windowName) : "") + "&format=" + fmt, download: "" }, icon("download"), label)),
        h("a", { class: "btn small", href: "#/device/" + encodeURIComponent(d.device) }, icon("layers"), "Open the device page")),
      d.accepted ? h("div", { style: { marginBottom: "14px" } }, alertBox("info", h("div", { class: "row" }, h("div", { class: "grow" }, h("strong", null, "Accepted"), d.accepted.note ? ": " + d.accepted.note : "", d.accepted.when ? h("span", { class: "muted" }, " · " + fmtWhen(d.accepted.when)) : null),
        opts.onUndo ? h("button", { class: "btn small ghost", onclick: () => { close(); opts.onUndo(d.device); } }, "Undo accept") : null)))
        : opts.onAccept && d.verdict !== "ready" ? h("div", { class: "row", style: { marginBottom: "14px" } }, h("button", { class: "btn small", onclick: () => { close(); askNote("Accept the findings of " + (d.name || d.device), "The findings are accepted as they are, so the step stops showing as pending for this device. A newer run has to be looked at again.", (note) => opts.onAccept(d.device, note)); } }, icon("check"), "Accept these findings")) : null,
      table([
        { label: "Priority", w: "80px", render: (r) => priorityTag(r.priority || 2) },
        { label: "Check", render: (r) => h("div", null, r.label, h("span", { class: "sub" }, r.category)) },
        { label: "Result", render: (r) => h("span", { class: "rg-status s-" + r.status }, MARK[r.status] + " " + r.status.toLowerCase()) },
        { label: "Why", render: (r) => r.reason ? linkify(r.reason) : null },
        { label: "What to do", render: (r) => r.remediation ? linkify(r.remediation) : null },
      ], rows));
  };
  const head = h("tr", null, h("th", { class: "rg-dev" }, "Device"), h("th", null, "Verdict"), grid.checks.map((c) => h("th", { class: "rg-col", title: "P" + (c.priority || 2) + " · " + c.label + " · " + c.category }, h("span", null, "P" + (c.priority || 2) + " " + c.label))), h("th", null, ""));
  const body = ordered.map((d) => (h("tr", { class: "rg-row", onclick: () => show(d), title: "Open the details",
    "data-pair": d._tile || null, style: d._colour ? { "--pair": d._colour, "--pair-tint": tint(d._colour, 0.1) } : null },
    h("td", { class: "rg-dev" }, h("div", null, devLink(d.device, d.device, "mono")), d.name ? h("div", { class: "small muted" }, d.name) : null),
    h("td", null, badge(...VERDICT[d.verdict]), d.accepted ? h("div", { style: { marginTop: "4px" } }, badge("info", "Accepted", "check")) : null, d.accepted && d.accepted.note ? h("div", { class: "small", style: { marginTop: "4px", maxWidth: "220px" }, title: d.accepted.note }, d.accepted.note) : null, h("div", { class: "small muted", style: { marginTop: "4px" } }, d.counts.SUCCESS + " ok" + (d.counts.FAIL + d.counts.ERROR ? " · " + (d.counts.FAIL + d.counts.ERROR) + " to fix" : "") + (d.counts.SKIPPED ? " · " + d.counts.SKIPPED + " skipped" : ""))),
    grid.checks.map((c) => { const r = d.checks[c.name]; return h("td", { class: "rg-cell" }, r ? h("span", { class: "rg-mark s-" + r.status, title: c.label + ": " + r.status.toLowerCase() + (r.reason ? " - " + r.reason : "") }, MARK[r.status]) : h("span", { class: "faint" }, "")); }),
    h("td", { class: "nowrap" }, h("button", { class: "btn small", onclick: (e) => { e.stopPropagation(); show(d); } }, "Details")))));
  const wrap = h("div", { class: "table-wrap" }, h("table", { class: "rg" }, h("thead", null, head), h("tbody", null, body)));
  if (opts.embedded) return wrap;  // inside another page: just the grid, which has its own heading there
  const ready = grid.devices.filter((d) => d.verdict === "ready").length;
  return h("section", { class: "card", style: { marginBottom: "16px" } },
    h("div", { class: "card-head" }, h("div", { class: "grow" }, h("h2", null, "Readiness"),
      h("p", null, ready + " of " + grid.devices.length + " ready. The latest run of each device. Click a row for the reasons.")),
      h("a", { class: "btn small", href: "#/run/readiness" }, icon("list-check"), "Run again")),
    wrap);
}

async function ResultsPage(root, _match, params = {}) {
  const only = params.devices ? new Set(params.devices.split(",").filter(Boolean)) : null;  // the devices of one run
  const data = await api("/api/results");
  if (only) data.rows = data.rows.filter((r) => only.has(r.device));
  root.append(h("div", { class: "page-head" }, h("div", { class: "grow" }, h("div", { class: "eyebrow" }, "Review"), h("h1", null, "Results"),
    h("p", null, "The saved readiness, post-upgrade comparison and capacity reports. Open one to see every check and why it passed or failed, or remove it."))));
  if (!data.rows.length) {
    root.append(h("div", { class: "card" }, emptyState("bar-chart", "No results yet", "Run readiness checks or a capacity report and they show up here.",
      h("a", { class: "btn primary", href: "#/run/readiness" }, icon("list-check"), "Run readiness checks"))));
    return;
  }
  if (only) root.append(h("div", { class: "alert info", style: { marginBottom: "16px" } }, icon("list-check"),
    h("div", { class: "alert-body row" }, h("div", { class: "grow" }, "Showing the " + plural(only.size, "device") + " of that run."), h("a", { class: "btn small", href: "#/results" }, "Show every device"))));
  const failing = data.rows.filter((r) => r.failed_checks_count > 0).length;
  root.append(h("div", { class: "grid stats", style: { marginBottom: "16px" } }, stat(data.rows.length, "Reports"), stat(data.rows.length - failing, "All checks passing"), stat(failing, "With failures")));
  const kind = { readiness: "info", "post-upgrade": "warn", capacity: "ok" };
  const REPORT_LABEL = { readiness: "Readiness", "post-upgrade": "Post-upgrade comparison", capacity: "Capacity" };
  const typeLabel = (r) => REPORT_LABEL[r.report_type] || r.report_type;
  const show = async (r) => {
    if (r.report_type === "post-upgrade") {  // the numbers, as on the device page, not just pass and fail
      try {
        const post = await api("/api/results/post-upgrade?device=" + encodeURIComponent(r.device) + "&timestamp=" + encodeURIComponent(r.timestamp));
        return openPostDrawer({ host: r.device, name: r.name || "", post_upgrade: post, full: true, when: r.timestamp }, null);
      } catch (e) { toast("bad", e.message); return; }
    }
    try {
      const detail = await api("/api/results/detail?device=" + encodeURIComponent(r.device) + "&type=" + encodeURIComponent(r.report_type) + "&timestamp=" + encodeURIComponent(r.timestamp));
      const cell = (v) => v === true ? badge("ok", "Pass", "check") : v === false ? badge("bad", "Fail", "x") : v === null || v === "" ? h("span", { class: "faint" }, "-") : String(v);
      const statusAt = detail.columns.indexOf("check_status");
      // the "passed" column follows the status: a skipped check is skipped, a warning is a warning, whatever the yes/no behind it
      const passed = (row, i) => {
        const status = statusAt >= 0 ? row[statusAt] : "";
        return status === "SKIPPED" ? badge("", "Skipped") : status === "WARNING" ? badge("warn", "Warning", "alert") : status === "ERROR" ? badge("warn", "Could not check", "alert") : cell(row[i]);
      };
      const head = h("div", { class: "row", style: { marginBottom: "14px" } }, badge(kind[r.report_type], typeLabel(r)), h("span", { class: "muted" }, fmtWhen(r.timestamp)));
      if (detail.readiness) {  // the same view as in the workflow: each check with its priority, result, why and what to do
        const links = () => [["csv", "CSV"], ["pdf", "PDF"]].map(([fmt, label]) => h("a", { class: "btn small", href: "/api/export/readiness?device=" + encodeURIComponent(r.device) + "&format=" + fmt, download: "" }, icon("download"), label));
        return openDrawer(r.device + " · " + typeLabel(r), h("div", null, head, readinessChecksView(detail.readiness.summary, detail.readiness.checks, links)));
      }
      openDrawer(r.device + " · " + typeLabel(r), detail.capacity ? h("div", null, head, capacityBody(detail.capacity)) : head,
        detail.capacity ? null : table(detail.columns.map((c, i) => ({ label: c.replace(/_/g, " "), render: (row) => c === "passed" ? passed(row, i) : cell(row[i]) })), detail.rows));
    } catch (e) { toast("bad", e.message); }
  };
  const holder = h("div", { class: "card" });
  const picked = new Set();
  let only_kind = "", query = "";
  const visible = () => data.rows.filter((r) => (!only_kind || r.report_type === only_kind) && (!query || (r.device + " " + (r.name || "")).toLowerCase().includes(query)));
  const removeRows = async (rows) => {
    const hidden = rows.filter((r) => !visible().includes(r)).length;
    const what = rows.length === 1 ? "this " + typeLabel(rows[0]).toLowerCase() + " report of " + rows[0].device + " from " + fmtWhen(rows[0].timestamp)
      : "these " + rows.length + " reports" + (hidden ? " (" + hidden + " of them are not shown by the current filter)" : "");
    if (!confirm("Remove " + what + "? The saved backups and snapshots are not touched.")) return;
    try {
      await api("/api/results/delete", { items: rows.map((r) => ({ device: r.device, type: r.report_type, timestamp: r.timestamp })) });
      data.rows = data.rows.filter((x) => !rows.includes(x)); rows.forEach((r) => picked.delete(r)); draw(); toast("ok", rows.length === 1 ? "Report removed" : rows.length + " reports removed");
    } catch (e) { toast("bad", e.message); }
  };
  const searchEl = searchBox("Search by address or hostname", (q) => { query = q; draw(); }, "");
  const searchInput = searchEl.querySelector("input");
  const draw = () => {
    const typing = document.activeElement === searchInput;
    paint();
    if (typing) { searchInput.focus(); const n = searchInput.value.length; searchInput.setSelectionRange(n, n); }
  };
  const paint = () => setChildren(holder, data.rows.length ? h("div", null, h("div", { class: "row results-bar", style: { padding: "4px 4px 12px" } },
    h("div", { class: "grow", style: { minWidth: "220px", maxWidth: "340px" } }, searchEl),
    h("label", { class: "field-inline" }, h("span", { class: "small muted" }, "Show"),
      h("select", { "aria-label": "Kind of report", onchange: (e) => { only_kind = e.target.value; draw(); } },
        [["", "All reports"], ["readiness", "Readiness"], ["post-upgrade", "Post-upgrade comparisons"], ["capacity", "Capacity"]].map(([v, l]) => h("option", { value: v, selected: v === only_kind }, l + (v ? " (" + data.rows.filter((r) => r.report_type === v).length + ")" : " (" + data.rows.length + ")"))))),
    h("label", { class: "row", style: { gap: "8px" } }, (() => { const all = h("input", { type: "checkbox", checked: visible().length > 0 && visible().every((r) => picked.has(r)), onchange: () => { if (all.checked) visible().forEach((r) => picked.add(r)); else visible().forEach((r) => picked.delete(r)); draw(); } }); all.indeterminate = visible().some((r) => picked.has(r)) && !visible().every((r) => picked.has(r)); return all; })(), h("span", { class: "small" }, "Select all shown")),
    h("span", { class: "grow small muted" }, picked.size ? picked.size + " selected" + (picked.size - visible().filter((r) => picked.has(r)).length ? " (" + (picked.size - visible().filter((r) => picked.has(r)).length) + " not shown by the filter)" : "") : "",
      picked.size ? h("button", { class: "btn small ghost", style: { marginLeft: "8px" }, onclick: () => { picked.clear(); draw(); } }, "Clear selection") : null),
    picked.size ? h("button", { class: "btn small", onclick: () => removeRows([...picked]) }, icon("trash"), "Remove selected (" + picked.size + ")") : null),
  table([
    { label: "", w: "36px", render: (r) => h("input", { type: "checkbox", checked: picked.has(r), "aria-label": "Select this report", onchange: (e) => { if (e.target.checked) picked.add(r); else picked.delete(r); draw(); } }) },
    { label: "Device", render: (r) => h("div", null, devLink(r.device, r.device, "mono"), r.name ? h("div", { class: "small muted" }, r.name) : null) },
    { label: "Type", render: (r) => badge(kind[r.report_type], typeLabel(r)) },
    { label: "Passed", cls: "num", render: (r) => String(r.passed_checks_count) },
    { label: "Failed", cls: "num", render: (r) => r.failed_checks_count ? badge("bad", String(r.failed_checks_count)) : "0" },
    { label: "When", render: (r) => r.made ? h("div", null, fmtWhen(r.made), h("span", { class: "sub" }, "data from " + fmtWhen(r.timestamp))) : fmtWhen(r.timestamp) },
    { label: "", cls: "nowrap", render: (r) => h("div", { class: "row" },
      r.report_type === "capacity" && r.report_url ? h("a", { class: "btn small", href: r.report_url, target: "_blank", rel: "noopener", title: "Open the capacity report" }, icon("file-text"), "Open the report")
        : h("button", { class: "btn small", onclick: () => show(r) }, "Details"),
      h("button", { class: "btn small ghost", title: "Remove this report", onclick: () => removeRows([r]) }, icon("trash"), "Remove")) },
  ], visible())) : emptyState("bar-chart", "No reports left", "Run readiness checks or a capacity report and they show up here."));
  draw();
  root.append(holder);
}


/* ---- importing devices from a CSV file ------------------------------------------------------------------------- */

const IMPORT_KIND = { firewall: { one: "firewall", many: "firewalls", title: "Firewalls" }, panorama: { one: "Panorama", many: "Panoramas", title: "Panoramas" } };
const IMPORT_STATUS = { new: ["ok", "New", "plus"], exists: ["info", "Already there", "check"], duplicate: ["", "Listed twice", "x"], invalid: ["bad", "Left out", "alert"] };

async function ImportPage(root) {
  const inv = await loadInventory();
  const I = { issueEls: {}, text: "", fileName: "", size: 0, view: null, error: "", choices: {}, filter: "all", q: "", shown: 100, done: null, busy: false };
  const holder = h("div", { class: "stack" });
  root.append(h("div", { class: "page-head" }, h("div", { class: "grow" }, h("div", { class: "eyebrow" }, h("a", { href: "#/inventory" }, "Inventory"), " / Import"), h("h1", null, "Import devices"),
    h("p", null, "Bring many Panoramas and firewalls into the inventory at once from a CSV file. Nothing changes until you press Import, and the current inventory file is saved as a .bak first."))), holder);
  if (inv.error) { holder.append(alertBox("bad", h("strong", null, "The inventory file can't be used. "), inv.error)); return; }
  if (!inv.path) { holder.append(alertBox("warn", "Choose an inventory file first on the ", h("a", { href: "#/inventory" }, "Inventory page"), ".")); return; }

  const today = new Date().toISOString().slice(0, 10);
  const defaults = (kind) => ({ destination: "new", batch: "imported-" + IMPORT_KIND[kind].many + "-" + today, existingBatch: "", logins: "file", user: "", password: "", env: "", useEnv: false, existing: "update" });

  async function load(file) {
    I.error = ""; I.view = null; I.done = null;
    if (!file) return;
    if (file.size > 900000) { I.error = "The file is larger than 900 KB. Import it in parts of up to about 5,000 devices."; return draw(); }
    if (/\.(xlsx?|xlsm|ods)$/i.test(file.name)) { I.error = "That is a spreadsheet workbook. In your spreadsheet choose Save As, then CSV (Comma delimited), and upload that file."; return draw(); }
    I.fileName = file.name; I.size = file.size;
    try { I.text = await file.text(); } catch (e) { I.error = "The file could not be read."; return draw(); }
    I.busy = true; draw();
    try {
      I.view = await api("/api/inventory/import/preview", { text: I.text });
      I.choices = {};
      for (const kind of ["firewall", "panorama"]) {
        const k = I.view.kinds[kind];
        if (!k.rows) continue;
        const c = defaults(kind);
        c.existingBatch = k.existing_batches[0] || "";
        if (k.file_batches.length) c.destination = "file";
        I.choices[kind] = c;
      }
      I.filter = I.view.counts.invalid || I.view.counts.duplicate ? "attention" : "all"; I.shown = 100; I.q = "";
      if (I.text.includes("�")) I.view.encoding = true;
    } catch (e) { I.error = e.message; I.view = null; }
    I.busy = false; draw();
  }

  function dropzone() {
    const input = h("input", { type: "file", accept: ".csv,.txt,text/csv,text/plain", style: { display: "none" }, onchange: () => load(input.files[0]) });
    const zone = h("div", { class: "dropzone", tabindex: "0", role: "button", "aria-label": "Choose the CSV file", onclick: () => input.click(),
      onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); input.click(); } },
      ondragover: (e) => { e.preventDefault(); zone.classList.add("over"); }, ondragleave: () => zone.classList.remove("over"),
      ondrop: (e) => { e.preventDefault(); zone.classList.remove("over"); load(e.dataTransfer.files[0]); } },
      icon("upload"), h("div", null, h("strong", null, I.fileName ? I.fileName : "Drop your CSV file here, or click to choose it"),
        h("div", { class: "small muted" }, I.fileName ? fmtBytes(I.size) + " · click to choose another file" : "A spreadsheet saved as CSV, up to about 5,000 devices")), input);
    return zone;
  }

  const loginText = (r) => !(r.user || r.has_password || r.password_env) ? h("span", { class: "faint" }, "none")
    : h("span", { class: "small" }, [r.user || "(no user)", r.has_password ? "password" : "", r.password_env ? "from $" + r.password_env : ""].filter(Boolean).join(" · "));

  function reviewCard() {
    const v = I.view, c = v.counts;
    const matches = (r) => (I.filter === "all" || (I.filter === "attention" ? ["invalid", "duplicate"].includes(r.status) : r.status === I.filter))
      && (!I.q || (r.host + " " + r.name + " " + r.serial + " " + r.batch).toLowerCase().includes(I.q));
    const list = v.rows.filter(matches);
    const chip = (id, label, n) => h("button", { class: "chip-btn" + (I.filter === id ? " active" : ""), onclick: () => { I.filter = id; I.shown = 100; draw(); } }, label, h("span", { class: "n" }, String(n)));
    const body = h("div");
    const paint = () => {
    const list = v.rows.filter(matches);
    setChildren(body, list.length ? table([
      { label: "Row", w: "56px", cls: "num", render: (r) => String(r.line) },
      { label: "Type", w: "100px", render: (r) => badge("", IMPORT_KIND[r.kind].one) },
      { label: "Address", render: (r) => h("span", { class: "mono" }, r.host || "-") },
      { label: "Name", render: (r) => r.name },
      { label: "Serial", render: (r) => r.serial ? h("span", { class: "mono small" }, r.serial) : null },
      { label: "Batch", render: (r) => r.batch },
      { label: "Login", render: loginText },
      { label: "Result", w: "34%", render: (r) => h("div", null, badge(IMPORT_STATUS[r.status][0], IMPORT_STATUS[r.status][1], IMPORT_STATUS[r.status][2]),
        r.status === "exists" ? h("div", { class: "small muted", style: { marginTop: "4px" } }, "Matched by " + r.where) : null,
        ...r.problems.map((m) => h("div", { class: "small", style: { marginTop: "4px", color: "var(--bad)" } }, m)),
        ...r.warnings.map((m) => h("div", { class: "small", style: { marginTop: "4px", color: "var(--warn)" } }, m))) },
    ], list.slice(0, I.shown), { fluid: true }) : h("p", { class: "muted" }, "No row matches."),
      list.length > I.shown ? h("button", { class: "btn small ghost", style: { marginTop: "10px" }, onclick: () => { I.shown += 200; paint(); } }, "Show more (" + (list.length - I.shown) + " more rows)") : null);
    };
    paint();
    const usable = c.new + c.exists;
    return h("section", { class: "card" },
      h("div", { class: "card-head" }, h("div", { class: "step-no" }, "2"), h("div", { class: "grow" }, h("h2", null, "Review the file"),
        h("p", null, plural(c.rows, "row") + " read: " + c.new + " new, " + c.exists + " already in the inventory" + (c.duplicate + c.invalid ? ", " + (c.duplicate + c.invalid) + " that will be left out" : "") + "."))),
      v.encoding ? alertBox("warn", "Some characters could not be read. Save the file as UTF-8 (in a spreadsheet: CSV UTF-8) if names look wrong.") : null,
      v.ignored_columns.length ? alertBox("info", "These columns are not used: " + v.ignored_columns.join(", ") + ".") : null,
      !usable ? alertBox("bad", "No row can be imported. Fix the file and upload it again.") : null,
      h("div", { class: "row", style: { margin: "12px 0" } }, h("div", { class: "chips" }, chip("all", "All", c.rows), chip("new", "New", c.new), chip("exists", "Already there", c.exists), chip("attention", "Left out", c.duplicate + c.invalid)),
        h("div", { class: "grow", style: { minWidth: "200px", maxWidth: "340px" } }, searchBox("Search the rows", (q) => { I.q = q; I.shown = 100; paint(); }, I.q))),
      body);
  }

  const problemsOf = (kind) => {
    const c = I.choices[kind], k = I.view.kinds[kind], out = [];
    const name = c.batch.trim();
    if (c.destination === "new") {
      if (!name) out.push("Give the new batch a name.");
      else if (k.existing_batches.includes(name) || Object.keys(I.choices).some((o) => o !== kind && I.choices[o].destination === "new" && I.choices[o].batch.trim() === name)) out.push("A batch called '" + name + "' already exists: choose another name, or add to it as an existing batch.");
      else if (/[\\/]/.test(name)) out.push("A batch name cannot contain / or \\.");
    }
    if (c.destination === "existing" && !c.existingBatch) out.push("There is no existing batch to add to.");
    if (c.logins === "same") {
      if (!c.user.trim()) out.push("Enter the username to use.");
      if (c.useEnv ? !c.env.trim() : !c.password) out.push(c.useEnv ? "Enter the name of the environment variable." : "Enter the password, or choose the environment variable.");
      if (c.useEnv && c.env.trim() && !/^[A-Za-z_][A-Za-z0-9_]*$/.test(c.env.trim())) out.push("That is not a valid environment variable name.");
    }
    return out;
  };

  function placeCard(kind, number) {
    const k = I.view.kinds[kind], c = I.choices[kind], names = IMPORT_KIND[kind];
    const radio = (group, value, label, hint, extra, disabled) => h("label", { class: "choice" + (disabled ? " off" : "") },
      h("input", { type: "radio", name: kind + "-" + group, checked: c[group] === value, disabled: !!disabled, onchange: () => { c[group] = value; draw(true); } }),
      h("div", { class: "grow" }, h("div", null, label), hint ? h("div", { class: "small muted" }, hint) : null, c[group] === value ? extra : null));
    const nameIn = h("input", { type: "text", value: c.batch, "aria-label": "New batch name", maxlength: 120, oninput: (e) => { c.batch = e.target.value; refreshSummary(); } });
    const select = h("select", { "aria-label": "Existing batch", onchange: (e) => { c.existingBatch = e.target.value; refreshSummary(); } }, k.existing_batches.map((b) => h("option", { value: b, selected: b === c.existingBatch }, b)));
    const userIn = h("input", { type: "text", value: c.user, autocomplete: "off", placeholder: "Username", "aria-label": "Username", oninput: (e) => { c.user = e.target.value; refreshSummary(); } });
    const passIn = h("input", { type: c.useEnv ? "text" : "password", value: c.useEnv ? c.env : c.password, autocomplete: "new-password", placeholder: c.useEnv ? "Environment variable, e.g. FW_PASSWORD" : "Password", "aria-label": c.useEnv ? "Environment variable" : "Password",
      oninput: (e) => { if (c.useEnv) c.env = e.target.value; else c.password = e.target.value; refreshSummary(); } });
    const envToggle = h("label", { class: "row small muted", style: { marginTop: "6px" } }, h("input", { type: "checkbox", checked: c.useEnv, onchange: (e) => { c.useEnv = e.target.checked; draw(true); } }), "Read the password from an environment variable, so it is not saved in the file");
    return h("section", { class: "card" },
      h("div", { class: "card-head" }, h("div", { class: "step-no" }, String(number)), h("div", { class: "grow" }, h("h2", null, names.title + ": " + plural(k.rows, names.one, names.many)),
        h("p", null, k.new + " new" + (k.exists ? ", " + k.exists + " already in the inventory" : "") + ". Decide how these are added; the " + (kind === "firewall" ? "Panoramas" : "firewalls") + " in the file are decided separately."))),
      h("div", { class: "label" }, "Where they go"),
      radio("destination", "new", "Create a new batch", "A new batch, named below.", h("div", { style: { marginTop: "8px", maxWidth: "380px" } }, nameIn)),
      radio("destination", "existing", "Add to an existing batch", k.existing_batches.length ? "The devices are added to a batch you already have." : "There is no batch of " + names.many + " yet.", h("div", { style: { marginTop: "8px", maxWidth: "380px" } }, select), !k.existing_batches.length),
      k.file_batches.length ? radio("destination", "file", "Use the batch column of the file", "Batches: " + k.file_batches.join(", ") + ". Batches that do not exist yet are created" + (k.without_batch ? "; " + plural(k.without_batch, "row") + " with no batch are listed directly" : "") + ".") : null,
      radio("destination", "none", "No batch", "They are listed directly in the inventory, outside any batch."),
      h("div", { class: "label", style: { marginTop: "18px" } }, "Logins"),
      radio("logins", "file", "Use the logins in the file", k.with_login ? plural(k.with_login, "row") + " in the file " + (k.with_login === 1 ? "has" : "have") + " a login. Devices without one are asked for the login when you run something." : "No row has a login, so each is asked for when you run something."),
      radio("logins", "none", "Do not save any login", "Ignore the username and password columns. Nothing secret is written to the inventory; the login is asked for when you run something."),
      radio("logins", "same", "Use one login for all of them", "Saved on the new batch, or on each device otherwise. A row with its own login in the file keeps it.",
        h("div", { style: { marginTop: "8px", maxWidth: "380px", display: "grid", gap: "8px" } }, userIn, passIn, envToggle)),
      k.exists ? h("div", null, h("div", { class: "label", style: { marginTop: "18px" } }, "The " + plural(k.exists, names.one, names.many) + " already in the inventory"),
        radio("existing", "update", "Fill in what is missing", "Adds the name, serial number and model where the inventory has none. Saved logins are never changed."),
        radio("existing", "also_add", "Fill in what is missing, and add them to the batch too", "A device can be in more than one batch.", null, c.destination === "none")) : null,
      (I.issueEls[kind] = h("div", { class: "issues" })));
  }

  const summaryBox = h("div");
  function refreshSummary() {
    const v = I.view, kinds = Object.keys(I.choices), c = v.counts;
    const problems = kinds.flatMap((k) => problemsOf(k));
    for (const k of kinds) if (I.issueEls[k]) setChildren(I.issueEls[k], ...problemsOf(k).map((m) => alertBox("warn", m)));
    const lines = kinds.map((kind) => {
      const k = v.kinds[kind], ch = I.choices[kind], names = IMPORT_KIND[kind];
      const where = ch.destination === "new" ? "a new batch '" + ch.batch.trim() + "'" : ch.destination === "existing" ? "the batch '" + ch.existingBatch + "'"
        : ch.destination === "file" ? "the batches named in the file" : "the inventory, outside any batch";
      const adds = ch.existing === "also_add" ? k.rows : k.new;
      const login = ch.logins === "none" ? "no logins saved" : ch.logins === "same" ? "one login for all" : "logins from the file";
      return h("li", null, h("strong", null, plural(adds, names.one, names.many)), " into " + where + ", " + login +
        (k.exists ? (ch.existing === "skip" ? "; the " + k.exists + " already there left as they are" : "; the " + k.exists + " already there filled in") : "") + ".");
    });
    const total = Object.entries(I.choices).reduce((n, [kind, ch]) => n + (ch.existing === "also_add" ? v.kinds[kind].rows : v.kinds[kind].new), 0);
    const updates = Object.entries(I.choices).reduce((n, [kind, ch]) => n + (ch.existing === "update" ? v.kinds[kind].exists : 0), 0);
    setChildren(summaryBox, h("section", { class: "card" },
      h("div", { class: "card-head" }, h("div", { class: "step-no" }, String(kinds.length + 2)), h("div", { class: "grow" }, h("h2", null, "Import"), h("p", null, "This is what will be written to " + baseName(inv.path) + "."))),
      h("ul", { class: "plain" }, ...lines, c.duplicate + c.invalid ? h("li", { class: "muted" }, plural(c.duplicate + c.invalid, "row") + " left out (see the review above).") : null),
      problems.length ? alertBox("warn", "Fix the choices marked above before importing.") : null,
      h("div", { class: "row", style: { marginTop: "14px" } },
        h("button", { class: "btn primary", disabled: I.busy || !!problems.length || !(total || updates), onclick: doImport }, icon("check"), I.busy ? "Importing..." : "Import" + (total ? " " + plural(total, "device") : "")),
        h("a", { class: "btn ghost", href: "#/inventory" }, "Cancel"))));
  }

  async function doImport() {
    I.busy = true; refreshSummary();
    const choices = {};
    for (const [kind, c] of Object.entries(I.choices)) {
      choices[kind] = { destination: c.destination, batch: c.destination === "existing" ? c.existingBatch : c.batch.trim(), logins: c.logins, existing: c.existing,
        user: c.user.trim(), password: c.useEnv ? "" : c.password, password_env: c.useEnv ? c.env.trim() : "" };
    }
    try {
      I.done = await api("/api/inventory/import/apply", { text: I.text, choices });
      for (const c of Object.values(I.choices)) c.password = "";
      I.text = ""; I.view = null; await loadState().catch(() => {});
    } catch (e) { toast("bad", e.message); }
    I.busy = false; draw();
  }

  function doneCard() {
    const d = I.done;
    const list = (title, items) => items.length ? h("details", { style: { marginTop: "10px" } }, h("summary", { class: "small" }, title + " (" + items.length + ")"),
      h("ul", { class: "plain mono small" }, ...items.slice(0, 200).map((x) => h("li", null, typeof x === "string" ? x : x.label + " - " + x.reason)), items.length > 200 ? h("li", { class: "muted" }, "and " + (items.length - 200) + " more") : null)) : null;
    return h("section", { class: "card" },
      h("div", { class: "card-head" }, h("div", { class: "grow" }, h("h2", null, "Import done"),
        h("p", null, d.added.length + " added" + (d.added_firewalls && d.added_panoramas ? " (" + plural(d.added_firewalls, "firewall") + ", " + plural(d.added_panoramas, "Panorama") + ")" : "") +
          (d.updated.length ? ", " + d.updated.length + " filled in" : "") + (d.skipped.length ? ", " + d.skipped.length + " left as they were" : "") + (d.left_out ? ", " + d.left_out + " rows left out" : "") + "."))),
      d.batches_created.length ? h("p", { class: "small" }, "New " + (d.batches_created.length === 1 ? "batch" : "batches") + ": " + d.batches_created.join(", ") + ".") : null,
      list("Added", d.added), list("Filled in", d.updated), list("Left as they were", d.skipped),
      d.backup ? h("p", { class: "small muted", style: { marginTop: "10px" } }, "The previous inventory file was saved as " + baseName(d.backup) + ".") : null,
      h("div", { class: "row", style: { marginTop: "14px" } }, h("a", { class: "btn primary", href: "#/inventory" }, "View the inventory"),
        d.hosts.length ? h("a", { class: "btn", href: "#/run/connectivity?targets=" + encodeURIComponent(d.hosts.slice(0, 500).join(",")) }, icon("wifi"), "Check connectivity and logins") : null,
        h("button", { class: "btn ghost", onclick: () => { I.done = null; I.fileName = ""; draw(); } }, "Import another file")));
  }

  function draw(keepScroll) {
    const y = window.scrollY;
    if (I.done) { setChildren(holder, doneCard()); return; }
    const kinds = I.view ? Object.keys(I.choices) : [];
    setChildren(holder,
      h("section", { class: "card" },
        h("div", { class: "card-head" }, h("div", { class: "step-no" }, "1"), h("div", { class: "grow" }, h("h2", null, "Get the template and upload your file"),
          h("p", null, "Download the template, fill it in (one device per row; only the address is required), save it as CSV and upload it here.")),
          h("a", { class: "btn", href: "/api/inventory/import/template", download: "device-import-template.csv" }, icon("download"), "Download the template")),
        dropzone(),
        I.busy && !I.view ? h("div", { class: "row muted", style: { marginTop: "12px" } }, h("div", { class: "spinner" }), "Reading the file...") : null,
        I.error ? h("div", { style: { marginTop: "12px" } }, alertBox("bad", I.error)) : null,
        h("ul", { class: "plain small muted", style: { marginTop: "12px" } },
          h("li", null, "Put Panoramas and firewalls in the same file if you like: the type column says which is which, and you decide for each kind where it goes."),
          h("li", null, "To save no login, leave username, password and password_env empty, or choose not to save logins after the upload."),
          h("li", null, "A password in the file is saved in the inventory file in plain text. Use password_env to name an environment variable instead."))),
      I.view ? reviewCard() : null,
      ...kinds.map((kind, i) => placeCard(kind, i + 3)),
      I.view && kinds.length ? summaryBox : null);
    if (I.view && kinds.length) refreshSummary();
    if (keepScroll) window.scrollTo(0, y);
  }
  draw();
}

async function FilesPage(root) {
  const data = await api("/api/files");
  root.append(h("div", { class: "page-head" }, h("div", { class: "grow" }, h("div", { class: "eyebrow" }, "Review"), h("h1", null, "Files"),
    h("p", null, "What has been saved on this computer. Tech support files, device states and configurations each have their own folder."))));
  const stack = h("div", { class: "stack" });
  for (const group of data.folders) {
    stack.append(h("section", { class: "card" },
      h("div", { class: "card-head" }, h("div", { class: "grow" }, h("h2", null, group.label), h("p", { class: "mono" }, group.path)),
        h("button", { class: "btn small ghost", onclick: () => copyText(group.path) }, icon("copy"), "Copy path")),
      group.files.length ? table([
        { label: "File", render: (f) => /^capacity-report_.*\.html$/.test(f.name)
          ? h("a", { class: "mono", href: "/api/reports/" + encodeURIComponent(f.name), target: "_blank", rel: "noopener" }, f.name) : h("span", { class: "mono" }, f.name) },
        { label: "Size", cls: "num", render: (f) => fmtBytes(f.size) },
        { label: "Saved", render: (f) => fmtWhen(f.modified) },
      ], group.files) : h("p", { class: "muted" }, "Nothing here yet.")));
  }
  root.append(stack);
}

/* ====================================================================================================
 * Start
 * ==================================================================================================== */

async function boot() {
  applyTheme(initialTheme());
  try { await loadState(); }
  catch (e) { setChildren($("#app"), h("main", { class: "page" }, errorCard(e), h("p", { class: "muted", style: { marginTop: "12px" } }, "If the access link has expired, open the link printed in the terminal again."))); return; }
  buildShell();
  window.addEventListener("hashchange", () => route());
  await route();
  setInterval(() => loadState().catch(() => {}), 6000);
}
boot();
})();
