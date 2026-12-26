"""v4: network scope safety, LAN scan, OUI, connections monitor, passwords, hashes, USB."""

import hashlib
import ipaddress
import socket
import threading
import time
from collections import namedtuple
from types import SimpleNamespace

import psutil
import pytest

from backend import lan as lanmod
from backend.hashes import HashesModule, hash_file, matches
from backend.lan import LanModule, OuiDb, clamp_network, in_scope, local_network
from backend.netmon import DnsCache, NetworkMonitorModule, is_public
from backend.passwords import (AMBIGUOUS, entropy_bits, generate_passphrase, generate_password, passphrase_bits,
                               strength, wordlist)
from backend.usb import UsbModule, drive_letters
from tests.conftest import wait_for


# ----------------------------------------------------------- scanning scope
def test_scope_only_private_and_inside_subnet():
    net = ipaddress.ip_network("192.168.1.0/24")
    assert in_scope("192.168.1.20", net)
    assert not in_scope("192.168.2.20", net)          # outside the subnet
    assert not in_scope("192.168.1.0", net)           # network address
    assert not in_scope("192.168.1.255", net)         # broadcast
    assert not in_scope("8.8.8.8", ipaddress.ip_network("8.8.8.0/24"))   # public networks: never


def test_big_networks_are_clamped_to_24():
    assert clamp_network(ipaddress.ip_network("10.0.0.0/8"), "10.1.2.3") == ipaddress.ip_network("10.1.2.0/24")
    assert clamp_network(ipaddress.ip_network("192.168.0.0/22"), "192.168.1.5").num_addresses == 1024


def test_local_network_reads_adapter_mask():
    Addr = namedtuple("Addr", "family address netmask")
    addrs = {"Wi-Fi": [Addr(socket.AF_INET, "192.168.10.7", "255.255.255.0")]}
    ip, net = local_network(get_ip=lambda: "192.168.10.7", if_addrs=lambda: addrs)
    assert ip == "192.168.10.7" and str(net) == "192.168.10.0/24"
    assert local_network(get_ip=lambda: None) is None


def test_oui_vendor_and_random_mac():
    db = OuiDb()
    assert db.vendor("3C-2E-FF-11-22-33") == "Apple"
    assert db.vendor("DA-A1-19-00-00-01") == "Private (random MAC)"   # locally administered bit
    assert db.vendor("zz") == "Unknown"


class FakeNet:
    def __init__(self, devices):
        self.devices = devices      # ip -> mac
        self.pinged = []

    def scope(self):
        return "192.168.1.10", ipaddress.ip_network("192.168.1.0/28")

    def ping(self, ip):
        self.pinged.append(ip)
        return ip in self.devices

    def arp(self):
        return {**self.devices, "192.168.5.5": "AA-AA-AA-AA-AA-AA"}   # out-of-scope entry must be ignored


def test_lan_scan_first_baseline_then_alerts(fake_app):
    net = FakeNet({"192.168.1.1": "3C-2E-FF-00-00-01"})
    m = LanModule(fake_app, scope=net.scope, arp=net.arp, pinger=net.ping, resolver=lambda ip: ("router.lan",),
                  gateway=lambda: "192.168.1.1")
    fake_app.modules.register(m)
    assert m.scan(auto=True) == [] and net.pinged == []          # never auto-scan an unapproved network
    with pytest.raises(PermissionError):
        m.start_scan()                                            # the page must ask "is this yours?" first
    assert len(m.scan(trust=True)) == 1
    assert m.trusted() and m.network_id == "192.168.1.0/28|3C-2E-FF-00-00-01"
    assert all(ipaddress.ip_address(ip) in ipaddress.ip_network("192.168.1.0/28") for ip in net.pinged)
    assert "192.168.1.10" not in net.pinged and fake_app.notifier.toasts == []   # baseline: no alert
    net.devices["192.168.1.4"] = "F0-D5-BF-00-00-02"                             # a stranger joins
    m.scan(auto=True)                                                            # approved now: background scan runs
    assert len(fake_app.notifier.toasts) == 1 and "192.168.1.4" in fake_app.notifier.toasts[0][1]
    devices = {d["mac"]: d for d in m.snapshot()["devices"]}
    assert devices["F0-D5-BF-00-00-02"]["known"] is False and "AA-AA-AA-AA-AA-AA" not in devices
    m.rename("F0-D5-BF-00-00-02", "Sara's laptop")
    assert {d["mac"]: d for d in m.snapshot()["devices"]}["F0-D5-BF-00-00-02"]["known"] is True


