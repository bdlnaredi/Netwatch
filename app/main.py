"""NetWatch web app and API."""
import hashlib
import hmac
import ipaddress
import re
import json
import logging
import os
import secrets
import threading
import time

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, Response as RawResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import blocker, catalog, db, dhcp, export, health, notify, scanner, usage

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")

VERSION = "1.6.0"
STATIC = os.path.join(os.path.dirname(__file__), "static")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")
DEMO = os.environ.get("DEMO") == "1"

app = FastAPI(title="NetWatch", docs_url=None, redoc_url=None)


def _secret():
    s = db.get_setting("session_secret")
    if not s:
        s = secrets.token_hex(32)
        db.set_setting("session_secret", s)
    return s


def _token():
    return hmac.new(_secret().encode(), ADMIN_PASSWORD.encode(), hashlib.sha256).hexdigest()


@app.middleware("http")
async def auth(request: Request, call_next):
    path = request.url.path
    if ADMIN_PASSWORD and path.startswith("/api/") and path not in ("/api/login", "/api/me"):
        if not hmac.compare_digest(request.cookies.get("nw_session", ""), _token()):
            return JSONResponse({"detail": "Please log in"}, status_code=401)
    return await call_next(request)


class Login(BaseModel):
    password: str


@app.post("/api/login")
def login(body: Login, response: Response):
    if not ADMIN_PASSWORD or hmac.compare_digest(body.password, ADMIN_PASSWORD):
        response.set_cookie("nw_session", _token() if ADMIN_PASSWORD else "", httponly=True,
                            samesite="lax", max_age=30 * 86400)
        return {"ok": True}
    time.sleep(1)
    raise HTTPException(401, "Wrong password")


@app.post("/api/logout")
def logout(response: Response):
    response.delete_cookie("nw_session")
    return {"ok": True}


@app.get("/api/me")
def me(request: Request):
    needs = bool(ADMIN_PASSWORD)
    ok = not needs or hmac.compare_digest(request.cookies.get("nw_session", ""), _token())
    return {"logged_in": ok, "password_required": needs}


# ------------------------------------------------------------------ status

@app.get("/api/status")
def status():
    t = db.q1("SELECT queries, blocked FROM daily_stats WHERE day=?", (db.today(),)) or {"queries": 0, "blocked": 0}
    counts = db.q1("SELECT COUNT(*) total, SUM(online) online, SUM(CASE WHEN known=0 THEN 1 ELSE 0 END) new "
                   "FROM devices")
    week = db.q("SELECT day, queries, blocked FROM daily_stats ORDER BY day DESC LIMIT 14")
    return {
        "version": VERSION,
        "net": scanner.STATE.get("net", {}),
        "last_scan": scanner.STATE["last_scan"],
        "scanning": scanner.STATE["scanning"],
        "scan_error": scanner.STATE["error"],
        "dns": blocker.STATE,
        "devices_total": counts["total"] or 0,
        "devices_online": counts["online"] or 0,
        "devices_new": counts["new"] or 0,
        "today": t,
        "history": list(reversed(week)),
        "conflicts": scanner.STATE.get("conflicts", []),
        "internet": {k: health.STATE[k] for k in ("online", "since", "internet_ms", "router_ms")},
        "alerts_configured": notify.configured(),
        "password_required": bool(ADMIN_PASSWORD),
        "usage_today": db.q1("SELECT rx, tx FROM usage_daily WHERE day=?", (db.today(),)),
        "usage_status": usage.STATE["status"],
    }


@app.post("/api/scan")
def scan_now():
    scanner.trigger()
    return {"ok": True}


# ----------------------------------------------------------------- devices

def _groups():
    return {g["id"]: g for g in db.q("SELECT * FROM groups")}


