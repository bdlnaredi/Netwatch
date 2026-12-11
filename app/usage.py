"""Total internet data used through the router, read from the router's UPnP counters.

Most home routers (including ZTE ONTs) answer the standard UPnP "WANCommonInterfaceConfig"
service with the total bytes sent and received on the internet connection. No router
password is needed. These are totals for the whole network, not per device.
"""
import logging
import re
import socket
import threading
import time
import urllib.parse
import urllib.request
from defusedxml import ElementTree as ET

from . import db, notify, scanner
from .errors import describe

log = logging.getLogger("netwatch.usage")

SERVICE = "urn:schemas-upnp-org:service:WANCommonInterfaceConfig:1"
STATE = {"status": "starting", "error": "", "router": "", "control_url": "", "method": "",
         "rx_rate": 0.0, "tx_rate": 0.0, "last": 0, "counters": 0}
WRAP = 2 ** 32


# ----------------------------------------------------------------- discovery

def ssdp_locations(timeout=3.0):
    """Ask the network for internet gateway devices. Returns {location_url: from_ip}."""
    targets = ["urn:schemas-upnp-org:device:InternetGatewayDevice:1",
               "urn:schemas-upnp-org:device:InternetGatewayDevice:2", SERVICE]
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
    s.settimeout(0.5)
    found = {}
    try:
        for st in targets:
            msg = ("M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\n"
                   f"MX: 2\r\nST: {st}\r\n\r\n").encode()
            s.sendto(msg, ("239.255.255.250", 1900))
        end = time.time() + timeout
        while time.time() < end:
            try:
                data, addr = s.recvfrom(4096)
            except socket.timeout:
                continue
            m = re.search(rb"(?im)^location:\s*(\S+)", data)
            if m:
                found[m.group(1).decode(errors="ignore")] = addr[0]
    finally:
        s.close()
    return found


def find_control_url(location):
    """Read the router's description file and return the WAN counters control URL."""
    with urllib.request.urlopen(location, timeout=5) as r:
        xml = r.read()
    root = ET.fromstring(xml)
    ns = ""
    if root.tag.startswith("{"):
        ns = root.tag.split("}")[0] + "}"
    base = root.findtext(f"{ns}URLBase") or location
    for svc in root.iter(f"{ns}service"):
        stype = svc.findtext(f"{ns}serviceType") or ""
        if "WANCommonInterfaceConfig" in stype:
            return urllib.parse.urljoin(base, svc.findtext(f"{ns}controlURL") or ""), stype
    return None, None


def soap(control_url, stype, action):
    body = (f'<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            f's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
            f'<u:{action} xmlns:u="{stype}"/></s:Body></s:Envelope>').encode()
    req = urllib.request.Request(control_url, data=body, method="POST", headers={
        "Content-Type": 'text/xml; charset="utf-8"', "SOAPAction": f'"{stype}#{action}"'})
    with urllib.request.urlopen(req, timeout=5) as r:
        text = r.read().decode(errors="ignore")
    m = re.search(r"<NewTotalBytes(?:Received|Sent)>(\d+)<", text)
    if not m:
        raise ValueError(f"Router gave no number for {action}")
    return int(m.group(1))


def discover():
    """Find the router's counters. Returns (control_url, service_type) or (None, None)."""
    manual = db.get_setting("upnp_location")
    gateway = scanner.STATE.get("net", {}).get("gateway")
    locations = {manual: gateway} if manual else ssdp_locations()
    # Prefer the device that is our router.
    ordered = sorted(locations.items(), key=lambda kv: 0 if kv[1] == gateway else 1)
    for loc, ip in ordered:
        try:
            url, stype = find_control_url(loc)
            if url:
                soap(url, stype, "GetTotalBytesReceived")  # make sure it really answers
                STATE["router"] = ip
                return url, stype
        except Exception as e:
            log.info("UPnP device %s not usable: %s", loc, e)
    return None, None


# ------------------------------------------------------------------- counting

def delta(prev, cur):
    """Bytes since the last reading, handling 32-bit wrap-around and router restarts."""
    if prev is None:
        return 0
    if cur >= prev:
        return cur - prev
    if prev > WRAP * 0.75 and cur < WRAP * 0.25:  # counter wrapped past 4 GB
        return cur + WRAP - prev
    return cur  # router restarted: counting began again from 0


def add_usage(rx, tx, now=None):
    day = time.strftime("%Y-%m-%d", time.localtime(now or time.time()))
    db.x("INSERT INTO usage_daily(day,rx,tx) VALUES(?,?,?) "
         "ON CONFLICT(day) DO UPDATE SET rx=rx+excluded.rx, tx=tx+excluded.tx", (day, rx, tx))


def cycle_start(today=None):
    """First day of the current billing cycle (setting billing_day, default 1)."""
    t = time.localtime(today or time.time())
    bd = max(1, min(int(db.get_setting("billing_day") or 1), 28))
    y, m = t.tm_year, t.tm_mon
    if t.tm_mday < bd:
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    return f"{y:04d}-{m:02d}-{bd:02d}"


