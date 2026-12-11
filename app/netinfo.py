"""Find the LAN interface, our IP, the subnet and the router (gateway)."""
import ipaddress
import os
import socket
import struct
import subprocess


def default_route():
    """Return (interface, gateway_ip) from /proc/net/route."""
    try:
        with open("/proc/net/route") as f:
            for line in f.readlines()[1:]:
                parts = line.split()
                if parts[1] == "00000000" and int(parts[3], 16) & 2:
                    gw = socket.inet_ntoa(struct.pack("<L", int(parts[2], 16)))
                    return parts[0], gw
    except (OSError, ValueError, IndexError):
        pass  # no readable routing table: fall back to settings
    return None, None


def _ioctl_cidr(iface):
    import fcntl
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    req = struct.pack("256s", iface[:15].encode())
    ip = socket.inet_ntoa(fcntl.ioctl(s.fileno(), 0x8915, req)[20:24])    # SIOCGIFADDR
    mask = socket.inet_ntoa(fcntl.ioctl(s.fileno(), 0x891b, req)[20:24])  # SIOCGIFNETMASK
    return f"{ip}/{ipaddress.ip_network('0.0.0.0/' + mask).prefixlen}"


def iface_cidr(iface):
    try:
        return _ioctl_cidr(iface)
    except (OSError, subprocess.SubprocessError):
        pass  # 'ip' tool missing or failed: caller falls back
    try:
        out = subprocess.run(["ip", "-o", "-4", "addr", "show", "dev", iface],
                             capture_output=True, text=True, timeout=5).stdout
        for line in out.splitlines():
            parts = line.split()
            if "inet" in parts:
                return parts[parts.index("inet") + 1]
    except OSError:
        pass  # interface without a MAC address file
    return None


def iface_mac(iface):
    try:
        with open(f"/sys/class/net/{iface}/address") as f:
            return f.read().strip().lower()
    except Exception:
        return ""


def detect():
    iface = os.environ.get("INTERFACE") or None
    auto_iface, gateway = default_route()
    iface = iface or auto_iface
    gateway = os.environ.get("ROUTER_IP") or gateway
    cidr = iface_cidr(iface) if iface else None
    ip, network = None, None
    if cidr:
        itf = ipaddress.ip_interface(cidr)
        ip = str(itf.ip)
        network = itf.network
        # Never sweep huge ranges: limit to the /24 around us.
        if network.prefixlen < 22:
            network = ipaddress.ip_network(f"{ip}/24", strict=False)
    if os.environ.get("SUBNET"):
        network = ipaddress.ip_network(os.environ["SUBNET"], strict=False)
    return {
        "interface": iface,
        "ip": os.environ.get("BIND_IP") or ip,
        "mac": iface_mac(iface) if iface else "",
        "subnet": str(network) if network else None,
        "gateway": gateway,
    }
