# mochi.spec - PyInstaller build recipe.  Build with:
#     pyinstaller mochi.spec --noconfirm --clean
# Output: dist\Mochi\Mochi.exe  (a folder build: --onedir starts faster and
# triggers far fewer antivirus false positives than --onefile).
#
# The focus-mode admin helper is NOT a separate file: it's Mochi.exe itself,
# started through UAC with `--hosts-helper ...` (see backend/hosts_helper.py).

import os

from PyInstaller.utils.hooks import collect_submodules

hidden = (
    collect_submodules("winrt")          # Media.Control, Storage.Streams, UI.Notifications, Devices.Radios...
    + collect_submodules("pycaw")
    + collect_submodules("backend")
    + collect_submodules("watchdog")     # downloads sorter (Windows observer backend)
    + collect_submodules("screen_brightness_control")
    + ["pystray._win32", "comtypes.stream", "comtypes.client", "clr", "pynvml", "wmi"]
)

a = Analysis(
    ["mochi.py"],
    pathex=["."],
    datas=[("frontend", "frontend"), ("assets", "assets")]
          # without it Mochi works too, only Talk to Mochi needs it (Mochi Setup downloads it instead)
          + ([("speech-model", "speech-model")] if os.path.isdir("speech-model") else []),
    hiddenimports=hidden,
    excludes=["tkinter", "pytest", "tests", "scripts", "bandit", "pip_audit",
              "onnxruntime"],       # faster-whisper's silence detector; voice.py has its own,
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,      # onedir
    name="Mochi",
    icon="assets/mochi.ico",
    console=False,              # no console window, ever
    upx=False,                  # UPX-packed exes are an antivirus magnet
)

coll = COLLECT(exe, a.binaries, a.datas, name="Mochi", upx=False)
