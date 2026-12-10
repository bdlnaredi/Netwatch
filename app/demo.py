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
    from . import blocker
    blocker.STATE.update(dns_running=True, bind="192.168.1.20:53")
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
    for d in range(14):
        day = time.strftime("%Y-%m-%d", time.localtime(now - d * 86400))
        q = random.randint(15000, 30000)
        db.x("INSERT INTO daily_stats(day,queries,blocked) VALUES(?,?,?)", (day, q, int(q * random.uniform(.08, .2))))
    from . import blocker
    blocker.STATE.update(dns_running=True, bind="192.168.1.20:53")
