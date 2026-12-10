"""Well-known blocklists you can add with one click. Every link here was checked to download."""

HZ = "https://raw.githubusercontent.com/hagezi/dns-blocklists/main/wildcard/{}-onlydomains.txt"
HZ_HOME = "https://github.com/hagezi/dns-blocklists"
BLP = "https://blocklistproject.github.io/Lists/alt-version/{}-nl.txt"
BLP_HOME = "https://github.com/blocklistproject/Lists"
SB = "https://raw.githubusercontent.com/StevenBlack/hosts/master/{}"
SB_HOME = "https://github.com/StevenBlack/hosts"


def _e(cat, name, url, home, desc, size=""):
    return {"category": cat, "name": name, "url": url, "homepage": home, "description": desc, "size": size}


CATALOG = [
    # ---------------------------------------------------------- ads & trackers
    _e("Ads & trackers", "StevenBlack Unified", SB.format("hosts"), SB_HOME,
       "The classic hosts list: ads and malware. Safe for everyone.", "~80k"),
    _e("Ads & trackers", "HaGeZi Light", HZ.format("light"), HZ_HOME,
       "Ads, tracking, malware — very few false blocks.", "~90k"),
    _e("Ads & trackers", "HaGeZi Multi Normal", HZ.format("multi"), HZ_HOME,
       "All-round list: ads, tracking, metrics, scams. A good default.", "~170k"),
    _e("Ads & trackers", "HaGeZi Pro", HZ.format("pro"), HZ_HOME,
       "Stronger blocking. Occasionally blocks something you want — use Allow rules.", "~230k"),
    _e("Ads & trackers", "OISD Small", "https://small.oisd.nl/domainswild", "https://oisd.nl",
       "Popular, carefully maintained list. Blocks ads without breaking sites."),
    _e("Ads & trackers", "AdGuard DNS filter", "https://adguardteam.github.io/AdGuardSDNSFilter/Filters/filter.txt",
       "https://github.com/AdguardTeam/AdGuardSDNSFilter", "The list AdGuard's own DNS service uses."),
    _e("Ads & trackers", "HaGeZi Pop-up ads", HZ.format("popupads"), HZ_HOME,
       "Pop-up and pop-under ad networks.", "~70k"),
    _e("Ads & trackers", "Block List Project — Ads", BLP.format("ads"), BLP_HOME, "Advertising servers."),
    _e("Ads & trackers", "Block List Project — Tracking", BLP.format("tracking"), BLP_HOME, "Tracking and analytics."),

    # ------------------------------------------------------------- security
    _e("Malware & scams", "HaGeZi Threat Intelligence (medium)", HZ.format("tif.medium"), HZ_HOME,
       "Malware, phishing, scams and crypto-jacking from many threat feeds. Recommended.", "~260k"),
    _e("Malware & scams", "HaGeZi Threat Intelligence (full)", HZ.format("tif"), HZ_HOME,
       "The complete threat list. Very large — uses more memory.", "~820k"),
    _e("Malware & scams", "HaGeZi Fake shops & scams", HZ.format("fake"), HZ_HOME,
       "Fake online shops, fake support and scam sites.", "~10k"),
    _e("Malware & scams", "Phishing Army", "https://phishing.army/download/phishing_army_blocklist.txt",
       "https://phishing.army", "Sites that steal passwords and bank details."),
    _e("Malware & scams", "Block List Project — Malware", BLP.format("malware"), BLP_HOME, "Sites that spread malware."),
    _e("Malware & scams", "Block List Project — Phishing", BLP.format("phishing"), BLP_HOME, "Password-stealing sites."),
    _e("Malware & scams", "Block List Project — Scam", BLP.format("scam"), BLP_HOME, "Scam websites."),
    _e("Malware & scams", "Block List Project — Fraud", BLP.format("fraud"), BLP_HOME, "Fraud websites."),
    _e("Malware & scams", "Block List Project — Ransomware", BLP.format("ransomware"), BLP_HOME, "Ransomware sites."),
    _e("Malware & scams", "NoCoin (crypto-mining)",
       "https://raw.githubusercontent.com/hoshsadiq/adblock-nocoin-list/master/hosts.txt",
       "https://github.com/hoshsadiq/adblock-nocoin-list", "Sites that secretly mine cryptocurrency in your browser."),

    # ---------------------------------------------------------------- adult
    _e("Adult", "StevenBlack Adult", SB.format("alternates/porn-only/hosts"), SB_HOME, "Adult websites."),
    _e("Adult", "HaGeZi NSFW", HZ.format("nsfw"), HZ_HOME, "Adult and NSFW sites — larger list.", "~105k"),
    _e("Adult", "Block List Project — Porn", BLP.format("porn"), BLP_HOME, "Adult websites."),

    # ------------------------------------------------------------- gambling
    _e("Gambling", "StevenBlack Gambling", SB.format("alternates/gambling-only/hosts"), SB_HOME, "Betting and casino sites."),
    _e("Gambling", "HaGeZi Gambling", HZ.format("gambling"), HZ_HOME, "Very complete betting/casino list. Large.", "~700k"),
    _e("Gambling", "Block List Project — Gambling", BLP.format("gambling"), BLP_HOME, "Betting and casino sites."),

    # -------------------------------------------------------- social & apps
    _e("Social media & apps", "StevenBlack Social", SB.format("alternates/social-only/hosts"), SB_HOME,
       "Facebook, Instagram, TikTok, Twitter/X, Reddit and more."),
    _e("Social media & apps", "HaGeZi Social networks", HZ.format("social"), HZ_HOME, "Social networks.", "~8k"),
    _e("Social media & apps", "Block List Project — TikTok", BLP.format("tiktok"), BLP_HOME, "TikTok only."),
    _e("Social media & apps", "Block List Project — Facebook", BLP.format("facebook"), BLP_HOME,
       "Facebook (and its services)."),
    _e("Social media & apps", "Block List Project — Twitter / X", BLP.format("twitter"), BLP_HOME, "Twitter / X."),
    _e("Social media & apps", "Block List Project — WhatsApp", BLP.format("whatsapp"), BLP_HOME, "WhatsApp (beta list)."),

    # ------------------------------------------------------- piracy & other
    _e("Piracy, drugs & fake news", "HaGeZi Anti-piracy", HZ.format("anti.piracy"), HZ_HOME,
       "Pirated movie, TV and software sites.", "~60k"),
    _e("Piracy, drugs & fake news", "Block List Project — Piracy", BLP.format("piracy"), BLP_HOME, "Piracy sites."),
    _e("Piracy, drugs & fake news", "Block List Project — Drugs", BLP.format("drugs"), BLP_HOME, "Drug-related sites."),
    _e("Piracy, drugs & fake news", "StevenBlack Fake news", SB.format("alternates/fakenews-only/hosts"), SB_HOME,
       "Known fake-news websites."),

    # ----------------------------------------------- phone & TV maker tracking
    _e("Phone & TV tracking", "Smart TV tracking (Perflyst)",
       "https://raw.githubusercontent.com/Perflyst/PiHoleBlocklist/master/SmartTV.txt",
       "https://github.com/Perflyst/PiHoleBlocklist", "Stops smart TVs reporting what you watch."),
    _e("Phone & TV tracking", "Android tracking (Perflyst)",
       "https://raw.githubusercontent.com/Perflyst/PiHoleBlocklist/master/android-tracking.txt",
       "https://github.com/Perflyst/PiHoleBlocklist", "Common Android app trackers."),
    _e("Phone & TV tracking", "Xiaomi / Redmi tracking", HZ.format("native.xiaomi"), HZ_HOME, "Xiaomi phone telemetry."),
    _e("Phone & TV tracking", "Oppo / Realme tracking", HZ.format("native.oppo-realme"), HZ_HOME, "Oppo and Realme telemetry."),
    _e("Phone & TV tracking", "Vivo tracking", HZ.format("native.vivo"), HZ_HOME, "Vivo phone telemetry."),
    _e("Phone & TV tracking", "Samsung tracking", HZ.format("native.samsung"), HZ_HOME, "Samsung phone and TV telemetry."),
    _e("Phone & TV tracking", "LG webOS TV tracking", HZ.format("native.lgwebos"), HZ_HOME, "LG TV telemetry."),
    _e("Phone & TV tracking", "TikTok tracking", HZ.format("native.tiktok"), HZ_HOME,
       "TikTok's tracking (the app keeps working)."),

    # ------------------------------------------------------ stop bypassing
    _e("Stop blocker bypass", "HaGeZi DoH / VPN / proxy bypass", HZ.format("doh-vpn-proxy-bypass"), HZ_HOME,
       "Blocks secure-DNS, free VPN and proxy services that skip the blocker. Can stop VPN apps working.", "~16k"),
    _e("Stop blocker bypass", "HaGeZi URL shorteners", HZ.format("urlshortener"), HZ_HOME,
       "Link shorteners often used to hide where a link goes.", "~9k"),
]

HOMEPAGES = {}
for _c in CATALOG:
    HOMEPAGES[_c["url"]] = _c["homepage"]
HOMEPAGES.update({
    "https://phishing.army/download/phishing_army_blocklist.txt": "https://phishing.army",
})


def homepage_for(url):
    return HOMEPAGES.get(url, "")