def _device_out(d, today_minutes, groups=None):
    d = dict(d)
    groups = groups if groups is not None else _groups()
    g = groups.get(d.get("group_id") or 0)
    d["group_name"] = g["name"] if g else ""
    d["group_icon"] = g["icon"] if g else ""
    d["effective_limit"] = d.get("limit_minutes") or (g["limit_minutes"] if g else 0) or 0
    d["blocked_reason"] = blocker.BLOCKER.device_block_reason(d["mac"])
    pu = d.get("pause_until") or 0
    gpu = (g or {}).get("pause_until") or 0
    d["paused_until"] = -1 if -1 in (pu, gpu) else max(pu, gpu) if max(pu, gpu) > time.time() else 0
    private = scanner.is_private_mac(d["mac"])
    fallback = f"Unknown device (.{d['ip'].split('.')[-1]})" if d.get("ip") else "Unknown device"
    d["display_name"] = d["name"] or d["hostname"] or (d["vendor"] if d["vendor"] and not private else fallback)
    d["today_minutes"] = round(today_minutes.get(d["mac"], 0), 1)
    d["private_mac"] = private
    return d


@app.get("/api/devices")
def devices():
    tm = {r["mac"]: r["minutes"] for r in db.q("SELECT mac, minutes FROM presence WHERE day=?", (db.today(),))}
    rows = db.q("SELECT * FROM devices ORDER BY online DESC, known ASC, last_seen DESC")
    blocker.BLOCKER.refresh_devices()
    groups = _groups()
    return [_device_out(d, tm, groups) for d in rows]


@app.get("/api/devices/{mac}")
def device(mac: str):
    mac = mac.lower()
    d = db.q1("SELECT * FROM devices WHERE mac=?", (mac,))
    if not d:
        raise HTTPException(404, "Device not found")
    days = []
    for i in range(13, -1, -1):
        day = time.strftime("%Y-%m-%d", time.localtime(time.time() - i * 86400))
        r = db.q1("SELECT minutes FROM presence WHERE mac=? AND day=?", (mac, day))
        days.append({"day": day, "minutes": round(r["minutes"], 1) if r else 0})
    sessions = db.q("SELECT start, end FROM sessions WHERE mac=? ORDER BY start DESC LIMIT 25", (mac,))
    now = time.time()
    for s in sessions:
        s["duration"] = ((s["end"] or now) - s["start"])
        s["active"] = s["end"] is None
    tm = {mac: days[-1]["minutes"]}
    blocker.BLOCKER.refresh_devices()
    out = _device_out(d, tm)
    out["days"] = days
    out["sessions"] = sessions
    out["rules"] = []
    for r in db.q("SELECT * FROM rules ORDER BY id"):
        r["devices"] = db.parse_devices(r["devices"])
        if blocker.BLOCKER.applies(r["devices"], mac):
            r["active_now"] = bool(r["enabled"]) and blocker.in_window(r)
            out["rules"].append(r)
    month = db.q1("SELECT SUM(minutes) m FROM presence WHERE mac=? AND day>=?",
                  (mac, time.strftime("%Y-%m-%d", time.localtime(now - 29 * 86400))))
    out["month_minutes"] = round(month["m"] or 0, 1)
    return out


class DeviceEdit(BaseModel):
    name: str | None = None
    kind: str | None = None
    notes: str | None = None
    known: bool | None = None
    group_id: int | None = None
    watch: bool | None = None
    limit_minutes: int | None = None
    fixed_ip: str | None = None


@app.patch("/api/devices/{mac}")
def edit_device(mac: str, body: DeviceEdit):
    mac = mac.lower()
    if not db.q1("SELECT mac FROM devices WHERE mac=?", (mac,)):
        raise HTTPException(404, "Device not found")
    for field in ("name", "kind", "notes"):
        v = getattr(body, field)
        if v is not None:
            db.x(f"UPDATE devices SET {field}=? WHERE mac=?", (v.strip()[:80], mac))
    if body.known is not None:
        db.x("UPDATE devices SET known=? WHERE mac=?", (1 if body.known else 0, mac))
    if body.group_id is not None:
        db.x("UPDATE devices SET group_id=? WHERE mac=?", (body.group_id or 0, mac))
    if body.watch is not None:
        db.x("UPDATE devices SET watch=? WHERE mac=?", (1 if body.watch else 0, mac))
    if body.limit_minutes is not None:
        db.x("UPDATE devices SET limit_minutes=? WHERE mac=?", (max(0, min(body.limit_minutes, 1440)), mac))
    if body.fixed_ip is not None:
        ip = body.fixed_ip.strip()
        if ip:
            others = [r for r in dhcp.reservations() if r["mac"] != mac] + [{"mac": mac, "fixed_ip": ip}]
            errs = [e for e in dhcp.validate(dhcp.effective(), others) if "Fixed IP" in e or "detected" in e]
            if errs:
                raise HTTPException(400, errs[0])
        db.x("UPDATE devices SET fixed_ip=? WHERE mac=?", (ip, mac))
        if dhcp.setting("dhcp_enabled") == "1":
            dhcp.poke()
    blocker.BLOCKER.refresh_devices()
    return {"ok": True}


