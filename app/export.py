"""Excel and CSV exports."""
import csv
import io
import time

from . import db

KIND_NAMES = {"phone": "Phone", "computer": "Computer", "tv": "TV", "router": "Router", "speaker": "Speaker",
              "camera": "Camera", "tablet": "Tablet", "server": "Server", "console": "Game console",
              "watch": "Watch", "other": "Other"}


def _name(d):
    private = bool(int(d["mac"].split(":")[0], 16) & 2)
    return d["name"] or d["hostname"] or (d["vendor"] if d["vendor"] and not private else f"Unknown device ({d['ip']})")


def tables():
    groups = {g["id"]: g["name"] for g in db.q("SELECT id, name FROM groups")}
    month_ago = time.strftime("%Y-%m-%d", time.localtime(time.time() - 29 * 86400))
    month = {r["mac"]: r["m"] for r in db.q("SELECT mac, SUM(minutes) m FROM presence WHERE day>=? GROUP BY mac",
                                            (month_ago,))}
    today = {r["mac"]: r["minutes"] for r in db.q("SELECT mac, minutes FROM presence WHERE day=?", (db.today(),))}
    devs = db.q("SELECT * FROM devices ORDER BY name, hostname")
    names = {d["mac"]: _name(d) for d in devs}

    devices = [["Name", "Type", "Group", "Maker", "IP address", "MAC address", "Online now", "First seen",
                "Last seen", "Online today (min)", "Online last 30 days (h)", "Daily limit (min)", "Notes"]]
    for d in devs:
        devices.append([_name(d), KIND_NAMES.get(d["kind"], d["kind"]), groups.get(d["group_id"], ""), d["vendor"],
                        d["ip"], d["mac"], "Yes" if d["online"] else "No", db.local_time(d["first_seen"]),
                        db.local_time(d["last_seen"]), round(today.get(d["mac"], 0)),
                        round(month.get(d["mac"], 0) / 60, 1), d["limit_minutes"] or "", d["notes"]])

    since = time.strftime("%Y-%m-%d", time.localtime(time.time() - 89 * 86400))
    online = [["Date", "Device", "MAC address", "Minutes online", "Hours online"]]
    for r in db.q("SELECT day, mac, minutes FROM presence WHERE day>=? ORDER BY day DESC, minutes DESC", (since,)):
        online.append([r["day"], names.get(r["mac"], r["mac"]), r["mac"], round(r["minutes"]),
                       round(r["minutes"] / 60, 2)])

    outages = [["Started", "Ended", "Minutes down"]]
    for o in db.q("SELECT * FROM outages ORDER BY start DESC"):
        end = o["end"]
        outages.append([db.local_time(o["start"]), db.local_time(end) if end else "Still down",
                        round(((end or time.time()) - o["start"]) / 60, 1)])

    speed = [["Time", "Download (Mbps)", "Upload (Mbps)", "Ping (ms)", "Error"]]
    for s in db.q("SELECT * FROM speedtests ORDER BY ts DESC"):
        speed.append([db.local_time(s["ts"]), s["down"], s["up"], s["ping"], s["error"]])

    use = [["Date", "Downloaded (GB)", "Uploaded (GB)", "Total (GB)"]]
    for u in db.q("SELECT * FROM usage_daily ORDER BY day DESC"):
        use.append([u["day"], round(u["rx"] / 1e9, 3), round(u["tx"] / 1e9, 3), round((u["rx"] + u["tx"]) / 1e9, 3)])

    return {"Devices": devices, "Data usage": use, "Online time": online, "Internet outages": outages, "Speed tests": speed}


CSV_NAMES = {"devices": "Devices", "data-usage": "Data usage", "online-time": "Online time", "outages": "Internet outages",
             "speedtests": "Speed tests"}


def to_csv(name):
    rows = tables()[CSV_NAMES[name]]
    buf = io.StringIO()
    csv.writer(buf).writerows(rows)
    return "﻿" + buf.getvalue()  # BOM so Excel shows Hindi/emoji names correctly


def to_xlsx():
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    wb = Workbook()
    wb.remove(wb.active)
    for title, rows in tables().items():
        ws = wb.create_sheet(title)
        for row in rows:
            ws.append(row)
        for cell in ws[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="16A37F")
        ws.freeze_panes = "A2"
        for col in ws.columns:
            width = max(len(str(c.value or "")) for c in col[:200])
            ws.column_dimensions[col[0].column_letter].width = min(max(width + 2, 10), 40)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
