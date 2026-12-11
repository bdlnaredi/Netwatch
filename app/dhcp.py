"""DHCP server: NetWatch hands out IP addresses using dnsmasq (the same engine Pi-hole uses).

dnsmasq runs with its DNS part switched off (port=0) because NetWatch already answers DNS.
Devices get: an IP from the range, the real router as their gateway, and NetWatch as DNS.
Off by default. Before switching on, the router's own DHCP server must be turned off.
"""
import ipaddress
import logging
import os
import random
import re
import shutil
import signal
import subprocess
import threading
import time

from . import db, notify, scanner

log = logging.getLogger("netwatch.dhcp")

DIR = os.path.join(db.DATA_DIR, "dhcp")
CONF = os.path.join(DIR, "dnsmasq.conf")
LEASES = os.path.join(DIR, "dnsmasq.leases")
LOGFILE = os.path.join(DIR, "dnsmasq.log")

STATE = {"running": False, "error": "", "pid": None, "started": 0, "other_servers": [], "last_check": 0,
         "checking": False}
_proc = None
_lock = threading.RLock()
_wake = threading.Event()

DEFAULTS = {
    "dhcp_enabled": "0",
    "dhcp_start": "",
    "dhcp_end": "",
    "dhcp_lease_hours": "12",
    "dhcp_gateway": "",
    "dhcp_dns": "",
    "dhcp_domain": "lan",
}


def setting(key):
    v = db.get_setting(key)
    return DEFAULTS.get(key, "") if v is None else v


def network():
    net = scanner.STATE.get("net", {})
    sub = net.get("subnet")
    return (ipaddress.ip_network(sub, strict=False) if sub else None), net.get("ip"), net.get("gateway"), net.get("interface")


def default_range(subnet, avoid):
    """The biggest block inside .100-.250 that leaves out the router and the server."""
    lo = int(subnet.network_address) + 100
    hi = min(int(subnet.broadcast_address) - 5, int(subnet.network_address) + 250)
    bad = sorted(int(ipaddress.ip_address(a)) for a in avoid if a and ipaddress.ip_address(a) in subnet)
    blocks, cur = [], lo
    for b in bad + [hi + 1]:
        if b < lo:
            continue
        if b > hi + 1:
            b = hi + 1
        if b - 1 >= cur:
            blocks.append((cur, b - 1))
        cur = max(cur, b + 1)
    a, z = max(blocks, key=lambda x: x[1] - x[0]) if blocks else (lo, hi)
    return str(ipaddress.ip_address(a)), str(ipaddress.ip_address(z))


def effective():
    """Settings with sensible defaults filled in from the network."""
    subnet, my_ip, gw, iface = network()
    start, end = setting("dhcp_start"), setting("dhcp_end")
    if subnet and not (start and end):
        start, end = default_range(subnet, [gw, my_ip])
    return {
        "enabled": setting("dhcp_enabled") == "1",
        "start": start, "end": end,
        "lease_hours": float(setting("dhcp_lease_hours") or 12),
        "gateway": setting("dhcp_gateway") or gw or "",
        "dns": setting("dhcp_dns") or my_ip or "",
        "domain": (setting("dhcp_domain") or "lan").strip(".") or "lan",
        "subnet": str(subnet) if subnet else "",
        "netmask": str(subnet.netmask) if subnet else "",
        "interface": iface or "",
        "server_ip": my_ip or "",
    }


def reservations():
    return db.q("SELECT mac, fixed_ip, name, hostname FROM devices WHERE fixed_ip != '' AND fixed_ip IS NOT NULL")


def slug(name):
    s = re.sub(r"[^a-z0-9-]+", "-", (name or "").lower()).strip("-")
    return s[:40]


