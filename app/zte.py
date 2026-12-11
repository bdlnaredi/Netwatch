"""Read data counters from a ZTE fibre router (F670L, F6600, H288A and similar) by logging in
to its web page with the user's own router username and password.

Two ways, best first:
  1. "wan": the internet connection's own byte counters, if the firmware shows them.
  2. "lan": add up the byte counters of every LAN port and Wi-Fi network (Local Network ->
     Status). Close to the internet total, but traffic between a wired port and Wi-Fi at
     home (e.g. Plex from the server to a phone) is counted too, so it's an estimate.
"""
import hashlib
import logging
import re
import time
import xml.etree.ElementTree as StdET

import requests
from defusedxml import ElementTree as ET

from .errors import describe

log = logging.getLogger("netwatch.zte")

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"

# The router only answers a data request if the page ("view") that uses it was opened just
# before, in the same session. So every data request below is preceded by its view.
WAN_VIEWS = ["ethWanStatus", "ponWanStatus", "internetStatus", "wanStatus", "IPv46WanStatus"]
LAN_VIEWS = ["localNetStatus"]
WAN_TAGS = [
    "wan_internetstatus_lua.lua&TypeUplink=1&pageType=1",
    "wan_internetstatus_lua.lua&TypeUplink=2&pageType=1",
    "wan_internet_lua.lua&TypeUplink=1&pageType=1",
    "wan_internet_lua.lua&TypeUplink=2&pageType=1",
    "eth_sfp_interface_status_lua.lua",
]
LAN_TAGS = ["status_lan_info_lua.lua", "localnet_lan_info_lua.lua", "lan_status_lua.lua",
            "eth_interface_status_lua.lua", "status_ethernet_info_lua.lua",
            "wlan_wlanstatus_lua.lua", "status_wlanap_info_lua.lua", "wlan_status_lua.lua",
            "localnet_status_lua.lua"]
TAG_RE = re.compile(r"([A-Za-z0-9_]+_lua)(\.lua)?((?:&[A-Za-z0-9_]+=[A-Za-z0-9_]+)*)")
SCRIPT_RE = re.compile(r"""src\s*=\s*["']([^"']+\.js)""", re.I)
SKIP_TAG = re.compile(r"(restart|reboot|reset|factory|upgrade|backup|restore|password|logout|set|del|add)", re.I)


MESSAGES = {
    "unreachable": "Can't reach the router. Check the router address.",
    "not_zte": "This router's login page is a different type than expected (no ZTE login data).",
    "no_session": "The router didn't give a login session.",
    "bad_token": "Couldn't read the router's login token.",
    "refused": "The router refused the login — check the username and password.",
    "unexpected": "The router gave an unexpected answer to the login.",
    "locked": "The router has locked logins after wrong passwords. Wait a few minutes and try again.",
}


class LoginError(Exception):
    """Login problem. `code` picks a fixed message from MESSAGES."""
    def __init__(self, code):
        super().__init__(code)
        self.code = code

    @property
    def message(self):
        return MESSAGES.get(self.code, "Logging in to the router failed.")


class LockedError(LoginError):
    def __init__(self):
        super().__init__("locked")


def _flatten(root):
    """ZTE answers <Instance><ParaName>a</ParaName><ParaValue>1</ParaValue>…</Instance>.
    Returns a list of (group_tag, {name: value}) for every Instance."""
    out = []
    for group in root:
        for inst in group.iter("Instance"):
            names, vals = inst.findall("ParaName"), inst.findall("ParaValue")
            if names and len(names) == len(vals):
                out.append((group.tag, {n.text or "": (v.text or "") for n, v in zip(names, vals, strict=True)}))
    return out


def classify(name):
    """'rx', 'tx', 'both' (value like '123/456') or None for a byte-counter field name."""
    n = name.lower()
    if "byte" not in n and "octet" not in n:
        return None
    if "packet" in n:
        return None
    has_rx = any(k in n for k in ("rx", "recv", "receiv", "down")) or n.startswith("in")
    has_tx = any(k in n for k in ("tx", "sent", "send", "up")) or n.startswith("out")
    if has_rx and has_tx:
        return "both"
    if has_rx:
        return "rx"
    if has_tx:
        return "tx"
    return None


def counters_of(fields):
    """Pull (rx, tx) bytes out of one Instance's fields, or None."""
    rx = tx = None
    for name, val in fields.items():
        kind = classify(name)
        if not kind:
            continue
        val = (val or "").strip()
        if kind == "both" and "/" in val:
            a, b = val.split("/", 1)
            if a.strip().isdigit() and b.strip().isdigit():
                rx, tx = int(a), int(b)
        elif kind == "rx" and val.isdigit():
            rx = int(val)
        elif kind == "tx" and val.isdigit():
            tx = int(val)
    if rx is None and tx is None:
        return None
    return rx or 0, tx or 0


