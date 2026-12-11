"""Internet health: up/down monitor with outage log, and scheduled speed tests."""
import logging
import socket
import threading
import time
import urllib.request

from . import db, notify, scanner
from .errors import describe

log = logging.getLogger("netwatch.health")

STATE = {"online": None, "since": None, "internet_ms": None, "router_ms": None, "last_check": 0,
         "speedtest_running": False, "speedtest_progress": "",
         # Live values for the speedometer while a test runs.
         "live": {"phase": "", "mbps": 0.0, "ping": None, "down": None, "up": None}}
INTERNET_TARGETS = [("1.1.1.1", 53), ("8.8.8.8", 53), ("208.67.222.222", 53), ("9.9.9.9", 53)]
_speed_lock = threading.Lock()


def tcp_ms(host, port, timeout=3.0):
    start = time.perf_counter()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return (time.perf_counter() - start) * 1000
    except OSError:
        return None


def check():
    results = [tcp_ms(h, p) for h, p in INTERNET_TARGETS[:3]]
    ok = [r for r in results if r is not None]
    internet_ms = min(ok) if ok else None
    router = scanner.STATE.get("net", {}).get("gateway")
    router_ms = None
    if router:
        for port in (80, 443, 53):
            router_ms = tcp_ms(router, port, timeout=1.5)
            if router_ms is not None:
                break
    return internet_ms is not None, internet_ms, router_ms


def _fmt_duration(sec):
    sec = int(sec)
    if sec < 60:
        return f"{sec} sec"
    if sec < 3600:
        return f"{sec // 60} min"
    return f"{sec // 3600} h {(sec % 3600) // 60} min"


def monitor_loop():
    fails = 0
    first_fail = None
    open_outage = db.q1("SELECT * FROM outages WHERE end IS NULL ORDER BY id DESC LIMIT 1")
    while True:
        now = time.time()
        try:
            ok, inet, rtr = check()
        except Exception:
            log.exception("health check failed")
            ok, inet, rtr = False, None, None
        STATE.update(internet_ms=inet, router_ms=rtr, last_check=now)
        db.x("INSERT OR REPLACE INTO health(ts,ok,internet_ms,router_ms) VALUES(?,?,?,?)",
             (now, int(ok), inet, rtr))
        if ok:
            if open_outage:
                db.x("UPDATE outages SET end=? WHERE id=?", (now, open_outage["id"]))
                dur = now - open_outage["start"]
                notify.send("internet", "✅ Internet is back",
                            f"It was down for {_fmt_duration(dur)} "
                            f"(from {time.strftime('%H:%M', time.localtime(open_outage['start']))}).")
                open_outage = None
                STATE["since"] = now
            if STATE["online"] is not True and STATE["since"] is None:
                STATE["since"] = now
            STATE["online"] = True
            fails, first_fail = 0, None
        else:
            fails += 1
            first_fail = first_fail or now
            if fails >= 2 and not open_outage:
                oid = db.x("INSERT INTO outages(start,end) VALUES(?,NULL)", (first_fail,))
                open_outage = {"id": oid, "start": first_fail}
                STATE.update(online=False, since=first_fail)
                router_note = "Your router is reachable, so the problem is probably with Netplus." if rtr \
                    else "Your router is not answering either — check it has power."
                # Usually can't be delivered while the internet is down; sent if it recovers quickly.
                notify.send("internet", "❌ Internet is down",
                            f"Down since {time.strftime('%H:%M', time.localtime(first_fail))}. {router_note}")
        time.sleep(60 if ok else 30)


# -------------------------------------------------------------- speed test
CF = "https://speed.cloudflare.com"


def _download(deadline, counter, lock):
    while time.time() < deadline:
        try:
            req = urllib.request.Request(f"{CF}/__down?bytes=50000000", headers={"User-Agent": "NetWatch"})
            with urllib.request.urlopen(req, timeout=15) as r:
                while time.time() < deadline:
                    chunk = r.read(65536)
                    if not chunk:
                        break
                    with lock:
                        counter[0] += len(chunk)
        except Exception:
            time.sleep(0.2)


