// NetWatch dashboard
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const view = $("#view");
const ICONS = { phone: "📱", computer: "💻", tv: "📺", router: "📡", speaker: "🔊", camera: "📷",
  tablet: "📲", server: "🗄️", console: "🎮", watch: "⌚", other: "🔌" };
const KIND_NAMES = { phone: "Phone", computer: "Computer", tv: "TV", router: "Router", speaker: "Speaker", camera: "Camera",
  tablet: "Tablet", server: "Server", console: "Game console", watch: "Watch", other: "Other" };
const KINDS = Object.keys(ICONS);
const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const GROUP_ICONS = ["👪", "🧒", "👧", "👦", "👵", "🧳", "🏠", "🏪", "📺", "🎮", "💼", "🔒"];
let devicesCache = [];
let groupsCache = [];
let filter = "all";
let search = "";
let refreshTimer = null;

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

async function api(path, opts = {}) {
  const res = await fetch("/api" + path, {
    method: opts.method || "GET",
    headers: opts.body ? { "Content-Type": "application/json" } : {},
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  if (res.status === 401 && path !== "/login") { showLogin(); throw new Error("login"); }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || "Something went wrong");
  return data;
}

function toast(msg) {
  const t = $("#toast"); t.textContent = msg; t.classList.add("show");
  clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove("show"), 3000);
}

function ago(ts) {
  if (!ts) return "never";
  const s = Date.now() / 1000 - ts;
  if (s < 90) return "just now";
  if (s < 3600) return Math.round(s / 60) + " min ago";
  if (s < 86400) return Math.round(s / 3600) + " h ago";
  return Math.round(s / 86400) + " days ago";
}
function hm(minutes) {
  minutes = Math.round(minutes || 0);
  if (minutes < 60) return minutes + " min";
  const h = Math.floor(minutes / 60), m = minutes % 60;
  return h + " h" + (m ? " " + m + " min" : "");
}
function bytes(b) {
  b = b || 0;
  if (b >= 1e12) return (b / 1e12).toFixed(2) + " TB";
  if (b >= 1e9) return (b / 1e9).toFixed(b >= 1e11 ? 0 : 1) + " GB";
  if (b >= 1e6) return Math.round(b / 1e6) + " MB";
  return Math.round(b / 1e3) + " KB";
}
function dur(sec) { return sec < 60 ? Math.round(sec) + " sec" : hm(sec / 60); }
function fmtWhen(ts) {
  return new Date(ts * 1000).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}
function clock(ts) { return new Date(ts * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }); }
function devName(mac) {
  const d = devicesCache.find(x => x.mac === mac);
  return d ? d.display_name : mac;
}
function targetName(t) {
  if (String(t).startsWith("group:")) {
    const g = groupsCache.find(x => "group:" + x.id === t);
    return g ? `${g.icon} ${g.name}` : "Deleted group";
  }
  return devName(t);
}
function forText(devs) {
  if (devs === "*") return "All devices";
  if (!devs.length) return "No devices";
  return devs.map(targetName).map(esc).join(", ");
}
function scheduleText(r) {
  const days = (r.days || "0123456");
  const dtxt = days.length === 7 ? "Every day" : days === "01234" ? "Weekdays" : days === "56" ? "Weekends"
    : days.split("").map(d => DAYS[+d]).join(", ");
  return r.start_time && r.end_time ? `${dtxt}, ${r.start_time}–${r.end_time}` : (days.length === 7 ? "Always" : dtxt);
}
function pauseText(until) {
  if (until === -1) return "Paused until you resume";
  return "Paused until " + clock(until);
}
function blockBadge(d) {
  if (d.blocked_reason === "paused") return '<span class="badge blk">PAUSED</span>';
  if (d.blocked_reason === "limit") return '<span class="badge blk">LIMIT REACHED</span>';
  return "";
}

function closeModal() { $("#modal").classList.add("hidden"); }
function openModal(html) { $("#modal-box").classList.remove("wide"); $("#modal-box").innerHTML = html; $("#modal").classList.remove("hidden"); }
$("#modal").addEventListener("click", e => { if (e.target.id === "modal") closeModal(); });

async function loadBasics() {
  [devicesCache, groupsCache] = await Promise.all([api("/devices"), api("/groups")]);
}

// Shared picker: all devices, or chosen groups and devices
function targetPicker(id, selected) {
  const all = selected === "*";
  const sel = all ? [] : selected;
  return `<label class="inline"><input type="checkbox" id="${id}-all" ${all ? "checked" : ""}> All devices</label>
    <div class="devpick" id="${id}-list" style="${all ? "display:none" : ""}">
      ${groupsCache.length ? `<div class="pick-h">Groups</div>` + groupsCache.map(g => `<label><input type="checkbox" value="group:${g.id}" ${sel.includes("group:" + g.id) ? "checked" : ""}> ${esc(g.icon)} ${esc(g.name)} <span class="muted">(${g.devices} devices)</span></label>`).join("") + `<div class="pick-h">Devices</div>` : ""}
      ${devicesCache.filter(d => d.kind !== "router" && d.kind !== "server").map(d => `<label><input type="checkbox" value="${esc(d.mac)}" ${sel.includes(d.mac) ? "checked" : ""}> ${ICONS[d.kind] || ""} ${esc(d.display_name)} <span class="muted mono">${esc(d.ip)}</span></label>`).join("")}
    </div>`;
}
function bindPicker(id) { $(`#${id}-all`).onchange = e => $(`#${id}-list`).style.display = e.target.checked ? "none" : ""; }
function readPicker(id) {
  return $(`#${id}-all`).checked ? "*" : $$(`#${id}-list input:checked`).map(i => i.value);
}

// Pause menu (device or group)
function pauseMenu(kind, id, label, current) {
  const paused = current && (current === -1 || current > Date.now() / 1000);
  openModal(`<h2>Pause internet: ${esc(label)}</h2>
    <p class="muted">While paused, websites and apps won't load on ${kind === "group" ? "these devices" : "this device"}.</p>
    ${paused ? `<div class="alert">${pauseText(current)}</div>` : ""}
    <div class="pause-grid">
      ${[[15, "15 min"], [30, "30 min"], [60, "1 hour"], [120, "2 hours"], [240, "4 hours"]].map(([m, l]) => `<button class="btn" data-m="${m}">${l}</button>`).join("")}
      <button class="btn" data-m="tomorrow">Until tomorrow 6 AM</button>
      <button class="btn" data-m="forever">Until I resume</button>
    </div>
    <div class="row" style="justify-content:flex-end;margin-top:16px">
      ${paused ? `<button class="btn primary" data-m="0">▶ Resume now</button>` : ""}
      <button class="btn" onclick="closeModal()">Cancel</button></div>`);
  $$("#modal-box [data-m]").forEach(b => b.onclick = async () => {
    let minutes = b.dataset.m;
    if (minutes === "forever") minutes = null;
    else if (minutes === "tomorrow") {
      const t = new Date(); t.setDate(t.getDate() + (t.getHours() >= 6 ? 1 : 0)); t.setHours(6, 0, 0, 0);
      minutes = Math.ceil((t - Date.now()) / 60000);
    } else minutes = +minutes;
    const path = kind === "group" ? `/groups/${id}/pause` : `/devices/${encodeURIComponent(id)}/pause`;
    await api(path, { method: "POST", body: { minutes } });
    closeModal(); toast(minutes === 0 ? "Internet resumed" : "Internet paused"); route();
  });
}

// ----------------------------------------------------------------- login
function showLogin() {
  clearInterval(refreshTimer);
  $(".top nav").style.visibility = "hidden";
  view.innerHTML = `<form class="login panel" id="lf">
    <img src="/static/icon.svg" alt=""><h1>NetWatch</h1><p class="sub">Enter the admin password</p>
    <div class="field"><input type="password" id="pw" style="width:100%" autofocus></div>
    <button class="btn primary" style="width:100%">Log in</button></form>`;
  $("#lf").onsubmit = async e => {
    e.preventDefault();
    try { await api("/login", { method: "POST", body: { password: $("#pw").value } });
      $(".top nav").style.visibility = ""; route(); }
    catch (err) { if (err.message !== "login") toast(err.message); }
  };
}

// --------------------------------------------------------------- devices
async function renderDevices() {
  const [st] = await Promise.all([api("/status"), loadBasics()]);
  const devs = devicesCache;
  const newCount = devs.filter(d => !d.known).length;
  let warn = "";
  if (st.internet && st.internet.online === false) warn += `<div class="alert bad">❌ The internet is down since ${clock(st.internet.since)}. <a href="#/health">Details</a></div>`;
  if (st.scan_error) warn += `<div class="alert">⚠️ ${esc(st.scan_error)}</div>`;
  if (st.dns && st.dns.dns_error) warn += `<div class="alert">⚠️ Blocker: ${esc(st.dns.dns_error)}</div>`;
  for (const c of st.conflicts || []) warn += `<div class="alert">⚠️ IP conflict: ${c.macs.map(devName).map(esc).join(" and ")} are both using ${esc(c.ip)}. Restart one of them.</div>`;
  const chips = [["all", "All"], ["online", "Online"], ["offline", "Offline"], ["new", "New"], ["blocked", "Paused / limited"]]
    .concat(groupsCache.map(g => ["g" + g.id, `${g.icon} ${g.name}`]));
  view.innerHTML = `
    ${warn}
    <div class="stats">
      <div class="stat"><div class="v">${st.devices_online}</div><div class="l">Online now</div></div>
      <div class="stat"><div class="v">${st.devices_total}</div><div class="l">Devices seen</div></div>
      <div class="stat"><div class="v">${newCount}</div><div class="l">New / unconfirmed</div></div>
      <a class="stat" href="#/health"><div class="v">${st.usage_today ? bytes(st.usage_today.rx + st.usage_today.tx) : "—"}</div><div class="l">Data used today</div></a>
      <a class="stat" href="#/health"><div class="v">${st.internet.online === false ? "Down" : st.internet.internet_ms != null ? Math.round(st.internet.internet_ms) + " ms" : "—"}</div><div class="l">Internet ${st.internet.online === false ? "" : "ping"}</div></a>
    </div>
    <div class="toolbar">
      <input type="search" id="q" placeholder="Search name, IP, maker…" value="${esc(search)}" class="grow" style="min-width:200px">
      <button class="btn" id="scan">↻ Scan now</button>
      ${newCount ? `<button class="btn" id="allknown">✓ Mark all as known</button>` : ""}
    </div>
    <div class="chips" id="chips" style="margin-bottom:14px">
      ${chips.map(([k, l]) => `<button class="chip ${filter === k ? "on" : ""}" data-f="${k}">${esc(l)}</button>`).join("")}
    </div>
    <div class="devices" id="list"></div>
    <p class="muted" style="margin-top:14px;font-size:13px">Last scan ${ago(st.last_scan)} on
      ${esc(st.net.interface || "?")} (${esc(st.net.subnet || "?")}). Router ${esc(st.net.gateway || "?")}.</p>`;
  drawList();
  $("#q").oninput = e => { search = e.target.value; drawList(); };
  $("#chips").onclick = e => { const f = e.target.dataset.f; if (f) { filter = f; $$("#chips .chip").forEach(c => c.classList.toggle("on", c.dataset.f === f)); drawList(); } };
  $("#scan").onclick = async () => { await api("/scan", { method: "POST" }); toast("Scanning… results in a few seconds");
    setTimeout(() => (location.hash || "#/") === "#/" && renderDevices(), 5000); };
  if ($("#allknown")) $("#allknown").onclick = async () => { await api("/devices/mark-all-known", { method: "POST" }); renderDevices(); };
}