def instance_label(fields, fallback):
    for key in ("_InstID", "WANCName", "Alias", "Name", "SSIDName", "ESSID", "PortName", "Port"):
        if fields.get(key):
            return fields[key]
    return fallback


class ZTERouter:
    def __init__(self, host, username, password, scheme="http"):
        self.base = f"{scheme}://{host}"
        self.username = username
        self.password = password
        self.s = None
        self.guid = int(time.time() * 1000)

    def _g(self):
        self.guid += 1
        return self.guid

    def _get(self, path, **kw):
        r = self.s.get(self.base + path, timeout=10, **kw)
        r.raise_for_status()
        return r

    def login(self):
        self.s = requests.Session()
        self.s.trust_env = False  # talk to the router directly
        self.s.headers.update({"User-Agent": UA, "Referer": self.base + "/", "X-Requested-With": "XMLHttpRequest"})
        # The router's login page sets this with JavaScript to check cookies work; without it,
        # the router treats every request after login as not logged in (404 / SessionTimeout).
        self.s.cookies.set("_TESTCOOKIESUPPORT", "1", path="/")
        try:
            self.s.get(self.base + "/", timeout=10)
            entry = self._get(f"/?_type=loginData&_tag=login_entry&_={self._g()}").json()
        except requests.RequestException:
            raise LoginError("unreachable") from None
        except ValueError:
            raise LoginError("not_zte") from None
        if entry.get("lockingTime", 0) not in (0, None):
            raise LockedError()
        sess = entry.get("sess_token")
        if not sess:
            raise LoginError("no_session")
        tok_xml = self._get(f"/?_type=loginData&_tag=login_token&_={self._g()}").content
        try:
            token = (ET.fromstring(tok_xml).text or "").strip()
        except StdET.ParseError:
            raise LoginError("bad_token") from None
        if not token:
            raise LoginError("bad_token")
        # The router's own login protocol requires SHA-256(password + one-time token).
        # This is not how NetWatch stores passwords; it is what the router expects.
        pw = hashlib.sha256((self.password + token).encode()).hexdigest()
        r = self.s.post(self.base + "/?_type=loginData&_tag=login_entry", timeout=10,
                        data={"action": "login", "Password": pw, "Username": self.username, "_sessionTOKEN": sess})
        r.raise_for_status()
        try:
            res = r.json()
        except ValueError:
            res = {}
        if res.get("lockingTime", 0) and res.get("lockingTime") != 0:
            raise LockedError()
        self.login_response = {k: v for k, v in res.items() if "token" not in k.lower() and "sess" not in k.lower()}
        if res.get("loginErrMsg"):
            raise LoginError("refused")
        if res.get("login_need_refresh") is None and not res:
            raise LoginError("unexpected")
        return True

    def logout(self):
        if not self.s:
            return
        try:
            self.s.post(self.base + "/?_type=loginData&_tag=logout_entry", timeout=5,
                        data={"IF_LogOff": "1"})
        except requests.RequestException:
            pass  # logging out is best-effort; the router ends the session itself later
        self.s.close()
        self.s = None

    def open_view(self, view):
        """Open a page of the router UI (needed right before asking for its data)."""
        text = ""
        for suffix in ("&Menu3Location=0", ""):
            try:
                text = self._get(f"/?_type=menuView&_tag={view}{suffix}&_={self._g()}").text
            except requests.RequestException:
                continue
            if text.strip() and "SessionTimeout" not in text[:300] and "404 Not Found" not in text[:300]:
                return text
        return ""

    def view_tags(self, view, report):
        """Open a page and list the data scripts it uses (also looking inside its .js files)."""
        html = self.open_view(view)
        info = {"length": len(html), "sample": re.sub(r"\s+", " ", html[:300])}
        texts = [html]
        scripts = [u for u in SCRIPT_RE.findall(html) if not u.startswith("http")][:6]
        info["scripts"] = scripts
        for src in scripts:
            try:
                texts.append(self._get(src if src.startswith("/") else "/" + src).text)
            except requests.RequestException:
                pass  # a script that won't load just isn't searched
        tags = set()
        for t in texts:
            for name, _, params in TAG_RE.findall(t):
                if not SKIP_TAG.search(name) and name not in ("menuView_lua",):
                    tags.add(f"{name}.lua{params}")
        info["tags"] = sorted(tags)
        report.setdefault("views", {})[view] = info
        return sorted(tags)

    def data(self, tag):
        """Returns (instances, problem). problem is '' on success, else a short reason."""
        try:
            r = self._get(f"/?_type=menuData&_tag={tag}&_={self._g()}")
            root = ET.fromstring(r.content)
        except (requests.RequestException, StdET.ParseError, ValueError) as e:
            return [], describe(e)
        err = root.findtext("IF_ERRORSTR") or ""
        if err and err != "SUCC":
            # The router's own status word, e.g. SessionTimeout (letters only).
            return [], re.sub(r"[^A-Za-z]", "", err)[:40] or "router error"
        return _flatten(root), ""

    def collect(self, views, known_tags, report):
        """For each view: open it, then fetch each data script right after re-opening it.
        Returns {label: ((rx, tx), fields)} for instances with byte counters."""
        found = {}
        done = set()
        for v in views:
            tags = self.view_tags(v, report)
            if not report["views"][v]["length"]:
                report["views"][v] = "not on this router"
                continue
            for t in known_tags:
                if t not in tags:
                    tags.append(t)
            for tag in tags:
                if tag in done:
                    continue
                self.open_view(v)
                insts, problem = self.data(tag)
                if problem:
                    report.setdefault("tags", {}).setdefault(tag, f"error after {v}: {problem}")
                    continue
                done.add(tag)
                self._take(tag, insts, found, report)
        return found

    def _take(self, tag, insts, found, report):
        fields_seen = sorted({k for _, f in insts for k in f})
        with_bytes = 0
        for i, (group, f) in enumerate(insts):
            c = counters_of(f)
            if c:
                with_bytes += 1
                found[f"{tag.split('.lua')[0]}|{group}|{instance_label(f, i)}"] = (c, f)
        report.setdefault("tags", {})[tag] = {"instances": len(insts), "with_byte_counters": with_bytes,
                                             "fields": fields_seen[:60]}


