"""Website blocker: rules, block lists, pause, time limits, SafeSearch, and the DNS server.

Privacy: this module never records which sites a device asks for. It only keeps
daily totals of how many requests were answered and how many were blocked.
"""
import logging
import os
import re
import threading
import time
import urllib.request

from . import db, scanner
from .errors import describe

log = logging.getLogger("netwatch.blocker")

LIST_DIR = os.path.join(db.DATA_DIR, "lists")
DOMAIN_RE = re.compile(r"^(?:\*\.)?[a-z0-9_]([a-z0-9_-]{0,62}\.)*[a-z0-9_-]{1,63}\.?$")

STATE = {"dns_running": False, "dns_error": "", "bind": ""}

# SafeSearch: point search sites at their "safe" addresses.
GOOGLE_RE = re.compile(r"^(www\.)?google\.(com|co\.in|co\.uk|com\.au|ca|de|fr|ae|com\.sg|co\.jp)$")
YOUTUBE_HOSTS = {"www.youtube.com", "m.youtube.com", "youtube.com", "youtubei.googleapis.com",
                 "youtube.googleapis.com", "www.youtube-nocookie.com", "music.youtube.com"}
BING_HOSTS = {"www.bing.com", "bing.com"}
DDG_HOSTS = {"duckduckgo.com", "www.duckduckgo.com"}


def safesearch_target(name):
    if GOOGLE_RE.match(name):
        return "forcesafesearch.google.com"
    if name in YOUTUBE_HOSTS:
        return "restrict.youtube.com"
    if name in BING_HOSTS:
        return "strict.bing.com"
    if name in DDG_HOSTS:
        return "safe.duckduckgo.com"
    return None


def clean_domain(text):
    d = (text or "").strip().lower()
    d = re.sub(r"^[a-z]+://", "", d)
    d = d.split("/")[0].split(":")[0].strip(".")
    if d.startswith("*."):
        d = d[2:]
    if d.startswith("www."):
        d = d[4:]
    return d


def valid_domain(d):
    return d == "*" or bool(DOMAIN_RE.match(d))


def parse_list(text):
    out = set()
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line or line.startswith("!"):
            continue
        if line.startswith("||"):
            dom = line[2:].split("^")[0]
        else:
            parts = line.split()
            dom = parts[1] if len(parts) >= 2 and parts[0] in ("0.0.0.0", "127.0.0.1", "::", "::1") else parts[0]
        dom = dom.lower().strip(".")
        if dom.startswith("*."):
            dom = dom[2:]
        if dom in ("localhost", "localhost.localdomain", "local", "broadcasthost", "0.0.0.0", "ip6-localhost"):
            continue
        if "." in dom and DOMAIN_RE.match(dom):
            out.add(dom)
    return out


def in_window(rule, now=None):
    """Is the rule active now? days: '0'..'6' = Mon..Sun. Times 'HH:MM'; empty = all day."""
    t = time.localtime(now or time.time())
    days = rule.get("days") or "0123456"
    start, end = rule.get("start_time") or "", rule.get("end_time") or ""
    if not start or not end:
        return str(t.tm_wday) in days
    cur = f"{t.tm_hour:02d}:{t.tm_min:02d}"
    if start <= end:
        return str(t.tm_wday) in days and start <= cur < end
    # Overnight, e.g. 22:00 -> 06:00
    if cur >= start:
        return str(t.tm_wday) in days
    if cur < end:
        return str((t.tm_wday - 1) % 7) in days
    return False


def paused(until, now=None):
    return until == -1 or (until or 0) > (now or time.time())