function drawList() {
  const s = search.toLowerCase();
  const list = devicesCache.filter(d => {
    const f = filter === "all" || (filter === "online" && d.online) || (filter === "offline" && !d.online) ||
      (filter === "new" && !d.known) || (filter === "blocked" && d.blocked_reason) || (filter === "g" + d.group_id);
    return f && (!s || [d.display_name, d.ip, d.mac, d.vendor, d.hostname, d.group_name].join(" ").toLowerCase().includes(s));
  });
  $("#list").innerHTML = list.length ? list.map(d => `
    <a class="dev ${d.blocked_reason ? "is-blocked" : ""}" href="#/device/${encodeURIComponent(d.mac)}">
      <div class="ic">${ICONS[d.kind] || ICONS.other}</div>
      <div class="info">
        <div class="name">${esc(d.display_name)}${d.known ? "" : '<span class="badge new">NEW</span>'}${blockBadge(d)}</div>
        <div class="meta"><span class="dot ${d.online ? "on" : ""}"></span>${d.online ? "Online" : "Seen " + ago(d.last_seen)}
          · ${esc(d.ip || "—")}</div>
        <div class="meta">Today: ${hm(d.today_minutes)}${d.effective_limit ? ` of ${hm(d.effective_limit)}` : ""}${d.group_name ? ` · ${esc(d.group_icon)} ${esc(d.group_name)}` : ""}</div>
        ${d.effective_limit ? `<div class="meter"><div style="width:${Math.min(100, d.today_minutes / d.effective_limit * 100)}%"></div></div>` : ""}
      </div>
    </a>`).join("") : `<div class="empty">No devices match.</div>`;
}