VIEW_RE = [re.compile(r"_tag=([A-Za-z][A-Za-z0-9_]{2,40})"),
           re.compile(r"""menuView[^"'\n]{0,40}["']([A-Za-z][A-Za-z0-9_]{2,40})["']"""),
           re.compile(r"""["']([a-z][A-Za-z0-9]{2,40}(?:Status|Info|Stat|Statu))["']"""),
           re.compile(r"""["']([a-z][a-z0-9]*(?:Status|Info)[A-Za-z0-9]*)["']""")]


def discover_views(router, report):
    """Read the router's main page and its scripts, and list page names that look like status pages."""
    info = report.setdefault("menu", {})
    try:
        main = router._get("/").text
    except requests.RequestException as e:
        info["error"] = describe(e)
        return []
    info["main_length"] = len(main)
    info["main_sample"] = re.sub(r"\s+", " ", main[:300])
    texts = [main]
    scripts = [u for u in SCRIPT_RE.findall(main) if not u.startswith("http")][:15]
    info["scripts"] = scripts
    for src in scripts:
        try:
            texts.append(router._get(src if src.startswith("/") else "/" + src).text)
        except requests.RequestException:
            pass  # the main page is optional; data requests work without it
    names = set()
    for t in texts:
        for rx in VIEW_RE:
            names.update(rx.findall(t))
    names = {n for n in names if not n.endswith("_lua") and not SKIP_TAG.search(n)
             and n not in ("loginData", "menuView", "menuData", "login_entry", "login_token")}
    # Status-looking pages first.
    ranked = sorted(names, key=lambda n: (0 if re.search(r"status|stat|info", n, re.I) else 1, n))[:40]
    working = []
    for n in ranked:
        if router.open_view(n):
            working.append(n)
    info["candidates"] = ranked
    info["working_views"] = working
    return working


def pick_wan(found):
    """Choose the internet connection among WAN instances with counters."""
    if not found:
        return {}
    internet = {k: v for k, v in found.items()
                if any("INTERNET" in str(val).upper() for val in v[1].values())}
    pool = internet or found
    # Prefer the busiest connection (the internet one carries far more than VoIP/TR-069).
    best = max(pool.items(), key=lambda kv: kv[1][0][0] + kv[1][0][1])
    return {best[0]: best[1][0]}


def read(host, username, password, report=None):
    """Log in, read counters, log out. Returns (method, {key: (rx_download, tx_upload)}).

    Directions are returned from the internet's point of view: first value = downloaded.
    """
    report = report if report is not None else {}
    r = ZTERouter(host, username, password)
    try:
        r.login()
        report["login"] = "ok"
        report["login_response"] = getattr(r, "login_response", {})
        # Like a browser after logging in: load the main page once.
        try:
            r.s.get(r.base + "/", timeout=10)
        except requests.RequestException:
            pass  # optional page load, same as a browser after login
        found_views = discover_views(r, report)
        wan_views = [v for v in found_views if re.search(r"wan|internet|pon", v, re.I)] + WAN_VIEWS
        lan_views = [v for v in found_views if not re.search(r"wan|internet|pon", v, re.I)] + LAN_VIEWS
        wan = pick_wan(r.collect(list(dict.fromkeys(wan_views)), WAN_TAGS, report.setdefault("wan", {})))
        if wan:
            return "wan", wan
        lan_found = r.collect(list(dict.fromkeys(lan_views)), LAN_TAGS, report.setdefault("lan", {}))
        # On LAN ports the router "receives" what devices upload and "sends" what they download.
        lan = {k: (c[1], c[0]) for k, (c, f) in lan_found.items()}
        if lan:
            return "lan", lan
        return "none", {}
    finally:
        r.logout()
