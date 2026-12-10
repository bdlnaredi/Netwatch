// NetWatch dashboard
const $ = (s, el = document) => el.querySelector(s);
const view = $("#view");
const ICONS = { phone: "📱", computer: "💻", tv: "📺", router: "📡", speaker: "🔊", camera: "📷",
  tablet: "📲", server: "🗄️", console: "🎮", watch: "⌚", other: "🔌" };
const KINDS = Object.keys(ICONS);
const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
let devicesCache = [];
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
  clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove("show"), 2600);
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
function when(ts) {
  return new Date(ts * 1000).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}
function devName(mac) {
  const d = devicesCache.find(x => x.mac === mac);
  return d ? d.display_name : mac;
}
function scheduleText(r) {
  const days = (r.days || "0123456");
  const dtxt = days.length === 7 ? "Every day" : days === "01234" ? "Weekdays" : days === "56" ? "Weekends"
    : days.split("").map(d => DAYS[+d]).join(", ");
  return r.start_time && r.end_time ? `${dtxt}, ${r.start_time}–${r.end_time}` : (days.length === 7 ? "Always" : dtxt);
}
function forText(devs) {
  if (devs === "*") return "All devices";
  return devs.map(devName).map(esc).join(", ");
}

function closeModal() { $("#modal").classList.add("hidden"); }
function openModal(html) {
  $("#modal-box").innerHTML = html; $("#modal").classList.remove("hidden");
}
$("#modal").addEventListener("click", e => { if (e.target.id === "modal") closeModal(); });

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
  const [st, devs] = await Promise.all([api("/status"), api("/devices")]);
  devicesCache = devs;
  const newCount = devs.filter(d => !d.known).length;
  let warn = "";
  if (st.scan_error) warn += `<div class="alert">⚠️ ${esc(st.scan_error)}</div>`;
  if (st.dns && st.dns.dns_error) warn += `<div class="alert">⚠️ Blocker: ${esc(st.dns.dns_error)}</div>`;
  view.innerHTML = `
    ${warn}
    <div class="stats">
      <div class="stat"><div class="v">${st.devices_online}</div><div class="l">Online now</div></div>
      <div class="stat"><div class="v">${st.devices_total}</div><div class="l">Devices seen</div></div>
      <div class="stat"><div class="v">${newCount}</div><div class="l">New / unconfirmed</div></div>
      <div class="stat"><div class="v">${(st.today.blocked || 0).toLocaleString()}</div><div class="l">Requests blocked today</div></div>
    </div>
    <div class="toolbar">
      <input type="search" id="q" placeholder="Search name, IP, maker…" value="${esc(search)}" class="grow" style="min-width:200px">
      <div class="chips" id="chips">
        ${[["all", "All"], ["online", "Online"], ["offline", "Offline"], ["new", "New"]].map(([k, l]) =>
          `<button class="chip ${filter === k ? "on" : ""}" data-f="${k}">${l}</button>`).join("")}
      </div>
      <button class="btn" id="scan">↻ Scan now</button>
      ${newCount ? `<button class="btn" id="allknown">✓ Mark all as known</button>` : ""}
    </div>
    <div class="devices" id="list"></div>
    <p class="muted" style="margin-top:14px;font-size:13px">Last scan ${ago(st.last_scan)} on
      ${esc(st.net.interface || "?")} (${esc(st.net.subnet || "?")}). Router ${esc(st.net.gateway || "?")}.</p>`;
  drawList();
  $("#q").oninput = e => { search = e.target.value; drawList(); };
  $("#chips").onclick = e => { const f = e.target.dataset.f; if (f) { filter = f; renderDevices(); } };
  $("#scan").onclick = async () => { await api("/scan", { method: "POST" }); toast("Scanning… results in a few seconds");
    setTimeout(() => location.hash.length <= 2 && renderDevices(), 5000); };
  if ($("#allknown")) $("#allknown").onclick = async () => { await api("/devices/mark-all-known", { method: "POST" }); renderDevices(); };
}