def _upload(deadline, counter, lock):
    body = b"0" * 4_000_000
    while time.time() < deadline:
        try:
            req = urllib.request.Request(f"{CF}/__up", data=body, method="POST",
                                         headers={"Content-Type": "application/octet-stream", "User-Agent": "NetWatch"})
            with urllib.request.urlopen(req, timeout=20) as r:
                r.read()
            if time.time() <= deadline + 2:
                with lock:
                    counter[0] += len(body)
        except Exception:
            time.sleep(0.2)


def _measure(fn, seconds, threads=4):
    counter, lock = [0], threading.Lock()
    start = time.time()
    deadline = start + seconds
    ts = [threading.Thread(target=fn, args=(deadline, counter, lock), daemon=True) for _ in range(threads)]
    for t in ts:
        t.start()
    # Update the live speed (last ~1.5 s) for the speedometer.
    history = [(start, 0)]
    while any(t.is_alive() for t in ts) and time.time() < deadline + 25:
        time.sleep(0.25)
        now = time.time()
        with lock:
            total = counter[0]
        history.append((now, total))
        while len(history) > 2 and now - history[0][0] > 1.5:
            history.pop(0)
        t0, b0 = history[0]
        if now > t0:
            STATE["live"]["mbps"] = round((total - b0) * 8 / (now - t0) / 1e6, 1)
        if now >= deadline:
            break
    for t in ts:
        t.join(max(0, deadline + 25 - time.time()))
    elapsed = max(min(time.time(), deadline + 2) - start, 0.1)
    return counter[0] * 8 / elapsed / 1e6


def run_speedtest():
    if not _speed_lock.acquire(blocking=False):
        return None
    STATE["speedtest_running"] = True
    live = STATE["live"]
    live.update(phase="ping", mbps=0.0, ping=None, down=None, up=None)
    try:
        STATE["speedtest_progress"] = "Measuring ping…"
        pings = []
        for _ in range(5):
            p = tcp_ms("speed.cloudflare.com", 443)
            if p is not None:
                pings.append(p)
                live["ping"] = round(min(pings), 1)
        if not pings:
            raise RuntimeError("Could not reach the speed test server")
        ping = min(pings)
        STATE["speedtest_progress"] = "Testing download…"
        live.update(phase="download", mbps=0.0)
        down = _measure(_download, 10)
        live.update(down=round(down, 1), phase="upload", mbps=0.0)
        STATE["speedtest_progress"] = "Testing upload…"
        up = _measure(_upload, 8)
        live.update(up=round(up, 1), phase="done", mbps=0.0)
        db.x("INSERT INTO speedtests(ts,down,up,ping,error) VALUES(?,?,?,?, '')",
             (time.time(), round(down, 1), round(up, 1), round(ping, 1)))
        threshold = float(db.get_setting("alert_speed_below") or 0)
        if threshold and down < threshold:
            notify.send(None, "🐢 Slow internet",
                        f"Speed test: {down:.0f} Mbps down / {up:.0f} Mbps up (your alert is below {threshold:.0f} Mbps).")
        return {"down": down, "up": up, "ping": ping}
    except Exception as e:  # record the failed test with a friendly reason
        live.update(phase="error", mbps=0.0)
        reason = "couldn't reach the speed test server" if isinstance(e, RuntimeError) else describe(e)
        db.x("INSERT INTO speedtests(ts,down,up,ping,error) VALUES(?,?,?,?,?)",
             (time.time(), 0, 0, 0, "Speed test failed: " + reason))
        return None
    finally:
        STATE["speedtest_running"] = False
        STATE["speedtest_progress"] = ""
        _speed_lock.release()


def speed_loop():
    time.sleep(120)
    while True:
        hours = float(db.get_setting("speedtest_hours") or 0)
        if hours > 0:
            last = db.q1("SELECT MAX(ts) t FROM speedtests")["t"] or 0
            if time.time() - last >= hours * 3600 and STATE["online"] is not False:
                run_speedtest()
        time.sleep(300)


def uptime(days):
    since = time.time() - days * 86400
    now = time.time()
    down = 0.0
    for o in db.q("SELECT start, end FROM outages WHERE end IS NULL OR end > ?", (since,)):
        down += (o["end"] or now) - max(o["start"], since)
    return round(100 * (1 - down / (days * 86400)), 2)


def start():
    threading.Thread(target=monitor_loop, daemon=True, name="health").start()
    threading.Thread(target=speed_loop, daemon=True, name="speedtest").start()
