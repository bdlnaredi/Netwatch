"""SQLite storage for NetWatch."""
import json
import os
import sqlite3
import threading
import time

DATA_DIR = os.environ.get("DATA_DIR", "/data")
DB_PATH = os.path.join(DATA_DIR, "netwatch.db")

_lock = threading.RLock()
_conn = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS devices (
    mac TEXT PRIMARY KEY,
    ip TEXT,
    hostname TEXT DEFAULT '',
    name TEXT DEFAULT '',
    vendor TEXT DEFAULT '',
    kind TEXT DEFAULT 'other',
    notes TEXT DEFAULT '',
    known INTEGER DEFAULT 0,
    online INTEGER DEFAULT 0,
    missed INTEGER DEFAULT 0,
    first_seen REAL,
    last_seen REAL
);
CREATE TABLE IF NOT EXISTS presence (
    mac TEXT,
    day TEXT,
    minutes REAL DEFAULT 0,
    PRIMARY KEY (mac, day)
);
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mac TEXT,
    start REAL,
    end REAL
);
CREATE INDEX IF NOT EXISTS idx_sessions_mac ON sessions(mac, start);
CREATE TABLE IF NOT EXISTS rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    action TEXT DEFAULT 'block',
    domain TEXT,
    devices TEXT DEFAULT '*',
    start_time TEXT DEFAULT '',
    end_time TEXT DEFAULT '',
    days TEXT DEFAULT '0123456',
    enabled INTEGER DEFAULT 1,
    note TEXT DEFAULT '',
    created REAL
);
CREATE TABLE IF NOT EXISTS lists (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT,
    url TEXT,
    devices TEXT DEFAULT '*',
    enabled INTEGER DEFAULT 0,
    builtin INTEGER DEFAULT 0,
    count INTEGER DEFAULT 0,
    last_update REAL DEFAULT 0,
    error TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS daily_stats (
    day TEXT PRIMARY KEY,
    queries INTEGER DEFAULT 0,
    blocked INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS groups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT,
    icon TEXT DEFAULT '👪',
    limit_minutes INTEGER DEFAULT 0,
    pause_until REAL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS outages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    start REAL,
    end REAL
);
CREATE TABLE IF NOT EXISTS health (
    ts REAL PRIMARY KEY,
    ok INTEGER,
    internet_ms REAL,
    router_ms REAL
);
CREATE TABLE IF NOT EXISTS speedtests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL,
    down REAL,
    up REAL,
    ping REAL,
    error TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS usage_daily (
    day TEXT PRIMARY KEY,
    rx INTEGER DEFAULT 0,
    tx INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""

# Extra columns added after version 1.0 (added automatically to old databases).
MIGRATIONS = [
    ("devices", "group_id", "INTEGER DEFAULT 0"),
    ("devices", "watch", "INTEGER DEFAULT 0"),
    ("devices", "limit_minutes", "INTEGER DEFAULT 0"),
    ("devices", "pause_until", "REAL DEFAULT 0"),
    ("devices", "fixed_ip", "TEXT DEFAULT ''"),
]

REPLACED_LISTS = [
    ("https://urlhaus.abuse.ch/downloads/hostfile/",
     "https://raw.githubusercontent.com/hagezi/dns-blocklists/main/wildcard/tif.medium-onlydomains.txt", "Malware & threats"),
]

BUILTIN_LISTS = [
    ("Ads & trackers", "https://raw.githubusercontent.com/StevenBlack/hosts/master/hosts"),
    ("Adult sites", "https://raw.githubusercontent.com/StevenBlack/hosts/master/alternates/porn-only/hosts"),
    ("Gambling", "https://raw.githubusercontent.com/StevenBlack/hosts/master/alternates/gambling-only/hosts"),
    ("Social media", "https://raw.githubusercontent.com/StevenBlack/hosts/master/alternates/social-only/hosts"),
    ("Malware & threats", "https://raw.githubusercontent.com/hagezi/dns-blocklists/main/wildcard/tif.medium-onlydomains.txt"),
    ("Scams & phishing", "https://phishing.army/download/phishing_army_blocklist.txt"),
]

DEFAULT_SETTINGS = {
    "upstream_dns": os.environ.get("UPSTREAM_DNS", "1.1.1.1,8.8.8.8"),
    "scan_interval": os.environ.get("SCAN_INTERVAL", "60"),
    "offline_after": "3",
    "dns_enabled": "1",
    "telegram_token": "",
    "telegram_chat": "",
    "ntfy_url": "",
    "alert_new_device": "1",
    "alert_internet": "1",
    "alert_offline": "1",
    "alert_ip_conflict": "1",
    "alert_speed_below": "0",
    "speedtest_hours": "6",
    "initial_scan_done": "0",
    "billing_day": "1",
    "data_cap_gb": "0",
    "upnp_location": "",
    "router_user": "",
    "router_password": "",
    "router_host": "",
    "router_poll_minutes": "5",
    "dhcp_enabled": "0",
    "dhcp_lease_hours": "12",
    "dhcp_domain": "lan",
}


def conn():
    global _conn
    if _conn is None:
        os.makedirs(DATA_DIR, exist_ok=True)
        _conn = sqlite3.connect(DB_PATH, check_same_thread=False, isolation_level=None)
        _conn.row_factory = sqlite3.Row
        _conn.execute("PRAGMA journal_mode=WAL")
        _conn.executescript(SCHEMA)
        for k, v in DEFAULT_SETTINGS.items():
            _conn.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", (k, v))
        for table, col, decl in MIGRATIONS:
            cols = [r[1] for r in _conn.execute(f"PRAGMA table_info({table})").fetchall()]
            if col not in cols:
                _conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
        # Lists whose links stopped working: move them to a maintained replacement.
        for old, new, name in REPLACED_LISTS:
            _conn.execute("UPDATE lists SET url=?, name=?, error='', last_update=0 WHERE url=?", (new, name, old))
        for name, url in BUILTIN_LISTS:
            if not _conn.execute("SELECT 1 FROM lists WHERE url=?", (url,)).fetchone():
                _conn.execute("INSERT INTO lists(name,url,builtin) VALUES(?,?,1)", (name, url))
    return _conn


def q(sql, args=()):
    with _lock:
        return [dict(r) for r in conn().execute(sql, args).fetchall()]


def q1(sql, args=()):
    rows = q(sql, args)
    return rows[0] if rows else None


def x(sql, args=()):
    with _lock:
        cur = conn().execute(sql, args)
        return cur.lastrowid


# Settings that are secrets: stored encrypted with a key kept in the data folder.
SECRET_KEYS = {"router_password", "telegram_token", "ntfy_url"}
_fernet = None


def _cipher():
    global _fernet
    if _fernet is None:
        from cryptography.fernet import Fernet
        path = os.path.join(DATA_DIR, ".secret.key")
        if not os.path.exists(path):
            os.makedirs(DATA_DIR, exist_ok=True)
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(Fernet.generate_key())
        with open(path, "rb") as f:
            _fernet = Fernet(f.read().strip())
    return _fernet


def _encrypt(value):
    return "enc:" + _cipher().encrypt(value.encode()).decode() if value else ""


def _decrypt(value):
    if not value or not value.startswith("enc:"):
        return value or ""
    from cryptography.fernet import InvalidToken
    try:
        return _cipher().decrypt(value[4:].encode()).decode()
    except InvalidToken:
        return ""  # key file replaced: the secret has to be entered again


def get_setting(key):
    r = q1("SELECT value FROM settings WHERE key=?", (key,))
    value = r["value"] if r else DEFAULT_SETTINGS.get(key)
    return _decrypt(value) if key in SECRET_KEYS else value


def set_setting(key, value):
    value = str(value)
    stored = _encrypt(value) if key in SECRET_KEYS else value
    x("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
      (key, stored))


def encrypt_old_secrets():
    """Encrypt secrets saved by older versions in plain text."""
    for key in SECRET_KEYS:
        r = q1("SELECT value FROM settings WHERE key=?", (key,))
        if r and r["value"] and not r["value"].startswith("enc:"):
            set_setting(key, r["value"])


def today():
    return time.strftime("%Y-%m-%d", time.localtime())


def bump_stats(queries=0, blocked=0):
    x("INSERT INTO daily_stats(day,queries,blocked) VALUES(?,?,?) "
      "ON CONFLICT(day) DO UPDATE SET queries=queries+excluded.queries, blocked=blocked+excluded.blocked",
      (today(), queries, blocked))


def parse_devices(value):
    """'*' means all devices, otherwise a JSON list of MACs and 'group:ID' entries."""
    if not value or value == "*":
        return "*"
    try:
        v = json.loads(value)
        return [str(m).lower() for m in v] if isinstance(v, list) else "*"
    except Exception:
        return "*"


def cleanup():
    cutoff = time.time() - 90 * 86400
    x("DELETE FROM sessions WHERE end IS NOT NULL AND end < ?", (cutoff,))
    day = time.strftime("%Y-%m-%d", time.localtime(time.time() - 400 * 86400))
    x("DELETE FROM presence WHERE day < ?", (day,))
    x("DELETE FROM daily_stats WHERE day < ?", (day,))
    x("DELETE FROM health WHERE ts < ?", (time.time() - 30 * 86400,))
    x("DELETE FROM outages WHERE start < ?", (time.time() - 400 * 86400,))
    x("DELETE FROM speedtests WHERE ts < ?", (time.time() - 400 * 86400,))


def local_time(ts):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts)) if ts else ""