// ---------------------------------------------------------- device page
async function renderDevice(mac) {
  await loadBasics();
  const d = await api("/devices/" + encodeURIComponent(mac));
  const max = Math.max(60, d.effective_limit || 0, ...d.days.map(x => x.minutes));
  const avg = d.days.reduce((a, b) => a + b.minutes, 0) / d.days.length;
  const lim = d.effective_limit;
  view.innerHTML = `
    <p><a href="#/">← All devices</a></p>
    <div class="row spread" style="margin-bottom:18px">
      <div class="row">
        <div class="ic big">${ICONS[d.kind] || ICONS.other}</div>
        <div><h1>${esc(d.display_name)}${d.known ? "" : '<span class="badge new">NEW</span>'}${blockBadge(d)}</h1>
          <div class="muted"><span class="dot ${d.online ? "on" : ""}"></span>${d.online ? "Online now" : "Offline · last seen " + ago(d.last_seen)}
          ${d.group_name ? ` · ${esc(d.group_icon)} ${esc(d.group_name)}` : ""}</div></div>
      </div>
      <div class="row">
        ${d.known ? "" : `<button class="btn primary" id="known">✓ I know this device</button>`}
        <button class="btn ${d.blocked_reason === "paused" ? "primary" : ""}" id="pause">${d.blocked_reason === "paused" ? "▶ Resume" : "Pause internet"}</button>
        <button class="btn" id="block">⛔ Block a site</button>
        <button class="btn" id="edit">✎ Edit</button>
      </div>
    </div>
    ${d.blocked_reason === "paused" ? `<div class="alert bad">${pauseText(d.paused_until)}${d.group_name && !d.pause_until ? ` (the whole ${esc(d.group_name)} group is paused)` : ""}.</div>` : ""}
    ${d.blocked_reason === "limit" ? `<div class="alert bad">⏱ Today's limit of ${hm(lim)} is used up. Internet comes back at midnight. To give more time, raise the limit in Edit.</div>` : ""}
    <div class="stats">
      <div class="stat"><div class="v">${hm(d.today_minutes)}</div><div class="l">Online today${lim ? ` (limit ${hm(lim)})` : ""}</div>
        ${lim ? `<div class="meter"><div style="width:${Math.min(100, d.today_minutes / lim * 100)}%"></div></div>` : ""}</div>
      <div class="stat"><div class="v">${hm(avg)}</div><div class="l">Daily average (14 days)</div></div>
      <div class="stat"><div class="v">${hm(d.month_minutes)}</div><div class="l">Last 30 days</div></div>
    </div>
    <div class="panel"><h2>Time online, last 14 days</h2>
      <div class="chart">${d.days.map((x, i) => `<div class="bar">
        <div class="fill ${i === 13 ? "today" : ""} ${lim && x.minutes >= lim ? "over" : ""}" style="height:${Math.max(1, x.minutes / max * 100)}%" data-tip="${hm(x.minutes)}"></div>
        <div class="lbl">${i === 13 ? "Today" : new Date(x.day + "T12:00").toLocaleDateString([], { weekday: "short" }).slice(0, 2)}</div></div>`).join("")}
      </div>${lim ? `<div class="muted small" style="margin-top:6px">Red bars are days the ${hm(lim)} limit was reached.</div>` : ""}</div>
    <div class="two">
      <div class="panel"><h2>Details</h2><div class="kv">
        <div>Type</div><div>${ICONS[d.kind]} ${KIND_NAMES[d.kind] || d.kind}</div>
        <div>Device name</div><div>${esc(d.hostname || "—")}</div>
        <div>Maker</div><div>${esc(d.vendor || "Unknown")}</div>
        <div>IP address</div><div class="mono">${esc(d.ip || "—")}${d.fixed_ip ? ` <span class="badge alw">FIXED ${esc(d.fixed_ip)}</span>` : ""}</div>
        <div>MAC address</div><div class="mono">${esc(d.mac)}</div>
        <div>First seen</div><div>${fmtWhen(d.first_seen)}</div>
        <div>Daily limit</div><div>${lim ? hm(lim) + (d.limit_minutes ? "" : " (from group)") : "None"}</div>
        <div>Offline alert</div><div>${d.watch ? "On" : "Off"}</div>
        <div>Notes</div><div>${esc(d.notes || "—")}</div>
      </div>
      ${d.private_mac ? `<p class="muted small">This device uses a private (random) MAC address, common on phones. Give it a name so you can recognise it.</p>` : ""}
      <div class="row" style="margin-top:14px"><button class="btn small" id="wake">⚡ Wake up (Wake-on-LAN)</button></div>
      </div>
      <div class="panel"><h2>Recent sessions</h2>
        ${d.sessions.length ? `<table><tr><th>Connected</th><th>For</th></tr>${d.sessions.map(s =>
          `<tr><td>${fmtWhen(s.start)}</td><td>${s.active ? '<span class="badge alw">now</span> ' : ""}${dur(s.duration)}</td></tr>`).join("")}</table>`
          : `<div class="empty">No sessions yet</div>`}
      </div>
    </div>
    <div class="panel"><h2>Rules that apply to this device</h2>${rulesTable(d.rules)}</div>
    <p><button class="btn danger small" id="forget">Forget this device</button></p>`;
  bindRuleButtons(() => renderDevice(mac));
  if ($("#known")) $("#known").onclick = async () => { await api("/devices/" + d.mac, { method: "PATCH", body: { known: true } }); renderDevice(mac); };
  $("#edit").onclick = () => editDevice(d);
  $("#pause").onclick = async () => {
    if (d.blocked_reason === "paused" && d.pause_until) { await api(`/devices/${d.mac}/pause`, { method: "POST", body: { minutes: 0 } }); toast("Internet resumed"); return renderDevice(mac); }
    if (d.blocked_reason === "paused") { location.hash = "#/groups"; return toast("The whole group is paused. Resume it on the Groups page."); }
    pauseMenu("device", d.mac, d.display_name, d.pause_until);
  };
  $("#block").onclick = () => ruleForm({ devices: [d.mac] }, () => renderDevice(mac));
  $("#wake").onclick = async () => {
    try { await api(`/devices/${d.mac}/wake`, { method: "POST" }); toast("Wake-up signal sent. Works only for wired PCs with Wake-on-LAN turned on."); }
    catch (e) { toast(e.message); }
  };
  $("#forget").onclick = async () => {
    if (!confirm("Forget this device and its history? It will reappear as new if it connects again.")) return;
    await api("/devices/" + d.mac, { method: "DELETE" }); location.hash = "#/";
  };
}

function editDevice(d) {
  openModal(`<h2>Edit device</h2>
    <div class="field"><label>Name</label><input type="text" id="e-name" value="${esc(d.name)}" placeholder="${esc(d.hostname || "e.g. Papa's phone")}"></div>
    <div class="two-f">
      <div class="field"><label>Type</label><select id="e-kind">${KINDS.map(k => `<option value="${k}" ${k === d.kind ? "selected" : ""}>${ICONS[k]} ${KIND_NAMES[k]}</option>`).join("")}</select></div>
      <div class="field"><label>Group</label><select id="e-group"><option value="0">No group</option>${groupsCache.map(g => `<option value="${g.id}" ${g.id === d.group_id ? "selected" : ""}>${esc(g.icon)} ${esc(g.name)}</option>`).join("")}</select></div>
    </div>
    <div class="field"><label>Daily time limit</label>
      <div class="row"><input type="number" id="e-limh" min="0" max="24" value="${Math.floor((d.limit_minutes || 0) / 60)}" style="width:80px"> h
        <input type="number" id="e-limm" min="0" max="59" step="5" value="${(d.limit_minutes || 0) % 60}" style="width:80px"> min</div>
      <div class="muted small" style="margin-top:4px">0 = no limit${d.group_name ? " (the group's limit is used)" : ""}. Counts the time the device is connected to Wi‑Fi, not screen time. When it's used up, the internet stops until midnight.</div></div>
    <div class="field"><label>Fixed IP address (optional)</label><input type="text" id="e-fixed" value="${esc(d.fixed_ip || "")}" placeholder="e.g. 192.168.0.50">
      <div class="muted small" style="margin-top:4px">Always gives this device the same address. Works when NetWatch's DHCP server is on (Settings → DHCP server).</div></div>
    <label class="inline"><input type="checkbox" id="e-watch" ${d.watch ? "checked" : ""}> Alert me when this device goes offline or comes back</label>
    <div class="field" style="margin-top:12px"><label>Notes</label><textarea id="e-notes" rows="2">${esc(d.notes)}</textarea></div>
    <div class="row" style="justify-content:flex-end"><button class="btn" onclick="closeModal()">Cancel</button><button class="btn primary" id="e-save">Save</button></div>`);
  $("#e-save").onclick = async () => {
    const limit = (+$("#e-limh").value || 0) * 60 + (+$("#e-limm").value || 0);
    try {
      await api("/devices/" + d.mac, { method: "PATCH", body: { name: $("#e-name").value, kind: $("#e-kind").value, notes: $("#e-notes").value,
        known: true, group_id: +$("#e-group").value, watch: $("#e-watch").checked, limit_minutes: limit, fixed_ip: $("#e-fixed").value.trim() } });
      closeModal(); toast("Saved"); renderDevice(d.mac);
    } catch (e) { toast(e.message); }
  };
}

// ---------------------------------------------------------------- groups
async function renderGroups() {
  await loadBasics();
  view.innerHTML = `
    <div class="row spread"><div><h1>Groups</h1>
      <p class="sub">Put devices together, like "Kids" or "Guests", to pause them all at once or give them the same time limit and rules.</p></div>
      <button class="btn primary" id="addg">+ New group</button></div>
    ${groupsCache.length ? `<div class="groups">${groupsCache.map(g => {
      const members = devicesCache.filter(d => d.group_id === g.id);
      return `<div class="panel group">
        <div class="row spread"><h2 style="margin:0">${esc(g.icon)} ${esc(g.name)} ${g.paused ? '<span class="badge blk">PAUSED</span>' : ""}</h2>
          <div class="row"><button class="btn small ${g.paused ? "primary" : ""}" data-gpause="${g.id}">${g.paused ? "▶ Resume" : "Pause"}</button>
          <button class="btn small" data-gedit="${g.id}">Edit</button></div></div>
        <p class="muted">${g.devices} devices · ${g.online} online · ${g.limit_minutes ? "Limit " + hm(g.limit_minutes) + " per device per day" : "No daily limit"}
          ${g.paused ? " · " + pauseText(g.pause_until) : ""}</p>
        ${members.length ? members.map(d => `<a class="member" href="#/device/${encodeURIComponent(d.mac)}"><span class="dot ${d.online ? "on" : ""}"></span>${ICONS[d.kind]} ${esc(d.display_name)}
          <span class="muted">${hm(d.today_minutes)} today</span>${blockBadge(d)}</a>`).join("") : `<div class="muted small">No devices yet. Open a device and choose this group in Edit, or use Edit here.</div>`}
      </div>`; }).join("")}</div>` : `<div class="panel empty">No groups yet. Create one, e.g. "Kids", and add their phones and tablets.</div>`}`;
  $("#addg").onclick = () => groupForm(null);
  $$("[data-gedit]").forEach(b => b.onclick = () => groupForm(groupsCache.find(g => g.id == b.dataset.gedit)));
  $$("[data-gpause]").forEach(b => b.onclick = async () => {
    const g = groupsCache.find(x => x.id == b.dataset.gpause);
    if (g.paused) { await api(`/groups/${g.id}/pause`, { method: "POST", body: { minutes: 0 } }); toast("Resumed"); renderGroups(); }
    else pauseMenu("group", g.id, g.name, g.pause_until);
  });
}

function groupForm(g) {
  const members = g ? devicesCache.filter(d => d.group_id === g.id).map(d => d.mac) : [];
  g = g || { name: "", icon: "👪", limit_minutes: 0 };
  openModal(`<h2>${g.id ? "Edit group" : "New group"}</h2>
    <div class="field"><label>Name</label><input type="text" id="g-name" value="${esc(g.name)}" placeholder="e.g. Kids"></div>
    <div class="field"><label>Icon</label><div class="chips" id="g-icons">${GROUP_ICONS.map(i => `<button type="button" class="chip ${i === g.icon ? "on" : ""}" data-i="${i}">${i}</button>`).join("")}</div></div>
    <div class="field"><label>Daily time limit for each device</label>
      <div class="row"><input type="number" id="g-limh" min="0" max="24" value="${Math.floor(g.limit_minutes / 60)}" style="width:80px"> h
      <input type="number" id="g-limm" min="0" max="59" step="5" value="${g.limit_minutes % 60}" style="width:80px"> min</div>
      <div class="muted small" style="margin-top:4px">0 = no limit. A device's own limit wins over the group's.</div></div>
    <div class="field"><label>Devices in this group</label><div class="devpick" id="g-devs">
      ${devicesCache.filter(d => d.kind !== "router" && d.kind !== "server").map(d => `<label><input type="checkbox" value="${esc(d.mac)}" ${members.includes(d.mac) ? "checked" : ""}> ${ICONS[d.kind]} ${esc(d.display_name)}
        ${d.group_id && (!g.id || d.group_id !== g.id) ? `<span class="muted">(in ${esc(d.group_name)})</span>` : ""}</label>`).join("")}</div></div>
    <div class="row spread">${g.id ? `<button class="btn danger" id="g-del">Delete group</button>` : "<span></span>"}
      <div class="row"><button class="btn" onclick="closeModal()">Cancel</button><button class="btn primary" id="g-save">Save</button></div></div>`);
  $("#g-icons").onclick = e => { if (e.target.dataset.i) { $$("#g-icons .chip").forEach(c => c.classList.remove("on")); e.target.classList.add("on"); } };
  $("#g-save").onclick = async () => {
    const body = { name: $("#g-name").value, icon: ($("#g-icons .on") || {}).dataset?.i || "👪",
      limit_minutes: (+$("#g-limh").value || 0) * 60 + (+$("#g-limm").value || 0) };
    try {
      let id = g.id;
      if (id) await api("/groups/" + id, { method: "PUT", body });
      else id = (await api("/groups", { method: "POST", body })).id;
      const chosen = $$("#g-devs input:checked").map(i => i.value);
      for (const d of devicesCache) {
        if (chosen.includes(d.mac) && d.group_id !== id) await api("/devices/" + d.mac, { method: "PATCH", body: { group_id: id } });
        else if (!chosen.includes(d.mac) && d.group_id === id) await api("/devices/" + d.mac, { method: "PATCH", body: { group_id: 0 } });
      }
      closeModal(); toast("Group saved"); renderGroups();
    } catch (e) { toast(e.message); }
  };
  if ($("#g-del")) $("#g-del").onclick = async () => {
    if (!confirm("Delete this group? Its devices stay, they just leave the group.")) return;
    await api("/groups/" + g.id, { method: "DELETE" }); closeModal(); renderGroups();
  };
}

// --------------------------------------------------------------- blocker
const ACTION_BADGE = { block: ["blk", "BLOCK"], allow: ["alw", "ALLOW"], safesearch: ["safe", "SAFE SEARCH"] };
function rulesTable(rules) {
  if (!rules.length) return `<div class="empty">No rules yet.</div>`;
  return `<table><tr><th>Rule</th><th class="hide-sm">For</th><th>When</th><th>On</th><th></th></tr>
    ${rules.map(r => {
      const [cls, label] = ACTION_BADGE[r.action] || ACTION_BADGE.block;
      const what = r.action === "safesearch" ? "Google, YouTube, Bing" : r.domain === "*" ? "Entire internet" : esc(r.domain);
      return `<tr>
      <td><span class="badge ${cls}" style="margin:0 6px 0 0">${label}</span><b>${what}</b>${r.note ? `<div class="muted small">${esc(r.note)}</div>` : ""}</td>
      <td class="hide-sm">${forText(r.devices)}</td>
      <td>${scheduleText(r)}${r.active_now ? ` <span class="badge ${r.action === "block" ? "blk" : "alw"}">active</span>` : ""}</td>
      <td><label class="switch"><input type="checkbox" data-toggle="${r.id}" ${r.enabled ? "checked" : ""}><span></span></label></td>
      <td style="white-space:nowrap"><button class="btn small" data-edit="${r.id}">Edit</button>
        <button class="btn small danger" data-del="${r.id}">✕</button></td></tr>`; }).join("")}</table>`;
}

let rulesCache = [];
function bindRuleButtons(after) {
  $$("[data-del]", view).forEach(b => b.onclick = async () => {
    if (!confirm("Delete this rule?")) return;
    await api("/rules/" + b.dataset.del, { method: "DELETE" }); after();
  });
  $$("[data-edit]", view).forEach(b => b.onclick = async () => {
    rulesCache = await api("/rules");
    ruleForm(rulesCache.find(r => r.id == b.dataset.edit), after);
  });
  $$("[data-toggle]", view).forEach(b => b.onchange = async () => {
    rulesCache = await api("/rules");
    const r = rulesCache.find(x => x.id == b.dataset.toggle);
    await api("/rules/" + r.id, { method: "PUT", body: { ...r, enabled: b.checked } });
    toast(b.checked ? "Rule turned on" : "Rule turned off"); after();
  });
}

function ruleForm(rule, after) {
  rule = Object.assign({ action: "block", domain: "", devices: "*", start_time: "", end_time: "", days: "0123456", enabled: true, note: "" }, rule || {});
  const scheduled = !!(rule.start_time && rule.end_time);
  openModal(`<h2>${rule.id ? "Edit rule" : "New rule"}</h2>
    <div class="field"><label>What to do</label><select id="r-action">
      <option value="block" ${rule.action === "block" ? "selected" : ""}>Block a website</option>
      <option value="allow" ${rule.action === "allow" ? "selected" : ""}>Always allow a website (overrides block lists)</option>
      <option value="safesearch" ${rule.action === "safesearch" ? "selected" : ""}>Safe search (Google SafeSearch + YouTube Restricted Mode)</option></select></div>
    <div class="field" id="r-site"><label>Website</label><input type="text" id="r-domain" value="${["*", "safesearch"].includes(rule.domain) ? "" : esc(rule.domain)}" placeholder="e.g. instagram.com">
      <label class="inline" style="margin-top:8px" id="r-all-l"><input type="checkbox" id="r-all" ${rule.domain === "*" ? "checked" : ""}> Block the entire internet (e.g. bedtime)</label></div>
    <div class="field" id="r-ss-note" style="display:none"><div class="muted small">Hides adult results on Google and Bing, and turns on YouTube Restricted Mode. Applies in browsers and the YouTube app.</div></div>
    <div class="field"><label>Devices</label>${targetPicker("r-t", rule.devices)}</div>
    <div class="field"><label class="inline"><input type="checkbox" id="r-sched" ${scheduled ? "checked" : ""}> Only at certain times</label>
      <div id="r-times" style="${scheduled ? "" : "display:none"};margin-top:8px">
        <div class="row"><input type="time" id="r-start" value="${esc(rule.start_time || "22:00")}"> to <input type="time" id="r-end" value="${esc(rule.end_time || "06:00")}"></div>
      </div>
      <div class="chips" id="r-days" style="margin-top:10px">${DAYS.map((d, i) => `<button type="button" class="chip ${rule.days.includes(i) ? "on" : ""}" data-d="${i}">${d}</button>`).join("")}</div></div>
    <div class="field"><label>Note (optional)</label><input type="text" id="r-note" value="${esc(rule.note)}" placeholder="e.g. Homework time"></div>
    <div class="row" style="justify-content:flex-end"><button class="btn" onclick="closeModal()">Cancel</button><button class="btn primary" id="r-save">Save rule</button></div>`);
  bindPicker("r-t");
  const syncAction = () => {
    const a = $("#r-action").value;
    $("#r-site").style.display = a === "safesearch" ? "none" : "";
    $("#r-ss-note").style.display = a === "safesearch" ? "" : "none";
    $("#r-all-l").style.display = a === "block" ? "" : "none";
    if (a !== "block") $("#r-all").checked = false;
    $("#r-domain").disabled = $("#r-all").checked;
  };
  $("#r-action").onchange = syncAction;
  $("#r-sched").onchange = e => $("#r-times").style.display = e.target.checked ? "" : "none";
  $("#r-all").onchange = syncAction;
  syncAction();
  $("#r-days").onclick = e => { if (e.target.dataset.d) e.target.classList.toggle("on"); };
  $("#r-save").onclick = async () => {
    const devices = readPicker("r-t");
    if (devices !== "*" && !devices.length) return toast("Pick at least one device or group");
    const action = $("#r-action").value;
    const body = {
      action, domain: action === "safesearch" ? "safesearch" : $("#r-all").checked ? "*" : $("#r-domain").value, devices,
      start_time: $("#r-sched").checked ? $("#r-start").value : "", end_time: $("#r-sched").checked ? $("#r-end").value : "",
      days: $$("#r-days .on").map(b => b.dataset.d).join("") || "0123456",
      enabled: rule.enabled !== false && rule.enabled !== 0, note: $("#r-note").value,
    };
    try {
      if (rule.id) await api("/rules/" + rule.id, { method: "PUT", body });
      else await api("/rules", { method: "POST", body });
      closeModal(); toast("Rule saved"); after();
    } catch (e) { toast(e.message); }
  };
}

async function renderBlocker() {
  const [st, rules, lists, cat] = await Promise.all([api("/status"), api("/rules"), api("/lists"), api("/lists/catalog"), loadBasics()]);
  rulesCache = rules;
  const dns = st.dns || {};
  const hist = st.history || [];
  const max = Math.max(1, ...hist.map(h => h.blocked));
  view.innerHTML = `
    <h1>Website blocker</h1>
    <p class="sub">Block websites for every device, a group or single devices, all the time or on a schedule. NetWatch only counts how many requests it blocked — it does not keep a list of the sites anyone visits.</p>
    ${dns.dns_running ? `<div class="alert ok">✓ Blocker is running at <span class="mono">${esc(dns.bind)}</span>. Devices are protected once your router hands out this address as its DNS server — see the setup guide in Settings.</div>`
      : `<div class="alert">⚠️ Blocker is not running. ${esc(dns.dns_error || "")}</div>`}
    <div class="stats">
      <div class="stat"><div class="v">${(st.today.blocked || 0).toLocaleString()}</div><div class="l">Blocked today</div></div>
      <div class="stat"><div class="v">${(st.today.queries || 0).toLocaleString()}</div><div class="l">Requests answered today</div></div>
      <div class="stat"><div class="v">${rules.filter(r => r.enabled).length}</div><div class="l">Active rules</div></div>
      <div class="stat"><div class="v">${lists.filter(l => l.enabled).reduce((a, l) => a + l.count, 0).toLocaleString()}</div><div class="l">Sites on block lists</div></div>
    </div>
    <div class="panel"><div class="row spread"><h2>Your rules</h2><div class="row">
      <button class="btn" id="addss">🛡 Safe search</button><button class="btn primary" id="add">+ Add rule</button></div></div>${rulesTable(rules)}</div>
    <div class="panel"><div class="row spread"><h2>Block lists</h2><div class="row"><button class="btn small" id="refresh">↻ Update lists</button><button class="btn small" id="addlist">+ Add list</button></div></div>
      <p class="muted" style="margin-top:0">Ready-made lists kept up to date by the community. They update every day. Malware and Scams are good to turn on for everyone, especially older family members.</p>
      <table><tr><th>List</th><th>Sites</th><th class="hide-sm">For</th><th>On</th><th></th></tr>
      ${lists.map(l => `<tr><td>${l.homepage ? `<a href="${esc(l.homepage)}" target="_blank" rel="noopener"><b>${esc(l.name)}</b> ↗</a>` : `<b>${esc(l.name)}</b>`}
          <div class="muted small list-links"><a href="${esc(l.url)}" target="_blank" rel="noopener">source file</a>${l.last_update ? " · updated " + ago(l.last_update) : ""}</div>
          ${l.error ? `<div style="color:var(--red);font-size:12px">${esc(l.error)}</div>` : ""}</td>
        <td>${l.count ? `<button class="linkbtn" data-lview="${l.id}">${l.count.toLocaleString()} sites</button>` : (l.enabled ? "loading…" : "—")}</td>
        <td class="hide-sm">${forText(l.devices)} <button class="btn small" data-ldev="${l.id}">change</button></td>
        <td><label class="switch"><input type="checkbox" data-lon="${l.id}" ${l.enabled ? "checked" : ""}><span></span></label></td>
        <td style="white-space:nowrap">${l.count ? `<button class="btn small" data-lview="${l.id}">View sites</button>` : ""}
          ${l.builtin ? "" : `<button class="btn small danger" data-ldel="${l.id}">✕</button>`}</td></tr>`).join("")}</table></div>
    <div class="panel"><h2>Add more block lists</h2>
      <p class="muted" style="margin-top:0">Popular lists used with Pi-hole and AdGuard. Press <b>Add</b> and it downloads and switches on for all devices — use <b>change</b> above to limit it to certain devices or groups.
        Start small: one ads list plus a malware list is plenty for most homes. Very big lists use more memory on the server.</p>
      ${[...new Set(cat.map(c => c.category))].map(group => `<h3 class="sub-h">${esc(group)}</h3>
        <div class="catalog">${cat.filter(c => c.category === group).map(c => `<div class="cat-item">
          <div class="cat-info"><div><b>${esc(c.name)}</b> ${c.size ? `<span class="muted small">${esc(c.size)} sites</span>` : ""}</div>
            <div class="muted small">${esc(c.description)}</div>
            <div class="small list-links"><a href="${esc(c.homepage)}" target="_blank" rel="noopener">website ↗</a> · <a href="${esc(c.url)}" target="_blank" rel="noopener">list file</a></div></div>
          ${c.added ? `<span class="badge alw">${c.enabled ? "ADDED" : "ADDED (OFF)"}</span>` : `<button class="btn small primary" data-cadd="${esc(c.url)}">+ Add</button>`}
        </div>`).join("")}</div>`).join("")}
    </div>
    <div class="panel"><h2>Test a website</h2><div class="row">
      <input type="text" id="t-domain" placeholder="e.g. youtube.com" class="grow">
      <select id="t-dev"><option value="">Any device</option>${devicesCache.map(d => `<option value="${esc(d.mac)}">${esc(d.display_name)}</option>`).join("")}</select>
      <button class="btn" id="t-go">Check</button></div><div id="t-out" style="margin-top:10px"></div></div>
    ${hist.length ? `<div class="panel"><h2>Blocked requests per day</h2><div class="chart">${hist.map((h, i) => `<div class="bar">
      <div class="fill red ${i === hist.length - 1 ? "today" : ""}" style="height:${Math.max(1, h.blocked / max * 100)}%" data-tip="${h.blocked.toLocaleString()} blocked"></div>
      <div class="lbl">${h.day.slice(8)}</div></div>`).join("")}</div></div>` : ""}`;
  $("#add").onclick = () => ruleForm(null, renderBlocker);
  $("#addss").onclick = () => ruleForm({ action: "safesearch", devices: groupsCache.length ? ["group:" + groupsCache[0].id] : "*" }, renderBlocker);
  bindRuleButtons(renderBlocker);
  $("#refresh").onclick = async () => { await api("/lists/refresh", { method: "POST" }); toast("Updating lists in the background"); setTimeout(renderBlocker, 6000); };
  $("#addlist").onclick = () => {
    openModal(`<h2>Add a block list</h2>
      <div class="field"><label>Name</label><input type="text" id="l-name" placeholder="e.g. Crypto scams"></div>
      <div class="field"><label>Link to the list (hosts file or domain list)</label><input type="text" id="l-url" placeholder="https://…"></div>
      <div class="row" style="justify-content:flex-end"><button class="btn" onclick="closeModal()">Cancel</button><button class="btn primary" id="l-save">Add</button></div>`);
    $("#l-save").onclick = async () => {
      try { await api("/lists", { method: "POST", body: { name: $("#l-name").value, url: $("#l-url").value } }); closeModal(); toast("List added, downloading…"); setTimeout(renderBlocker, 4000); }
      catch (e) { toast(e.message); }
    };
  };
  $$("[data-cadd]").forEach(b => b.onclick = async () => {
    const c = cat.find(x => x.url === b.dataset.cadd);
    b.disabled = true; b.textContent = "Adding…";
    try { await api("/lists", { method: "POST", body: { name: c.name, url: c.url } }); toast(`${c.name} added — downloading`); setTimeout(renderBlocker, 4000); }
    catch (e) { toast(e.message); b.disabled = false; b.textContent = "+ Add"; }
  });
  $$("[data-lview]").forEach(b => b.onclick = () => viewListSites(+b.dataset.lview));
  $$("[data-lon]").forEach(b => b.onchange = async () => {
    await api("/lists/" + b.dataset.lon, { method: "PATCH", body: { enabled: b.checked } });
    toast(b.checked ? "List on — downloading" : "List off"); setTimeout(renderBlocker, b.checked ? 5000 : 300);
  });
  $$("[data-ldel]").forEach(b => b.onclick = async () => {
    if (confirm("Remove this list?")) { await api("/lists/" + b.dataset.ldel, { method: "DELETE" }); renderBlocker(); }
  });
  $$("[data-ldev]").forEach(b => b.onclick = () => {
    const l = lists.find(x => x.id == b.dataset.ldev);
    openModal(`<h2>${esc(l.name)}: which devices?</h2>${targetPicker("ld", l.devices)}
      <div class="row" style="justify-content:flex-end;margin-top:14px"><button class="btn" onclick="closeModal()">Cancel</button><button class="btn primary" id="ld-save">Save</button></div>`);
    bindPicker("ld");
    $("#ld-save").onclick = async () => {
      const devices = readPicker("ld");
      if (devices !== "*" && !devices.length) return toast("Pick at least one device or group");
      await api("/lists/" + l.id, { method: "PATCH", body: { devices } }); closeModal(); renderBlocker();
    };
  });
  $("#t-go").onclick = async () => {
    let r;
    try { r = await api("/rules/check", { method: "POST", body: { domain: $("#t-domain").value, mac: $("#t-dev").value || null } }); }
    catch (e) { $("#t-out").textContent = e.message; return; }
    $("#t-out").innerHTML = (r.blocked ? `<span class="badge blk" style="margin:0">BLOCKED</span>` : `<span class="badge alw" style="margin:0">ALLOWED</span>`)
      + ` right now — ${esc(r.reason)}. <a href="#/sites">More on the Sites page</a>`;
  };
}


// ---------------------------------------------------------- speedometer
const SCALE = [0, 5, 10, 50, 100, 250, 500, 750, 1000];
const G = { cx: 160, cy: 160, r: 120, sweep: 240 };
const ARC_LEN = G.r * G.sweep * Math.PI / 180;
function gFrac(v) {
  v = Math.max(0, v || 0);
  if (v >= SCALE[SCALE.length - 1]) return 1;
  for (let i = 1; i < SCALE.length; i++) {
    if (v <= SCALE[i]) return (i - 1 + (v - SCALE[i - 1]) / (SCALE[i] - SCALE[i - 1])) / (SCALE.length - 1);
  }
  return 1;
}
function gPoint(frac, r) {
  const a = (-G.sweep / 2 + frac * G.sweep) * Math.PI / 180;
  return [G.cx + r * Math.sin(a), G.cy - r * Math.cos(a)];
}
function speedGauge() {
  const [sx, sy] = gPoint(0, G.r), [ex, ey] = gPoint(1, G.r);
  const arc = `M${sx.toFixed(2)},${sy.toFixed(2)} A${G.r},${G.r} 0 1 1 ${ex.toFixed(2)},${ey.toFixed(2)}`;
  const labels = SCALE.map((v, i) => {
    const [x, y] = gPoint(i / (SCALE.length - 1), G.r - 44);
    return `<text x="${x.toFixed(1)}" y="${(y + 4).toFixed(1)}" text-anchor="middle" class="g-lbl">${v}</text>`;
  }).join("");
  const ticks = Array.from({ length: (SCALE.length - 1) * 4 + 1 }, (_, i) => {
    const f = i / ((SCALE.length - 1) * 4), major = i % 4 === 0;
    const [x1, y1] = gPoint(f, G.r - 14), [x2, y2] = gPoint(f, G.r - (major ? 22 : 18));
    return `<line x1="${x1.toFixed(1)}" y1="${y1.toFixed(1)}" x2="${x2.toFixed(1)}" y2="${y2.toFixed(1)}" class="g-tick ${major ? "major" : ""}"/>`;
  }).join("");
  return `<div class="speedo" id="speedo">
    <div class="speedo-dial">
      <svg viewBox="0 0 320 290" class="g-svg">
        <defs>
          <linearGradient id="g-down" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#1fb5e8"/><stop offset="1" stop-color="#2dd4a7"/></linearGradient>
          <linearGradient id="g-up" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#8b5cf6"/><stop offset="1" stop-color="#d946ef"/></linearGradient>
          <filter id="g-glow"><feGaussianBlur stdDeviation="4" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>
        </defs>
        <path d="${arc}" class="g-track"/>
        <path d="${arc}" class="g-fill" id="g-fill" stroke="url(#g-down)" stroke-dasharray="0 ${ARC_LEN}" filter="url(#g-glow)" style="opacity:0"/>
        ${ticks}${labels}
        <g id="g-needle" class="g-needle" style="transform: rotate(-120deg)">
          <polygon points="${G.cx - 5},${G.cy} ${G.cx},${G.cy - G.r + 30} ${G.cx + 5},${G.cy}" class="g-needle-body"/>
        </g>
        <circle cx="${G.cx}" cy="${G.cy}" r="12" class="g-hub"/>
        <text x="${G.cx}" y="${G.cy + 62}" text-anchor="middle" class="g-num" id="g-num">0</text>
        <text x="${G.cx}" y="${G.cy + 84}" text-anchor="middle" class="g-unit" id="g-unit">Mbps</text>
      </svg>
      <button class="go-btn" id="go"><span>GO</span></button>
    </div>
    <div class="speedo-results">
      <div class="sr" id="sr-ping"><div class="sr-h"><span class="sr-ic ping">◷</span>PING <small>ms</small></div><div class="sr-v">—</div></div>
      <div class="sr" id="sr-down"><div class="sr-h"><span class="sr-ic down">↓</span>DOWNLOAD <small>Mbps</small></div><div class="sr-v">—</div></div>
      <div class="sr" id="sr-up"><div class="sr-h"><span class="sr-ic up">↑</span>UPLOAD <small>Mbps</small></div><div class="sr-v">—</div></div>
    </div>
    <div class="speedo-status muted small" id="g-status"></div>
  </div>`;
}
function fmtMbps(v) { return v == null ? "—" : v >= 100 ? Math.round(v) : v.toFixed(1); }
function setGauge(v, phase) {
  const f = gFrac(v);
  const needle = $("#g-needle"); if (!needle) return;
  needle.style.transform = `rotate(${-G.sweep / 2 + f * G.sweep}deg)`;
  const fill = $("#g-fill");
  fill.setAttribute("stroke-dasharray", `${(f * ARC_LEN).toFixed(1)} ${ARC_LEN}`);
  fill.style.opacity = f > 0.003 ? 1 : 0;
  fill.setAttribute("stroke", phase === "upload" ? "url(#g-up)" : "url(#g-down)");
  $("#g-num").textContent = fmtMbps(v || 0);
  $("#speedo").dataset.phase = phase || "";
}
function setResults(r) {
  const put = (id, v, active) => { const e = $(id); if (!e) return; e.querySelector(".sr-v").textContent = v; e.classList.toggle("active", !!active); };
  put("#sr-ping", r.ping == null ? "—" : Math.round(r.ping), r.phase === "ping");
  put("#sr-down", fmtMbps(r.down), r.phase === "download");
  put("#sr-up", fmtMbps(r.up), r.phase === "upload");
}
let gaugePoll = null;
function startGaugePolling() {
  clearInterval(gaugePoll);
  $("#speedo").classList.add("running");
  gaugePoll = setInterval(async () => {
    if (!$("#speedo")) return clearInterval(gaugePoll);
    let x; try { x = await api("/speedtest/live"); } catch { return; }
    const phaseText = { ping: "Measuring ping…", download: "Testing download…", upload: "Testing upload…" }[x.phase] || "";
    $("#g-status").textContent = phaseText;
    if (x.phase === "download" || x.phase === "upload") setGauge(x.mbps, x.phase);
    else setGauge(0, x.phase);
    setResults(x);
    const liveBox = { download: "#sr-down", upload: "#sr-up" }[x.phase];
    if (liveBox && x.running) $(liveBox + " .sr-v").textContent = fmtMbps(x.mbps);
    if (!x.running) {
      clearInterval(gaugePoll);
      $("#speedo").classList.remove("running");
      setGauge(0, "");
      if (x.phase === "error") { $("#g-status").textContent = "The test failed — check the internet connection and try again."; }
      else { $("#g-status").textContent = "Done."; setTimeout(renderHealth, 1500); }
    }
  }, 300);
}

// ------------------------------------------------------------ sites page
let sitesTab = "blocked";
async function renderSites() {
  await loadBasics();
  view.innerHTML = `
    <h1>Blocked & allowed sites</h1>
    <p class="sub">Which websites your rules and block lists block or allow. This shows your settings — NetWatch doesn't keep a history of the sites anyone visits.</p>
    <div class="panel"><h2>Check a site</h2>
      <div class="row"><input type="text" id="c-domain" placeholder="e.g. instagram.com" class="grow">
        <select id="c-dev"><option value="">Any device (no device rules)</option>${devicesCache.filter(d => d.kind !== "router" && d.kind !== "server").map(d => `<option value="${esc(d.mac)}">${ICONS[d.kind] || ""} ${esc(d.display_name)}</option>`).join("")}</select>
        <button class="btn primary" id="c-go">Check</button></div>
      <div id="c-out" style="margin-top:12px"></div></div>
    <div class="chips" id="s-tabs" style="margin-bottom:14px">
      <button class="chip ${sitesTab === "blocked" ? "on" : ""}" data-t="blocked">⛔ Blocked</button>
      <button class="chip ${sitesTab === "allowed" ? "on" : ""}" data-t="allowed">✅ Allowed</button></div>
    <div id="s-body"><div class="loading">Loading…</div></div>`;
  $("#s-tabs").onclick = e => { if (e.target.dataset.t) { sitesTab = e.target.dataset.t; renderSites(); } };
  const check = async () => {
    const domain = $("#c-domain").value.trim(); if (!domain) return;
    try {
      const r = await api("/rules/check", { method: "POST", body: { domain, mac: $("#c-dev").value || null } });
      const forDev = $("#c-dev").value;
      $("#c-out").innerHTML = `<div class="alert ${r.blocked ? "bad" : "ok"}"><b>${esc(r.domain)}</b> is <b>${r.blocked ? "BLOCKED" : "ALLOWED"}</b> right now
          ${forDev ? "for " + esc(devName(forDev)) : ""} — ${esc(r.reason)}.
          ${r.lists ? `<div class="small" style="margin-top:4px">Matched ${r.lists.map(h => `<b>${esc(h.entry)}</b> on ${esc(h.list)}`).join(", ")}</div>` : ""}</div>
        <div class="row">
          ${r.blocked && r.kind === "list" ? `<button class="btn" id="c-allow">✅ Allow ${esc(r.domain)}</button>` : ""}
          ${r.blocked && r.kind === "block_rule" ? `<button class="btn" id="c-rule">Edit the rule</button>` : ""}
          ${!r.blocked && r.kind !== "allow_rule" ? `<button class="btn" id="c-block">⛔ Block ${esc(r.domain)}</button>` : ""}
          ${r.kind === "allow_rule" ? `<button class="btn" id="c-rule">Edit the allow rule</button>` : ""}
          ${r.kind === "paused" || r.kind === "limit" ? `<a class="btn" href="#/device/${encodeURIComponent(forDev)}">Open device</a>` : ""}
        </div>`;
      const devs = forDev ? [forDev] : "*";
      if ($("#c-allow")) $("#c-allow").onclick = () => ruleForm({ action: "allow", domain: r.domain, devices: devs }, () => { renderSites(); });
      if ($("#c-block")) $("#c-block").onclick = () => ruleForm({ action: "block", domain: r.domain, devices: devs }, () => { renderSites(); });
      if ($("#c-rule")) $("#c-rule").onclick = async () => { rulesCache = await api("/rules"); ruleForm(rulesCache.find(x => x.id === r.rule_id), renderSites); };
    } catch (e) { $("#c-out").innerHTML = `<div class="alert">${esc(e.message)}</div>`; }
  };
  $("#c-go").onclick = check;
  $("#c-domain").onkeydown = e => { if (e.key === "Enter") check(); };
  sitesTab === "allowed" ? drawAllowed() : drawBlocked();
}

async function drawAllowed() {
  const r = await api("/sites?kind=allowed");
  $("#s-body").innerHTML = `<div class="panel"><div class="row spread"><h2>Always allowed</h2><button class="btn primary" id="a-add">+ Allow a site</button></div>
    <p class="muted" style="margin-top:0">Allowed sites are never blocked by block lists — use this when a list blocks something you need (a bank, a game, a work site).
      Pause, time limits and "block the entire internet" rules still apply.</p>
    ${rulesTable(r.rules)}</div>`;
  $("#a-add").onclick = () => ruleForm({ action: "allow" }, renderSites);
  bindRuleButtons(renderSites);
}

let blockedQ = "";
async function drawBlocked(offset = 0) {
  const r = await api(`/sites?kind=blocked&q=${encodeURIComponent(blockedQ)}&offset=${offset}&limit=100`);
  if (offset === 0) {
    $("#s-body").innerHTML = `
      <div class="panel"><div class="row spread"><h2>Your blocked sites</h2><button class="btn primary" id="b-add">+ Block a site</button></div>
        ${rulesTable(r.rules)}</div>
      <div class="panel"><h2>Sites on your block lists</h2>
        <p class="muted" style="margin-top:0">${r.lists.length ? `${r.list_total.toLocaleString()} sites from ${r.lists.length} switched-on list${r.lists.length === 1 ? "" : "s"}: ${r.lists.map(l => `<b>${esc(l.name)}</b> (${l.count.toLocaleString()}${l.devices === "*" ? "" : ", some devices"})`).join(", ")}.`
          : `No block lists are switched on. Turn some on in the <a href="#/blocker">Blocker</a> page.`} Subdomains of each site are blocked too.</p>
        <input type="search" id="b-q" placeholder="Search all lists, e.g. tiktok, casino, .xyz" value="${esc(blockedQ)}" style="width:100%">
        <div class="muted small" id="b-count" style="margin:8px 0"></div>
        <div id="b-list"></div>
        <div class="row" style="justify-content:center;margin-top:10px"><button class="btn small" id="b-more" style="display:none">Show more</button></div>
      </div>`;
    $("#b-add").onclick = () => ruleForm({ action: "block" }, renderSites);
    bindRuleButtons(renderSites);
    let t;
    $("#b-q").oninput = e => { clearTimeout(t); t = setTimeout(() => { blockedQ = e.target.value; drawBlockedResults(0); }, 300); };
  }
  showBlockedResults(r, offset);
}
async function drawBlockedResults(offset) {
  const r = await api(`/sites?kind=blocked&q=${encodeURIComponent(blockedQ)}&offset=${offset}&limit=100`);
  showBlockedResults(r, offset);
}
function showBlockedResults(r, offset) {
  const q = blockedQ.trim();
  if (q.length < 2) {
    $("#b-count").textContent = "Type at least 2 letters to search.";
    $("#b-list").innerHTML = ""; $("#b-more").style.display = "none"; return;
  }
  $("#b-count").textContent = r.matches ? `${r.matches.toLocaleString()} blocked site${r.matches === 1 ? "" : "s"} match${r.matches === 1 ? "es" : ""} "${q}"` : `No blocked sites match "${q}" — it isn't on any of your switched-on lists.`;
  const rows = r.items.map(i => `<tr><td class="mono">${esc(i.domain)}</td><td class="muted small hide-sm">${i.lists.map(esc).join(", ")}</td>
    <td style="text-align:right"><button class="btn small" data-allow="${esc(i.domain)}">Allow</button></td></tr>`).join("");
  if (offset === 0) $("#b-list").innerHTML = r.items.length ? `<table><tr><th>Site</th><th class="hide-sm">On list</th><th></th></tr><tbody id="b-rows">${rows}</tbody></table>` : "";
  else $("#b-rows").insertAdjacentHTML("beforeend", rows);
  const shown = offset + r.items.length;
  $("#b-more").style.display = shown < r.matches ? "" : "none";
  $("#b-more").onclick = () => drawBlockedResults(shown);
  $$("[data-allow]").forEach(b => b.onclick = () => ruleForm({ action: "allow", domain: b.dataset.allow }, renderSites));
}

