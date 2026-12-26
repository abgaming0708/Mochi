"""
lan.py - who's on my Wi-Fi? Lists devices on YOUR OWN local subnet only.

Safety rules (scanning other people's networks is not okay):
  * The range comes from this PC's own adapter: its IP + subnet mask.
  * Only PRIVATE networks are scanned (192.168.x.x, 10.x.x.x, 172.16-31.x.x).
  * At most 1024 addresses; on a bigger network only your own /24 is scanned.
  * Every address is checked again right before sending anything (`in_scope`).
  * AUTOMATIC scans only run on networks you have approved. The first scan on
    a network is always one you start yourself, after confirming it's your own
    (home Wi-Fi, your hotspot). Campus/café Wi-Fi is never scanned in the background.
    A network is identified by its subnet + your router's MAC address.
  * The "scan" is gentle: one ICMP echo per address (no port scanning), plus
    reading Windows' own ARP table.

Vendors come from an offline copy of the IEEE OUI list (assets/oui.json.gz).
Phones often use random "private" MAC addresses; those are labelled as such.
New unknown devices trigger a toast (but not on the very first scan).
"""

from __future__ import annotations

import ctypes
import gzip
import ipaddress
import json
import socket
import time
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes

import psutil

from . import paths
from .logger import get_logger
from .modules import FeatureModule

log = get_logger("lan")

MAX_HOSTS = 1024
AUTO_SCAN_EVERY = 15 * 60
PING_TIMEOUT_MS = 400
PING_WORKERS = 32


# ------------------------------------------------------------------ scope
def local_network(get_ip=None, if_addrs=psutil.net_if_addrs) -> tuple[str, ipaddress.IPv4Network] | None:
    """(my_ip, network to scan) for the adapter that reaches the internet, or None."""
    ip = (get_ip or _primary_ip)()
    if not ip:
        return None
    for addrs in if_addrs().values():
        for a in addrs:
            if a.family == socket.AF_INET and a.address == ip and a.netmask:
                return ip, clamp_network(ipaddress.ip_network(f"{ip}/{a.netmask}", strict=False), ip)
    return ip, clamp_network(ipaddress.ip_network(f"{ip}/24", strict=False), ip)


def clamp_network(net: ipaddress.IPv4Network, ip: str) -> ipaddress.IPv4Network:
    if net.num_addresses > MAX_HOSTS:
        return ipaddress.ip_network(f"{ip}/24", strict=False)
    return net


def _primary_ip() -> str | None:
    """The local IP Windows would use to go online. (UDP 'connect' sends no packets.)"""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 53))
            return s.getsockname()[0]
    except OSError:
        return None


class MIB_IPFORWARDROW(ctypes.Structure):
    _fields_ = [(n, wintypes.DWORD) for n in (
        "dwForwardDest", "dwForwardMask", "dwForwardPolicy", "dwForwardNextHop", "dwForwardIfIndex", "dwForwardType",
        "dwForwardProto", "dwForwardAge", "dwForwardNextHopAS", "dwForwardMetric1", "dwForwardMetric2",
        "dwForwardMetric3", "dwForwardMetric4", "dwForwardMetric5")]


def default_gateway() -> str | None:
    """Your router's IP (the next hop towards the internet), via GetBestRoute. No packets sent."""
    try:
        row = MIB_IPFORWARDROW()
        dest = int.from_bytes(socket.inet_aton("8.8.8.8"), "little")
        if ctypes.windll.iphlpapi.GetBestRoute(dest, 0, ctypes.byref(row)) == 0 and row.dwForwardNextHop:
            return socket.inet_ntoa(row.dwForwardNextHop.to_bytes(4, "little"))
    except Exception:
        pass
    return None


def in_scope(ip: str, net: ipaddress.IPv4Network) -> bool:
    a = ipaddress.ip_address(ip)
    return net.is_private and a in net and a not in (net.network_address, net.broadcast_address)


# ------------------------------------------------------------------ vendors
class OuiDb:
    def __init__(self) -> None:
        self._db: dict[str, str] | None = None

    def vendor(self, mac: str) -> str:
        hexes = mac.replace("-", "").replace(":", "").upper()
        if len(hexes) < 6:
            return "Unknown"
        if int(hexes[1], 16) & 0x2:
            return "Private (random MAC)"
        if self._db is None:
            try:
                with gzip.open(paths.resource("assets", "oui.json.gz"), "rt", encoding="utf-8") as f:
                    self._db = json.load(f)
            except OSError:
                self._db = {}
        return self._db.get(hexes[:6], "Unknown")


