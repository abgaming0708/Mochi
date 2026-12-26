# Mochi 🍡 — a cute desktop companion for Windows 11

Made by **Abdullah**

![Home: Mochi under the evening sky](docs/home.jpg)

## Get Mochi

### [⬇ Download Mochi for Windows 11](https://github.com/abgaming0708/Mochi/releases/latest/download/Mochi-Setup.exe)

Open **Mochi-Setup.exe**, tick what you'd like, press **Install**. That's all: no Python, no admin rights.

- Windows may say *"Windows protected your PC"*, because Mochi is new and not signed. Click **More info**, then
  **Run anyway**. (On a PC with Smart App Control switched on, Windows doesn't offer that button for unsigned apps.)
- **Talk to Mochi** needs a speech model, 486 MB more, downloaded during the setup. Leave it out if you're in a hurry:
  run the setup again later to add it.
- To update, run the newest setup; your settings stay. To remove Mochi: Windows Settings → Apps → Installed apps.

## What it does

Mochi lives in your tray and as a Dynamic Island at the top of your screen. It has six tabs:
- **Home**: clock, the weather and prayer times where you are, your next class, deadlines and to-dos.
- **Music**: a spinning vinyl for whatever's playing (Spotify, YouTube...), with synced lyrics.
- **Focus**: timers, alarms, a sleep timer, pomodoro, site blocking, student mode and focus stats.
- **Tools**: quick toggles, battery, screenshots, clipboard history, a launcher, a downloads sorter and a system monitor.
- **Cyber**: live connections, devices on your Wi-Fi, a password generator, a file hash checker and USB alerts.
- **AI**: a private local assistant (Ollama) that can control Mochi, plus notes and to-dos.

The whole window is one little world: a landscape under the real sky, where every page is a place and Mochi, a 3D
jelly you can stroke, poke and stretch, hops along with you. He dances when music plays, naps when it's paused, and
cheers when you finish things.

It's built with Python (backend) and HTML/CSS/vanilla JS (UI) in a native window (pywebview). There's no web
server and no cloud service (Google Gemini is optional and off by default). Fonts and icons are bundled.

---

| The Stage | Music |
|---|---|
| ![Mochi performs on your record](docs/stage.jpg) | ![The record with its glow and the lyrics](docs/music.jpg) |
| **Pomodoro: the moon fills as you focus** | **The Island** |
| ![The Pomodoro moon over the lake](docs/pomodoro.jpg) | ![The island: music, listening, thinking, answering](docs/island.jpg) |

<sub>The song, artist, cover and lyrics in the pictures are made up.</sub>

---

## 1. Build it yourself

Only for people who want to change Mochi; everyone else just [downloads it](#get-mochi).
You need Windows 11 and Python 3.12. Then, in PowerShell, in this folder:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe scripts\get_speech_model.py     # once: 486 MB, for Talk to Mochi
.\.venv\Scripts\python.exe mochi.py                    # run (watchdog + app)
.\.venv\Scripts\python.exe mochi.py --no-watchdog      # run without the watchdog (debugging)
```

Build the app and install it for your user (no admin needed):

```powershell
.\.venv\Scripts\pyinstaller.exe mochi.spec --noconfirm --clean
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

- The build is **`dist\Mochi\Mochi.exe`** (a `--onedir` build). `install.ps1` copies it to
  `%LOCALAPPDATA%\Programs\Mochi`, adds Start menu and Desktop shortcuts, and starts it.
- On first run Mochi registers itself to start at sign-in, pointing at the installed exe. Turn this off in Settings.
- Re-run `install.ps1` after every rebuild. `uninstall.ps1` removes Mochi (add `-RemoveData` to also delete
  your data).

**Mochi-Setup.exe** is made by GitHub, not by hand: a version tag (`git tag v1.0.1`, `git push origin v1.0.1`) starts
`.github/workflows/installer.yml`. It runs the tests, builds Mochi, packs it with Inno Setup (`installer/mochi.iss`),
tries the result like a new user (`installer/check_setup.ps1`: install, start, talk, update, remove) and only then puts it
on the Releases page.

## 2. Tests

```powershell
.\.venv\Scripts\python.exe -m pytest -q                       # 409 tests: hardware, network, Ollama and admin parts are faked
.\.venv\Scripts\python.exe scripts\stress_test.py -n 400      # real windows: 400 rounds of play/skip/island, checks errors + memory
.\.venv\Scripts\python.exe scripts\soak_test.py --minutes 30  # every module on for 30 min: CPU + memory per phase
.\.venv\Scripts\python.exe -m bandit -q -r backend -lll       # security linter
```

---

## 3. Hotkeys

| Keys | What it does |
|---|---|
| **Ctrl+Alt+Space** | Play / pause |
| **Ctrl+Alt+→ / ←** | Next / previous song |
| **Ctrl+Alt+M** | Island on / off (Ctrl+Alt+I if another app already uses Ctrl+Alt+M) |
| **Ctrl+Alt+S** | Screenshot: drag a region, Enter = full screen, Esc = cancel |
| **Ctrl+Alt+V** | Clipboard history (Enter pastes into the app you were in, Shift+Enter only copies) |
| **Alt+Space** | Launcher: apps, recent files, commands, calculator, unit conversion |
| **Ctrl+Alt+A** | Quick-ask the AI |
| **Ctrl+Alt+T** (tap or hold) | Talk to Mochi (Ctrl+Alt+J if another app already uses Ctrl+Alt+T) |
| **F11 / Esc** | Fullscreen on / off (main window) |
| On the Stage: **Space**, **← / →**, **Esc** | Play / pause, 10 seconds back / on, leave the Stage |

If another app already owns a combination, Mochi skips it and Settings shows a warning. Change hotkeys in `%APPDATA%\Mochi\settings.json` → `"hotkeys"`
(quit Mochi first).

Launcher commands: `timer 10` · `timer 90s` · `pomodoro` · `sleep 30` · `sleep song` · `focus 45` · `next` ·
`previous` · `pause` · `stopwatch` · `screenshot` · `clipboard` · `dark` / `light` · `home`/`music`/`focus`/`tools`/`cyber`/`ai`/`settings` ·
`ask <question>` · maths like `12*(3+4)^2` · conversions like `5 km to mi`, `100 f to c`, `2 kg in lb`, `1 gb in mb`.

---

## 4. What each tab does

### The world behind the pages
- One landscape for all pages: hills at home, a lake with a big moon for the Pomodoro, a city for Cyber.
- The sky follows the real sunrise and Maghrib, and the weather. The Pomodoro moon fills up while you focus. More lit
  windows in the city = more open connections.
- Nothing is drawn while nobody is there or the window is hidden. Windows' "animation effects" off = everything stands still.
- Drawn by the graphics card (WebGL2). Without one, Mochi falls back to a plain background and the flat Mochi.

### Home
- Clock and greeting.
- Weather (Open-Meteo).
- Prayer times with a countdown (Aladhan). The calculation method follows your place; you can fix it, and the Asr school, in settings.json.
- On the first start Mochi asks what to call you (your Windows account's first name is filled in) and where you are. **Use my location**
  asks Windows; **Type a city** works without it. Until Mochi knows, it shows no prayer times or weather at all. Change both in Settings.
- Now-playing card.
- **Today** card: your next class ("Next: Physics in 20 min"), the most urgent deadlines and open to-dos.

### Music
- A vinyl that spins with the music. A tonearm swings on and off, and the disc slides on track changes.
- The glow and accent colour match the album art.
- Seek bar and per-app volume.
- Synced lyrics from LRCLIB (click a line to jump there).
- Maximise or fullscreen layout.
- **The Stage**: press "Stage" under the record (or double-click the record). Your record becomes the stage, Mochi performs on it
  in the song's colours, an audience of mochis waves light sticks, and the lyrics light up word by word (the words' timing is
  estimated: LRCLIB only knows when each line starts). Move the mouse for the controls.

- **Play opens the player for you**: if nothing is open, play (button, hotkey, tray, island, AI) starts Spotify and
  continues your last song. The Spotify / YouTube buttons pick one directly and pause the other.
- YouTube uses the installed YouTube Music app, or else your browser. It plays your "My Supermix", or your own link.
- Settings → Music: which one play opens, your YouTube link, and whether its window is minimised.
- No Spotify or YouTube web API: `backend/player.py` opens the app and presses play in Windows' media controls.

### Focus
- **Timers**:
  - Presets of 5/10/25/45 min plus custom ones, several at once, shown on the island.
  - Stopwatch with laps.
  - Alarms with repeat days that either chime or resume your music.
  - Sleep timer (15/30/45/60 min or end of song): fades the music over the last 2 minutes, pauses, then puts
    the volume back.
  - Everything is saved and survives restarts.
- **Pomodoro**: lengths are adjustable (default 25/5/15, a long break every 4 rounds). Music drops to 30% on
  breaks and comes back up for focus. The moon over the lake fills up while you focus.
- **Focus mode**: blocks a list of sites through the hosts file for the session. Windows asks for admin permission
  when blocking starts and ends. If you say no, the session still runs without blocking.
- **Student**: weekly timetable (toast 10 min before each class) and deadlines with colour-coded urgency (toasts
  1 day and 2 hours before).
- **Stats**: focus-hours heatmap for 20 weeks, current streak, weekly and daily totals.

### Tools
- **Quick**: Wi-Fi, Bluetooth, Windows dark mode, Mochi's do-not-disturb, mute, brightness, system volume.
- **Monitor**: CPU, RAM and RTX GPU (NVML) graphs, temperatures, top 5 processes by CPU and by RAM. It only
  measures while you're looking at it.
- **Clipboard**: last 50 text and image items, with search, pin, delete, clear all, and pause.
- **Screenshots**: saved to `Pictures\Mochi`, copied to the clipboard, with a toast showing a thumbnail.
- **Downloads sorter**: off by default. Preview first, then turn it on. Sorts finished downloads into
  Images/Videos/Music/Documents/Archives/Installers/Code/Other, never overwrites, and keeps an undo for the last 20 moves.
- **Launcher**: indexes Start-menu apps, Store apps and recent files.
- The sidebar shows battery level, with reminders at 20% ("plug in") and 90% while charging ("unplug").

### Cyber
- **Connections**: live per-app connections with server names, new ones highlighted, and a filter.
- **Devices**: devices on your own network with vendor names (offline IEEE list), nicknames, and an alert when
  a new device joins.
- **Passwords**: passwords or passphrases made with Python's `secrets`, with a strength meter. Copying keeps
  them out of clipboard history and clears them from the clipboard after 30 seconds.
- **Hashes**: drop a file (or click) to get MD5, SHA-1 and SHA-256 with a progress bar, then paste an expected
  hash to see ✅ or ❌.
- **USB**: a toast when a USB drive is plugged in or removed, plus a log.

### AI
- A local assistant using **Ollama** (`127.0.0.1:11434` only).
- Shows setup steps if Ollama is missing or stopped, and a model picker with recommendations for a 6 GB GPU
  (one-click download).
- Streaming answers rendered as markdown, with chat history saved.
- It can control Mochi: music, volume, timers, pomodoro, sleep timer, deadlines, notes, to-dos, next class,
  system stats. Each action shows as a chip.
- It **asks you first** before deleting anything or changing system settings.
- **Notes** (markdown with a live preview) and **To-do** (due dates; shown on Home).

### Gemini (optional)
Off until you add your own key: Settings → Gemini → Google AI Studio (18+) → copy the key → **Paste and turn on**.
- It then handles **everything you say** with Ctrl+Alt+T, and typed requests that aren't everyday commands. It stays on
  until you turn it off.
- Several things at once work: "Pause the music, start a pomodoro and add a to-do to call Ali".
- "Search YouTube for Rehna Tu and play it" / "Play Shape of You" finds the song and plays it in YouTube Music (this also works
  without Gemini if you say "on YouTube"). It can't pick a specific song on Spotify.
- New actions: open an installed app, open a Google / YouTube search, set an alarm, louder / quieter. It can only use
  Mochi's own actions; it can't tap around inside other apps.
- Too slow or the free limit is used up? Mochi asks the other Gemini model. No luck, or no internet? This PC takes over: everyday commands, then Ollama.
- The code: `backend/gemini.py` (talking to Google) and `backend/ai.py` (what it may do).

### Talk to Mochi
Tap **Ctrl+Alt+T** and speak: it stops when you stop, or when you tap again. Or hold the keys while you speak. (Or right-click
the island → Talk to Mochi.)
Mochi shows what it heard, does it, and answers out loud. English only. Things to say:
- "Play music" · "Open Spotify" · "Play YouTube Music" · "Pause" · "Next song" · "What song is this?" · "Volume 40 percent" · "Turn it down"
- "Set a 25 minute timer for tea" · "How long is left?" · "Cancel the timer" · "Sleep timer for half an hour" · "Start a pomodoro"
- "What's my next class?" · "Any deadlines?" · "Add buy milk to my to-do list" · "Take a note, ..." · "What time is it?" · "Open settings"
- Anything else goes to the AI assistant on this PC (needs Ollama), or to Gemini if you turned it on. It asks Yes / No before changing something important.

Press the keys again, or click the island, to interrupt. Settings → Talk to Mochi: read aloud on/off and which voice.
The code: `backend/voice.py` (the conversation) and `backend/voice_intents.py` (understanding a sentence).

### The Island
A black capsule at the top centre of the screen. It shows what's going on and lets clicks through everywhere else.
- **Music**: a tiny spinning record and a waveform. Hover (0.4 s) or click for the full player.
- **Timers, pomodoro, sleep timer, stopwatch**: shown on the island, or in a bubble that splits off while music plays.
- **Talking to Mochi**: same island. The little record keeps its place next to him, and the edge glows with your voice.
- **Alerts**: song changes, timers, alarms, battery and charger, USB, classes, deadlines, new Wi-Fi devices. One at a
  time, 3 seconds each; an alarm stays until you click it. While the island is hidden you get normal Windows toasts.
- **Mouse**: wheel = volume, right-click = menu, album art = open the Music page, drag sideways to move it
  (near the middle it snaps back to the centre).
- It hides while something is fullscreen on its monitor, and fades out after 5 idle seconds.
- Settings → Island: on/off, monitor, fade, bubble, speed, which alerts, position reset.
- The code: `backend/island.py` decides *what* to show, `frontend/js/island.js` + `spring.js` draw it.

### Settings
- **Move with the music**: a glow in the album cover's colours, behind the record, follows the sound your PC plays (measured on the spot, never recorded or sent).
- Name, theme, launch at startup, startup mode (island or tray).
- Mascot on/off and bedtime nudges.
- Online lyrics on/off.
- Background Wi-Fi device watch.
- Do-not-disturb.
- Hotkey warnings.
- **Features**: an on/off switch for every module. Switched-off modules are stopped completely and use no CPU.
- Health status of each module.
- Open logs folder and Quit.

---

## 5. Privacy & security

**Microphone:** on only while you hold the hotkey, or after a tap (or clicking Talk) until you stop speaking: at most 20 seconds, 5 if you say nothing. The sound is turned into
text on this PC and thrown away: never saved, never sent. The text of everyday commands isn't stored or logged either;
questions for the AI are kept in the "Quick ask" chat, like typed ones.

**What leaves your PC:**
- Your place: Windows' location service finds it (Windows may use Microsoft's service for that), only after you said yes, and again every
  few hours while the window is open. Mochi keeps it rounded to about 1 km, never writes it to the log, and uses it for the next two only.
  A city you type is looked up at geocoding-api.open-meteo.com instead.
- Weather: open-meteo.com, with that rough position.
- Prayer times: aladhan.com, with that rough position.
- Lyrics: lrclib.net, with the song title and artist. You can switch this off.
- Server-name lookups for the connections table go to your DNS server. You can switch this off.
- Playing a song by name: the search words go to youtube.com, like searching there in a browser.
- Model downloads go to Ollama only when you click "Get".
- Gemini, **only if you turned it on**: the text of what you say, typed requests that aren't everyday commands, the last few
  requests Gemini answered, and what Mochi's actions reported back (e.g. the song title). On Google's free plan this can be
  used to improve their products and read by reviewers. **Never sent:** your voice, older chats with the local AI, the name you
  gave Mochi. Your classes, deadlines and to-do list are only shared if you allow it in Settings (new ones you dictate
  are part of what you say). Text that looks like a password or card number is held back, but this can't catch everything.
- The Gemini key is in Windows Credential Manager ("Mochi/Gemini"), never in a file or log, and only sent to Google.

Everything else stays local, including clipboard history, chats, notes, screenshots and stats.

**Security design**:

- **No listening ports.** Pages load from disk (`file://`), and pushes travel over WebView2's message channel.
- **Locked-down pages.**
  - Mochi's windows never navigate anywhere: links open in your normal browser, and `window.open`, form posts
    and file drops are blocked.
  - Python also refuses every API call if a Mochi window is ever showing something other than Mochi's own pages.
  - All data (song titles, lyrics, hostnames, USB labels, clipboard, AI answers) is shown as text or escaped
    markdown, never as raw HTML.
- **A whitelisted API.** The page can only call module actions on an explicit list. The launcher opens items by
  index id, never by a path the page sends.
- **Admin rights only for focus mode**, and only through a UAC prompt each time.
  - The helper accepts nothing but validated domain names.
  - It only edits between Mochi's markers and backs up the original hosts file once.
  - Writes are atomic.
  - Leftover blocks are removed on the next start (crash or power cut). Your other hosts entries are never
    touched (tested byte-for-byte).
- **AI safety.**
  - It only talks to localhost and can only use the listed tools, with checked arguments.
  - Anything destructive or system-changing needs your "Yes".
  - At most 5 tool rounds per message.
  - Note contents aren't written to logs.
- **Network scanning.**
  - Only your own private subnet (at most 1024 addresses), one ping per address, no port scans.
  - Background scans only on networks you approved by scanning them yourself once ("Is this your own network?").
    Campus or café Wi-Fi is never scanned in the background.
- **Passwords** are never stored or logged.
- **Scan results.** `bandit` reports no high-severity findings, and no installed package has a known
  vulnerability (OSV database, checked during development).

**Known limits:**
- The installed app lives in your user folder, like most per-user apps. Software already running as you could
  tamper with it, so only approve Mochi's UAC prompt when you just started a focus session.
- The exe isn't code-signed, so SmartScreen and UAC show "Unknown publisher".
- Clipboard history, chats and notes are stored unencrypted in your profile (`mochi.db`).

---

## 6. Where your data lives

`%APPDATA%\Mochi\`:
- `settings.json` holds settings. Writes are atomic, and a corrupted file is backed up and replaced with defaults.
- `mochi.db` (SQLite, WAL) holds timers, alarms, focus log, classes, deadlines, clipboard history, download moves,
  devices, USB log, chats, notes and to-dos. Schema migrations keep data across updates, and a damaged database
  is moved aside and recreated.
- `logs\` holds `mochi.log` (5 × 1 MB) and `watchdog.log`.
- `cache\` holds weather, prayer, lyrics and the launcher index.
- `clipboard\` holds images from clipboard history.

Screenshots go to `Pictures\Mochi`.

Settings you might edit by hand (quit Mochi first):
- `prayer`: `method` is `"auto"` (the authority nearest to you) or an [Aladhan method number](https://api.aladhan.com/v1/methods),
  `school` is `1` for Hanafi Asr (later) or `0` for the standard one
- `hotkeys`
- `pomodoro`
- `focus.sites`
- `battery_low` / `battery_high`

---

## 7. Troubleshooting

| Problem | Fix |
|---|---|
| "I can't use the microphone" | Windows Settings → Privacy & security → Microphone → let desktop apps use it. |
| "There isn't enough free memory for this AI model" | Close some apps, or pick a smaller model (`qwen3:4b`) in the AI tab. |
| Gemini says the key wasn't accepted | A new key can need a minute. Otherwise make a new one in Google AI Studio (Settings → Gemini). |
| "Gemini's free limit is used up" | Wait (the daily limit resets at midnight Pacific time) or pick the other model in Settings. |
| "I couldn't find you" | Windows Settings → Privacy & security → Location → turn on Location services and "Let desktop apps access your location". Or type your city. |
| A hotkey does nothing | Settings → Hotkeys shows whether another app owns it. Change it in settings.json. |
| No toasts | Turn off Do-not-disturb (Settings / Tools → Quick) and Windows Focus Assist. Mochi falls back to tray balloons. |
| AI says Ollama isn't running | Start Ollama (AI tab → "Start Ollama") or install it with `winget install Ollama.Ollama`. |
| AI is slow | The model is probably too big for your graphics card's memory. Click "Get" on `qwen3:4b` in the AI tab. |
| Focus mode doesn't block | You declined the UAC prompt, or the browser cached the site: close and reopen the tab. Chrome's "Secure DNS" still respects the hosts file. |
| Sites still blocked after a crash | Start Mochi: it removes leftover blocks. Or Focus → Focus mode → "Unblock now". |
| CPU temperature says unavailable | Windows only exposes it to admin apps. GPU temperature still works. |
| Brightness slider greyed out | External monitors often don't support software brightness. |
| Lyrics missing | Not every song is on LRCLIB. YouTube titles are cleaned up before the lookup. Check Settings → Fetch lyrics online. |
| Something broke | Settings → Open logs folder, then open `mochi.log`. Each module shows its own error on its card; the rest keeps working. |

---

## 8. Folder structure

```
mochi.py              entry: watchdog by default · --child = the app · --hosts-helper = elevated helper
mochi.spec            PyInstaller recipe          install.ps1 / uninstall.ps1
backend/
  app.py              windows, popup, hotkeys, wiring, crash isolation, API origin check
  api.py              what JavaScript may call (module_call → whitelisted actions only)
  bridge.py           Python → page pushes (WebView2 messages, per-window delta resync)
  modules.py          FeatureModule base + ModuleManager (on/off, threads, whitelists)
  features.py         the list of feature modules
  db.py               SQLite + migrations       notify.py   toasts + chime + DND
  media.py volume.py colors.py lyrics.py weather.py prayer.py net.py      (v1)
  place.py person.py                                                     where you are, and what Mochi calls you
  timers.py pomodoro.py focus.py hosts_helper.py student.py              (v2 Focus)
  quick.py battery.py screenshot.py clipboard.py winclip.py launcher.py downloads.py sysmon.py   (v3 Tools)
  netmon.py lan.py passwords.py hashes.py usb.py                         (v4 Cyber)
  ai.py notes.py                                                         (v5 AI)
  hotkeys.py power.py startup.py farewell.py tray.py watchdog.py winutil.py settings.py logger.py safety.py paths.py
frontend/
  index.html island.html popup.html capture.html
  js/  bridge ui icons vinyl music rhythm lyrics home place welcome sky settings focus student tools cyber ai md mascot popup ask calc spring ambient island main
       world world-shader (the landscape) · jelly jelly-shader (3D Mochi) · stage stage-shader (the concert)
  css/ base vinyl app features home focus tools cyber ai mascot ambient world stage welcome island popup
assets/  icon, chime, oui.json.gz (IEEE vendors), eff_large_wordlist.txt, LICENSES.txt
tests/   pytest suite (fake winrt / network / Ollama / hosts / clipboard / hardware)
installer/ mochi.iss check_setup.ps1 versions.txt release-notes.md world.png
scripts/ stress_test.py soak_test.py make_icon.py make_chime.py check_install.ps1
```

---

## 9. Licence

[MIT](LICENSE): use it, change it and share it, just keep the licence text. The bundled font, icons, word list and vendor list
have their own licences: see `assets/LICENSES.txt`, `frontend/fonts/OFL-Nunito.txt` and `frontend/js/LUCIDE-LICENSE.txt`.

Mochi isn't made by or connected to Spotify, YouTube, Google or Ollama.