function drawList() {
  const s = search.toLowerCase();
  const list = devicesCache.filter(d =>
    (filter === "all" || (filter === "online" && d.online) || (filter === "offline" && !d.online) || (filter === "new" && !d.known)) &&
    (!s || [d.display_name, d.ip, d.mac, d.vendor, d.hostname].join(" ").toLowerCase().includes(s)));
  $("#list").innerHTML = list.length ? list.map(d => `
    <a class="dev" href="#/device/${encodeURIComponent(d.mac)}">
      <div class="ic">${ICONS[d.kind] || ICONS.other}</div>
      <div class="info">
        <div class="name">${esc(d.display_name)}${d.known ? "" : '<span class="badge new">NEW</span>'}</div>
        <div class="meta"><span class="dot ${d.online ? "on" : ""}"></span>${d.online ? "Online" : "Seen " + ago(d.last_seen)}
          · ${esc(d.ip || "—")}</div>
        <div class="meta">Online today: ${hm(d.today_minutes)}</div>
      </div>
    </a>`).join("") : `<div class="empty">No devices match.</div>`;
}

// ---------------------------------------------------------- device page
async function renderDevice(mac) {
  if (!devicesCache.length) devicesCache = await api("/devices");
  const d = await api("/devices/" + encodeURIComponent(mac));
  const max = Math.max(60, ...d.days.map(x => x.minutes));
  const avg = d.days.reduce((a, b) => a + b.minutes, 0) / d.days.length;
  view.innerHTML = `
    <p><a href="#/">← All devices</a></p>
    <div class="row spread" style="margin-bottom:18px">
      <div class="row">
        <div class="dev" style="padding:0;border:0;background:none;cursor:default"><div class="ic" style="width:56px;height:56px;font-size:28px">${ICONS[d.kind] || ICONS.other}</div></div>
        <div><h1>${esc(d.display_name)}${d.known ? "" : '<span class="badge new">NEW</span>'}</h1>
          <div class="muted"><span class="dot ${d.online ? "on" : ""}"></span>${d.online ? "Online now" : "Offline · last seen " + ago(d.last_seen)}</div></div>
      </div>
      <div class="row">
        ${d.known ? "" : `<button class="btn primary" id="known">✓ I know this device</button>`}
        <button class="btn" id="edit">✎ Edit</button>
        <button class="btn" id="block">⛔ Block a site</button>
      </div>
    </div>
    <div class="stats">
      <div class="stat"><div class="v">${hm(d.today_minutes)}</div><div class="l">Online today</div></div>
      <div class="stat"><div class="v">${hm(avg)}</div><div class="l">Daily average (14 days)</div></div>
      <div class="stat"><div class="v">${hm(d.month_minutes)}</div><div class="l">Last 30 days</div></div>
    </div>
    <div class="panel"><h2>Time online, last 14 days</h2>
      <div class="chart">${d.days.map((x, i) => `<div class="bar">
        <div class="fill ${i === 13 ? "today" : ""}" style="height:${Math.max(1, x.minutes / max * 100)}%" data-tip="${hm(x.minutes)}"></div>
        <div class="lbl">${i === 13 ? "Today" : new Date(x.day + "T12:00").toLocaleDateString([], { weekday: "short" }).slice(0, 2)}</div></div>`).join("")}
      </div></div>
    <div class="two">
      <div class="panel"><h2>Details</h2><div class="kv">
        <div>Name</div><div>${esc(d.name || "—")}</div>
        <div>Device name</div><div>${esc(d.hostname || "—")}</div>
        <div>Maker</div><div>${esc(d.vendor || "Unknown")}</div>
        <div>IP address</div><div class="mono">${esc(d.ip || "—")}</div>
        <div>MAC address</div><div class="mono">${esc(d.mac)}</div>
        <div>First seen</div><div>${when(d.first_seen)}</div>
        <div>Notes</div><div>${esc(d.notes || "—")}</div>
      </div>
      ${d.private_mac ? `<p class="muted" style="font-size:13px;margin-bottom:0">This device uses a private (random) MAC address, common on phones. Give it a name so you can recognise it.</p>` : ""}
      </div>
      <div class="panel"><h2>Recent sessions</h2>
        ${d.sessions.length ? `<table><tr><th>Connected</th><th>For</th></tr>${d.sessions.map(s =>
          `<tr><td>${when(s.start)}</td><td>${s.active ? '<span class="badge alw">now</span> ' : ""}${hm(s.duration / 60)}</td></tr>`).join("")}</table>`
          : `<div class="empty">No sessions yet</div>`}
      </div>
    </div>
    <div class="panel"><div class="row spread"><h2>Block rules for this device</h2></div>
      ${rulesTable(d.rules, true)}</div>
    <p><button class="btn danger small" id="forget">Forget this device</button></p>`;
  bindRuleButtons(() => renderDevice(mac));
  if ($("#known")) $("#known").onclick = async () => { await api("/devices/" + d.mac, { method: "PATCH", body: { known: true } }); renderDevice(mac); };
  $("#edit").onclick = () => editDevice(d);
  $("#block").onclick = () => ruleForm({ devices: [d.mac] }, () => renderDevice(mac));
  $("#forget").onclick = async () => {
    if (!confirm("Forget this device and its history? It will reappear as new if it connects again.")) return;
    await api("/devices/" + d.mac, { method: "DELETE" }); location.hash = "#/";
  };
}

