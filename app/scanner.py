"""Finds devices on the network and tracks when they are online."""
import csv
import logging
import threading
import time

import ipaddress
import socket

from . import db, notify
from .errors import describe
from .netinfo import detect

log = logging.getLogger("netwatch.scanner")

_vendors = {}
STATE = {"last_scan": 0, "scanning": False, "error": "", "net": {}, "conflicts": []}
_alerted_conflicts = set()
_wake = threading.Event()


def load_vendors():
    paths = ["/usr/share/ieee-data/oui.csv", "/app/oui.csv"]
    for p in paths:
        try:
            with open(p, newline="", encoding="utf-8", errors="ignore") as f:
                for row in csv.reader(f):
                    if len(row) >= 3 and len(row[1]) == 6:
                        _vendors[row[1].upper()] = row[2].strip()
            log.info("Loaded %d MAC vendors", len(_vendors))
            return
        except FileNotFoundError:
            continue


def is_private_mac(mac):
    try:
        return bool(int(mac.split(":")[0], 16) & 0x02)
    except Exception:
        return False


def vendor_for(mac):
    if is_private_mac(mac):
        return "Private (randomised) address"
    return _vendors.get(mac.replace(":", "")[:6].upper(), "")


def guess_kind(vendor, hostname):
    text = f"{vendor} {hostname}".lower()
    rules = [
        ("phone", ["iphone", "android", "galaxy", "redmi", "xiaomi", "oneplus", "oppo", "vivo", "realme",
                   "motorola", "pixel", "private (randomised)", "huawei", "nothing"]),
        ("tv", ["tv", "roku", "chromecast", "firetv", "fire tv", "lg electronics", "tcl", "hisense", "sony"]),
        ("computer", ["laptop", "desktop", "-pc", "macbook", "intel", "dell", "hewlett", "lenovo", "asustek",
                      "micro-star", "acer", "windows"]),
        ("router", ["zte", "tp-link", "netgear", "d-link", "tenda", "mikrotik", "ubiquiti", "router"]),
        ("speaker", ["echo", "amazon", "google home", "nest", "sonos"]),
        ("camera", ["camera", "cam", "hikvision", "dahua", "ezviz", "imou", "cp plus"]),
        ("tablet", ["ipad", "tab"]),
        ("server", ["unraid", "server", "nas", "synology"]),
    ]
    for kind, words in rules:
        if any(w in text for w in words):
            return kind
    return "other"


def lookup_hostname(ip, router):
    """Ask the router for the device's name (reverse DNS). Many routers answer this."""
    if not router:
        return ""
    try:
        from dnslib import DNSRecord, QTYPE
        rev = ".".join(reversed(ip.split("."))) + ".in-addr.arpa"
        ans = DNSRecord.parse(DNSRecord.question(rev, "PTR").send(router, 53, timeout=1.5))
        for rr in ans.rr:
            if rr.rtype == QTYPE.PTR:
                name = str(rr.rdata).rstrip(".")
                return name.split(".")[0] if name and not name[0].isdigit() else ""
    except Exception:
        pass  # many routers don't answer name lookups; the name stays empty
    return ""


def upsert_seen(mac, ip, now, hostname=""):
    mac = mac.lower()
    dev = db.q1("SELECT * FROM devices WHERE mac=?", (mac,))
    if not dev:
        vendor = vendor_for(mac)
        db.x("INSERT INTO devices(mac,ip,hostname,vendor,kind,first_seen,last_seen,online,missed) "
             "VALUES(?,?,?,?,?,?,?,0,0)", (mac, ip, hostname, vendor, guess_kind(vendor, hostname), now, now))
        dev = db.q1("SELECT * FROM devices WHERE mac=?", (mac,))
        if db.get_setting("initial_scan_done") == "1":
            label = hostname or (vendor if vendor and not is_private_mac(mac) else "Unknown device")
            notify.send("new_device", "🆕 New device on your Wi-Fi",
                        f"{label}\nIP {ip or '?'} · MAC {mac}\nOpen NetWatch to name it or block it.")
    return dev