class PauseIn(BaseModel):
    minutes: int | None = None  # None = until turned back on, 0 = resume


def _pause_value(body: PauseIn):
    if body.minutes is None:
        return -1
    if body.minutes <= 0:
        return 0
    return time.time() + min(body.minutes, 7 * 1440) * 60


@app.post("/api/devices/{mac}/pause")
def pause_device(mac: str, body: PauseIn):
    db.x("UPDATE devices SET pause_until=? WHERE mac=?", (_pause_value(body), mac.lower()))
    blocker.BLOCKER.refresh_devices()
    return {"ok": True}


@app.post("/api/devices/{mac}/wake")
def wake_device(mac: str):
    try:
        scanner.wake(mac.lower())
    except Exception as e:
        raise HTTPException(400, f"Could not send: {e}")
    return {"ok": True}


# ------------------------------------------------------------------ groups

class GroupIn(BaseModel):
    name: str
    icon: str = "👪"
    limit_minutes: int = 0


@app.get("/api/groups")
def groups():
    out = db.q("SELECT * FROM groups ORDER BY name")
    counts = {r["group_id"]: r for r in db.q("SELECT group_id, COUNT(*) n, SUM(online) o FROM devices GROUP BY group_id")}
    now = time.time()
    for g in out:
        c = counts.get(g["id"]) or {}
        g["devices"] = c.get("n", 0)
        g["online"] = c.get("o", 0) or 0
        g["paused"] = blocker.paused(g["pause_until"], now)
    return out


@app.post("/api/groups")
def add_group(body: GroupIn):
    if not body.name.strip():
        raise HTTPException(400, "Give the group a name")
    gid = db.x("INSERT INTO groups(name,icon,limit_minutes) VALUES(?,?,?)",
               (body.name.strip()[:40], body.icon[:4] or "👪", max(0, min(body.limit_minutes, 1440))))
    return {"id": gid}


@app.put("/api/groups/{gid}")
def edit_group(gid: int, body: GroupIn):
    db.x("UPDATE groups SET name=?, icon=?, limit_minutes=? WHERE id=?",
         (body.name.strip()[:40], body.icon[:4] or "👪", max(0, min(body.limit_minutes, 1440)), gid))
    blocker.BLOCKER.refresh_devices()
    return {"ok": True}


@app.delete("/api/groups/{gid}")
def delete_group(gid: int):
    db.x("DELETE FROM groups WHERE id=?", (gid,))
    db.x("UPDATE devices SET group_id=0 WHERE group_id=?", (gid,))
    tag = f"group:{gid}"
    for table in ("rules", "lists"):
        for r in db.q(f"SELECT id, devices FROM {table}"):
            devs = db.parse_devices(r["devices"])
            if devs != "*" and tag in devs:
                devs = [d for d in devs if d != tag]
                db.x(f"UPDATE {table} SET devices=? WHERE id=?", (json.dumps(devs) if devs else "[]", r["id"]))
    blocker.BLOCKER.reload()
    return {"ok": True}


@app.post("/api/groups/{gid}/pause")
def pause_group(gid: int, body: PauseIn):
    db.x("UPDATE groups SET pause_until=? WHERE id=?", (_pause_value(body), gid))
    blocker.BLOCKER.refresh_devices()
    return {"ok": True}


@app.post("/api/devices/mark-all-known")
def mark_all_known():
    db.x("UPDATE devices SET known=1")
    return {"ok": True}


@app.delete("/api/devices/{mac}")
def delete_device(mac: str):
    mac = mac.lower()
    for t in ("devices", "presence", "sessions"):
        db.x(f"DELETE FROM {t} WHERE mac=?", (mac,))
    return {"ok": True}


