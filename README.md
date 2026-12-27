# Curren_QwertyPiano

Drop in a MIDI, and it plays itself.

A lightweight WebUI that turns MIDI files into QWERTY keystrokes and plays them on a game piano (e.g., Roblox).

## Features

- Full 88 keys: C2–C7 (that's the 61-key range — entirely deepseek's fault)
- Tempo, transpose, track select, velocity filter
- Drag & drop MIDI, live key highlighting
- Hotkeys: F8 start / F9 stop
(To be honest, the hotkeys are the only part that's actually useful.)

## Check environment

`check_env.bat` verifies that Python is on PATH and that `mido` is installed:

```bat
check_env.bat           :: interactive, offers to install mido if missing
check_env.bat /fix      :: install mido automatically
check_env.bat /nopause  :: exit without waiting for a key
```

Exit code `0` = ready, `1` = something is missing. `check_env.bat` and `check_env.ps1` must stay in the same folder.

## Run

Double-click `start.bat`, or run this in Python:

```bat
python midi_qwerty.py --open
```

Then open <http://127.0.0.1:8765/>.
(It opens automatically anyway — deepseek ate the context again.)

## Usage

1. Drop a `.mid` file into the page
2. Pick layout, track, speed and transpose (you probably don't need to touch any of it)
3. Click Start and focus the game during the countdown, or just use F8 / F9 from any window

Windows only. Keys are sent with `SendInput`.