// ------------------------------------------------------ list site viewer
async function viewListSites(id) {
  let offset = 0, q = "";
  openModal(`<div class="row spread"><h2 id="lv-title" style="margin:0">Sites on this list</h2><button class="btn small" onclick="closeModal()">Close</button></div>
    <div class="muted small" id="lv-links" style="margin:6px 0 12px"></div>
    <input type="search" id="lv-q" placeholder="Search, e.g. instagram or .xyz" style="width:100%">
    <div class="muted small" id="lv-count" style="margin:8px 0"></div>
    <div id="lv-list" class="lv-list"></div>
    <div class="row" style="justify-content:center;margin-top:10px"><button class="btn small" id="lv-more">Show more</button></div>`);
  $("#modal-box").classList.add("wide");
  const load = async (append) => {
    const r = await api(`/lists/${id}/domains?q=${encodeURIComponent(q)}&offset=${offset}&limit=200`);
    $("#lv-title").textContent = r.name;
    $("#lv-links").innerHTML = `${r.homepage ? `<a href="${esc(r.homepage)}" target="_blank" rel="noopener">List website ↗</a> · ` : ""}<a href="${esc(r.url || "")}" target="_blank" rel="noopener">Original list file ↗</a>${r.updated ? " · downloaded " + ago(r.updated) : ""}`;
    if (!r.downloaded) { $("#lv-list").innerHTML = `<div class="empty">Not downloaded yet. Turn the list on and wait a moment.</div>`; $("#lv-more").style.display = "none"; return; }
    $("#lv-count").textContent = q ? `${r.matches.toLocaleString()} of ${r.total.toLocaleString()} sites match` : `${r.total.toLocaleString()} sites — subdomains of each are blocked too`;
    const html = r.items.map(d => `<div class="mono">${esc(d)}</div>`).join("");
    $("#lv-list").innerHTML = append ? $("#lv-list").innerHTML + html : (html || `<div class="empty">Nothing matches.</div>`);
    offset += r.items.length;
    $("#lv-more").style.display = offset < r.matches ? "" : "none";
  };
  let t;
  $("#lv-q").oninput = e => { clearTimeout(t); t = setTimeout(() => { q = e.target.value; offset = 0; load(false); }, 250); };
  $("#lv-more").onclick = () => load(true);
  load(false);
}

