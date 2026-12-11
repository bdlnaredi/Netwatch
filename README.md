# NetWatch

A small app for your Unraid server that:

- **Finds every device on your home network**: phones, laptops, TVs, cameras and smart speakers, with their name, maker, IP and MAC address. New devices are flagged so you can spot strangers on your Wi‑Fi.
- **Tracks when each device is online**: time online today, a 14-day chart, a 30-day total and recent sessions.
- **Blocks websites**: for every device, a group or chosen devices, always or on a schedule (e.g. block Instagram on the kids' tablet from 22:00 to 06:00, or turn off the whole internet at bedtime). Ready-made lists for ads and trackers, adult sites, gambling, social media, malware and scams.
- **Blocklist catalog**: 40+ well-known lists (StevenBlack, HaGeZi, OISD, AdGuard, Block List Project, Phishing Army, Perflyst and more) with one-click **Add**, links to each list's website and file, and a searchable **View sites** for every list.
- **Sites page**: check any site to see if it's blocked or allowed right now and why (which rule or list), search every site on your switched-on lists, and allow or block a site in one click. It shows your settings only — no history of visited sites is kept.
- **Pause the internet** on one device or a whole group for 15 minutes to "until I resume".
- **Daily time limits**: e.g. 3 hours a day for the kids' tablet; after that its internet stops until midnight. (Counts time connected to Wi‑Fi, not screen time.)
- **Groups** like "Kids" or "Guests" to pause, limit and set rules for several devices at once.
- **Safe search**: forces Google SafeSearch and YouTube Restricted Mode (also Bing and DuckDuckGo) on chosen devices.
- **Phone alerts** through Telegram or ntfy: new device on the Wi‑Fi, internet down / back, a watched device going offline, IP address conflicts, slow speed tests.
- **Internet health**: checks the connection every minute, keeps an outage log (handy proof for complaints to your ISP), ping chart, and scheduled speed tests (Cloudflare).
- **Wake-on-LAN** to turn on a PC from the dashboard.
- **Export** everything to Excel or CSV.
- **Install on your phone** as an app (Add to Home screen).

NetWatch does **not** record which websites anyone visits. The blocker only keeps a daily count of how many requests it answered and how many it blocked.

- **Total data usage for the whole network**: today, this month (with your billing day), daily chart, monthly totals, live download/upload speed, and an optional monthly data limit with alerts at 80% and 100%.

> Data used **per device** is not available. The router only reports the total for the whole network.

## Data usage: turn on UPnP

NetWatch reads the router's internet data counters through **UPnP** (no router password needed). On the ZTE router: log in at `192.168.1.1` → **Application → UPnP** (or **Network → UPnP**) → tick **Enable** → save. NetWatch finds it automatically within 5 minutes, or press **Try again** on the Internet page.

Counting starts when NetWatch first connects to the router, so earlier usage isn't included.

### No UPnP? Use the router login (ZTE F670L and similar)

In **Settings → Data usage → Router login**, enter the username and password you use on the router's web page and press **Test router login**, then **Save settings**. NetWatch logs in every few minutes (default 5), reads the counters and logs out again.

- If the firmware shows the internet connection's own byte counters, NetWatch uses them (exact).
- Otherwise it adds up the router's LAN ports and Wi‑Fi networks (**Local Network → Status**). This is a close **estimate**: traffic between a wired device and a Wi‑Fi device on the ZTE (e.g. Plex from Unraid to a phone on the ZTE's Wi‑Fi) is counted too.
- Many ZTE routers allow only one login at a time, so your browser session on the router page may be logged out when NetWatch checks. Use a longer interval if that bothers you.
- After a wrong password NetWatch stops trying until you change it, so the router doesn't lock you out.

## Install on Unraid

### Option A: template (Community Apps style)
1. Copy `unraid/netwatch.xml` to `/boot/config/plugins/dockerMan/templates-user/my-netwatch.xml` on your flash drive.
2. Go to **Docker → Add Container**, pick **netwatch** from the template list.
3. Set an **Admin password**, keep **Network Type: host**, and click **Apply**.
4. Open `http://YOUR-UNRAID-IP:8790`.

### Option B: Docker Compose
Use `docker-compose.yml` from this repo (change `ADMIN_PASSWORD` first).

The container needs **host networking** and the `NET_RAW` and `NET_ADMIN` capabilities to find devices and to answer DNS on your network.

## Turn on the website blocker

Devices only get blocked if they use NetWatch as their DNS server. Set this once on the router:

1. Open the ZTE router page (usually `http://192.168.1.1`) and log in. The details are on the router sticker; Netplus support can give you the admin login if the default doesn't work.
2. Find **Local Network → LAN → DHCP Server** (on some models it's **Network → LAN → DHCP**).
3. Set **Primary DNS** to your Unraid server's IP address. Leave **Secondary DNS** empty or set it to the same IP, because any other server lets devices skip the blocker.
4. Save, then turn Wi‑Fi off and on again on your devices (or wait a few hours).
5. On Android phones turn off **Settings → Network → Private DNS**. In Chrome or Edge turn off **Use secure DNS**. Both skip the blocker.

If the router doesn't let you change DNS, you can set the DNS server on each device's Wi‑Fi settings instead.

**Important:** devices that use NetWatch for DNS can't open websites while your Unraid server or the container is off. If that happens, change the router's DNS back to automatic.

If another DNS app (Pi-hole, AdGuard Home) is already using port 53 on your server, the blocker won't start. The dashboard will say so.

## DHCP server (optional)

NetWatch can hand out IP addresses instead of the router (using dnsmasq, the same engine as Pi-hole). Benefits: **fixed IPs** for any device (set in the device's Edit), every device's **name** is known, every device uses the **blocker automatically**, and devices can be reached by name (e.g. `tv.lan`). The router stays the gateway to the internet.

It's **off by default**. Settings → DHCP server:
1. Press **Check for other DHCP servers** (it should find the router).
2. Turn off the router's DHCP: **Local Network → LAN → DHCP Server** (may need the admin login on Netplus routers). The Archer C7, as an access point, should already have DHCP off.
3. Check again, then **Turn DHCP server on**. Devices switch over as their old addresses expire (turn Wi‑Fi off/on to switch at once).

NetWatch keeps checking every 30 minutes and alerts you if another DHCP server appears. **If the Unraid server is off for a long time, new devices can't join** — turn the router's DHCP back on in that case.

## Phone alerts

In **Settings → Phone alerts** add either:
- **Telegram**: create a bot with @BotFather, press Start in your bot, get your chat ID from @userinfobot.
- **ntfy**: install the ntfy app, subscribe to a long secret topic name, and paste `https://ntfy.sh/<topic>`.

The "internet is down" alert can only reach you while the internet is down if ntfy runs on your own network (e.g. an ntfy container on Unraid). The "internet is back" alert, with how long it was down, always arrives.

## Good to know

- **Phones use private (random) MAC addresses** on each Wi‑Fi network. They show up as "Unknown device". Open the device and give it a name. On Android you can switch the home Wi‑Fi to "Use device MAC" so it stays the same.
- **Online time** is based on scans every 60 seconds. Sleeping phones sometimes don't answer, so a device is marked offline only after 3 missed scans (changeable in Settings).
- Website blocking, pause, time limits and safe search work through DNS. Apps that use their own secure DNS or a VPN skip them.
- Speed tests use about 100–250 MB each on a fast connection. Change how often they run (or turn them off) in Settings.
- Wake-on-LAN works for wired PCs that have it turned on in the BIOS/network settings.

## Settings (environment variables)

| Variable | Default | What it does |
|---|---|---|
| `WEB_PORT` | `8790` | Dashboard port |
| `ADMIN_PASSWORD` | *(empty)* | Dashboard password |
| `UPSTREAM_DNS` | `1.1.1.1,8.8.8.8` | Where allowed lookups go |
| `TZ` | `Asia/Kolkata` | Time zone for days and schedules |
| `INTERFACE`, `SUBNET`, `ROUTER_IP`, `BIND_IP` | auto | Override detection |
| `DNS_PORT` | `53` | DNS port (testing only) |

## Development

```bash
pip install -r requirements.txt
DEMO=1 DATA_DIR=./data python run.py   # fake devices, no network access needed
```

The Docker image is built by GitHub Actions and published to `ghcr.io/bdlnaredi/netwatch` on every push to `main` and on `v*` tags.

## Security notes

- The dashboard login uses a random session code (30 days), not anything derived from your password. Changing `ADMIN_PASSWORD` logs everyone out.
- The router password, Telegram token and ntfy link are stored **encrypted** in `/data` (key in `/data/.secret.key`) and are never sent back to the browser.
- Error messages shown in the dashboard are fixed, friendly texts; full details only go to the container log.

Some GitHub code-scanning alerts are expected for what NetWatch does and can be dismissed as **"Won't fix"**:
- *Use of a broken or weak hashing algorithm on sensitive data* in `app/zte.py`: the ZTE router's own login requires SHA-256(password + one-time token). NetWatch doesn't store passwords this way.
- *Server-side request forgery* for block-list links, the router address and the ntfy link: downloading from addresses the admin enters is the feature itself (only logged-in admins can set them).
- *Failure to use secure cookies*: the cookie is marked Secure automatically when you open NetWatch over https; on plain http inside your home network a Secure cookie wouldn't work.