# ------------------------------------------------------------------ Windows ARP + ping
class MIB_IPNETROW(ctypes.Structure):
    _fields_ = [("dwIndex", wintypes.DWORD), ("dwPhysAddrLen", wintypes.DWORD), ("bPhysAddr", ctypes.c_ubyte * 8),
                ("dwAddr", wintypes.DWORD), ("dwType", wintypes.DWORD)]


def arp_table() -> dict[str, str]:
    """{ip: mac} from Windows' ARP cache (no packets sent)."""
    iphlp = ctypes.windll.iphlpapi
    size = wintypes.ULONG(0)
    iphlp.GetIpNetTable(None, ctypes.byref(size), False)
    buf = ctypes.create_string_buffer(size.value)
    if iphlp.GetIpNetTable(buf, ctypes.byref(size), True) != 0:
        return {}
    n = ctypes.c_ulong.from_buffer(buf).value
    rows = ctypes.cast(ctypes.addressof(buf) + ctypes.sizeof(ctypes.c_ulong), ctypes.POINTER(MIB_IPNETROW * n)).contents
    out = {}
    for r in rows:
        if r.dwType in (3, 4) and r.dwPhysAddrLen == 6:   # dynamic / static entries only
            ip = socket.inet_ntoa(r.dwAddr.to_bytes(4, "little"))
            mac = "-".join(f"{b:02X}" for b in r.bPhysAddr[:6])
            if mac not in ("FF-FF-FF-FF-FF-FF", "00-00-00-00-00-00") and not mac.startswith("01-00-5E"):
                out[ip] = mac
    return out


def ping(ip: str, timeout_ms: int = PING_TIMEOUT_MS) -> bool:
    """One ICMP echo via IcmpSendEcho (works without admin)."""
    icmp = ctypes.windll.iphlpapi
    icmp.IcmpCreateFile.restype = wintypes.HANDLE
    handle = icmp.IcmpCreateFile()
    try:
        addr = int.from_bytes(socket.inet_aton(ip), "little")
        data = b"mochi"
        reply = ctypes.create_string_buffer(64 + len(data))
        icmp.IcmpSendEcho.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_char_p, wintypes.WORD,
                                      ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD]
        return icmp.IcmpSendEcho(handle, addr, data, len(data), None, reply, len(reply), timeout_ms) > 0
    finally:
        icmp.IcmpCloseHandle(wintypes.HANDLE(handle))