# ------------------------------------------------------------------- rules

class RuleIn(BaseModel):
    action: str = "block"
    domain: str
    devices: list[str] | str = "*"
    start_time: str = ""
    end_time: str = ""
    days: str = "0123456"
    enabled: bool = True
    note: str = ""


def _check_rule(body: RuleIn):
    if body.action == "safesearch":
        body.domain = "safesearch"
    domain = "*" if body.domain.strip() == "*" else blocker.clean_domain(body.domain)
    if body.action != "safesearch" and not blocker.valid_domain(domain):
        raise HTTPException(400, "That doesn't look like a website address. Try something like youtube.com")
    if body.action not in ("block", "allow", "safesearch"):
        raise HTTPException(400, "Action must be block, allow or safesearch")
    if body.action == "allow" and domain == "*":
        raise HTTPException(400, "Use a specific website for allow rules")
    for t in (body.start_time, body.end_time):
        if t and not (len(t) == 5 and t[2] == ":" and t[:2].isdigit() and t[3:].isdigit()):
            raise HTTPException(400, "Times must look like 21:30")
    days = "".join(sorted(set(c for c in body.days if c in "0123456"))) or "0123456"
    if body.devices != "*" and not body.devices:
        raise HTTPException(400, "Pick at least one device or group")
    devices = "*" if body.devices == "*" else json.dumps([m.lower() for m in body.devices])
    return domain, devices, days


@app.get("/api/rules")
def rules():
    out = db.q("SELECT * FROM rules ORDER BY action, domain")
    for r in out:
        r["devices"] = db.parse_devices(r["devices"])
        r["active_now"] = bool(r["enabled"]) and blocker.in_window(r)
    return out


@app.post("/api/rules")
def add_rule(body: RuleIn):
    domain, devices, days = _check_rule(body)
    rid = db.x("INSERT INTO rules(action,domain,devices,start_time,end_time,days,enabled,note,created) "
               "VALUES(?,?,?,?,?,?,?,?,?)",
               (body.action, domain, devices, body.start_time, body.end_time, days, int(body.enabled),
                body.note[:120], time.time()))
    blocker.BLOCKER.reload()
    return {"id": rid}


@app.put("/api/rules/{rid}")
def update_rule(rid: int, body: RuleIn):
    domain, devices, days = _check_rule(body)
    db.x("UPDATE rules SET action=?,domain=?,devices=?,start_time=?,end_time=?,days=?,enabled=?,note=? WHERE id=?",
         (body.action, domain, devices, body.start_time, body.end_time, days, int(body.enabled),
          body.note[:120], rid))
    blocker.BLOCKER.reload()
    return {"ok": True}


@app.delete("/api/rules/{rid}")
def delete_rule(rid: int):
    db.x("DELETE FROM rules WHERE id=?", (rid,))
    blocker.BLOCKER.reload()
    return {"ok": True}


class CheckIn(BaseModel):
    domain: str
    mac: str | None = None


@app.post("/api/rules/check")
def check(body: CheckIn):
    """Would this site be blocked for this device right now, and why?"""
    domain = blocker.clean_domain(body.domain)
    if not domain or not blocker.valid_domain(domain):
        raise HTTPException(400, "Type a website like youtube.com")
    blocker.BLOCKER.refresh_devices()
    out = blocker.BLOCKER.explain(domain, (body.mac or "").lower() or None)
    out["domain"] = domain
    return out


@app.get("/api/sites")
def sites(kind: str = "blocked", q: str = "", offset: int = 0, limit: int = 100):
    """Blocked / allowed sites from your rules and switched-on lists (your settings, not a history)."""
    rules = db.q("SELECT * FROM rules ORDER BY domain")
    for r in rules:
        r["devices"] = db.parse_devices(r["devices"])
        r["active_now"] = bool(r["enabled"]) and blocker.in_window(r)
    needle = q.strip().lower()
    if kind == "allowed":
        items = [r for r in rules if r["action"] == "allow" and needle in r["domain"]]
        return {"rules": items, "total": len(items)}
    custom = [r for r in rules if r["action"] == "block" and (not needle or needle in r["domain"] or (r["domain"] == "*" and "internet".startswith(needle)))]
    total = 0
    items = []
    if needle and len(needle) >= 2:
        total, items = blocker.BLOCKER.search_lists(needle, offset, max(1, min(limit, 500)))
    lists = db.q("SELECT id, name, count, enabled, devices FROM lists WHERE enabled=1 ORDER BY name")
    for l in lists:
        l["devices"] = db.parse_devices(l["devices"])
    return {"rules": custom, "lists": lists, "list_total": sum(l["count"] for l in lists),
            "matches": total, "items": items}