// ---------------------------------------------------------------- health
function lineChart(points, key, color, unit) {
  const vals = points.map(p => p[key]).filter(v => v != null);
  if (vals.length < 2) return `<div class="empty">Not enough data yet — check back in an hour.</div>`;
  const W = 800, H = 160, max = Math.max(...vals) * 1.15, n = points.length;
  const x = i => i / (n - 1) * W, y = v => H - v / max * H;
  let d = "", started = false;
  points.forEach((p, i) => {
    if (p[key] == null) { started = false; return; }
    d += (started ? "L" : "M") + x(i).toFixed(1) + "," + y(p[key]).toFixed(1); started = true;
  });
  const downs = points.map((p, i) => !p.ok ? `<rect x="${(x(i) - W / n / 2).toFixed(1)}" y="0" width="${(W / n + 1).toFixed(1)}" height="${H}" fill="rgba(240,86,106,.25)"/>` : "").join("");
  const labels = [0, Math.floor(n / 2), n - 1].map(i => `<span>${clock(points[i].ts)}</span>`).join("");
  return `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" class="line">${downs}
    <path d="${d}" fill="none" stroke="${color}" stroke-width="2" vector-effect="non-scaling-stroke"/></svg>
    <div class="row spread muted small">${labels}</div>
    <div class="muted small">Peak ${Math.round(Math.max(...vals))} ${unit} · typical ${Math.round(vals.slice().sort((a, b) => a - b)[Math.floor(vals.length / 2)])} ${unit}</div>`;
}

