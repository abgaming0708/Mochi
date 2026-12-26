"""
quick.py - Quick controls: screen brightness, Wi-Fi/Bluetooth radios, Windows
dark/light mode, system volume + mute, and Mochi's do-not-disturb.

Nothing here polls: state is read when the Tools tab asks (refresh), and the
radios push their own "state changed" events. Every control fails on its own
(e.g. no brightness control on an external monitor) and the card shows
"not available" for just that control.
"""

from __future__ import annotations

import asyncio
import ctypes
import threading
import winreg
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from .logger import get_logger
from .modules import FeatureModule

log = get_logger("quick")

PERSONALIZE = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"


# ----------------------------------------------------------------- dark mode
def get_windows_dark() -> bool:
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, PERSONALIZE) as k:
        return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0


def set_windows_dark(dark: bool) -> None:
    value = 0 if dark else 1
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, PERSONALIZE, 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, "AppsUseLightTheme", 0, winreg.REG_DWORD, value)
        winreg.SetValueEx(k, "SystemUsesLightTheme", 0, winreg.REG_DWORD, value)
    # tell running apps (taskbar, Explorer...) to re-read the theme
    HWND_BROADCAST, WM_SETTINGCHANGE, SMTO_ABORTIFHUNG = 0xFFFF, 0x001A, 0x0002
    result = ctypes.c_ulong()
    ctypes.windll.user32.SendMessageTimeoutW(HWND_BROADCAST, WM_SETTINGCHANGE, 0, "ImmersiveColorSet",
                                             SMTO_ABORTIFHUNG, 2000, ctypes.byref(result))


# ------------------------------------------------------------ system volume
def _com_init():
    import comtypes

    comtypes.CoInitialize()


class QuickControlsModule(FeatureModule):
    name = "quick"
    title = "Quick controls"
    description = "Brightness, Wi-Fi, Bluetooth, dark mode, volume"

    def on_start(self) -> None:
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="quick", initializer=_com_init)
        self._loop = asyncio.new_event_loop()
        self._radios: dict[str, Any] = {}
        self._tokens: list = []
        self._state: dict[str, Any] = {}
        threading.Thread(target=self._loop.run_forever, name="quick-radios", daemon=True).start()
        self.spawn(self.refresh, "quick-first-read")

    def on_stop(self) -> None:
        for radio, token in self._tokens:
            try:
                radio.remove_state_changed(token)
            except Exception:
                pass
        self._tokens = []
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._pool.shutdown(wait=False, cancel_futures=True)

    def _run(self, fn, *args, timeout: float = 4):
        return self._pool.submit(fn, *args).result(timeout=timeout)

    def _await(self, coro, timeout: float = 5):
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout=timeout)

    @property
    def actions(self):
        return {"refresh": self.refresh, "set_brightness": self.set_brightness, "set_radio": self.set_radio,
                "set_dark": self.set_dark, "set_volume": self.set_volume, "set_mute": self.set_mute,
                "set_dnd": self.set_dnd}

    # ------------------------------------------------------------- reading
    def refresh(self) -> dict:
        st: dict[str, Any] = {}
        try:
            import screen_brightness_control as sbc

            st["brightness"] = int(self._run(lambda: sbc.get_brightness(display=0)[0], timeout=6))
        except Exception as e:
            log.info("brightness unavailable: %s", e)
            st["brightness"] = None
        try:
            ev = self._run(lambda: self._endpoint())
            st["volume"] = round(ev[0] * 100)
            st["mute"] = bool(ev[1])
        except Exception as e:
            log.info("system volume unavailable: %s", e)
            st["volume"], st["mute"] = None, None
        try:
            st["dark"] = get_windows_dark()
        except OSError:
            st["dark"] = None
        try:
            st["radios"] = self._await(self._read_radios())
        except Exception as e:
            log.info("radios unavailable: %s", e)
            st["radios"] = {}
        self._state = st
        self.push()
        return st

    @staticmethod
    def _endpoint():
        from pycaw.pycaw import AudioUtilities

        ev = AudioUtilities.GetSpeakers().EndpointVolume
        return ev.GetMasterVolumeLevelScalar(), ev.GetMute()

    async def _read_radios(self) -> dict:
        from winrt.windows.devices.radios import Radio, RadioKind, RadioState

        if not self._radios:
            await Radio.request_access_async()
            for r in await Radio.get_radios_async():
                kind = {RadioKind.WI_FI: "wifi", RadioKind.BLUETOOTH: "bluetooth"}.get(r.kind)
                if kind and kind not in self._radios:
                    self._radios[kind] = r
                    self._tokens.append((r, r.add_state_changed(lambda *_: self.spawn(self.refresh, "quick-radio-evt"))))
        return {k: r.state == RadioState.ON for k, r in self._radios.items()}

    # ------------------------------------------------------------- writing
    def set_brightness(self, value: int) -> None:
        import screen_brightness_control as sbc

        value = max(0, min(100, int(value)))
        self._run(lambda: sbc.set_brightness(value, display=0), timeout=6)
        self._state["brightness"] = value

    def set_radio(self, kind: str, on: bool) -> dict:
        from winrt.windows.devices.radios import RadioAccessStatus, RadioState

        radio = self._radios.get(kind)
        if radio is None:
            raise ValueError(f"No {kind} radio found on this PC")
        result = self._await(radio.set_state_async(RadioState.ON if on else RadioState.OFF))
        if result != RadioAccessStatus.ALLOWED:
            raise PermissionError("Windows didn't allow changing that radio (check Settings → Privacy → Radios)")
        return self.refresh()

    def set_dark(self, dark: bool) -> None:
        set_windows_dark(bool(dark))
        self._state["dark"] = bool(dark)
        self.push()

    def set_volume(self, value: int) -> None:
        def go():
            from pycaw.pycaw import AudioUtilities

            AudioUtilities.GetSpeakers().EndpointVolume.SetMasterVolumeLevelScalar(max(0, min(100, int(value))) / 100, None)
        self._run(go)
        self._state["volume"] = int(value)

    def set_mute(self, mute: bool) -> None:
        def go():
            from pycaw.pycaw import AudioUtilities

            AudioUtilities.GetSpeakers().EndpointVolume.SetMute(1 if mute else 0, None)
        self._run(go)
        self._state["mute"] = bool(mute)
        self.push()

    def set_dnd(self, on: bool) -> None:
        self.app.settings.update({"dnd": bool(on)})
        self.app.bridge.emit("settings", self.app.public_settings())
        self.push()

    def snapshot(self) -> dict:
        return {**self._state, "dnd": bool(self.app.settings.get("dnd"))}