class Blocker:
    def __init__(self):
        self.lock = threading.RLock()
        self.rules = []
        self.lists = []  # (devices, set_of_domains, name, id)
        self.ip_mac = {}
        self.dev = {}     # mac -> {group_id, pause_until, limit_minutes, today}
        self.groups = {}  # id -> {pause_until, limit_minutes}
        self.dev_time = 0

    def reload(self):
        rules = []
        for r in db.q("SELECT * FROM rules WHERE enabled=1"):
            r["devices"] = db.parse_devices(r["devices"])
            rules.append(r)
        lists = []
        for l in db.q("SELECT * FROM lists WHERE enabled=1"):
            path = os.path.join(LIST_DIR, f"{l['id']}.txt")
            if os.path.exists(path):
                with open(path, encoding="utf-8", errors="ignore") as f:
                    lists.append((db.parse_devices(l["devices"]), set(f.read().split()), l["name"], l["id"]))
        with self.lock:
            self.rules, self.lists = rules, lists
        self.refresh_devices()

    def refresh_devices(self):
        today = {r["mac"]: r["minutes"] for r in db.q("SELECT mac, minutes FROM presence WHERE day=?", (db.today(),))}
        devs = db.q("SELECT mac, ip, group_id, pause_until, limit_minutes FROM devices")
        groups = {g["id"]: g for g in db.q("SELECT id, pause_until, limit_minutes FROM groups")}
        with self.lock:
            self.ip_mac = {d["ip"]: d["mac"] for d in devs if d["ip"]}
            self.dev = {d["mac"]: dict(d, today=today.get(d["mac"], 0)) for d in devs}
            self.groups = groups
            self.dev_time = time.time()

    def _fresh(self):
        if time.time() - self.dev_time > 20:
            self.refresh_devices()

    def mac_of(self, ip):
        self._fresh()
        return self.ip_mac.get(ip)

    def applies(self, devices, mac):
        if devices == "*":
            return True
        if mac is None:
            return False
        if mac in devices:
            return True
        gid = (self.dev.get(mac) or {}).get("group_id")
        return bool(gid) and f"group:{gid}" in devices

    def limit_for(self, mac):
        d = self.dev.get(mac) or {}
        if d.get("limit_minutes"):
            return d["limit_minutes"]
        g = self.groups.get(d.get("group_id") or 0) or {}
        return g.get("limit_minutes") or 0

    def device_block_reason(self, mac, now=None):
        """'paused', 'limit' or None: whole-internet blocks for one device."""
        if not mac:
            return None
        self._fresh()
        d = self.dev.get(mac)
        if not d:
            return None
        now = now or time.time()
        g = self.groups.get(d.get("group_id") or 0) or {}
        if paused(d.get("pause_until"), now) or paused(g.get("pause_until"), now):
            return "paused"
        lim = self.limit_for(mac)
        if lim and d.get("today", 0) >= lim:
            return "limit"
        return None

    def is_blocked(self, qname, client_ip):
        name = qname.lower().rstrip(".")
        labels = name.split(".")
        suffixes = {".".join(labels[i:]) for i in range(len(labels))}
        mac = self.mac_of(client_ip)
        now = time.time()
        if self.device_block_reason(mac, now):
            return True
        with self.lock:
            rules, lists = self.rules, self.lists
        for r in rules:
            if r["action"] == "allow" and self.applies(r["devices"], mac) and in_window(r, now) \
                    and (r["domain"] in suffixes):
                return False
        for r in rules:
            if r["action"] == "block" and self.applies(r["devices"], mac) and in_window(r, now) \
                    and (r["domain"] == "*" or r["domain"] in suffixes):
                return True
        for devices, domains, _name, _id in lists:
            if self.applies(devices, mac) and not suffixes.isdisjoint(domains):
                return True
        return False

    def explain(self, qname, mac=None, now=None):
        """Why a site is blocked or allowed. mac=None means 'a device with no special rules'."""
        name = qname.lower().rstrip(".")
        labels = name.split(".")
        suffixes = {".".join(labels[i:]) for i in range(len(labels))}
        now = now or time.time()
        reason = self.device_block_reason(mac, now) if mac else None
        if reason == "paused":
            return {"blocked": True, "reason": "This device's internet is paused", "kind": "paused"}
        if reason == "limit":
            return {"blocked": True, "reason": "This device has used up today's time limit", "kind": "limit"}
        with self.lock:
            rules, lists = self.rules, self.lists
        everyone = mac is None
        for r in rules:
            if r["action"] == "allow" and (r["domain"] in suffixes) and in_window(r, now) \
                    and (self.applies(r["devices"], mac) or (everyone and r["devices"] == "*")):
                return {"blocked": False, "reason": f"Allowed by your rule for {r['domain']}", "kind": "allow_rule", "rule_id": r["id"]}
        for r in rules:
            if r["action"] == "block" and (r["domain"] == "*" or r["domain"] in suffixes) and in_window(r, now) \
                    and (self.applies(r["devices"], mac) or (everyone and r["devices"] == "*")):
                what = "the whole internet" if r["domain"] == "*" else r["domain"]
                return {"blocked": True, "reason": f"Blocked by your rule for {what}", "kind": "block_rule", "rule_id": r["id"]}
        hits = []
        for devices, domains, lname, lid in lists:
            if (self.applies(devices, mac) or (everyone and devices == "*")):
                m = suffixes & domains
                if m:
                    hits.append({"list": lname, "list_id": lid, "entry": sorted(m, key=len)[0]})
        if hits:
            return {"blocked": True, "reason": "On block list: " + ", ".join(h["list"] for h in hits), "kind": "list", "lists": hits}
        return {"blocked": False, "reason": "Not on any of your block lists or rules", "kind": "none"}

    def search_lists(self, q, offset=0, limit=100):
        """Search the sites on all switched-on lists. Returns (total_matches, items)."""
        q = q.strip().lower()
        with self.lock:
            lists = self.lists
        found = {}
        for _devices, domains, lname, _lid in lists:
            for d in domains:
                if q in d:
                    found.setdefault(d, []).append(lname)
        keys = sorted(found, key=lambda d: (not d.startswith(q), len(d), d))
        return len(keys), [{"domain": d, "lists": found[d]} for d in keys[offset:offset + limit]]

    def safesearch(self, qname, client_ip):
        name = qname.lower().rstrip(".")
        target = safesearch_target(name)
        if not target:
            return None
        mac = self.mac_of(client_ip)
        with self.lock:
            rules = self.rules
        for r in rules:
            if r["action"] == "safesearch" and self.applies(r["devices"], mac) and in_window(r):
                return target
        return None