def cycle_total():
    r = db.q1("SELECT SUM(rx) rx, SUM(tx) tx FROM usage_daily WHERE day>=?", (cycle_start(),))
    return (r["rx"] or 0), (r["tx"] or 0)


def check_cap():
    cap_gb = float(db.get_setting("data_cap_gb") or 0)
    if not cap_gb:
        return
    rx, tx = cycle_total()
    used = (rx + tx) / 1e9
    start = cycle_start()
    for pct in (80, 100):
        key = f"cap_alert_{pct}"
        if used >= cap_gb * pct / 100 and db.get_setting(key) != start:
            db.set_setting(key, start)
            notify.send(None, "📶 Data limit" if pct == 100 else "📶 Data usage at 80%",
                        f"{used:.1f} GB of your {cap_gb:.0f} GB monthly data used since {start}.")


MAX_BPS = 2.5e9 / 8  # ignore impossible jumps (more than 2.5 Gbps)


def _router_creds():
    return (db.get_setting("router_user") or "").strip(), db.get_setting("router_password") or ""


def _record(prev, cur, now, prev_t):
    """Per-counter deltas -> totals. Returns (drx, dtx)."""
    drx = dtx = 0
    secs = max(now - prev_t, 1) if prev_t else None
    for key, (rx, tx) in cur.items():
        if key in prev:
            a, b = delta(prev[key][0], rx), delta(prev[key][1], tx)
            if secs and (a > MAX_BPS * secs or b > MAX_BPS * secs):
                continue
            drx += a
            dtx += b
    return drx, dtx


def loop():
    time.sleep(10)
    url = stype = None
    prev, prev_t, prev_method = {}, None, None
    last_discover = 0
    zte_wait_until = 0
    zte_fail_creds = None
    while True:
        now = time.time()
        method, cur, interval = None, None, 15
        # 1) UPnP (exact, no password)
        if not url and (now - last_discover > 300 or STATE.pop("retry", False)):
            last_discover = now
            try:
                url, stype = discover()
            except Exception as e:
                log.warning("UPnP discovery failed: %s", e)
            if url:
                STATE.update(control_url=url)
                log.info("Reading data usage from %s", url)
        if url:
            try:
                cur = {"upnp": (soap(url, stype, "GetTotalBytesReceived"), soap(url, stype, "GetTotalBytesSent"))}
                method = "upnp"
            except Exception as e:
                log.info("UPnP read failed: %s", e)
                url = None
        # 2) Router login (ZTE), if UPnP isn't available and a password is set
        user, pw = _router_creds()
        if method is None and user and pw:
            interval = max(60, int(float(db.get_setting("router_poll_minutes") or 5) * 60))
            creds = (user, pw)
            if creds == zte_fail_creds:
                STATE.update(status="error", method="", error=STATE.get("error") or "Router login failed.")
            elif now >= zte_wait_until or STATE.pop("retry_router", False):
                from . import zte
                gateway = db.get_setting("router_host") or scanner.STATE.get("net", {}).get("gateway")
                try:
                    m, cur = zte.read(gateway, user, pw)
                    if m == "none":
                        STATE.update(status="error", method="", error="Logged in to the router, but found no data counters. "
                                     "Use 'Test router login' in Settings and send the report.")
                        cur = None
                        zte_wait_until = now + 1800
                    else:
                        method = f"zte_{m}"
                except zte.LockedError:
                    STATE.update(status="error", method="", error=zte.MESSAGES["locked"])
                    zte_wait_until = now + 900
                except zte.LoginError as e:
                    STATE.update(status="error", method="", error=zte.MESSAGES.get(e.code, "Router login failed."))
                    if e.code == "refused":
                        zte_fail_creds = creds  # wrong password: stop until it's changed, to avoid a lockout
                    else:
                        zte_wait_until = now + 600
                except Exception as e:  # keep the loop alive whatever happens
                    log.exception("router read failed")
                    STATE.update(status="error", method="", error=f"Reading the router failed: {describe(e)}.")
                    zte_wait_until = now + 600
            else:
                interval = max(5, int(zte_wait_until - now)) if zte_wait_until > now else interval
        if method is None and not (user and pw) and not url:
            STATE.update(status="unavailable", method="",
                         error="Your router didn't answer UPnP. Turn on UPnP, or add your router login in Settings.")
        if method:
            if method != prev_method:
                prev, prev_t = {}, None  # new source: start counting from here
            drx, dtx = _record(prev, cur, now, prev_t)
            if prev_t:
                secs = max(now - prev_t, 1)
                STATE.update(rx_rate=drx * 8 / secs / 1e6, tx_rate=dtx * 8 / secs / 1e6)
            if drx or dtx:
                add_usage(drx, dtx, now)
            prev, prev_t, prev_method = cur, now, method
            STATE.update(status="ok", method=method, last=now, error="", counters=len(cur))
            check_cap()
        # Sleep, but wake early for "Try again".
        for _ in range(int(interval)):
            if STATE.get("retry") or STATE.get("retry_router"):
                break
            time.sleep(1)


def start():
    threading.Thread(target=loop, daemon=True, name="usage").start()