class LanModule(FeatureModule):
    name = "lan"
    title = "Wi-Fi devices"
    description = "Devices on your own network, with alerts for new ones"

    def __init__(self, app, scope=local_network, arp=arp_table, pinger=ping, resolver=socket.gethostbyaddr,
                 gateway=default_gateway) -> None:
        super().__init__(app)
        self._scope, self._arp, self._ping, self._resolve, self._gateway = scope, arp, pinger, resolver, gateway
        self.network_id: str | None = None
        self.oui = OuiDb()
        self.scanning = False
        self.last_scan: float | None = None
        self.network: str | None = None
        self.message = ""

    def on_start(self) -> None:
        self.spawn(self._identify, "lan-id")
        self.spawn(self._loop, "lan")

    def _identify(self) -> str | None:
        """'192.168.0.0/24|50-0F-F5-98-99-E0' for the network we're on now (no scanning)."""
        scope = self._scope()
        if not scope:
            self.network_id = None
            return None
        _ip, net = scope
        gw = self._gateway()
        mac = self._arp().get(gw) if gw else None
        self.network_id = f"{net}|{mac or gw or '?'}"
        self.push()
        return self.network_id

    def trusted(self) -> bool:
        return bool(self.network_id) and self.network_id in (self.app.settings.get("lan_trusted") or [])

    @property
    def actions(self):
        return {"scan": self.start_scan, "rename": self.rename, "set_known": self.set_known, "forget": self.forget,
                "untrust": self.untrust}

    def untrust(self) -> None:
        """Stop background scans on the current network."""
        trusted = [n for n in (self.app.settings.get("lan_trusted") or []) if n != self.network_id]
        self.app.settings.update({"lan_trusted": trusted})
        self.push()

    def _loop(self) -> None:
        self.stopping.wait(30)   # don't scan during startup
        while not self.stopping.is_set():
            if self.app.settings.get("lan_auto_scan") is not False:
                try:
                    self.scan(auto=True)
                except Exception:
                    if not self.stopping.is_set():   # errors while Mochi is closing don't matter
                        log.exception("LAN scan failed")
            self.stopping.wait(AUTO_SCAN_EVERY)

    def start_scan(self, confirm_own_network: bool = False) -> None:
        """Manual scan. On a network you haven't approved yet the page must ask you first."""
        self._identify()
        if not self.trusted() and not confirm_own_network:
            raise PermissionError("confirm_network")
        if not self.scanning:
            self.spawn(lambda: self.scan(trust=True), "lan-scan")

    def scan(self, trust: bool = False, auto: bool = False) -> list[dict]:
        if self.scanning:
            return []
        self._identify()
        if trust and self.network_id and not self.trusted():
            self.app.settings.update({"lan_trusted": (self.app.settings.get("lan_trusted") or []) + [self.network_id]})
        if auto and not self.trusted():
            self.message = "Background scans are off on this network until you scan it once yourself."
            self.push()
            return []
        self.scanning = True
        self.push()
        try:
            scope = self._scope()
            if not scope:
                self.message = "Not connected to a network right now."
                return []
            my_ip, net = scope
            if not net.is_private:
                self.message = "This network isn't a private home/office network, so Mochi won't scan it."
                return []
            self.network = str(net)
            targets = [str(h) for h in net.hosts() if in_scope(str(h), net) and str(h) != my_ip]
            # One ping per address fills Windows' ARP cache with every device that's awake.
            with ThreadPoolExecutor(max_workers=PING_WORKERS, thread_name_prefix="ping") as pool:
                list(pool.map(self._ping, targets))
            if self.stopping.is_set():
                return []   # Mochi is closing: don't touch the database any more
            table = {ip: mac for ip, mac in self._arp().items() if in_scope(ip, net)}
            first_scan = not self.db.one("SELECT 1 FROM lan_devices")
            now = time.time()
            found = []
            # names in parallel: a reverse lookup for a silent device can take seconds
            with ThreadPoolExecutor(max_workers=8, thread_name_prefix="lan-dns") as pool:
                hosts = dict(zip(table, pool.map(self._hostname, table)))
            if self.stopping.is_set():
                return []
            for ip, mac in table.items():
                host = hosts.get(ip)
                vendor = self.oui.vendor(mac)
                row = self.db.one("SELECT * FROM lan_devices WHERE mac=?", (mac,))
                if row:
                    self.db.execute("UPDATE lan_devices SET ip=?, hostname=COALESCE(?, hostname), vendor=?, last_seen=? WHERE mac=?",
                                    (ip, host, vendor, now, mac))
                else:
                    self.db.execute("INSERT INTO lan_devices(mac, ip, hostname, vendor, first_seen, last_seen, known) "
                                    "VALUES(?,?,?,?,?,?,?)", (mac, ip, host, vendor, now, now, 1 if first_scan else 0))
                    if not first_scan:
                        self.notify("📡 New device on your network", f"{host or vendor} · {ip}", kind="network")
                found.append(mac)
            self.last_scan = now
            self.message = f"Found {len(found)} devices on {net}."
            log.info("LAN scan: %d devices on %s", len(found), net)
            return found
        finally:
            self.scanning = False
            self.push()

    def _hostname(self, ip: str) -> str | None:
        try:
            return self._resolve(ip)[0]
        except Exception:
            return None

    def rename(self, mac: str, nickname: str) -> None:
        self.db.execute("UPDATE lan_devices SET nickname=?, known=1 WHERE mac=?", (str(nickname)[:40], str(mac)))
        self.push()

    def set_known(self, mac: str, known: bool = True) -> None:
        self.db.execute("UPDATE lan_devices SET known=? WHERE mac=?", (1 if known else 0, str(mac)))
        self.push()

    def forget(self, mac: str) -> None:
        self.db.execute("DELETE FROM lan_devices WHERE mac=?", (str(mac),))
        self.push()

    def snapshot(self) -> dict:
        devices = self.db.query("SELECT * FROM lan_devices ORDER BY known, last_seen DESC")
        cutoff = (self.last_scan or 0) - 1
        return {
            "scanning": self.scanning, "network": self.network, "message": self.message, "trusted": self.trusted(),
            "last_scan": self.last_scan * 1000 if self.last_scan else None,
            "devices": [{**d, "known": bool(d["known"]), "online": d["last_seen"] >= cutoff,
                         "last_seen": d["last_seen"] * 1000, "first_seen": d["first_seen"] * 1000} for d in devices],
        }
