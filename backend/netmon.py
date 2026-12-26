"""
netmon.py - live table of this PC's network connections (like a friendly netstat).

  * Uses psutil.net_connections(). System processes we may not inspect
    (AccessDenied) are shown as "System (protected)" instead of crashing.
  * Reverse DNS ("which server is this?") runs on a small thread pool with a
    cache. The table never waits for DNS: hostnames appear once resolved.
  * New connections carry `first_seen`, so the UI can highlight them for a few seconds.
  * Like the system monitor, it only samples while the Cyber → Connections view
    is open (a lease renewed by the page), so it costs nothing otherwise.
"""

from __future__ import annotations

import ipaddress
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import psutil

from .logger import get_logger
from .modules import FeatureModule

log = get_logger("netmon")

LEASE = 12
INTERVAL = 3
DNS_WORKERS = 4
MAX_ROWS = 400


class DnsCache:
    """Non-blocking reverse DNS: lookup() returns what's known now and resolves in the background."""

    def __init__(self, resolver=socket.gethostbyaddr, workers: int = DNS_WORKERS, max_size: int = 2000) -> None:
        self._resolver = resolver
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="rdns")
        self._cache: dict[str, str | None] = {}
        self._pending: set[str] = set()
        self._lock = threading.Lock()
        self.max_size = max_size

    def lookup(self, ip: str) -> str | None:
        with self._lock:
            if ip in self._cache:
                return self._cache[ip]
            if ip in self._pending:
                return None
            if len(self._cache) > self.max_size:
                self._cache.clear()   # simple bound so it can't grow forever
            self._pending.add(ip)
        self._pool.submit(self._resolve, ip)
        return None

    def _resolve(self, ip: str) -> None:
        try:
            name = self._resolver(ip)[0]
        except Exception:
            name = None
        with self._lock:
            self._cache[ip] = name
            self._pending.discard(ip)

    def shutdown(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)


def is_public(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip)
        return not (a.is_private or a.is_loopback or a.is_link_local or a.is_multicast or a.is_unspecified)
    except ValueError:
        return False


class NetworkMonitorModule(FeatureModule):
    name = "netmon"
    title = "Connections monitor"
    description = "Live per-app network connections (only while you look)"

    def __init__(self, app, connections=psutil.net_connections) -> None:
        super().__init__(app)
        self._connections = connections

    def on_start(self) -> None:
        self.dns = DnsCache()
        self._lease_until = 0.0
        self._sampling = False
        self._first_seen: dict[tuple, float] = {}
        self._baseline_done = False
        self._names: dict[int, str] = {}
        self.rows: list[dict] = []
        self.resolve_dns = True

    def on_stop(self) -> None:
        self._lease_until = 0
        self.dns.shutdown()

    @property
    def actions(self):
        return {"watch": self.watch, "set_dns": self.set_dns}

    def set_dns(self, on: bool) -> None:
        self.resolve_dns = bool(on)

    def watch(self) -> None:
        self._lease_until = time.time() + LEASE
        if not self._sampling:
            self._sampling = True
            self.spawn(self._loop, "netmon")

    def _loop(self) -> None:
        try:
            while not self.stopping.is_set() and time.time() < self._lease_until:
                try:
                    self.sample()
                except Exception:
                    log.exception("connection sample failed")
                self.stopping.wait(INTERVAL)
        finally:
            self._sampling = False

    def _proc_name(self, pid: int | None) -> str:
        if not pid:
            return "System"
        if pid in self._names:
            return self._names[pid]
        try:
            name = psutil.Process(pid).name()
        except psutil.AccessDenied:
            name = "System (protected)"
        except psutil.NoSuchProcess:
            name = "(exited)"
        self._names[pid] = name
        return name

    def sample(self) -> list[dict]:
        now = time.time()
        try:
            conns = self._connections(kind="inet")
        except psutil.AccessDenied:
            conns = []
        rows, keys = [], set()
        for c in conns:
            if not c.raddr:   # listening sockets are noise here
                continue
            key = (c.pid, c.laddr.ip, c.laddr.port, c.raddr.ip, c.raddr.port)
            keys.add(key)
            # the very first sample is the baseline: those aren't "new" connections
            first = self._first_seen.setdefault(key, now if self._baseline_done else 0.0)
            host = self.dns.lookup(c.raddr.ip) if self.resolve_dns and is_public(c.raddr.ip) else None
            rows.append({"pid": c.pid or 0, "process": self._proc_name(c.pid), "local": f"{c.laddr.ip}:{c.laddr.port}",
                         "remote_ip": c.raddr.ip, "remote_port": c.raddr.port, "host": host,
                         "state": c.status, "first_seen": first * 1000})
        for k in list(self._first_seen):   # forget closed connections (no leak)
            if k not in keys:
                del self._first_seen[k]
        if len(self._names) > 2000:
            self._names.clear()
        self._baseline_done = True
        rows.sort(key=lambda r: (-r["first_seen"], r["process"].lower()))
        self.rows = rows[:MAX_ROWS]
        self.push()
        return self.rows

    def snapshot(self) -> dict:
        return {"rows": self.rows, "now": time.time() * 1000, "dns": self.resolve_dns}
