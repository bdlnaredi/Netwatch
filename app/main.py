"""NetWatch web app and API."""
import hashlib
import hmac
import json
import logging
import os
import secrets
import threading
import time

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import blocker, db, scanner

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")

VERSION = "1.0.0"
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
    }


@app.post("/api/scan")
def scan_now():
    scanner.trigger()
    return {"ok": True}


# ----------------------------------------------------------------- devices

def _device_out(d, today_minutes):
    d = dict(d)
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
    return [_device_out(d, tm) for d in rows]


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
    out = _device_out(d, tm)
    out["days"] = days
    out["sessions"] = sessions
    out["rules"] = [r for r in db.q("SELECT * FROM rules ORDER BY id")
                    if db.parse_devices(r["devices"]) == "*" or mac in db.parse_devices(r["devices"])]
    month = db.q1("SELECT SUM(minutes) m FROM presence WHERE mac=? AND day>=?",
                  (mac, time.strftime("%Y-%m-%d", time.localtime(now - 29 * 86400))))
    out["month_minutes"] = round(month["m"] or 0, 1)
    return out


class DeviceEdit(BaseModel):
    name: str | None = None
    kind: str | None = None
    notes: str | None = None
    known: bool | None = None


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
    domain = "*" if body.domain.strip() == "*" else blocker.clean_domain(body.domain)
    if not blocker.valid_domain(domain):
        raise HTTPException(400, "That doesn't look like a website address. Try something like youtube.com")
    if body.action not in ("block", "allow"):
        raise HTTPException(400, "Action must be block or allow")
    if body.action == "allow" and domain == "*":
        raise HTTPException(400, "Use a specific website for allow rules")
    for t in (body.start_time, body.end_time):
        if t and not (len(t) == 5 and t[2] == ":" and t[:2].isdigit() and t[3:].isdigit()):
            raise HTTPException(400, "Times must look like 21:30")
    days = "".join(sorted(set(c for c in body.days if c in "0123456"))) or "0123456"
    devices = "*" if body.devices == "*" or not body.devices else json.dumps([m.lower() for m in body.devices])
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
    """Would this site be blocked for this device right now?"""
    dev = db.q1("SELECT ip FROM devices WHERE mac=?", ((body.mac or "").lower(),)) if body.mac else None
    ip = dev["ip"] if dev else "0.0.0.0"
    return {"blocked": blocker.BLOCKER.is_blocked(blocker.clean_domain(body.domain), ip)}


# ------------------------------------------------------------------- lists

@app.get("/api/lists")
def lists():
    out = db.q("SELECT * FROM lists ORDER BY builtin DESC, id")
    for l in out:
        l["devices"] = db.parse_devices(l["devices"])
    return out


class ListIn(BaseModel):
    name: str | None = None
    url: str | None = None
    enabled: bool | None = None
    devices: list[str] | str | None = None


@app.post("/api/lists")
def add_list(body: ListIn):
    if not body.url or not body.url.startswith(("http://", "https://")):
        raise HTTPException(400, "Enter a link that starts with https://")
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
    blocker.BLOCKER.reload()
    return {"ok": True}


@app.post("/api/lists/refresh")
def refresh():
    threading.Thread(target=blocker.refresh_lists, kwargs={"force": True}, daemon=True).start()
    return {"ok": True}


# ---------------------------------------------------------------- settings

SETTING_KEYS = {"upstream_dns", "scan_interval", "offline_after", "dns_enabled"}


@app.get("/api/settings")
def get_settings():
    return {k: db.get_setting(k) for k in SETTING_KEYS}


@app.put("/api/settings")
def put_settings(body: dict):
    for k, v in body.items():
        if k not in SETTING_KEYS:
            continue
        v = str(v).strip()
        if k == "scan_interval" and not (v.isdigit() and 15 <= int(v) <= 3600):
            raise HTTPException(400, "Scan interval must be between 15 and 3600 seconds")
        if k == "offline_after" and not (v.isdigit() and 1 <= int(v) <= 30):
            raise HTTPException(400, "Offline after must be between 1 and 30 missed scans")
        db.set_setting(k, v)
    return {"ok": True, "note": "Turning the blocker on or off takes effect after restarting the container."}


# ------------------------------------------------------------------ static

app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
def index():
    return FileResponse(os.path.join(STATIC, "index.html"))


@app.on_event("startup")
def startup():
    db.conn()
    if DEMO:
        from . import demo
        demo.seed()
        return
    scanner.start()
    blocker.start_dns()
