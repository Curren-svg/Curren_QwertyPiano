@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Starting MIDI -^> QWERTY player...
python midi_qwerty.py --open
pause