function editDevice(d) {
  openModal(`<h2>Edit device</h2>
    <div class="field"><label>Name</label><input type="text" id="e-name" value="${esc(d.name)}" placeholder="${esc(d.hostname || "e.g. Papa's phone")}"></div>
    <div class="field"><label>Type</label><select id="e-kind">${KINDS.map(k => `<option value="${k}" ${k === d.kind ? "selected" : ""}>${ICONS[k]} ${k}</option>`).join("")}</select></div>
    <div class="field"><label>Notes</label><textarea id="e-notes" rows="2">${esc(d.notes)}</textarea></div>
    <div class="row" style="justify-content:flex-end"><button class="btn" onclick="closeModal()">Cancel</button><button class="btn primary" id="e-save">Save</button></div>`);
  $("#e-save").onclick = async () => {
    await api("/devices/" + d.mac, { method: "PATCH", body: { name: $("#e-name").value, kind: $("#e-kind").value, notes: $("#e-notes").value, known: true } });
    closeModal(); toast("Saved"); renderDevice(d.mac);
  };
}

// --------------------------------------------------------------- blocker
function rulesTable(rules, compact) {
  if (!rules.length) return `<div class="empty">No rules yet.</div>`;
  return `<table><tr><th>Website</th><th class="hide-sm">For</th><th>When</th><th>On</th><th></th></tr>
    ${rules.map(r => `<tr>
      <td><span class="badge ${r.action === "allow" ? "alw" : "blk"}" style="margin:0 6px 0 0">${r.action === "allow" ? "ALLOW" : "BLOCK"}</span>
        <b>${r.domain === "*" ? "Entire internet" : esc(r.domain)}</b>${r.note ? `<div class="muted" style="font-size:13px">${esc(r.note)}</div>` : ""}</td>
      <td class="hide-sm">${forText(typeof r.devices === "string" && r.devices !== "*" ? JSON.parse(r.devices) : r.devices)}</td>
      <td>${scheduleText(r)}${r.active_now ? ' <span class="badge blk">active</span>' : ""}</td>
      <td><label class="switch"><input type="checkbox" data-toggle="${r.id}" ${r.enabled ? "checked" : ""}><span></span></label></td>
      <td style="white-space:nowrap"><button class="btn small" data-edit="${r.id}">Edit</button>
        <button class="btn small danger" data-del="${r.id}">✕</button></td></tr>`).join("")}</table>`;
}