def test_lan_refuses_public_network(fake_app):
    m = LanModule(fake_app, scope=lambda: ("8.8.8.8", ipaddress.ip_network("8.8.8.0/24")),
                  arp=lambda: {}, pinger=lambda ip: pytest.fail("must not ping"), gateway=lambda: None)
    assert m.scan(trust=True) == [] and "won't scan" in m.message


# ---------------------------------------------------------- connections
Conn = namedtuple("Conn", "fd family type laddr raddr status pid")
A = namedtuple("A", "ip port")


def test_dns_cache_never_blocks():
    gate = threading.Event()

    def slow(ip):
        gate.wait(2)
        return ("example.com", [], [ip])

    dns = DnsCache(resolver=slow)
    t = time.time()
    assert dns.lookup("93.184.216.34") is None and time.time() - t < 0.1   # answered instantly
    gate.set()
    assert wait_for(lambda: dns.lookup("93.184.216.34") == "example.com")
    dns.shutdown()


def test_netmon_rows_access_denied_and_cleanup(fake_app, monkeypatch):
    conns = [Conn(1, 2, 1, A("192.168.1.10", 5000), A("140.82.112.3", 443), "ESTABLISHED", 4242),
             Conn(2, 2, 1, A("0.0.0.0", 135), (), "LISTEN", 900)]

    class P:
        def __init__(self, pid):
            if pid == 4242:
                raise psutil.AccessDenied(pid)

    monkeypatch.setattr("backend.netmon.psutil.Process", P)
    m = NetworkMonitorModule(fake_app, connections=lambda kind: list(conns))
    fake_app.modules.register(m)
    m.start()
    m.dns = DnsCache(resolver=lambda ip: ("lb.github.com",))
    rows = m.sample()
    assert len(rows) == 1 and rows[0]["process"] == "System (protected)"   # listening socket skipped
    assert wait_for(lambda: m.sample()[0]["host"] == "lb.github.com")
    conns.clear()
    m.sample()
    assert m._first_seen == {}


def test_is_public():
    assert is_public("140.82.112.3") and not is_public("192.168.1.1") and not is_public("127.0.0.1")


# ------------------------------------------------------------- passwords
def test_password_rules():
    for _ in range(50):
        pw = generate_password(20, avoid_ambiguous=True)
        assert len(pw) == 20 and not set(pw) & AMBIGUOUS
        assert any(c.isupper() for c in pw) and any(c.isdigit() for c in pw)
    assert generate_password(10, upper=False, digits=False, symbols=False).islower()
    with pytest.raises(ValueError):
        generate_password(4)
    with pytest.raises(ValueError):
        generate_password(12, False, False, False, False)


def test_passphrase_and_strength():
    words = set(wordlist())
    assert len(words) == 7776
    pp = generate_passphrase(6, "-", capitalize=False, add_number=False).split("-")
    assert len(pp) == 6 and all(w in words for w in pp)
    assert passphrase_bits(6, False) == pytest.approx(77.5, abs=0.1)
    assert entropy_bits(16) > 100 and strength(30) == "weak" and strength(90) == "very strong"


def test_password_copy_is_private_and_cleared(fake_app, monkeypatch):
    from backend import passwords as pmod
    calls = []
    monkeypatch.setattr(pmod.winclip, "set_text", lambda v, private=False: calls.append(("set", v, private)) or 7)
    monkeypatch.setattr(pmod.winclip, "clear_if", lambda seq: calls.append(("clear", seq)) or True)
    monkeypatch.setattr(pmod, "CLEAR_AFTER", 0.2)
    pmod.PasswordsModule(fake_app).copy("S3cret!")
    assert calls[0] == ("set", "S3cret!", True)
    assert wait_for(lambda: ("clear", 7) in calls)


