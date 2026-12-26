"""
launcher.py - Alt+Space: a Spotlight-style search bar.

Python's only job is to build the INDEX (apps from the Start Menu, Store apps,
recent files) in the background and to OPEN an entry when asked. Searching,
fuzzy matching, the calculator, unit conversion and Mochi commands all run
in JavaScript inside the popup, so typing is instant (no round trips).

Security: the page can only ask to open an entry by its index id. It can't
pass a path or command line, so a bug in the page can't make Mochi run
arbitrary programs.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

from .logger import get_logger
from .modules import FeatureModule

log = get_logger("launcher")

REFRESH_EVERY = 15 * 60
LINK_TYPES = (".lnk", ".url", ".appref-ms")
SKIP_WORDS = ("uninstall", "readme", "help", "documentation", "license", "release notes", "website")


def start_menu_dirs() -> list[Path]:
    dirs = []
    for env in ("APPDATA", "PROGRAMDATA"):
        base = os.environ.get(env)
        if base:
            dirs.append(Path(base) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
    return dirs


def scan_shortcuts(dirs: list[Path]) -> list[dict]:
    seen, out = set(), []
    for d in dirs:
        if not d.exists():
            continue
        for p in d.rglob("*"):
            if p.suffix.lower() not in LINK_TYPES:
                continue
            name = p.stem
            if any(w in name.lower() for w in SKIP_WORDS) or name.lower() in seen:
                continue
            seen.add(name.lower())
            out.append({"name": name, "kind": "app", "target": str(p)})
    return out


def scan_recent(limit: int = 40) -> list[dict]:
    base = os.environ.get("APPDATA")
    if not base:
        return []
    d = Path(base) / "Microsoft" / "Windows" / "Recent"
    try:
        files = sorted((p for p in d.glob("*.lnk")), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return []
    return [{"name": p.stem, "kind": "recent", "target": str(p)} for p in files[:limit]]


def scan_store_apps(timeout: float = 20) -> list[dict]:
    """Store/UWP apps (Settings, Calculator, Spotify from the Store...) via Get-StartApps."""
    ps = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    try:
        out = subprocess.run([str(ps), "-NoProfile", "-NonInteractive", "-Command",
                              "Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress"],
                             capture_output=True, text=True, timeout=timeout, creationflags=0x08000000)
        rows = json.loads(out.stdout or "[]")
        rows = rows if isinstance(rows, list) else [rows]
        return [{"name": r["Name"], "kind": "store", "target": r["AppID"]} for r in rows
                if r.get("Name") and r.get("AppID") and "!" in r["AppID"]]
    except Exception as e:
        log.info("Store apps unavailable: %s", e)
        return []


class LauncherModule(FeatureModule):
    name = "launcher"
    title = "Launcher"
    description = "Alt+Space: search apps, recent files, Mochi commands, maths"

    def on_start(self) -> None:
        self.entries: list[dict] = self.db.kv_get("launcher_index", [])
        self._indexed_at = 0.0
        self.spawn(self._loop, "launcher-index")

    @property
    def actions(self):
        return {"open": self.open, "reindex": self.reindex}

    def _loop(self) -> None:
        while not self.stopping.is_set():
            try:
                self.reindex()
            except Exception:
                log.exception("indexing failed")
            self.stopping.wait(REFRESH_EVERY)

    def reindex(self) -> int:
        apps = scan_shortcuts(start_menu_dirs())
        names = {a["name"].lower() for a in apps}
        store = [s for s in scan_store_apps() if s["name"].lower() not in names]
        entries = apps + store + scan_recent()
        for i, e in enumerate(entries):
            e["id"] = i
        self.entries = entries
        self._indexed_at = time.time()
        self.db.kv_set("launcher_index", entries)
        self.push()
        return len(entries)

    def open(self, id: int) -> None:
        """Open an indexed entry - by id only (the page never sends paths)."""
        id = int(id)
        entry = next((e for e in self.entries if e["id"] == id), None)
        if entry is None:
            raise ValueError("That item isn't in the launcher index any more")
        if entry["kind"] == "store":
            explorer = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "explorer.exe"
            subprocess.Popen([str(explorer), f"shell:AppsFolder\\{entry['target']}"], close_fds=True)
        else:
            os.startfile(entry["target"])  # noqa: S606 - a shortcut from the Start Menu / Recent folder
        log.info("Launcher opened %s (%s)", entry["name"], entry["kind"])

    def snapshot(self) -> dict:
        # names + kinds only; targets stay in Python
        return {"entries": [{"id": e["id"], "name": e["name"], "kind": e["kind"]} for e in self.entries]}
