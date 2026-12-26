"""
sysmon.py - CPU, RAM, GPU (NVIDIA NVML), temperatures and top processes.

It only samples while someone is LOOKING: the Tools → Monitor view calls
`watch` every few seconds (a lease). When the lease runs out (view closed,
window hidden), the sampling thread stops - so this module costs nothing
in the background. Other features (the AI's "read system stats") can take
one-off readings with `quick_stats()`.
"""

from __future__ import annotations

import time
from collections import deque
from typing import Any

import psutil

from .logger import get_logger
from .modules import FeatureModule

log = get_logger("sysmon")

LEASE = 12          # seconds a `watch` call keeps sampling alive
INTERVAL = 2        # seconds between samples
HISTORY = 60        # points kept for the little graphs (2 minutes)


class Gpu:
    """NVML wrapper. If there's no NVIDIA GPU/driver, `available` is False and reads return None."""

    def __init__(self) -> None:
        self.available = False
        self.name = None
        self._nv = None
        self._h = None
        try:
            import pynvml as nv

            nv.nvmlInit()
            self._nv, self._h = nv, nv.nvmlDeviceGetHandleByIndex(0)
            name = nv.nvmlDeviceGetName(self._h)
            self.name = name.decode() if isinstance(name, bytes) else name
            self.available = True
        except Exception as e:
            log.info("NVIDIA GPU stats unavailable: %s", e)

    def read(self) -> dict | None:
        if not self.available:
            return None
        nv, h = self._nv, self._h
        try:
            mem = nv.nvmlDeviceGetMemoryInfo(h)
            return {"name": self.name, "util": nv.nvmlDeviceGetUtilizationRates(h).gpu,
                    "temp": nv.nvmlDeviceGetTemperature(h, nv.NVML_TEMPERATURE_GPU),
                    "vram_used": round(mem.used / 2**20), "vram_total": round(mem.total / 2**20)}
        except Exception as e:
            log.info("GPU read failed: %s", e)
            return None

    def close(self) -> None:
        if self.available:
            try:
                self._nv.nvmlShutdown()
            except Exception:
                pass


def read_cpu_temp() -> float | None:
    """ACPI thermal zone via WMI. Usually needs admin; returns None (→ "unavailable") otherwise."""
    try:
        import comtypes
        import comtypes.client as cc

        comtypes.CoInitialize()
        svc = cc.CreateObject("WbemScripting.SWbemLocator").ConnectServer(".", "root\\wmi")
        res = svc.ExecQuery("SELECT CurrentTemperature FROM MSAcpi_ThermalZoneTemperature")
        temps = [res.ItemIndex(i).Properties_.Item("CurrentTemperature").Value / 10 - 273.15 for i in range(res.Count)]
        temps = [t for t in temps if 0 < t < 120]
        return round(max(temps), 1) if temps else None
    except Exception:
        return None


def top_processes(procs: dict[int, psutil.Process], n: int = 5) -> dict[str, list[dict]]:
    """Top n by CPU and by RAM. `procs` caches Process objects so cpu_percent has a baseline."""
    seen, rows = set(), []
    cpus = psutil.cpu_count() or 1
    for p in psutil.process_iter(["pid", "name"]):
        seen.add(p.pid)
        proc = procs.setdefault(p.pid, p)
        try:
            cpu = proc.cpu_percent(None) / cpus
            rss = proc.memory_info().rss
            rows.append({"pid": p.pid, "name": p.info["name"] or "?", "cpu": round(cpu, 1), "mem": round(rss / 2**20)})
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    for pid in list(procs):
        if pid not in seen:
            procs.pop(pid, None)   # forget exited processes (no leak)
    rows = [r for r in rows if r["pid"] != 0]   # "System Idle Process"
    return {"cpu": sorted(rows, key=lambda r: -r["cpu"])[:n], "mem": sorted(rows, key=lambda r: -r["mem"])[:n]}


class SystemMonitorModule(FeatureModule):
    name = "sysmon"
    title = "System monitor"
    description = "CPU, RAM, GPU, temperatures and top processes (only while you look)"

    def on_start(self) -> None:
        self._lease_until = 0.0
        self._sampling = False
        self.gpu = None
        self.cpu_hist: deque = deque(maxlen=HISTORY)
        self.ram_hist: deque = deque(maxlen=HISTORY)
        self.gpu_hist: deque = deque(maxlen=HISTORY)
        self._procs: dict[int, psutil.Process] = {}
        self.latest: dict[str, Any] = {}
        self.cpu_temp_available: bool | None = None

    def on_stop(self) -> None:
        self._lease_until = 0
        if self.gpu:
            self.gpu.close()
            self.gpu = None

    @property
    def actions(self):
        return {"watch": self.watch, "stats": self.quick_stats}

    def watch(self) -> None:
        """Keep sampling for the next LEASE seconds."""
        self._lease_until = time.time() + LEASE
        if not self._sampling:
            self._sampling = True
            self.spawn(self._loop, "sysmon")

    def _loop(self) -> None:
        if self.gpu is None:
            self.gpu = Gpu()
        if self.cpu_temp_available is None:
            self.cpu_temp_available = read_cpu_temp() is not None
        psutil.cpu_percent(None)
        tick = 0
        try:
            while not self.stopping.is_set() and time.time() < self._lease_until:
                self.stopping.wait(INTERVAL)
                # processes need two readings for a CPU %, so take the first two back-to-back
                self._sample(with_procs=tick % 2 == 0 or tick == 1, with_temp=tick % 5 == 0)
                tick += 1
        finally:
            self._sampling = False
            self._procs.clear()

    def _sample(self, with_procs: bool, with_temp: bool) -> None:
        cpu = psutil.cpu_percent(None)
        vm = psutil.virtual_memory()
        gpu = self.gpu.read() if self.gpu else None
        self.cpu_hist.append(round(cpu, 1))
        self.ram_hist.append(round(vm.percent, 1))
        self.gpu_hist.append(gpu["util"] if gpu else 0)
        self.latest.update({
            "cpu": round(cpu, 1), "ram": round(vm.percent, 1),
            "ram_used": round(vm.used / 2**30, 1), "ram_total": round(vm.total / 2**30, 1),
            "gpu": gpu,
        })
        if with_temp and self.cpu_temp_available:
            self.latest["cpu_temp"] = read_cpu_temp()
        if with_procs:
            self.latest["top"] = top_processes(self._procs)
        self.push()

    def quick_stats(self) -> dict:
        """A single reading (used by the AI assistant)."""
        vm = psutil.virtual_memory()
        gpu = (self.gpu or Gpu()).read()
        bat = psutil.sensors_battery()
        return {"cpu_percent": psutil.cpu_percent(interval=0.3), "ram_percent": vm.percent,
                "gpu": gpu, "battery": {"percent": bat.percent, "plugged": bat.power_plugged} if bat else None}

    def snapshot(self) -> dict:
        return {**self.latest, "cpu_hist": list(self.cpu_hist), "ram_hist": list(self.ram_hist),
                "gpu_hist": list(self.gpu_hist), "cpu_temp_available": self.cpu_temp_available,
                "sampling": self._sampling}