# ------------------------------------------------------------------- lists

@app.get("/api/lists")
def lists():
    out = db.q("SELECT * FROM lists ORDER BY builtin DESC, id")
    for l in out:
        l["devices"] = db.parse_devices(l["devices"])
        l["homepage"] = catalog.homepage_for(l["url"])
    return out


@app.get("/api/lists/catalog")
def list_catalog():
    have = {l["url"]: l for l in db.q("SELECT id, url, enabled FROM lists")}
    out = []
    for c in catalog.CATALOG:
        l = have.get(c["url"])
        out.append(dict(c, added=bool(l), list_id=l["id"] if l else None, enabled=bool(l and l["enabled"])))
    return out


@app.get("/api/lists/{lid}/domains")
def list_domains(lid: int, q: str = "", offset: int = 0, limit: int = 200):
    """The sites a list blocks (as downloaded), with search."""
    l = db.q1("SELECT * FROM lists WHERE id=?", (lid,))
    if not l:
        raise HTTPException(404, "List not found")
    path = os.path.join(blocker.LIST_DIR, f"{lid}.txt")
    if not os.path.exists(path):
        return {"name": l["name"], "total": 0, "matches": 0, "items": [], "downloaded": False}
    with open(path, encoding="utf-8", errors="ignore") as f:
        domains = f.read().split()
    needle = q.strip().lower()
    hits = [d for d in domains if needle in d] if needle else domains
    limit = max(1, min(limit, 1000))
    return {"name": l["name"], "url": l["url"], "homepage": catalog.homepage_for(l["url"]), "total": len(domains),
            "matches": len(hits), "items": hits[offset:offset + limit], "downloaded": True,
            "updated": l["last_update"]}


class ListIn(BaseModel):
    name: str | None = None
    url: str | None = None
    enabled: bool | None = None
    devices: list[str] | str | None = None


@app.post("/api/lists")
def add_list(body: ListIn):
    if not body.url or not body.url.startswith(("http://", "https://")):
        raise HTTPException(400, "Enter a link that starts with https://")
    if db.q1("SELECT id FROM lists WHERE url=?", (body.url,)):
        raise HTTPException(400, "That list is already added")
    lid = db.x("INSERT INTO lists(name,url,enabled) VALUES(?,?,1)", ((body.name or body.url)[:60], body.url))
    threading.Thread(target=blocker.refresh_lists, daemon=True).start()
    return {"id": lid}


@app.patch("/api/lists/{lid}")
def edit_list(lid: int, body: ListIn):
    if body.enabled is not None:
        db.x("UPDATE lists SET enabled=? WHERE id=?", (int(body.enabled), lid))
    if body.devices is not None:
        devices = "*" if body.devices == "*" or not body.devices else json.dumps([m.lower() for m in body.devices])
        db.x("UPDATE lists SET devices=? WHERE id=?", (devices, lid))
    if body.name:
        db.x("UPDATE lists SET name=? WHERE id=?", (body.name[:60], lid))
    threading.Thread(target=blocker.refresh_lists, daemon=True).start()
    return {"ok": True}


@app.delete("/api/lists/{lid}")
def delete_list(lid: int):
    l = db.q1("SELECT builtin FROM lists WHERE id=?", (lid,))
    if l and l["builtin"]:
        raise HTTPException(400, "Built-in lists can be turned off but not deleted")
    db.x("DELETE FROM lists WHERE id=?", (lid,))
    try:
        os.remove(os.path.join(blocker.LIST_DIR, f"{lid}.txt"))
    except FileNotFoundError:
        pass
    blocker.BLOCKER.reload()
    return {"ok": True}