BLOCKER = Blocker()

_local = {"t": 0, "map": {}}


def local_ip(qname):
    """Answer home device names: 'tv', 'tv.lan', 'papas-phone.lan'."""
    name = qname.lower().rstrip(".")
    domain = (db.get_setting("dhcp_domain") or "lan").lower()
    if name.endswith("." + domain):
        name = name[: -len(domain) - 1]
    if "." in name or not name:
        return None
    if time.time() - _local["t"] > 30:
        m = {}
        for d in db.q("SELECT name, hostname, ip FROM devices WHERE ip != ''"):
            for n in (d["name"], d["hostname"]):
                s = re.sub(r"[^a-z0-9-]+", "-", (n or "").lower()).strip("-")
                if s and s not in m:
                    m[s] = d["ip"]
        _local.update(t=time.time(), map=m)
    return _local["map"].get(name)


def update_list(lst):
    os.makedirs(LIST_DIR, exist_ok=True)
    try:
        req = urllib.request.Request(lst["url"], headers={"User-Agent": "NetWatch/1.1"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            text = resp.read().decode("utf-8", errors="ignore")
        domains = parse_list(text)
        with open(os.path.join(LIST_DIR, f"{lst['id']}.txt"), "w") as f:
            f.write("\n".join(sorted(domains)))
        db.x("UPDATE lists SET count=?, last_update=?, error='' WHERE id=?", (len(domains), time.time(), lst["id"]))
    except Exception as e:  # any download/parse problem is shown on the list, the rest keep working
        db.x("UPDATE lists SET error=? WHERE id=?", ("Download failed: " + describe(e), lst["id"]))


def refresh_lists(force=False):
    for lst in db.q("SELECT * FROM lists WHERE enabled=1"):
        if force or time.time() - (lst["last_update"] or 0) > 86400 \
                or not os.path.exists(os.path.join(LIST_DIR, f"{lst['id']}.txt")):
            update_list(lst)
    BLOCKER.reload()


# ---------------------------------------------------------------- DNS server

class _Quiet:
    """dnslib logger that records nothing (no per-site history is kept)."""
    def __getattr__(self, name):
        return lambda *a, **k: None


_counts = {"q": 0, "b": 0}
_counts_lock = threading.Lock()


def _count(blocked):
    with _counts_lock:
        _counts["q"] += 1
        if blocked:
            _counts["b"] += 1


def _flush_counts():
    while True:
        time.sleep(30)
        with _counts_lock:
            q, b = _counts["q"], _counts["b"]
            _counts["q"] = _counts["b"] = 0
        if q or b:
            db.bump_stats(q, b)


PRIVATE_PTR = ("10.in-addr.arpa", "168.192.in-addr.arpa") + tuple(f"{i}.172.in-addr.arpa" for i in range(16, 32))


class Resolver:
    def __init__(self):
        self.cache = {}
        self.cache_lock = threading.Lock()

    def upstreams(self, qname):
        name = qname.lower().rstrip(".")
        router = scanner.STATE.get("net", {}).get("gateway")
        if router and ("." not in name or name.endswith((".lan", ".local", ".home", *PRIVATE_PTR))):
            return [router]
        ups = [u.strip() for u in (db.get_setting("upstream_dns") or "1.1.1.1").split(",") if u.strip()]
        return ups or ["1.1.1.1"]

    def forward(self, qname, qtype, request_id):
        """Ask an upstream server (with a small cache). Returns a DNSRecord or None."""
        from dnslib import DNSRecord, DNSQuestion, RCODE
        key = (qname.lower(), qtype)
        now = time.time()
        with self.cache_lock:
            hit = self.cache.get(key)
        if hit and hit[0] > now:
            reply = DNSRecord.parse(hit[1])
            reply.header.id = request_id
            return reply
        question = DNSRecord(q=DNSQuestion(qname, qtype))
        question.header.id = request_id
        question.header.rd = 1
        for up in self.upstreams(qname):
            try:
                reply = DNSRecord.parse(question.send(up, 53, timeout=2.5))
                if reply.header.tc:
                    reply = DNSRecord.parse(question.send(up, 53, tcp=True, timeout=3))
                ttls = [rr.ttl for rr in reply.rr] or [30]
                ttl = max(10, min(min(ttls), 300))
                if reply.header.rcode in (RCODE.NOERROR, RCODE.NXDOMAIN):
                    with self.cache_lock:
                        if len(self.cache) > 8000:
                            self.cache.clear()
                        self.cache[key] = (now + ttl, reply.pack())
                reply.header.id = request_id
                return reply
            except Exception:
                continue
        return None

    def resolve(self, request, handler):
        from dnslib import QTYPE, RR, A, AAAA, CNAME, RCODE
        qname = str(request.q.qname)
        qtype = request.q.qtype
        client = handler.client_address[0]
        if BLOCKER.is_blocked(qname, client):
            _count(True)
            reply = request.reply()
            if qtype == QTYPE.A:
                reply.add_answer(RR(qname, QTYPE.A, rdata=A("0.0.0.0"), ttl=60))
            elif qtype == QTYPE.AAAA:
                reply.add_answer(RR(qname, QTYPE.AAAA, rdata=AAAA("::"), ttl=60))
            return reply
        _count(False)
        if qtype in (QTYPE.A, QTYPE.AAAA):
            local = local_ip(qname)
            if local:
                reply = request.reply()
                if qtype == QTYPE.A:
                    reply.add_answer(RR(qname, QTYPE.A, rdata=A(local), ttl=60))
                return reply
        target = BLOCKER.safesearch(qname, client) if qtype in (QTYPE.A, QTYPE.AAAA, QTYPE.HTTPS) else None
        if target:
            reply = request.reply()
            if qtype == QTYPE.HTTPS:  # no shortcuts that skip SafeSearch
                return reply
            reply.add_answer(RR(qname, QTYPE.CNAME, rdata=CNAME(target + "."), ttl=300))
            up = self.forward(target, qtype, request.header.id)
            if up:
                for rr in up.rr:
                    reply.add_answer(rr)
            return reply
        reply = self.forward(qname, qtype, request.header.id)
        if reply is None:
            reply = request.reply()
            reply.header.rcode = RCODE.SERVFAIL
            return reply
        # Keep the client's original question flags (e.g. recursion desired).
        reply.header.rd = request.header.rd
        return reply


def start_dns():
    if db.get_setting("dns_enabled") != "1":
        STATE["dns_error"] = "Blocker is turned off in Settings."
        return
    from dnslib.server import DNSServer

    def run():
        # Wait for the scanner to find our LAN address so we bind to it, not 0.0.0.0
        # (Unraid's VM manager may already use port 53 on another address).
        for _ in range(30):
            if scanner.STATE.get("net", {}).get("ip"):
                break
            time.sleep(1)
        bind = os.environ.get("BIND_IP") or scanner.STATE.get("net", {}).get("ip") or "0.0.0.0"
        port = int(os.environ.get("DNS_PORT", "53"))
        resolver = Resolver()
        try:
            udp = DNSServer(resolver, port=port, address=bind, logger=_Quiet())
            tcp = DNSServer(resolver, port=port, address=bind, tcp=True, logger=_Quiet())
            udp.start_thread()
            tcp.start_thread()
            STATE.update(dns_running=True, dns_error="", bind=f"{bind}:{port}")
            log.info("DNS blocker listening on %s:%s", bind, port)
        except OSError as e:
            log.error("DNS bind failed: %s", e)
            STATE.update(dns_running=False, dns_error=f"Could not use port {port} on {bind}. "
                                                       "Another DNS app (Pi-hole, AdGuard) may be using it.")
            log.error(STATE["dns_error"])

    BLOCKER.reload()
    threading.Thread(target=run, daemon=True, name="dns").start()
    threading.Thread(target=_flush_counts, daemon=True).start()

    def list_loop():
        while True:
            try:
                refresh_lists()
            except Exception:
                log.exception("list refresh failed")
            time.sleep(3600)
    threading.Thread(target=list_loop, daemon=True).start()