def record_scan(found, now, interval, offline_after):
    """found: {mac: ip}. Updates online state, sessions and daily online minutes."""
    grace = (offline_after + 1) * interval
    day = db.today()
    for mac, ip in found.items():
        dev = upsert_seen(mac, ip, now)
        add = 0.0
        if dev["online"]:
            add = min(max(now - (dev["last_seen"] or now), 0), grace)
        else:
            db.x("INSERT INTO sessions(mac,start,end) VALUES(?,?,NULL)", (mac, now))
            if dev.get("watch"):
                notify.send("offline", "✅ Device back online", f"{display(dev)} is connected again.")
        db.x("UPDATE devices SET ip=?, last_seen=?, online=1, missed=0 WHERE mac=?", (ip, now, mac))
        if add:
            db.x("INSERT INTO presence(mac,day,minutes) VALUES(?,?,?) "
                 "ON CONFLICT(mac,day) DO UPDATE SET minutes=minutes+excluded.minutes", (mac, day, add / 60))
    for dev in db.q("SELECT * FROM devices WHERE online=1"):
        if dev["mac"] in found:
            continue
        missed = dev["missed"] + 1
        if missed >= offline_after:
            db.x("UPDATE devices SET online=0, missed=0 WHERE mac=?", (dev["mac"],))
            db.x("UPDATE sessions SET end=? WHERE mac=? AND end IS NULL", (dev["last_seen"], dev["mac"]))
            if dev.get("watch"):
                notify.send("offline", "⚠️ Device went offline",
                            f"{display(dev)} ({dev['ip']}) left the network at "
                            f"{time.strftime('%H:%M', time.localtime(dev['last_seen']))}.")
        else:
            db.x("UPDATE devices SET missed=? WHERE mac=?", (missed, dev["mac"]))


def display(dev):
    return dev.get("name") or dev.get("hostname") or dev.get("vendor") or dev.get("mac")


def check_conflicts(answers, net):
    """answers: list of (ip, mac). Two different devices answering for one IP = conflict."""
    by_ip = {}
    for ip, mac in answers:
        by_ip.setdefault(ip, set()).add(mac)
    conflicts = [{"ip": ip, "macs": sorted(macs)} for ip, macs in by_ip.items() if len(macs) > 1]
    STATE["conflicts"] = conflicts
    for c in conflicts:
        key = (c["ip"], tuple(c["macs"]), db.today())
        if key in _alerted_conflicts:
            continue
        _alerted_conflicts.add(key)
        names = []
        for m in c["macs"]:
            d = db.q1("SELECT * FROM devices WHERE mac=?", (m,))
            names.append(display(d) if d else m)
        notify.send("ip_conflict", "⚠️ IP address conflict",
                    f"{len(names)} devices are using {c['ip']}: {', '.join(names)}. "
                    "One of them may lose its connection. Restart one of them or give it a different fixed IP.")


def wake(mac):
    """Send a Wake-on-LAN magic packet."""
    raw = bytes.fromhex(mac.replace(":", "").replace("-", ""))
    if len(raw) != 6:
        raise ValueError("Bad MAC address")
    packet = b"\xff" * 6 + raw * 16
    targets = {"255.255.255.255"}
    subnet = STATE.get("net", {}).get("subnet")
    if subnet:
        targets.add(str(ipaddress.ip_network(subnet, strict=False).broadcast_address))
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    try:
        for t in targets:
            for port in (9, 7):
                s.sendto(packet, (t, port))
    finally:
        s.close()


def arp_sweep(net):
    from scapy.all import ARP, Ether, srp, conf
    conf.verb = 0
    ans, _ = srp(Ether(dst="ff:ff:ff:ff:ff:ff") / ARP(pdst=net["subnet"]),
                 iface=net["interface"], timeout=2, retry=1, inter=0.002)
    found, answers = {}, []
    for _, r in ans:
        found[r[ARP].hwsrc.lower()] = r[ARP].psrc
        answers.append((r[ARP].psrc, r[ARP].hwsrc.lower()))
    check_conflicts(answers, net)
    return found


