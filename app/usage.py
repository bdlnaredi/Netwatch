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
import xml.etree.ElementTree as ET

from . import db, notify, scanner

log = logging.getLogger("netwatch.usage")

SERVICE = "urn:schemas-upnp-org:service:WANCommonInterfaceConfig:1"
STATE = {"status": "starting", "error": "", "router": "", "control_url": "",
         "rx_rate": 0.0, "tx_rate": 0.0, "last": 0}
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


def loop():
    time.sleep(10)
    url = stype = None
    prev_rx = prev_tx = None
    prev_t = None
    last_discover = 0
    while True:
        if not url and (time.time() - last_discover > 300 or STATE.pop("retry", False)):
            last_discover = time.time()
            STATE.update(status="searching", error="")
            try:
                url, stype = discover()
            except Exception as e:
                log.warning("UPnP discovery failed: %s", e)
            if url:
                STATE.update(status="ok", control_url=url, error="")
                log.info("Reading data usage from %s", url)
            else:
                STATE.update(status="unavailable",
                             error="Your router didn't answer. Turn on UPnP in the router settings, then wait 5 minutes.")
        if url:
            try:
                rx = soap(url, stype, "GetTotalBytesReceived")
                tx = soap(url, stype, "GetTotalBytesSent")
                now = time.time()
                drx, dtx = delta(prev_rx, rx), delta(prev_tx, tx)
                if prev_t:
                    secs = max(now - prev_t, 1)
                    STATE.update(rx_rate=drx * 8 / secs / 1e6, tx_rate=dtx * 8 / secs / 1e6)
                if drx or dtx:
                    add_usage(drx, dtx, now)
                prev_rx, prev_tx, prev_t = rx, tx, now
                STATE.update(status="ok", last=now, error="")
                check_cap()
            except Exception as e:
                STATE.update(status="error", error=f"Lost contact with the router's counters: {e}")
                url = None
                prev_rx = prev_tx = prev_t = None
        for _ in range(15):
            if STATE.get("retry") and not url:
                break
            time.sleep(1)


def start():
    threading.Thread(target=loop, daemon=True, name="usage").start()
