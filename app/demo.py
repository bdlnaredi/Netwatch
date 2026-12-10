"""Fake data so the dashboard can be tried without a network (DEMO=1)."""
import random
import time

from . import db, scanner

DEVICES = [
    ("8c:dc:02:11:22:33", "192.168.1.1", "ZTE router", "zte-router", "router", 1),
    ("02:1a:2b:3c:4d:5e", "192.168.1.5", "Rahul's phone", "Galaxy-S24", "phone", 1),
    ("3c:22:fb:aa:bb:cc", "192.168.1.8", "", "LAPTOP-7HQ2", "computer", 1),
    ("a4:77:33:12:34:56", "192.168.1.12", "Living room TV", "", "tv", 1),
    ("d8:3a:dd:01:02:03", "192.168.1.20", "Unraid", "Tower", "server", 1),
    ("76:9f:10:44:55:66", "192.168.1.31", "", "", "phone", 0),
    ("fc:65:de:77:88:99", "192.168.1.40", "Echo Dot", "", "speaker", 1),
]


def seed():
    now = time.time()
    scanner.STATE.update(last_scan=now, net={"interface": "br0", "ip": "192.168.1.20", "mac": "d8:3a:dd:01:02:03",
                                             "subnet": "192.168.1.0/24", "gateway": "192.168.1.1"})
    from . import blocker, health
    blocker.STATE.update(dns_running=True, bind="192.168.1.20:53")
    from . import usage
    usage.STATE.update(status="ok", router="192.168.1.1", rx_rate=23.6, tx_rate=2.1, last=now)
    health.STATE.update(online=True, since=now - 3 * 3600, internet_ms=18.4, router_ms=1.2, last_check=now)
    from . import dhcp
    import os
    os.makedirs(dhcp.DIR, exist_ok=True)
    with open(dhcp.LEASES, "w") as f:
        for mac, ip, host in (("02:1a:2b:3c:4d:5e", "192.168.1.105", "Galaxy-S24"), ("a4:77:33:12:34:56", "192.168.1.50", "*"),
                              ("76:9f:10:44:55:66", "192.168.1.131", "*"), ("fc:65:de:77:88:99", "192.168.1.140", "echo")):
            f.write(f"{int(now) + 30000} {mac} {ip} {host} *\n")
    dhcp.STATE.update(running=True, last_check=now - 300, other_servers=[])
    if db.q1("SELECT COUNT(*) c FROM devices")["c"]:
        return
    scanner.load_vendors()
    for i, (mac, ip, name, host, kind, known) in enumerate(DEVICES):
        online = 0 if i == 2 else 1
        db.x("INSERT INTO devices(mac,ip,hostname,name,vendor,kind,known,online,first_seen,last_seen) "
             "VALUES(?,?,?,?,?,?,?,?,?,?)",
             (mac, ip, host, name, scanner.vendor_for(mac) or "Unknown maker", kind, known, online,
              now - 20 * 86400, now - (5400 if i == 2 else 30)))
        for d in range(14):
            day = time.strftime("%Y-%m-%d", time.localtime(now - d * 86400))
            mins = 1440 if kind in ("router", "server") else random.randint(30, 600)
            db.x("INSERT INTO presence(mac,day,minutes) VALUES(?,?,?)", (mac, day, mins))
        for s in range(6):
            start = now - s * 20000 - random.randint(3000, 9000)
            end = None if (s == 0 and online) else start + random.randint(600, 9000)
            db.x("INSERT INTO sessions(mac,start,end) VALUES(?,?,?)", (mac, start, end))
    db.x("INSERT INTO rules(action,domain,devices,start_time,end_time,days,enabled,note,created) "
         "VALUES('block','instagram.com','[\"02:1a:2b:3c:4d:5e\"]','22:00','06:00','0123456',1,'Bedtime',?)", (now,))
    db.x("INSERT INTO rules(action,domain,devices,days,enabled,created) VALUES('block','bet365.com','*','0123456',1,?)",
         (now,))
    db.x("UPDATE lists SET enabled=1, count=81234, last_update=? WHERE id=1", (now,))
    os.makedirs(blocker_dir(), exist_ok=True)
    with open(os.path.join(blocker_dir(), "1.txt"), "w") as f:
        f.write("\n".join(sorted(f"ads{i}.example-{c}.com" for i in range(400) for c in "abc") + ["instagram-ads.net", "doubleclick.net"]))
    for d in range(14):
        day = time.strftime("%Y-%m-%d", time.localtime(now - d * 86400))
        q = random.randint(15000, 30000)
        db.x("INSERT INTO daily_stats(day,queries,blocked) VALUES(?,?,?)", (day, q, int(q * random.uniform(.08, .2))))
    gid = db.x("INSERT INTO groups(name,icon,limit_minutes) VALUES('Kids','🧒',180)")
    db.x("INSERT INTO groups(name,icon) VALUES('Guests','🧳')")
    db.x("UPDATE devices SET group_id=? WHERE mac IN ('02:1a:2b:3c:4d:5e','a4:77:33:12:34:56')", (gid,))
    db.x("UPDATE devices SET watch=1, fixed_ip='192.168.1.50' WHERE mac='a4:77:33:12:34:56'")
    db.set_setting("dhcp_enabled", "1")
    db.x("UPDATE devices SET pause_until=? WHERE mac='fc:65:de:77:88:99'", (now + 1800,))
    db.x("INSERT INTO rules(action,domain,devices,days,enabled,created) VALUES('safesearch','safesearch',?,'0123456',1,?)",
         ('["group:%d"]' % gid, now))
    for d in range(45):
        day = time.strftime("%Y-%m-%d", time.localtime(now - d * 86400))
        rx = int(random.uniform(8, 35) * 1e9) if d else int(9.4e9)
        db.x("INSERT INTO usage_daily(day,rx,tx) VALUES(?,?,?)", (day, rx, int(rx * random.uniform(.08, .2))))
    db.set_setting("data_cap_gb", "1000")
    for i in range(3):
        st = now - (i + 1) * 2.3 * 86400
        db.x("INSERT INTO outages(start,end) VALUES(?,?)", (st, st + random.randint(120, 3000)))
    for i in range(20):
        db.x("INSERT INTO speedtests(ts,down,up,ping) VALUES(?,?,?,?)",
             (now - i * 6 * 3600, random.uniform(70, 98), random.uniform(60, 95), random.uniform(6, 14)))
    for i in range(1440):
        ts = now - i * 60
        db.x("INSERT INTO health(ts,ok,internet_ms,router_ms) VALUES(?,?,?,?)",
             (ts, 1, random.uniform(12, 30) + (40 if 600 < i < 640 else 0), random.uniform(0.6, 2)))


def blocker_dir():
    from . import blocker
    return blocker.LIST_DIR


def fake_speedtest():
    """Demo only: animate the speedometer without using the network."""
    import math
    from . import health
    s, live = health.STATE, health.STATE["live"]
    s["speedtest_running"] = True
    live.update(phase="ping", mbps=0.0, ping=None, down=None, up=None)
    time.sleep(1.2)
    live["ping"] = 9.0
    for phase, target, secs in (("download", 94.0, 5), ("upload", 88.0, 4)):
        live.update(phase=phase, mbps=0.0)
        t0 = time.time()
        while time.time() - t0 < secs:
            k = min(1, (time.time() - t0) / 1.2)
            live["mbps"] = round(target * k * (1 + 0.06 * math.sin(time.time() * 7)), 1)
            time.sleep(0.1)
        live[{"download": "down", "upload": "up"}[phase]] = target
    db.x("INSERT INTO speedtests(ts,down,up,ping) VALUES(?,?,?,?)", (time.time(), 94.0, 88.0, 9.0))
    live.update(phase="done", mbps=0.0)
    s["speedtest_running"] = False