function usagePanel(u) {
  const st = u.state;
  if (st.status !== "ok" && !u.days.some(d => d.rx || d.tx)) {
    return `<div class="panel"><h2>Data usage</h2>
      <div class="alert">${st.status === "searching" || st.status === "starting" ? "Looking for your router's data counters…" : esc(st.error || "Your router didn't answer.")}</div>
      <p style="margin-top:0">NetWatch can get the total data used from your router in two ways:</p>
      <ol style="padding-left:20px">
        <li><b>UPnP</b> (no password needed): on the router page find <b>Application → UPnP</b>, tick <b>Enable</b> and save.</li>
        <li><b>Router login</b> (ZTE routers like the F670L): add the router's username and password in <a href="#/settings">Settings → Data usage</a> and press <b>Test router login</b>.</li>
      </ol>
      <button class="btn" id="u-retry">↻ Try again</button></div>`;
  }
  const cyc = u.cycle, total = cyc.rx + cyc.tx, cap = u.cap_gb * 1e9;
  const max = Math.max(1, ...u.days.map(d => d.rx + d.tx));
  const avg = u.days.slice(0, -1).reduce((a, d) => a + d.rx + d.tx, 0) / Math.max(1, u.days.length - 1);
  const METHOD = { upnp: "Read from the router (UPnP)", zte_wan: "Read from the router's internet counters",
    zte_lan: "Estimate from the router's LAN ports + Wi‑Fi" };
  const note = st.method === "zte_lan" ? `<div class="alert" style="margin:10px 0 0">≈ This is an <b>estimate</b>: your router doesn't show internet totals, so NetWatch adds up its LAN ports and Wi‑Fi networks. Traffic between a wired device and a Wi‑Fi device at home on the ground floor (e.g. Plex from Unraid to a phone on the ZTE Wi‑Fi) is counted as well, so the real internet usage can be a bit lower.</div>` : "";
  return `<div class="panel"><div class="row spread"><h2>Data usage — whole network ${st.method === "zte_lan" ? '<span class="badge new">ESTIMATE</span>' : ""}</h2>
      ${st.status === "ok" ? `<span class="muted small"><span class="dot on"></span>${st.method && st.method.startsWith("zte") ? "Average" : "Live"}: ↓ ${st.rx_rate.toFixed(1)} Mbps · ↑ ${st.tx_rate.toFixed(1)} Mbps</span>` : `<span class="badge blk">${esc(st.error || "router not answering")}</span>`}</div>
    <div class="stats" style="margin-top:6px">
      <div class="stat flat"><div class="v">${bytes(u.today.rx + u.today.tx)}</div><div class="l">Today · ↓ ${bytes(u.today.rx)} ↑ ${bytes(u.today.tx)}</div></div>
      <div class="stat flat"><div class="v">${bytes(total)}</div><div class="l">This month (since ${new Date(cyc.start + "T12:00").toLocaleDateString([], { day: "numeric", month: "short" })}) · ↓ ${bytes(cyc.rx)} ↑ ${bytes(cyc.tx)}</div>
        ${cap ? `<div class="meter"><div style="width:${Math.min(100, total / cap * 100)}%"></div></div><div class="muted small" style="margin-top:4px">${Math.round(total / cap * 100)}% of ${u.cap_gb} GB limit</div>` : ""}</div>
      <div class="stat flat"><div class="v">${bytes(avg)}</div><div class="l">Daily average (30 days)</div></div>
    </div>
    <div class="chart usage">${u.days.map((d, i) => `<div class="bar">
      <div class="stack" style="height:${Math.max(0.5, (d.rx + d.tx) / max * 100)}%" data-tip="${new Date(d.day + "T12:00").toLocaleDateString([], { day: "numeric", month: "short" })}: ↓ ${bytes(d.rx)} ↑ ${bytes(d.tx)}">
        <div class="seg up" style="flex:${d.tx}"></div><div class="seg" style="flex:${d.rx || (d.tx ? 0 : 1)}"></div></div>
      <div class="lbl">${i % 5 === 4 || i === u.days.length - 1 ? (i === u.days.length - 1 ? "Today" : new Date(d.day + "T12:00").getDate()) : ""}</div></div>`).join("")}</div>
    <div class="row muted small" style="margin-top:6px"><span class="key"></span> Download <span class="key up"></span> Upload
      <span style="margin-left:auto">${esc(METHOD[st.method] || "")}${st.last ? " · updated " + ago(st.last) : ""} · whole network, not per device</span></div>
    ${note}
    ${u.months.length > 1 ? `<table style="margin-top:12px"><tr><th>Month</th><th>Download</th><th>Upload</th><th>Total</th></tr>
      ${u.months.map(m => `<tr><td>${new Date(m.month + "-15").toLocaleDateString([], { month: "long", year: "numeric" })}</td><td>${bytes(m.rx)}</td><td>${bytes(m.tx)}</td><td><b>${bytes(m.rx + m.tx)}</b></td></tr>`).join("")}</table>` : ""}
  </div>`;
}