@app.post("/api/lists/refresh")
def refresh():
    threading.Thread(target=blocker.refresh_lists, kwargs={"force": True}, daemon=True).start()
    return {"ok": True}


# ---------------------------------------------------------------- settings

SETTING_KEYS = {"upstream_dns", "scan_interval", "offline_after", "dns_enabled", "telegram_token", "telegram_chat",
                "ntfy_url", "alert_new_device", "alert_internet", "alert_offline", "alert_ip_conflict",
                "alert_speed_below", "speedtest_hours", "billing_day", "data_cap_gb", "upnp_location",
                "router_user", "router_password", "router_host", "router_poll_minutes"}


@app.get("/api/settings")
def get_settings():
    out = {k: db.get_setting(k) for k in SETTING_KEYS}
    out["router_password_set"] = bool(out.pop("router_password"))
    return out


@app.put("/api/settings")
def put_settings(body: dict):
    for k, v in body.items():
        if k not in SETTING_KEYS:
            continue
        v = str(v).strip()
        if k == "router_password" and not v:
            continue  # empty = keep the saved password
        if k == "router_poll_minutes" and not (v.isdigit() and 1 <= int(v) <= 60):
            raise HTTPException(400, "Router check interval must be 1–60 minutes")
        if k == "scan_interval" and not (v.isdigit() and 15 <= int(v) <= 3600):
            raise HTTPException(400, "Scan interval must be between 15 and 3600 seconds")
        if k == "offline_after" and not (v.isdigit() and 1 <= int(v) <= 30):
            raise HTTPException(400, "Offline after must be between 1 and 30 missed scans")
        if k in ("alert_speed_below", "speedtest_hours"):
            try:
                if not 0 <= float(v or 0) <= 10000:
                    raise ValueError
            except ValueError:
                raise HTTPException(400, "Enter a number")
        if k == "billing_day" and not (v.isdigit() and 1 <= int(v) <= 28):
            raise HTTPException(400, "Billing day must be between 1 and 28")
        if k == "data_cap_gb":
            try:
                if float(v or 0) < 0:
                    raise ValueError
            except ValueError:
                raise HTTPException(400, "Data limit must be a number of GB (0 = no limit)")
        if k == "upnp_location" and v and not v.startswith("http://"):
            raise HTTPException(400, "The UPnP address must start with http://")
        if k == "ntfy_url" and v and not v.startswith(("http://", "https://")):
            raise HTTPException(400, "The ntfy link must start with https:// (e.g. https://ntfy.sh/my-topic)")
        db.set_setting(k, v)
    return {"ok": True, "note": "Turning the blocker on or off takes effect after restarting the container."}


# -------------------------------------------------------------------- dhcp

@app.get("/api/dhcp")
def get_dhcp():
    cfg = dhcp.effective()
    names = {d["mac"]: d for d in db.q("SELECT mac, name, hostname, vendor, kind FROM devices")}
    now = time.time()
    ls = []
    for l in dhcp.leases():
        d = names.get(l["mac"]) or {}
        vendor = d.get("vendor") or ""
        vendor = "" if vendor.startswith("Private") else vendor
        ls.append(dict(l, name=d.get("name") or d.get("hostname") or l["hostname"] or vendor or "",
                       kind=d.get("kind", "other"), left=max(0, l["expires"] - now) if l["expires"] else None))
    res = []
    for r in dhcp.reservations():
        res.append(dict(r, display=r["name"] or r["hostname"] or r["mac"]))
    return {"config": cfg, "state": {k: v for k, v in dhcp.STATE.items()}, "leases": ls, "reservations": res,
            "problems": dhcp.validate(cfg) if cfg["subnet"] else []}


class DhcpIn(BaseModel):
    enabled: bool
    start: str
    end: str
    lease_hours: float = 12
    gateway: str = ""
    dns: str = ""
    domain: str = "lan"
    force: bool = False