def validate(cfg, extra_reservations=None):
    """Return a list of problems (empty = OK)."""
    errs = []
    if not cfg["subnet"]:
        return ["NetWatch hasn't detected your network yet. Wait a minute and try again."]
    net = ipaddress.ip_network(cfg["subnet"])
    try:
        a, b = ipaddress.ip_address(cfg["start"]), ipaddress.ip_address(cfg["end"])
    except ValueError:
        return ["The address range must be two IP addresses, like 192.168.0.100 and 192.168.0.250"]
    if a not in net or b not in net:
        errs.append(f"The range must be inside your network {net}.")
    if a > b:
        errs.append("The first address of the range must be lower than the last.")
    for label, ip in (("router", cfg["gateway"]), ("Unraid server", cfg["server_ip"])):
        try:
            if ip and a <= ipaddress.ip_address(ip) <= b:
                errs.append(f"The range includes the {label}'s address {ip}. Pick a range that leaves it out.")
        except ValueError:
            pass  # not an IP address: nothing to compare
    try:
        if ipaddress.ip_address(cfg["gateway"]) not in net:
            errs.append("The gateway (router) must be on your network.")
    except ValueError:
        errs.append("Gateway must be an IP address.")
    try:
        ipaddress.ip_address(cfg["dns"])
    except ValueError:
        errs.append("DNS server must be an IP address.")
    if not 0.5 <= cfg["lease_hours"] <= 24 * 30:
        errs.append("Lease time must be between 0.5 and 720 hours.")
    seen = {}
    for r in (extra_reservations if extra_reservations is not None else reservations()):
        try:
            ip = ipaddress.ip_address(r["fixed_ip"])
        except ValueError:
            errs.append(f"Fixed IP {r['fixed_ip']} is not valid.")
            continue
        if ip not in net:
            errs.append(f"Fixed IP {ip} is outside your network.")
        if str(ip) in (cfg["gateway"], cfg["server_ip"]):
            errs.append(f"Fixed IP {ip} is already the router's or server's address.")
        if str(ip) in seen:
            errs.append(f"Fixed IP {ip} is given to two devices.")
        seen[str(ip)] = r["mac"]
    return errs


def build_conf(cfg):
    lease = int(cfg["lease_hours"] * 3600)
    lines = [
        "# Written by NetWatch. Changes here are overwritten.",
        "port=0",                                  # no DNS: NetWatch answers DNS itself
        f"interface={cfg['interface']}",
        "bind-dynamic",
        "dhcp-authoritative",
        f"dhcp-range={cfg['start']},{cfg['end']},{cfg['netmask']},{lease}",
        f"dhcp-option=option:router,{cfg['gateway']}",
        f"dhcp-option=option:dns-server,{cfg['dns']}",
        f"dhcp-option=option:domain-name,{cfg['domain']}",
        f"domain={cfg['domain']}",
        f"dhcp-leasefile={LEASES}",
        "dhcp-rapid-commit",
        f"log-facility={LOGFILE}",
        "user=root",
    ]
    for r in reservations():
        name = slug(r["name"] or r["hostname"])
        lines.append(f"dhcp-host={r['mac']},{r['fixed_ip']}" + (f",{name}" if name else ""))
    return "\n".join(lines) + "\n"


def leases():
    """Active leases from dnsmasq: expiry mac ip hostname clientid."""
    out = []
    try:
        with open(LEASES) as f:
            for line in f:
                p = line.split()
                if len(p) >= 4:
                    out.append({"expires": int(p[0]), "mac": p[1].lower(), "ip": p[2],
                                "hostname": "" if p[3] == "*" else p[3]})
    except FileNotFoundError:
        pass  # no leases yet
    return out


def _stop():
    global _proc
    if _proc and _proc.poll() is None:
        _proc.send_signal(signal.SIGTERM)
        try:
            _proc.wait(5)
        except subprocess.TimeoutExpired:
            _proc.kill()
    _proc = None
    STATE.update(running=False, pid=None)