async function renderHealth() {
  const [h, u] = await Promise.all([api("/health"), api("/usage")]);
  const s = h.state;
  const tests = h.speedtests.filter(t => !t.error);
  const last = tests[tests.length - 1];
  const maxSpeed = Math.max(10, ...tests.map(t => Math.max(t.down, t.up)));
  view.innerHTML = `
    <h1>Internet</h1>
    <p class="sub">Data used, connection checks every minute, and speed tests.</p>
    ${s.online === false ? `<div class="alert bad">❌ The internet is down since ${clock(s.since)}. ${s.router_ms != null ? "Your router is answering, so the problem is probably on Netplus's side." : "Your router isn't answering either — check it has power and the lights are normal."}</div>`
      : s.online ? `<div class="alert ok">✓ Internet is working${s.since ? " — up since " + fmtWhen(s.since) : ""}.</div>` : `<div class="alert">Checking the connection…</div>`}
    <div class="stats">
      <div class="stat"><div class="v">${h.uptime.day}%</div><div class="l">Uptime today (24 h)</div></div>
      <div class="stat"><div class="v">${h.uptime.week}%</div><div class="l">Uptime 7 days · ${h.outages_week} outages</div></div>
      <div class="stat"><div class="v">${s.internet_ms != null ? Math.round(s.internet_ms) + " ms" : "—"}</div><div class="l">Ping to internet</div></div>
      <div class="stat"><div class="v">${s.router_ms != null ? s.router_ms.toFixed(1) + " ms" : "—"}</div><div class="l">Ping to router</div></div>
    </div>
    ${usagePanel(u)}
    <div class="panel"><h2>Speed test</h2>
      ${speedGauge()}
      <h2 style="margin-top:22px">History</h2>
      ${tests.length ? `<div class="chart speed">${tests.map((t, i) => `<div class="bar">
        <div class="pair"><div class="fill" style="height:${t.down / maxSpeed * 100}%" data-tip="⬇ ${Math.round(t.down)} Mbps"></div>
        <div class="fill up" style="height:${t.up / maxSpeed * 100}%" data-tip="⬆ ${Math.round(t.up)} Mbps"></div></div>
        <div class="lbl">${i === 0 || new Date(t.ts * 1000).getDate() !== new Date(tests[i - 1].ts * 1000).getDate() ? new Date(t.ts * 1000).getDate() + " " + new Date(t.ts * 1000).toLocaleDateString([], { month: "short" }) : ""}</div></div>`).join("")}</div>
        <div class="row muted small" style="margin-top:6px"><span class="key"></span> Download <span class="key up"></span> Upload</div>`
        : `<div class="empty">No speed tests yet.</div>`}
      ${h.speedtests.length && h.speedtests[h.speedtests.length - 1].error ? `<div class="muted small" style="color:var(--red)">Last test failed: ${esc(h.speedtests[h.speedtests.length - 1].error)}</div>` : ""}
      <p class="muted small">Each test downloads and uploads for about 20 seconds using Cloudflare's speed test, so it uses some data and briefly slows other devices. Change how often it runs in Settings.</p>
    </div>
    <div class="panel"><h2>Ping to the internet, last 24 hours</h2>${lineChart(h.chart, "ms", "var(--accent2)", "ms")}
      <div class="muted small">Red areas are times the internet was down.</div></div>
    <div class="panel"><div class="row spread"><h2>Outages</h2><a class="btn small" href="/api/export/outages.csv">⬇ Download log</a></div>
      ${h.outages.length ? `<table><tr><th>Started</th><th>Lasted</th></tr>${h.outages.map(o => `<tr><td>${fmtWhen(o.start)}</td>
        <td>${o.end ? dur(o.duration) : '<span class="badge blk">still down</span> ' + dur(o.duration)}</td></tr>`).join("")}</table>
        <p class="muted small">You can share this log with Netplus as proof when you complain about outages.</p>`
        : `<div class="empty">No outages recorded. 🎉</div>`}</div>`;
  if (last) {
    setResults({ ping: last.ping, down: last.down, up: last.up });
    $("#g-status").textContent = `Last test ${ago(last.ts)}`;
  }
  if (s.speedtest_running) startGaugePolling();
  if ($("#u-retry")) $("#u-retry").onclick = async () => { await api("/usage/retry", { method: "POST" }); toast("Looking for the router… check back in a few seconds"); setTimeout(renderHealth, 6000); };
  $("#go").onclick = async () => {
    await api("/speedtest", { method: "POST" });
    setResults({ ping: null, down: null, up: null, phase: "ping" });
    startGaugePolling();
  };
}

// -------------------------------------------------------------- settings
async function renderSettings() {
  const [s, st] = await Promise.all([api("/settings"), api("/status")]);
  const ip = (st.net && st.net.ip) || "YOUR-UNRAID-IP";
  const tog = (key, label) => `<label class="inline"><label class="switch"><input type="checkbox" data-set="${key}" ${s[key] === "1" ? "checked" : ""}><span></span></label> ${label}</label>`;
  view.innerHTML = `
    <h1>Settings</h1><p class="sub">NetWatch version <b>${esc(st.version)}</b></p>
    <div class="panel"><h2>Phone alerts</h2>
      <p class="muted" style="margin-top:0">Get alerts on your phone through Telegram, ntfy, or both.</p>
      <div class="two">
        <div><div class="field"><label>Telegram bot token</label><div class="row"><input type="password" id="s-tgt" class="grow" value="" autocomplete="off" placeholder="${s.telegram_token_set ? "•••••• saved — type to change" : "123456:ABC-DEF…"}">${s.telegram_token_set ? `<button class="btn small" data-clear="s-tgt">remove</button>` : ""}</div></div>
          <div class="field"><label>Telegram chat ID</label><input type="text" id="s-tgc" value="${esc(s.telegram_chat)}" placeholder="e.g. 987654321"></div>
          <details class="muted small"><summary>How to set up Telegram</summary><ol>
            <li>In Telegram, message <b>@BotFather</b>, send <span class="mono">/newbot</span> and follow the steps. Copy the token it gives you.</li>
            <li>Open your new bot and press <b>Start</b>.</li>
            <li>Message <b>@userinfobot</b> to get your chat ID (a number).</li></ol></details></div>
        <div><div class="field"><label>ntfy link</label><div class="row"><input type="password" id="s-ntfy" class="grow" value="" autocomplete="off" placeholder="${s.ntfy_url_set ? "•••••• saved — type to change" : "https://ntfy.sh/my-secret-topic-name"}">${s.ntfy_url_set ? `<button class="btn small" data-clear="s-ntfy">remove</button>` : ""}</div></div>
          <details class="muted small"><summary>How to set up ntfy</summary><ol>
            <li>Install the <b>ntfy</b> app from the Play Store.</li>
            <li>Tap <b>+</b> and subscribe to a topic with a long, hard-to-guess name.</li>
            <li>Paste <span class="mono">https://ntfy.sh/</span> + that name here. If you run ntfy on Unraid, use its address instead — then you also get the "internet down" alert while the internet is down.</li></ol></details></div>
      </div>
      <div class="alert-toggles">
        ${tog("alert_new_device", "New device joins the Wi‑Fi")}
        ${tog("alert_internet", "Internet goes down / comes back")}
        ${tog("alert_offline", "Watched devices go offline (turn on per device in Edit)")}
        ${tog("alert_ip_conflict", "IP address conflicts")}
      </div>
      <div class="field" style="margin-top:12px"><label>Alert when download speed is below (Mbps, 0 = off)</label><input type="number" id="s-slow" min="0" value="${esc(s.alert_speed_below)}" style="width:120px"></div>
      <button class="btn" id="s-test">🔔 Send test alert</button> <span class="muted small">(save first)</span>
    </div>
    <div class="panel"><h2>Scanning & speed tests</h2>
      <div class="two-f">
        <div class="field"><label>Scan every (seconds)</label><input type="number" id="s-int" min="15" max="3600" value="${esc(s.scan_interval)}"></div>
        <div class="field"><label>Offline after this many missed scans</label><input type="number" id="s-off" min="1" max="30" value="${esc(s.offline_after)}"></div>
        <div class="field"><label>Run a speed test every (hours, 0 = never)</label><input type="number" id="s-sth" min="0" max="168" value="${esc(s.speedtest_hours)}"></div>
      </div>
      <div class="muted small">Phones go quiet to save battery, so 3–5 missed scans avoids them flickering offline. Speed tests use data — every 6 hours is a good balance.</div>
    </div>
    <div class="panel"><h2>Data usage</h2>
      <div class="two-f">
        <div class="field"><label>Monthly data limit (GB, 0 = none)</label><input type="number" id="s-cap" min="0" value="${esc(s.data_cap_gb)}"></div>
        <div class="field"><label>Billing month starts on day</label><input type="number" id="s-bill" min="1" max="28" value="${esc(s.billing_day)}"></div>
        <div class="field"><label>Router UPnP address (leave empty = automatic)</label><input type="text" id="s-upnp" value="${esc(s.upnp_location)}" placeholder="http://192.168.0.1:…/….xml"></div>
      </div>
      <h3 class="sub-h">Router login <span class="muted small">— used when UPnP isn't available (ZTE F670L and similar)</span></h3>
      <div class="two-f">
        <div class="field"><label>Router username</label><input type="text" id="s-ruser" value="${esc(s.router_user)}" placeholder="e.g. user or admin" autocomplete="off"></div>
        <div class="field"><label>Router password</label><input type="password" id="s-rpass" value="" placeholder="${s.router_password_set ? "•••••• saved — type to change" : "Router web page password"}" autocomplete="new-password"></div>
        <div class="field"><label>Router address (empty = automatic)</label><input type="text" id="s-rhost" value="${esc(s.router_host)}" placeholder="${esc((st.net && st.net.gateway) || "192.168.0.1")}"></div>
        <div class="field"><label>Check every (minutes)</label><input type="number" id="s-rpoll" min="1" max="60" value="${esc(s.router_poll_minutes)}"></div>
      </div>
      <div class="row"><button class="btn" id="s-rtest">🔌 Test router login</button><span class="muted small">Uses the details typed above (you don't need to save first).</span></div>
      <div id="s-rout" style="margin-top:10px"></div>
      <div class="muted small">Same login you use at the router's web page. Many ZTE routers allow only one person logged in at a time, so NetWatch logs in briefly every few minutes and logs out again — if the router page in your browser logs you out, that's why. A longer interval avoids it.</div>
      <div class="muted small">You get an alert at 80% and 100% of the limit (if phone alerts are set up). Netplus plans are usually unlimited with a fair-use limit — enter that here if you have one.</div>
    </div>
    <div class="panel" id="dhcp-panel"><h2>DHCP server</h2><div class="muted">Loading…</div></div>
    <div class="panel"><h2>Blocker</h2>
      <div class="field"><label>Upstream DNS servers (comma separated)</label><input type="text" id="s-dns" value="${esc(s.upstream_dns)}">
        <div class="muted small" style="margin-top:4px">Allowed requests are passed to these. 1.1.1.1 is Cloudflare, 8.8.8.8 is Google.</div></div>
      ${tog("dns_enabled", "Blocker turned on (restart the container after changing)")}
    </div>
    <button class="btn primary" id="s-save">Save settings</button>

    <div class="panel" style="margin-top:20px"><h2>Download your data</h2>
      <p class="muted" style="margin-top:0">Devices, daily online time (last 90 days), data usage, internet outages and speed tests.</p>
      <div class="row"><a class="btn primary" href="/api/export.xlsx">⬇ Excel file (all sheets)</a>
        <a class="btn" href="/api/export/devices.csv">Devices CSV</a><a class="btn" href="/api/export/data-usage.csv">Data usage CSV</a><a class="btn" href="/api/export/online-time.csv">Online time CSV</a>
        <a class="btn" href="/api/export/outages.csv">Outages CSV</a><a class="btn" href="/api/export/speedtests.csv">Speed tests CSV</a></div>
    </div>
    <div class="panel"><h2>Install on your phone</h2>
      <p class="muted" style="margin-top:0">Open NetWatch in Chrome on your Android phone, tap <b>⋮</b> → <b>Add to Home screen</b> (or <b>Install app</b>). It opens full-screen like an app.
      For the full app experience (and access from outside home), open it through your Tailscale or Cloudflare address with https.</p>
      <button class="btn" id="install" style="${window._installPrompt ? "" : "display:none"}">📲 Install NetWatch</button>
    </div>
    <div class="panel"><h2>Setup guide: make your devices use the blocker</h2>
      <ol style="padding-left:20px;margin:0">
        <li>Open your ZTE router's page (usually <span class="mono">192.168.1.1</span>) and log in with the admin details from the sticker or from Netplus.</li>
        <li>Go to <b>Local Network → LAN → DHCP Server</b> (on some models <b>Network → LAN → DHCP</b>).</li>
        <li>Set <b>Primary DNS</b> to <span class="mono">${esc(ip)}</span>. Leave Secondary DNS empty or set it to the same address — any other server there lets devices skip the blocker.</li>
        <li>Save, then reconnect devices to Wi‑Fi (or wait a few hours) so they get the new setting.</li>
        <li>On Android phones turn off <b>Settings → Private DNS</b>, and in Chrome turn off <b>Use secure DNS</b>, otherwise they skip the blocker, pause and time limits.</li>
      </ol>
      <p class="muted small">If your Unraid server is off, devices set this way can't open websites. If that happens, change the router's DNS back to automatic.</p>
    </div>
    ${st.password_required === false ? "" : `<p><button class="btn small" id="logout">Log out</button></p>`}`;
  $("#s-save").onclick = async () => {
    const body = { scan_interval: $("#s-int").value, offline_after: $("#s-off").value, speedtest_hours: $("#s-sth").value,
      upstream_dns: $("#s-dns").value, telegram_token: secretValue("s-tgt"), telegram_chat: $("#s-tgc").value.trim(),
      ntfy_url: secretValue("s-ntfy"), alert_speed_below: $("#s-slow").value || "0",
      data_cap_gb: $("#s-cap").value || "0", billing_day: $("#s-bill").value || "1", upnp_location: $("#s-upnp").value.trim(),
      router_user: $("#s-ruser").value.trim(), router_password: $("#s-rpass").value, router_host: $("#s-rhost").value.trim(),
      router_poll_minutes: $("#s-rpoll").value || "5" };
    $$("[data-set]").forEach(c => body[c.dataset.set] = c.checked ? "1" : "0");
    try {
      const r = await api("/settings", { method: "PUT", body });
      toast("Saved. " + (s.dns_enabled !== body.dns_enabled ? r.note : ""));
      if (body.router_password) { $("#s-rpass").value = ""; $("#s-rpass").placeholder = "•••••• saved — type to change"; }
      if (body.router_user) api("/usage/retry", { method: "POST" }).catch(() => {});
      Object.assign(s, body);
    } catch (e) { toast(e.message); }
  };
  renderDhcpPanel();
  // Saved secrets are not shown. Empty field = keep it; "remove" = clear it.
  clearedSecrets.clear();
  $$("[data-clear]").forEach(b => b.onclick = () => { clearedSecrets.add(b.dataset.clear); $("#" + b.dataset.clear).placeholder = "will be removed when you save"; b.remove(); });
  $("#s-rtest").onclick = async () => {
    const out = $("#s-rout");
    out.innerHTML = `<div class="alert">Logging in to the router… (takes up to 30 seconds)</div>`;
    try {
      const r = await api("/usage/router-test", { method: "POST", body: { user: $("#s-ruser").value.trim(),
        password: $("#s-rpass").value || null, host: $("#s-rhost").value.trim() || null } });
      const report = JSON.stringify(r, null, 1);
      out.innerHTML = `<div class="alert ${r.ok ? "ok" : "bad"}">${r.ok ? "✓" : "✕"} ${esc(r.result)}
        ${r.ok ? "<br>Press <b>Save settings</b> to start tracking." : ""}</div>
        <details class="small"><summary>Technical report (send this to me if something looks wrong)</summary>
        <pre class="report">${esc(report)}</pre><button class="btn small" id="s-rcopy">Copy report</button></details>`;
      $("#s-rcopy").onclick = () => { navigator.clipboard?.writeText(report); toast("Report copied"); };
    } catch (e) { out.innerHTML = `<div class="alert bad">✕ ${esc(e.message)}</div>`; }
  };
  $("#s-test").onclick = async () => {
    try { const r = await api("/notify/test", { method: "POST" }); toast("Sent to " + r.sent.join(" and ")); }
    catch (e) { toast(e.message); }
  };
  $("#install").onclick = async () => { if (window._installPrompt) { window._installPrompt.prompt(); window._installPrompt = null; } };
  if ($("#logout")) $("#logout").onclick = async () => { await api("/logout", { method: "POST" }); location.reload(); };
}