@app.put("/api/dhcp")
def put_dhcp(body: DhcpIn):
    cfg = dict(dhcp.effective(), start=body.start.strip(), end=body.end.strip(), lease_hours=body.lease_hours,
               gateway=body.gateway.strip() or dhcp.effective()["gateway"], dns=body.dns.strip() or dhcp.effective()["dns"],
               domain=re.sub(r"[^a-z0-9.-]", "", body.domain.lower()).strip(".") or "lan")
    errs = dhcp.validate(cfg)
    if errs:
        raise HTTPException(400, errs[0])
    if body.enabled and dhcp.setting("dhcp_enabled") != "1" and not body.force:
        others = dhcp.STATE["other_servers"] if time.time() - dhcp.STATE["last_check"] < 600 else None
        if others is None:
            try:
                others = dhcp.check_now()
            except Exception as e:
                raise HTTPException(400, f"Couldn't check for other DHCP servers: {e}")
        if others:
            raise HTTPException(409, "Another DHCP server is still on: " + ", ".join(o["server"] for o in others)
                                + ". Turn off DHCP on your router first.")
    for k, v in (("dhcp_start", cfg["start"]), ("dhcp_end", cfg["end"]), ("dhcp_lease_hours", cfg["lease_hours"]),
                 ("dhcp_gateway", body.gateway.strip()), ("dhcp_dns", body.dns.strip()), ("dhcp_domain", cfg["domain"]),
                 ("dhcp_enabled", "1" if body.enabled else "0")):
        db.set_setting(k, v)
    dhcp.apply()
    if body.enabled and not dhcp.STATE["running"]:
        raise HTTPException(500, dhcp.STATE["error"] or "The DHCP server didn't start")
    return {"ok": True, "running": dhcp.STATE["running"]}


@app.post("/api/dhcp/check")
def dhcp_check():
    try:
        return {"servers": dhcp.check_now()}
    except Exception as e:
        raise HTTPException(400, f"Check failed: {e}")


@app.post("/api/notify/test")
def notify_test():
    if not notify.configured():
        raise HTTPException(400, "Add Telegram or ntfy details first, then save")
    res = notify.send_now("🔔 NetWatch test", "Alerts are working.")
    errors = [f"{ch}: {err}" for ch, err in res if err]
    if errors:
        raise HTTPException(400, "Failed — " + "; ".join(errors))
    return {"ok": True, "sent": [ch for ch, _ in res]}


# ------------------------------------------------------------------ health