def _start(cfg):
    global _proc
    os.makedirs(DIR, exist_ok=True)
    if not shutil.which("dnsmasq"):
        STATE["error"] = "dnsmasq is missing from the container image."
        return
    with open(CONF, "w") as f:
        f.write(build_conf(cfg))
    test = subprocess.run(["dnsmasq", "--test", f"--conf-file={CONF}"], capture_output=True, text=True)
    if test.returncode != 0:
        STATE["error"] = "Bad DHCP settings: " + (test.stderr or test.stdout).strip()[:200]
        return
    _proc = subprocess.Popen(["dnsmasq", "--keep-in-foreground", f"--conf-file={CONF}", f"--pid-file={DIR}/dnsmasq.pid"],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    time.sleep(1.0)
    if _proc.poll() is not None:
        out = (_proc.stdout.read() or "").strip()
        msg = out.splitlines()[-1] if out else "dnsmasq stopped"
        if "Address in use" in out or "address already in use" in out.lower():
            msg = "Port 67 is already used by another DHCP server on the Unraid server (e.g. Pi-hole or another dnsmasq)."
        STATE.update(error=f"DHCP server could not start: {msg}", running=False)
        _proc = None
        return
    STATE.update(running=True, pid=_proc.pid, error="", started=time.time())
    log.info("DHCP server running on %s, range %s-%s", cfg["interface"], cfg["start"], cfg["end"])


def apply():
    """(Re)start or stop dnsmasq to match the settings."""
    with _lock:
        cfg = effective()
        _stop()
        if not cfg["enabled"]:
            STATE["error"] = ""
            return
        errs = validate(cfg)
        if errs:
            STATE["error"] = errs[0]
            return
        _start(cfg)


# ------------------------------------------------------------- conflict check

def find_other_servers(timeout=4.0):
    """Send a DHCP 'discover' and list every server that answers (except NetWatch itself)."""
    from scapy.all import BOOTP, DHCP, IP, UDP, Ether, AsyncSniffer, sendp, conf
    conf.verb = 0
    subnet, my_ip, gw, iface = network()
    if not iface:
        raise RuntimeError("Network not detected yet")
    fake_mac = "02:%02x:%02x:%02x:%02x:%02x" % tuple(random.randint(0, 255) for _ in range(5))
    raw = bytes.fromhex(fake_mac.replace(":", ""))
    xid = random.randint(1, 2 ** 31)
    sn = AsyncSniffer(iface=iface, filter="udp and (port 67 or port 68)", store=True)
    sn.start()
    time.sleep(0.3)
    pkt = (Ether(src=scanner.STATE.get("net", {}).get("mac") or None, dst="ff:ff:ff:ff:ff:ff")
           / IP(src="0.0.0.0", dst="255.255.255.255") / UDP(sport=68, dport=67)
           / BOOTP(chaddr=raw + b"\0" * 10, xid=xid, flags=0x8000)
           / DHCP(options=[("message-type", "discover"), ("hostname", "netwatch-check"), "end"]))
    sendp(pkt, iface=iface)
    time.sleep(timeout)
    found = {}
    try:
        captured = sn.stop() or []
    except Exception as e:
        raise RuntimeError("couldn't listen for DHCP answers") from e
    for p in captured:
        try:
            if BOOTP in p and p[BOOTP].xid == xid and p[BOOTP].op == 2:
                opts = {o[0]: o[1] for o in p[DHCP].options if isinstance(o, tuple)}
                server = opts.get("server_id") or p[IP].src
                if str(server) == my_ip and STATE["running"]:
                    continue
                found[str(server)] = {"server": str(server), "mac": p[Ether].src.lower(),
                                      "offered": p[BOOTP].yiaddr, "router": str(opts.get("router", "")),
                                      "dns": str(opts.get("name_server", ""))}
        except Exception:
            continue
    return list(found.values())


def check_now():
    STATE["checking"] = True
    try:
        others = find_other_servers()
        STATE.update(other_servers=others, last_check=time.time())
        return others
    finally:
        STATE["checking"] = False


def sync_hostnames():
    """Use the names devices give when asking for an address."""
    for l in leases():
        if l["hostname"]:
            db.x("UPDATE devices SET hostname=? WHERE mac=? AND (hostname='' OR hostname IS NULL)", (l["hostname"], l["mac"]))


def loop():
    time.sleep(8)  # let the scanner detect the network first
    apply()
    last_check = 0
    alerted = set()
    while True:
        try:
            if setting("dhcp_enabled") == "1":
                if _proc is None or _proc.poll() is not None:
                    if _proc is not None:
                        log.warning("DHCP server stopped unexpectedly; restarting")
                    apply()
                sync_hostnames()
                if time.time() - last_check > 1800:
                    last_check = time.time()
                    try:
                        others = check_now()
                        for o in others:
                            key = (o["server"], time.strftime("%Y-%m-%d"))
                            if key not in alerted:
                                alerted.add(key)
                                notify.send(None, "⚠️ Two DHCP servers",
                                            f"{o['server']} is also handing out IP addresses. Turn off DHCP on that device "
                                            "(usually your router), or turn off NetWatch's DHCP server.")
                    except Exception as e:
                        log.info("DHCP check failed: %s", e)
        except Exception:
            log.exception("DHCP loop error")
        _wake.wait(30)
        _wake.clear()


def poke():
    threading.Thread(target=apply, daemon=True).start()


def start():
    os.makedirs(DIR, exist_ok=True)
    threading.Thread(target=loop, daemon=True, name="dhcp").start()
