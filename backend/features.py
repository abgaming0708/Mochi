"""
features.py - the list of feature modules Mochi loads (in this order).
Adding a feature = write backend/<feature>.py with a FeatureModule subclass,
then add it here. It automatically gets an on/off switch in Settings → Modules.
"""

from .focus import FocusModule
from .pomodoro import PomodoroModule
from .student import StudentModule
from .timers import TimersModule
from .quick import QuickControlsModule
from .battery import BatteryModule
from .screenshot import ScreenshotModule
from .clipboard import ClipboardModule
from .launcher import LauncherModule
from .downloads import DownloadsModule
from .sysmon import SystemMonitorModule
from .netmon import NetworkMonitorModule
from .lan import LanModule
from .passwords import PasswordsModule
from .hashes import HashesModule
from .usb import UsbModule
from .notes import NotesModule
from .ai import AIModule
from .voice import VoiceModule

FEATURES = [
    TimersModule,
    PomodoroModule,
    FocusModule,
    StudentModule,
    # v3 - Tools
    QuickControlsModule,
    BatteryModule,
    ScreenshotModule,
    ClipboardModule,
    LauncherModule,
    DownloadsModule,
    SystemMonitorModule,
    # v4 - Cyber
    NetworkMonitorModule,
    LanModule,
    PasswordsModule,
    HashesModule,
    UsbModule,
    # v5 - AI
    NotesModule,
    AIModule,
    VoiceModule,        # uses all of the above
]