@app.get("/api/health")
def get_health():
    now = time.time()
    samples = db.q("SELECT ts, ok, internet_ms, router_ms FROM health WHERE ts>? ORDER BY ts", (now - 86400,))
    # One point per 10 minutes for the chart.
    buckets = {}
    for smp in samples:
        b = int(smp["ts"] // 600) * 600
        cur = buckets.setdefault(b, {"ts": b, "ok": 1, "ms": [], "rms": []})
        cur["ok"] = min(cur["ok"], smp["ok"])
        if smp["internet_ms"] is not None:
            cur["ms"].append(smp["internet_ms"])
        if smp["router_ms"] is not None:
            cur["rms"].append(smp["router_ms"])
    chart = [{"ts": b["ts"], "ok": b["ok"], "ms": round(sorted(b["ms"])[len(b["ms"]) // 2], 1) if b["ms"] else None,
              "router_ms": round(sorted(b["rms"])[len(b["rms"]) // 2], 1) if b["rms"] else None}
             for b in sorted(buckets.values(), key=lambda x: x["ts"])]
    outages = db.q("SELECT * FROM outages ORDER BY start DESC LIMIT 30")
    for o in outages:
        o["duration"] = (o["end"] or now) - o["start"]
    week = db.q1("SELECT COUNT(*) n FROM outages WHERE start>?", (now - 7 * 86400,))["n"]
    return {
        "state": health.STATE,
        "uptime": {"day": health.uptime(1), "week": health.uptime(7), "month": health.uptime(30)},
        "outages": outages,
        "outages_week": week,
        "chart": chart,
        "speedtests": list(reversed(db.q("SELECT * FROM speedtests ORDER BY ts DESC LIMIT 40"))),
    }


@app.get("/api/usage")
def get_usage():
    days = []
    for i in range(29, -1, -1):
        day = time.strftime("%Y-%m-%d", time.localtime(time.time() - i * 86400))
        r = db.q1("SELECT rx, tx FROM usage_daily WHERE day=?", (day,))
        days.append({"day": day, "rx": r["rx"] if r else 0, "tx": r["tx"] if r else 0})
    crx, ctx = usage.cycle_total()
    months = db.q("SELECT substr(day,1,7) month, SUM(rx) rx, SUM(tx) tx FROM usage_daily "
                  "GROUP BY month ORDER BY month DESC LIMIT 12")
    return {
        "state": usage.STATE,
        "today": days[-1],
        "cycle": {"start": usage.cycle_start(), "rx": crx, "tx": ctx},
        "cap_gb": float(db.get_setting("data_cap_gb") or 0),
        "days": days,
        "months": months,
    }


@app.post("/api/usage/retry")
def usage_retry():
    usage.STATE["retry"] = True
    usage.STATE["retry_router"] = True
    return {"ok": True}


class RouterTest(BaseModel):
    user: str | None = None
    password: str | None = None
    host: str | None = None


@app.post("/api/usage/router-test")
def router_test(body: RouterTest):
    """Log in once with the given (or saved) details and report what was found. Returns no counter values."""
    from . import zte
    user = (body.user or db.get_setting("router_user") or "").strip()
    pw = body.password or db.get_setting("router_password") or ""
    host = (body.host or db.get_setting("router_host") or scanner.STATE.get("net", {}).get("gateway") or "").strip()
    if not (user and pw and host):
        raise HTTPException(400, "Enter the router username and password first")
    report = {"router": host}
    try:
        method, counters = zte.read(host, user, pw, report)
        report["result"] = {"wan": "Found the internet connection's own counters (exact).",
                            "lan": f"Using LAN ports + Wi-Fi counters ({len(counters)} found) — a close estimate.",
                            "none": "Logged in, but found no byte counters."}[method]
        report["ok"] = method != "none"
        report["counters"] = sorted(k.split("|", 1)[-1] for k in counters)
    except zte.LockedError as e:
        report.update(ok=False, result=str(e))
    except zte.LoginError as e:
        report.update(ok=False, result=str(e))
    except Exception as e:
        report.update(ok=False, result=f"Error: {e}")
    return report


@app.get("/api/speedtest/live")
def speedtest_live():
    return {"running": health.STATE["speedtest_running"], **health.STATE["live"]}


@app.post("/api/speedtest")
def speedtest():
    if health.STATE["speedtest_running"]:
        return {"ok": True, "running": True}
    if DEMO:
        from . import demo
        threading.Thread(target=demo.fake_speedtest, daemon=True).start()
    else:
        threading.Thread(target=health.run_speedtest, daemon=True).start()
    return {"ok": True}


# ------------------------------------------------------------------ export

@app.get("/api/export.xlsx")
def export_xlsx():
    name = f"NetWatch {time.strftime('%Y-%m-%d')}.xlsx"
    return RawResponse(export.to_xlsx(),
                       media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                       headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/api/export/{name}.csv")
def export_csv(name: str):
    if name not in export.CSV_NAMES:
        raise HTTPException(404, "Unknown export")
    return RawResponse(export.to_csv(name), media_type="text/csv; charset=utf-8",
                       headers={"Content-Disposition": f'attachment; filename="netwatch-{name}.csv"'})


# ------------------------------------------------------------------ static

@app.get("/sw.js")
def service_worker():
    return FileResponse(os.path.join(STATIC, "sw.js"), media_type="application/javascript",
                        headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"})


@app.get("/manifest.webmanifest")
def manifest():
    return FileResponse(os.path.join(STATIC, "manifest.webmanifest"), media_type="application/manifest+json")


app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
def index():
    # Add the version to file links so browsers load the new files after an update.
    with open(os.path.join(STATIC, "index.html"), encoding="utf-8") as f:
        html = f.read()
    for name in ("app.js", "style.css"):
        html = html.replace(f"/static/{name}", f"/static/{name}?v={VERSION}")
    return RawResponse(html, media_type="text/html", headers={"Cache-Control": "no-cache"})


@app.middleware("http")
async def no_stale_static(request: Request, call_next):
    response = await call_next(request)
    if request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.on_event("startup")
def startup():
    db.conn()
    if DEMO:
        from . import demo
        demo.seed()
        return
    scanner.start()
    blocker.start_dns()
    health.start()
    usage.start()
    dhcp.start()