# --------------------------------------------------------------- hashes
def test_hash_known_vectors_and_match(tmp_path):
    f = tmp_path / "abc.txt"
    f.write_bytes(b"abc")
    h = hash_file(f)
    assert h["md5"] == "900150983cd24fb0d6963f7d28e17f72"
    assert h["sha256"] == hashlib.sha256(b"abc").hexdigest()
    assert matches("  900150983CD24FB0D6963F7D28E17F72 ", h) == "md5"
    assert matches("deadbeef", h) is None


def test_hash_large_file_progress_and_cancel(tmp_path):
    f = tmp_path / "big.bin"
    f.write_bytes(b"\0" * (6 * 1024 * 1024))
    seen = []
    from backend import hashes as hmod
    hmod_last = hmod.time.time
    assert hash_file(f, on_progress=seen.append)["sha1"] == hashlib.sha1(b"\0" * (6 * 1024 * 1024)).hexdigest()
    cancel = threading.Event()
    cancel.set()
    assert hash_file(f, cancel=cancel) is None


def test_hash_drop_only_when_armed(fake_app, tmp_path):
    f = tmp_path / "x.txt"
    f.write_text("hi")
    m = HashesModule(fake_app)
    fake_app.modules.register(m)
    m.start()
    m.on_drop(str(f))
    assert m.job is None                       # drop zone not on screen: ignored
    m.arm(True)
    m.on_drop(str(f))
    assert wait_for(lambda: m.job and m.job["hashes"])
    assert m.check(m.job["hashes"]["sha1"])["algorithm"] == "sha1"
    with pytest.raises(ValueError):
        m.hash_path(str(tmp_path))             # a folder isn't a file


# ------------------------------------------------------------------ usb
def test_usb_plug_and_unplug(fake_app):
    state = {"mask": 0b100}   # C:
    info = {"C": ("Disk", "Windows"), "E": ("USB drive", "KINGSTON"), "Z": ("Network drive", "share")}
    m = UsbModule(fake_app, get_mask=lambda: state["mask"], info=lambda d: info[d])
    fake_app.modules.register(m)
    m.on_start = lambda: None
    m._known = drive_letters(state["mask"])
    state["mask"] |= 1 << 4                      # E: plugged in
    assert m.check() == [("added", "E")]
    assert "KINGSTON" in fake_app.notifier.toasts[-1][1]
    state["mask"] |= 1 << 25                     # a network drive is not a USB event
    assert m.check() == []
    state["mask"] &= ~(1 << 4)
    assert m.check() == [("removed", "E")]
    assert [e["action"] for e in m.snapshot()["events"]] == ["removed", "added"]


# ------------------------------------------------- every module starts & stops
def test_every_feature_module_starts_and_stops(fake_app, tmp_path, monkeypatch):
    """Guards against things like a subclass accidentally shadowing start()/stop()."""
    from backend import hosts_helper
    from backend.downloads import DownloadsModule
    from backend.features import FEATURES
    from backend.focus import FocusModule
    from backend.launcher import LauncherModule

    monkeypatch.setattr(hosts_helper, "run_elevated", lambda *a, **k: pytest.fail("no elevation in tests"))
    monkeypatch.setattr("backend.launcher.scan_store_apps", lambda: [])
    for cls in FEATURES:
        if cls is FocusModule:
            m = cls(fake_app, run_elevated=lambda *a, **k: "ok", read_hosts=lambda: "")
        elif cls is DownloadsModule:
            (tmp_path / "dl").mkdir(exist_ok=True)
            m = cls(fake_app, folder=tmp_path / "dl")
        else:
            m = cls(fake_app)
        fake_app.modules.register(m)
        m.start()
        assert m.running, cls.__name__
        assert isinstance(m.snapshot(), dict)
        m.stop()
        assert not m.running, cls.__name__