// Saved secrets (tokens, links) are never shown. Empty field = keep; "remove" = clear.
const clearedSecrets = new Set();
function secretValue(id) {
  const v = $("#" + id).value.trim();
  return v || (clearedSecrets.has(id) ? "" : "__keep__");
}

// ------------------------------------------------------------ dhcp panel
async function renderDhcpPanel() {
  const box = $("#dhcp-panel"); if (!box) return;
  let d; try { d = await api("/dhcp"); } catch (e) { box.innerHTML = `<h2>DHCP server</h2><div class="alert">${esc(e.message)}</div>`; return; }
  const c = d.config, st = d.state, on = c.enabled;
  const statusLine = on ? (st.running ? `<div class="alert ok">✓ NetWatch is handing out IP addresses (${c.start} – ${c.end}). ${d.leases.length} devices have an address from it.</div>`
      : `<div class="alert bad">✕ DHCP server is switched on but not running: ${esc(st.error || "starting…")}</div>`)
    : `<div class="alert">DHCP server is <b>off</b>. Your router is handing out IP addresses.</div>`;
  const others = st.last_check ? (st.other_servers.length ? `<div class="alert bad">Another DHCP server is on: ${st.other_servers.map(o => `<b>${esc(o.server)}</b>`).join(", ")}. Turn off DHCP on your router before switching NetWatch's on.</div>`
      : `<div class="alert ok">✓ No other DHCP server found (checked ${ago(st.last_check)}).</div>`) : "";
  box.innerHTML = `<h2>DHCP server</h2>
    <p class="muted" style="margin-top:0">Let NetWatch hand out IP addresses instead of the router. Then you can give devices fixed IPs, NetWatch learns every device's name,
      and every device uses the blocker automatically. Devices still use your router (${esc(c.gateway || "router")}) to reach the internet.</p>
    ${statusLine}${others}
    <div class="two-f">
      <div class="field"><label>First address</label><input type="text" id="d-start" value="${esc(c.start)}"></div>
      <div class="field"><label>Last address</label><input type="text" id="d-end" value="${esc(c.end)}"></div>
      <div class="field"><label>Lease time (hours)</label><input type="number" id="d-lease" min="0.5" max="720" step="0.5" value="${esc(c.lease_hours)}"></div>
      <div class="field"><label>Gateway (your router)</label><input type="text" id="d-gw" value="${esc(c.gateway)}"></div>
      <div class="field"><label>DNS server given to devices</label><input type="text" id="d-dns" value="${esc(c.dns)}"></div>
      <div class="field"><label>Local domain</label><input type="text" id="d-domain" value="${esc(c.domain)}"></div>
    </div>
    <div class="muted small" style="margin-bottom:10px">Devices with a fixed IP: ${d.reservations.length ? d.reservations.map(r => `${esc(r.display)} → <span class="mono">${esc(r.fixed_ip)}</span>`).join(", ") : "none yet (set one in a device's Edit)"}.
      Devices can be reached by name, e.g. <span class="mono">tv.${esc(c.domain)}</span>.</div>
    <div class="row">
      <button class="btn" id="d-check">🔍 Check for other DHCP servers</button>
      ${on ? `<button class="btn primary" id="d-save">Save DHCP settings</button><button class="btn danger" id="d-off">Turn DHCP server off</button>`
        : `<button class="btn primary" id="d-on">Turn DHCP server on</button><button class="btn" id="d-save">Save without turning on</button>`}
    </div>
    <details class="muted small" ${on ? "" : "open"}><summary>How to switch over safely</summary><ol>
      <li>Press <b>Check for other DHCP servers</b> — it should find your router.</li>
      <li>On the router page go to <b>Local Network → LAN → DHCP Server</b> and turn it <b>off</b>, then save. (On Netplus routers this may need the admin login.) Make sure the Archer C7's DHCP is off too — as an access point it normally is.</li>
      <li>Check again — it should now say no other DHCP server, then press <b>Turn DHCP server on</b>.</li>
      <li>Devices move over when their old address expires; turning Wi‑Fi off and on makes it immediate.</li>
      <li>To undo: turn NetWatch's DHCP off and the router's DHCP back on. <b>If the Unraid server is off for long, new devices can't join</b> until it's back or you turn the router's DHCP on.</li></ol></details>
    ${d.leases.length ? `<details style="margin-top:8px"><summary>Addresses handed out (${d.leases.length})</summary><table style="margin-top:8px"><tr><th>Device</th><th>IP</th><th class="hide-sm">MAC</th><th>Renews in</th></tr>
      ${d.leases.sort((a, b) => a.ip.localeCompare(b.ip, undefined, { numeric: true })).map(l => `<tr><td>${ICONS[l.kind] || ""} ${esc(l.name || "Unknown")}</td><td class="mono">${esc(l.ip)}</td><td class="mono hide-sm">${esc(l.mac)}</td><td>${l.left == null ? "never" : dur(l.left)}</td></tr>`).join("")}</table></details>` : ""}`;
  const body = (enabled, force) => ({ enabled, force: !!force, start: $("#d-start").value.trim(), end: $("#d-end").value.trim(),
    lease_hours: +$("#d-lease").value || 12, gateway: $("#d-gw").value.trim(), dns: $("#d-dns").value.trim(), domain: $("#d-domain").value.trim() });
  const save = async (enabled, force) => {
    try { await api("/dhcp", { method: "PUT", body: body(enabled, force) }); toast(enabled ? "DHCP server is on" : "Saved"); renderDhcpPanel(); }
    catch (e) {
      if (/Another DHCP server/.test(e.message) && confirm(e.message + "\n\nTurn NetWatch's DHCP on anyway? (Not recommended — two DHCP servers cause connection problems.)")) return save(enabled, true);
      toast(e.message);
    }
  };
  $("#d-check").onclick = async () => { $("#d-check").disabled = true; $("#d-check").textContent = "Checking…";
    try { await api("/dhcp/check", { method: "POST" }); } catch (e) { toast(e.message); } renderDhcpPanel(); };
  if ($("#d-on")) $("#d-on").onclick = () => save(true);
  if ($("#d-off")) $("#d-off").onclick = () => { if (confirm("Turn off NetWatch's DHCP server? Turn your router's DHCP back on first, or new devices won't get an address.")) save(false); };
  $("#d-save").onclick = () => save(on);
}

// ----------------------------------------------------------------- router
async function route() {
  clearInterval(refreshTimer);
  const h = location.hash || "#/";
  const section = h.startsWith("#/device") || h === "#/" ? "devices" : h.slice(2).split("/")[0];
  $$("[data-nav]").forEach(a => a.classList.toggle("active", a.dataset.nav === section));
  try {
    if (h.startsWith("#/device/")) await renderDevice(decodeURIComponent(h.slice(9)));
    else if (h.startsWith("#/groups")) await renderGroups();
    else if (h.startsWith("#/blocker")) await renderBlocker();
    else if (h.startsWith("#/sites")) await renderSites();
    else if (h.startsWith("#/health")) { await renderHealth(); refreshTimer = setInterval(() => $("#modal").classList.contains("hidden") && !($("#speedo") && $("#speedo").classList.contains("running")) && renderHealth(), 60000); }
    else if (h.startsWith("#/settings")) await renderSettings();
    else { await renderDevices(); refreshTimer = setInterval(() => { if (!$("#modal").classList.contains("hidden")) return;
      if (document.activeElement && document.activeElement.id === "q") return; renderDevices(); }, 30000); }
  } catch (e) { if (e.message !== "login") view.innerHTML = `<div class="alert">${esc(e.message)}</div>`; }
}
window.addEventListener("hashchange", route);
window.addEventListener("beforeinstallprompt", e => { e.preventDefault(); window._installPrompt = e; const b = $("#install"); if (b) b.style.display = ""; });
if ("serviceWorker" in navigator && window.isSecureContext) navigator.serviceWorker.register("/sw.js").catch(() => {});
(async () => {
  const me = await fetch("/api/me").then(r => r.json()).catch(() => ({ logged_in: true }));
  if (!me.logged_in) showLogin(); else route();
})();