let rulesCache = [];
function bindRuleButtons(after) {
  view.querySelectorAll("[data-del]").forEach(b => b.onclick = async () => {
    if (!confirm("Delete this rule?")) return;
    await api("/rules/" + b.dataset.del, { method: "DELETE" }); after();
  });
  view.querySelectorAll("[data-edit]").forEach(b => b.onclick = async () => {
    rulesCache = await api("/rules");
    ruleForm(rulesCache.find(r => r.id == b.dataset.edit), after);
  });
  view.querySelectorAll("[data-toggle]").forEach(b => b.onchange = async () => {
    rulesCache = await api("/rules");
    const r = rulesCache.find(x => x.id == b.dataset.toggle);
    await api("/rules/" + r.id, { method: "PUT", body: { ...r, enabled: b.checked } });
    toast(b.checked ? "Rule turned on" : "Rule turned off"); after();
  });
}

function ruleForm(rule, after) {
  rule = Object.assign({ action: "block", domain: "", devices: "*", start_time: "", end_time: "", days: "0123456", enabled: true, note: "" }, rule || {});
  const sel = rule.devices === "*" ? [] : rule.devices;
  const scheduled = !!(rule.start_time && rule.end_time);
  openModal(`<h2>${rule.id ? "Edit rule" : "New rule"}</h2>
    <div class="field"><label>What to do</label><select id="r-action">
      <option value="block" ${rule.action === "block" ? "selected" : ""}>Block</option>
      <option value="allow" ${rule.action === "allow" ? "selected" : ""}>Always allow (overrides block lists)</option></select></div>
    <div class="field"><label>Website</label><input type="text" id="r-domain" value="${rule.domain === "*" ? "" : esc(rule.domain)}" placeholder="e.g. instagram.com">
      <label style="margin-top:8px;display:flex;gap:8px;align-items:center;color:var(--text)"><input type="checkbox" id="r-all" ${rule.domain === "*" ? "checked" : ""}> Block the entire internet (e.g. bedtime)</label></div>
    <div class="field"><label>Devices</label>
      <label style="display:flex;gap:8px;align-items:center;color:var(--text);margin-bottom:6px"><input type="checkbox" id="r-every" ${rule.devices === "*" ? "checked" : ""}> All devices</label>
      <div class="devpick" id="r-devs" style="${rule.devices === "*" ? "display:none" : ""}">
        ${devicesCache.filter(d => d.kind !== "router" && d.kind !== "server").map(d => `<label><input type="checkbox" value="${esc(d.mac)}" ${sel.includes(d.mac) ? "checked" : ""}> ${ICONS[d.kind] || ""} ${esc(d.display_name)} <span class="muted mono">${esc(d.ip)}</span></label>`).join("")}
      </div></div>
    <div class="field"><label style="display:flex;gap:8px;align-items:center;color:var(--text)"><input type="checkbox" id="r-sched" ${scheduled ? "checked" : ""}> Only at certain times</label>
      <div id="r-times" style="${scheduled ? "" : "display:none"};margin-top:8px">
        <div class="row"><input type="time" id="r-start" value="${esc(rule.start_time || "22:00")}"> to <input type="time" id="r-end" value="${esc(rule.end_time || "06:00")}"></div>
      </div>
      <div class="chips" id="r-days" style="margin-top:10px">${DAYS.map((d, i) => `<button type="button" class="chip ${rule.days.includes(i) ? "on" : ""}" data-d="${i}">${d}</button>`).join("")}</div></div>
    <div class="field"><label>Note (optional)</label><input type="text" id="r-note" value="${esc(rule.note)}" placeholder="e.g. Homework time"></div>
    <div class="row" style="justify-content:flex-end"><button class="btn" onclick="closeModal()">Cancel</button><button class="btn primary" id="r-save">Save rule</button></div>`);
  $("#r-every").onchange = e => $("#r-devs").style.display = e.target.checked ? "none" : "";
  $("#r-sched").onchange = e => $("#r-times").style.display = e.target.checked ? "" : "none";
  $("#r-all").onchange = e => $("#r-domain").disabled = e.target.checked;
  $("#r-domain").disabled = rule.domain === "*";
  $("#r-days").onclick = e => { if (e.target.dataset.d) e.target.classList.toggle("on"); };
  $("#r-save").onclick = async () => {
    const devices = $("#r-every").checked ? "*" : [...$("#r-devs").querySelectorAll("input:checked")].map(i => i.value);
    if (devices !== "*" && !devices.length) return toast("Pick at least one device");
    const body = {
      action: $("#r-action").value, domain: $("#r-all").checked ? "*" : $("#r-domain").value, devices,
      start_time: $("#r-sched").checked ? $("#r-start").value : "", end_time: $("#r-sched").checked ? $("#r-end").value : "",
      days: [...$("#r-days").querySelectorAll(".on")].map(b => b.dataset.d).join("") || "0123456",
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
  const [st, rules, lists, devs] = await Promise.all([api("/status"), api("/rules"), api("/lists"), api("/devices")]);
  devicesCache = devs; rulesCache = rules;
  const dns = st.dns || {};
  const hist = st.history || [];
  const max = Math.max(1, ...hist.map(h => h.blocked));
  view.innerHTML = `
    <h1>Website blocker</h1>
    <p class="sub">Block websites for every device or only some, all the time or on a schedule. NetWatch only counts how many requests it blocked — it does not keep a list of the sites anyone visits.</p>
    ${dns.dns_running ? `<div class="alert ok">✓ Blocker is running at <span class="mono">${esc(dns.bind)}</span>. Devices are protected once your router hands out this address as its DNS server — see the setup guide in Settings.</div>`
      : `<div class="alert">⚠️ Blocker is not running. ${esc(dns.dns_error || "")}</div>`}
    <div class="stats">
      <div class="stat"><div class="v">${(st.today.blocked || 0).toLocaleString()}</div><div class="l">Blocked today</div></div>
      <div class="stat"><div class="v">${(st.today.queries || 0).toLocaleString()}</div><div class="l">Requests answered today</div></div>
      <div class="stat"><div class="v">${rules.filter(r => r.enabled).length}</div><div class="l">Active rules</div></div>
      <div class="stat"><div class="v">${lists.filter(l => l.enabled).reduce((a, l) => a + l.count, 0).toLocaleString()}</div><div class="l">Sites on block lists</div></div>
    </div>
    <div class="panel"><div class="row spread"><h2>Your rules</h2><button class="btn primary" id="add">+ Add rule</button></div>${rulesTable(rules)}</div>
    <div class="panel"><div class="row spread"><h2>Block lists</h2><div class="row"><button class="btn small" id="refresh">↻ Update lists</button><button class="btn small" id="addlist">+ Add list</button></div></div>
      <p class="muted" style="margin-top:0">Ready-made lists kept up to date by the community. They update every day.</p>
      <table><tr><th>List</th><th>Sites</th><th class="hide-sm">For</th><th>On</th><th></th></tr>
      ${lists.map(l => `<tr><td><b>${esc(l.name)}</b>${l.error ? `<div style="color:var(--red);font-size:12px">${esc(l.error)}</div>` : ""}</td>
        <td>${l.count ? l.count.toLocaleString() : (l.enabled ? "loading…" : "—")}</td>
        <td class="hide-sm">${forText(l.devices)} <button class="btn small" data-ldev="${l.id}">change</button></td>
        <td><label class="switch"><input type="checkbox" data-lon="${l.id}" ${l.enabled ? "checked" : ""}><span></span></label></td>
        <td>${l.builtin ? "" : `<button class="btn small danger" data-ldel="${l.id}">✕</button>`}</td></tr>`).join("")}</table></div>
    <div class="panel"><h2>Test a website</h2><div class="row">
      <input type="text" id="t-domain" placeholder="e.g. youtube.com" class="grow">
      <select id="t-dev"><option value="">Any device</option>${devs.map(d => `<option value="${esc(d.mac)}">${esc(d.display_name)}</option>`).join("")}</select>
      <button class="btn" id="t-go">Check</button></div><div id="t-out" style="margin-top:10px"></div></div>
    ${hist.length ? `<div class="panel"><h2>Blocked requests per day</h2><div class="chart">${hist.map((h, i) => `<div class="bar">
      <div class="fill ${i === hist.length - 1 ? "today" : ""}" style="height:${Math.max(1, h.blocked / max * 100)}%;background:${i === hist.length - 1 ? "var(--red)" : "#a8404f"}" data-tip="${h.blocked.toLocaleString()} blocked"></div>
      <div class="lbl">${h.day.slice(8)}</div></div>`).join("")}</div></div>` : ""}`;
  $("#add").onclick = () => ruleForm(null, renderBlocker);
  bindRuleButtons(renderBlocker);
  $("#refresh").onclick = async () => { await api("/lists/refresh", { method: "POST" }); toast("Updating lists in the background"); setTimeout(renderBlocker, 6000); };
  $("#addlist").onclick = () => {
    openModal(`<h2>Add a block list</h2>
      <div class="field"><label>Name</label><input type="text" id="l-name" placeholder="e.g. Malware"></div>
      <div class="field"><label>Link to the list (hosts file or domain list)</label><input type="text" id="l-url" placeholder="https://…"></div>
      <div class="row" style="justify-content:flex-end"><button class="btn" onclick="closeModal()">Cancel</button><button class="btn primary" id="l-save">Add</button></div>`);
    $("#l-save").onclick = async () => {
      try { await api("/lists", { method: "POST", body: { name: $("#l-name").value, url: $("#l-url").value } }); closeModal(); toast("List added, downloading…"); setTimeout(renderBlocker, 4000); }
      catch (e) { toast(e.message); }
    };
  };
  view.querySelectorAll("[data-lon]").forEach(b => b.onchange = async () => {
    await api("/lists/" + b.dataset.lon, { method: "PATCH", body: { enabled: b.checked } });
    toast(b.checked ? "List on — downloading" : "List off"); setTimeout(renderBlocker, b.checked ? 5000 : 300);
  });
  view.querySelectorAll("[data-ldel]").forEach(b => b.onclick = async () => {
    if (confirm("Remove this list?")) { await api("/lists/" + b.dataset.ldel, { method: "DELETE" }); renderBlocker(); }
  });
  view.querySelectorAll("[data-ldev]").forEach(b => b.onclick = () => {
    const l = lists.find(x => x.id == b.dataset.ldev);
    const sel = l.devices === "*" ? [] : l.devices;
    openModal(`<h2>${esc(l.name)}: which devices?</h2>
      <label style="display:flex;gap:8px;align-items:center;margin-bottom:8px"><input type="checkbox" id="ld-all" ${l.devices === "*" ? "checked" : ""}> All devices</label>
      <div class="devpick" id="ld-devs" style="${l.devices === "*" ? "display:none" : ""}">${devs.map(d => `<label><input type="checkbox" value="${esc(d.mac)}" ${sel.includes(d.mac) ? "checked" : ""}> ${esc(d.display_name)}</label>`).join("")}</div>
      <div class="row" style="justify-content:flex-end;margin-top:14px"><button class="btn" onclick="closeModal()">Cancel</button><button class="btn primary" id="ld-save">Save</button></div>`);
    $("#ld-all").onchange = e => $("#ld-devs").style.display = e.target.checked ? "none" : "";
    $("#ld-save").onclick = async () => {
      const devices = $("#ld-all").checked ? "*" : [...$("#ld-devs").querySelectorAll("input:checked")].map(i => i.value);
      await api("/lists/" + l.id, { method: "PATCH", body: { devices } }); closeModal(); renderBlocker();
    };
  });
  $("#t-go").onclick = async () => {
    const r = await api("/rules/check", { method: "POST", body: { domain: $("#t-domain").value, mac: $("#t-dev").value || null } });
    $("#t-out").innerHTML = r.blocked ? `<span class="badge blk" style="margin:0">BLOCKED</span> right now` : `<span class="badge alw" style="margin:0">ALLOWED</span> right now`;
  };
}

// -------------------------------------------------------------- settings
async function renderSettings() {
  const [s, st] = await Promise.all([api("/settings"), api("/status")]);
  const ip = (st.net && st.net.ip) || "YOUR-UNRAID-IP";
  view.innerHTML = `
    <h1>Settings</h1><p class="sub">NetWatch ${esc(st.version)}</p>
    <div class="panel"><h2>Scanning</h2>
      <div class="field"><label>Scan every (seconds)</label><input type="number" id="s-int" min="15" max="3600" value="${esc(s.scan_interval)}"></div>
      <div class="field"><label>Mark a device offline after this many missed scans</label><input type="number" id="s-off" min="1" max="30" value="${esc(s.offline_after)}">
        <div class="muted" style="font-size:13px;margin-top:4px">Phones go quiet to save battery. 3–5 avoids them flickering offline.</div></div>
    </div>
    <div class="panel"><h2>Blocker</h2>
      <div class="field"><label>Upstream DNS servers (comma separated)</label><input type="text" id="s-dns" value="${esc(s.upstream_dns)}">
        <div class="muted" style="font-size:13px;margin-top:4px">Allowed requests are passed to these. 1.1.1.1 is Cloudflare, 8.8.8.8 is Google.</div></div>
      <label style="display:flex;gap:10px;align-items:center"><label class="switch"><input type="checkbox" id="s-on" ${s.dns_enabled === "1" ? "checked" : ""}><span></span></label> Blocker turned on (restart the container after changing)</label>
    </div>
    <button class="btn primary" id="s-save">Save settings</button>
    <div class="panel" style="margin-top:20px"><h2>Setup guide: make your devices use the blocker</h2>
      <ol style="padding-left:20px;margin:0">
        <li>Open your ZTE router's page (usually <span class="mono">192.168.1.1</span>) and log in with the admin details from the sticker or from Netplus.</li>
        <li>Go to <b>Local Network → LAN → DHCP Server</b> (on some models <b>Network → LAN → DHCP</b>).</li>
        <li>Set <b>Primary DNS</b> to <span class="mono">${esc(ip)}</span>. Leave Secondary DNS empty or set it to the same address — any other server there lets devices skip the blocker.</li>
        <li>Save, then reconnect devices to Wi‑Fi (or wait a few hours) so they get the new setting.</li>
        <li>On Android phones turn off <b>Settings → Private DNS</b>, and in Chrome turn off <b>Use secure DNS</b>, otherwise they skip the blocker.</li>
      </ol>
      <p class="muted" style="font-size:13px">If your Unraid server is off, devices set this way can't open websites. If that happens, change the router's DNS back to automatic.</p>
    </div>
    ${st.password_required === false ? "" : ""}`;
  $("#s-save").onclick = async () => {
    try {
      const r = await api("/settings", { method: "PUT", body: { scan_interval: $("#s-int").value, offline_after: $("#s-off").value,
        upstream_dns: $("#s-dns").value, dns_enabled: $("#s-on").checked ? "1" : "0" } });
      toast("Saved. " + (s.dns_enabled !== ($("#s-on").checked ? "1" : "0") ? r.note : ""));
    } catch (e) { toast(e.message); }
  };
}

// ----------------------------------------------------------------- router
async function route() {
  clearInterval(refreshTimer);
  const h = location.hash || "#/";
  document.querySelectorAll("[data-nav]").forEach(a => a.classList.toggle("active",
    (h === "#/" || h.startsWith("#/device")) ? a.dataset.nav === "devices" : h.startsWith("#/" + a.dataset.nav)));
  try {
    if (h.startsWith("#/device/")) await renderDevice(decodeURIComponent(h.slice(9)));
    else if (h.startsWith("#/blocker")) await renderBlocker();
    else if (h.startsWith("#/settings")) await renderSettings();
    else { await renderDevices(); refreshTimer = setInterval(() => { if (!$("#modal").classList.contains("hidden")) return;
      if (document.activeElement && document.activeElement.id === "q") return; renderDevices(); }, 30000); }
  } catch (e) { if (e.message !== "login") view.innerHTML = `<div class="alert">${esc(e.message)}</div>`; }
}
window.addEventListener("hashchange", route);
(async () => {
  const me = await fetch("/api/me").then(r => r.json()).catch(() => ({ logged_in: true }));
  if (!me.logged_in) showLogin(); else route();
})();