def scan_once():
    net = detect()
    STATE["net"] = net
    if not net["subnet"] or not net["interface"]:
        STATE["error"] = "Could not find the network. Make sure the container uses Network Type: host."
        return
    STATE["scanning"] = True
    try:
        found = arp_sweep(net)
        if net["ip"] and net["mac"]:
            found[net["mac"]] = net["ip"]  # the Unraid server itself
        interval = int(db.get_setting("scan_interval") or 60)
        offline_after = int(db.get_setting("offline_after") or 3)
        record_scan(found, time.time(), interval, offline_after)
        # Fill in missing names from the router.
        for dev in db.q("SELECT mac,ip,vendor FROM devices WHERE hostname='' AND online=1"):
            name = lookup_hostname(dev["ip"], net["gateway"])
            if name:
                db.x("UPDATE devices SET hostname=? WHERE mac=?", (name, dev["mac"]))
        if net["mac"]:
            db.x("UPDATE devices SET kind='server' WHERE mac=? AND kind='other'", (net["mac"],))
        if db.get_setting("initial_scan_done") != "1":
            db.set_setting("initial_scan_done", "1")
            db.x("UPDATE devices SET known=1")  # everything there on day one is yours
        from . import blocker
        blocker.BLOCKER.refresh_devices()  # time limits use the new online minutes
        STATE["error"] = ""
    except PermissionError:
        STATE["error"] = "No permission to scan. Run with Network Type: host and add --cap-add=NET_RAW --cap-add=NET_ADMIN."
    except Exception as e:  # keep running whatever happens
        log.exception("scan failed")
        STATE["error"] = f"Scan failed: {describe(e)}."
    finally:
        STATE["scanning"] = False
        STATE["last_scan"] = time.time()


def start_dhcp_listener():
    """Devices announce their name when they join the network (DHCP). Pick that up."""
    def run():
        try:
            from scapy.all import AsyncSniffer, DHCP, Ether
        except Exception:
            return

        def handle(pkt):
            try:
                if DHCP not in pkt:
                    return
                opts = {o[0]: o[1] for o in pkt[DHCP].options if isinstance(o, tuple) and len(o) >= 2}
                name = opts.get("hostname")
                if not name:
                    return
                if isinstance(name, bytes):
                    name = name.decode(errors="ignore")
                mac = pkt[Ether].src.lower()
                dev = upsert_seen(mac, "", time.time(), name)
                if not dev.get("hostname") or dev["hostname"] != name:
                    db.x("UPDATE devices SET hostname=? WHERE mac=?", (name[:63], mac))
                    if dev.get("kind") == "other":
                        db.x("UPDATE devices SET kind=? WHERE mac=?", (guess_kind(dev.get("vendor", ""), name), mac))
            except Exception:
                pass  # ignore packets we can't read

        net = detect()
        try:
            AsyncSniffer(iface=net["interface"], filter="udp and (port 67 or port 68)",
                         prn=handle, store=False).start()
            log.info("Listening for device names on %s", net["interface"])
        except Exception as e:
            log.warning("Device name listener not started: %s", e)

    threading.Thread(target=run, daemon=True).start()


def trigger():
    _wake.set()


def loop():
    load_vendors()
    start_dhcp_listener()
    last_cleanup = 0
    while True:
        scan_once()
        if time.time() - last_cleanup > 86400:
            db.cleanup()
            last_cleanup = time.time()
        interval = max(int(db.get_setting("scan_interval") or 60), 15)
        _wake.wait(interval)
        _wake.clear()


def start():
    threading.Thread(target=loop, daemon=True, name="scanner").start()


def mac_for_ip(ip):
    r = db.q1("SELECT mac FROM devices WHERE ip=? ORDER BY last_seen DESC LIMIT 1", (ip,))
    return r["mac"] if r else None
