#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MIDI -> QWERTY 演奏器（WebUI 版）

把 MIDI 文件按时间轴转换成键盘按键，发送给当前获得焦点的窗口，
可用于网页钢琴（Virtual Piano 等）、游戏内钢琴、BongoCat 等。

运行:
    python midi_qwerty.py --open

依赖:
    python -m pip install mido
"""

from __future__ import annotations

import argparse
import bisect
import ctypes
import json
import os
import sys
import threading
import time
import uuid
import webbrowser
from collections import Counter
from ctypes import wintypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from urllib.parse import parse_qs, urlparse

try:
    import mido
except ImportError:  # pragma: no cover
    print("缺少依赖 mido，请先运行: python -m pip install mido")
    raise SystemExit(1)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
BACKGROUND_PATH = os.path.join(BASE_DIR, "background.jpg")


# ---------------------------------------------------------------------------
# 键盘布局预设
# 每个预设由若干 "行" 组成: (起始 MIDI 音高, 该行按键字符串)，音高按半音递增。
# 后面的行会覆盖前面的行（用于处理不同八度之间的重复按键）。
# ---------------------------------------------------------------------------
WHITE_KEYS = "1234567890qwertyuiopasdfghjklzxcvbnm"
WHITE_STEPS = (0, 2, 4, 5, 7, 9, 11)

# 黑键标签 = Shift + 左侧白键标签（与截图中的 61 键布局一致）
_SHIFT_CHARS = {
    "1": "!", "2": "@", "3": "#", "4": "$", "5": "%",
    "6": "^", "7": "&", "8": "*", "9": "(", "0": ")",
}
_SHIFT_CHARS.update({c: c.upper() for c in "abcdefghijklmnopqrstuvwxyz"})
_SHIFT_CHARS.update({
    "-": "_", "=": "+", "[": "{", "]": "}", "\\": "|",
    ";": ":", "'": '"', ",": "<", ".": ">", "/": "?", "`": "~",
})
_BASE_FROM_SHIFT = {v: k for k, v in _SHIFT_CHARS.items()}

PRESETS = {
    "piano61": {
        "name": "61 键钢琴（C2–C7，Shift 黑键）",
        "kind": "piano",
        "start": 36,
        "octaves": 5,
        "white_keys": WHITE_KEYS,
        "hint": "白键：1–0 / QWERTY / ASDF / ZXCVBNM；黑键：Shift + 左侧白键（例如 ! = Shift+1）",
    },
    "piano88": {
        "name": "88 键钢琴（A0–C8，Ctrl 外区 + Shift 黑键）",
        "kind": "piano88",
        "hint": "中间 C2–C7：白键普通键、黑键 Shift；低音区 A0–B1 与高音区 C#7–C8：Ctrl + 带下划线的键（如 Ctrl+1=A0，Ctrl+u=D7）",
    },
    "virtualpiano": {
        "name": "Virtual Piano（C4–E6，两排键）",
        "kind": "rows",
        "rows": [
            (72, "q2w3er5t6y7ui9o0p"),
            (60, "zsxdcvgbhnjm,l.;/"),
        ],
    },
    "chroma36": {
        "name": "半音 36 键（C4–B6，字母数字）",
        "kind": "rows",
        "rows": [
            (60, "1234567890qwertyuiopasdfghjklzxcvbnm"),
        ],
    },
}

NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]

# 扫描码（set 1），发送给游戏 / 浏览器兼容性最好
_SCANCODES = {
    "q": 0x10, "w": 0x11, "e": 0x12, "r": 0x13, "t": 0x14, "y": 0x15,
    "u": 0x16, "i": 0x17, "o": 0x18, "p": 0x19,
    "a": 0x1E, "s": 0x1F, "d": 0x20, "f": 0x21, "g": 0x22, "h": 0x23,
    "j": 0x24, "k": 0x25, "l": 0x26,
    "z": 0x2C, "x": 0x2D, "c": 0x2E, "v": 0x2F, "b": 0x30, "n": 0x31, "m": 0x32,
    "1": 0x02, "2": 0x03, "3": 0x04, "4": 0x05, "5": 0x06,
    "6": 0x07, "7": 0x08, "8": 0x09, "9": 0x0A, "0": 0x0B,
    ";": 0x27, "'": 0x28, ",": 0x33, ".": 0x34, "/": 0x35,
    "[": 0x1A, "]": 0x1B, "\\": 0x2B, "-": 0x0C, "=": 0x0D, "`": 0x29,
    " ": 0x39,
}

_VK_CODES = {
    ";": 0xBA, "'": 0xDE, ",": 0xBC, ".": 0xBE, "/": 0xBF,
    "[": 0xDB, "]": 0xDD, "\\": 0xDC, "-": 0xBD, "=": 0xBB, "`": 0xC0,
    " ": 0x20,
}


def key_codes(ch: str):
    """返回 (虚拟键码, 扫描码)。"""
    if ch in _SCANCODES and ch not in _VK_CODES:
        if ch.isalpha():
            return ord(ch.upper()), _SCANCODES[ch]
        if ch.isdigit():
            return ord(ch), _SCANCODES[ch]
    if ch in _VK_CODES:
        return _VK_CODES[ch], _SCANCODES[ch]
    raise KeyError(f"不支持的按键: {ch!r}")


def piano_layout(preset: dict) -> dict:
    """生成 61 键钢琴的按键布局：白键 + 黑键（黑键为 Shift + 左侧白键）。"""
    whites = []
    for i, ch in enumerate(preset["white_keys"]):
        note = preset["start"] + (i // 7) * 12 + WHITE_STEPS[i % 7]
        whites.append({"note": note, "label": ch})
    blacks = []
    for octave in range(preset["octaves"]):
        base_note = preset["start"] + octave * 12
        for semitone, left_offset in ((1, 0), (3, 1), (6, 3), (8, 4), (10, 5)):
            left_index = octave * 7 + left_offset
            blacks.append({
                "note": base_note + semitone,
                "label": _SHIFT_CHARS[preset["white_keys"][left_index]],
                "after": left_index,
            })
    blacks.sort(key=lambda item: item["after"])
    return {"whites": whites, "blacks": blacks}


def is_white_note(note: int) -> bool:
    return note % 12 in (0, 2, 4, 5, 7, 9, 11)


def piano88_layout() -> dict:
    """88 键钢琴：A0–B1 与 C#7–C8 额外音区使用 Ctrl + 带下划线的标签。"""
    entries = []
    for i, ch in enumerate("1234567890qwert"):
        entries.append({"note": 21 + i, "label": ch, "ctrl": True})
    mid = piano_layout(PRESETS["piano61"])
    for item in mid["whites"] + mid["blacks"]:
        entries.append({"note": item["note"], "label": item["label"], "ctrl": False})
    for i, ch in enumerate("yuiopasdfghj"):
        entries.append({"note": 97 + i, "label": ch, "ctrl": True})
    entries.sort(key=lambda item: item["note"])
    whites = [e for e in entries if is_white_note(e["note"])]
    blacks = [e for e in entries if not is_white_note(e["note"])]
    white_notes = [w["note"] for w in whites]
    for black in blacks:
        black["after"] = bisect.bisect_right(white_notes, black["note"]) - 1
    return {"whites": whites, "blacks": blacks}


def preset_layout(preset_id: str):
    kind = PRESETS[preset_id].get("kind")
    if kind == "piano":
        return piano_layout(PRESETS[preset_id])
    if kind == "piano88":
        return piano88_layout()
    return None


def label_to_base(label: str):
    """标签字符 -> (基础按键, 是否需要按住 Shift)。"""
    if label in _BASE_FROM_SHIFT:
        return _BASE_FROM_SHIFT[label], True
    return label, False


def preset_map(preset_id: str) -> dict:
    """预设 -> {MIDI 音高: (按键标签, 是否需要按住 Ctrl)}"""
    layout = preset_layout(preset_id)
    if layout:
        return {
            item["note"]: (item["label"], bool(item.get("ctrl")))
            for item in layout["whites"] + layout["blacks"]
        }
    mapping = {}
    for start, keys in PRESETS[preset_id]["rows"]:
        for i, ch in enumerate(keys):
            mapping[start + i] = (ch, False)
    return mapping


# ---------------------------------------------------------------------------
# Windows SendInput 按键注入
# ---------------------------------------------------------------------------
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_SCANCODE = 0x0008
INPUT_KEYBOARD = 1


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG), ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


class Keyboard:
    """向当前前台窗口发送按键（默认扫描码模式）。"""

    def __init__(self, mode: str = "scan"):
        self.mode = mode
        self.lock = threading.Lock()
        self.fail_count = 0
        self.unavailable = ""
        if os.name != "nt":
            self.unavailable = "仅支持 Windows"
            return
        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._user32.SendInput.argtypes = (
            wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int,
        )
        self._user32.SendInput.restype = wintypes.UINT

    def _send(self, ch: str, up: bool) -> None:
        if self.unavailable:
            return
        try:
            vk, scan = key_codes(ch)
        except KeyError:
            return
        self._send_codes(vk, scan, up)

    def _send_codes(self, vk: int, scan: int, up: bool, modifier: bool = False) -> None:
        if self.unavailable:
            return
        flags = 0
        if self.mode == "scan" and not modifier:
            flags |= KEYEVENTF_SCANCODE
        if up:
            flags |= KEYEVENTF_KEYUP
        inp = INPUT(type=INPUT_KEYBOARD)
        inp.ki = KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=0)
        with self.lock:
            sent = self._user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
        if sent != 1:
            self.fail_count += 1

    def set_shift(self, down: bool) -> None:
        self._send_codes(0x10, 0x2A, not down, modifier=True)

    def set_ctrl(self, down: bool) -> None:
        self._send_codes(0x11, 0x1D, not down, modifier=True)

    def down(self, ch: str) -> None:
        self._send(ch, False)

    def up(self, ch: str) -> None:
        self._send(ch, True)


# ---------------------------------------------------------------------------
# MIDI 解析
# ---------------------------------------------------------------------------
def build_tempo_points(mf) -> list:
    """收集整个文件的变速信息，返回 [(tick, 秒, 每拍微秒)]，按 tick 升序。"""
    raw = []
    for track in mf.tracks:
        tick = 0
        for msg in track:
            tick += msg.time
            if msg.type == "set_tempo":
                raw.append((tick, msg.tempo))
    raw.sort()
    tpb = mf.ticks_per_beat or 480
    points = [(0, 0.0, 500000)]
    for tick, tempo in raw:
        p_tick, p_sec, p_tempo = points[-1]
        if tick < p_tick:
            continue
        sec = p_sec + (tick - p_tick) * p_tempo / 1e6 / tpb
        points.append((tick, sec, tempo))
    return points


def make_tick_to_sec(points, ticks_per_beat):
    ticks = [p[0] for p in points]

    def sec_at(tick: int) -> float:
        i = bisect.bisect_right(ticks, tick) - 1
        t0, s0, tempo = points[i]
        return s0 + (tick - t0) * tempo / 1e6 / ticks_per_beat

    return sec_at


def parse_midi(data: bytes, track_index=None, min_velocity: int = 1) -> dict:
    """解析 MIDI，返回选中轨道的音符列表与各轨道信息。"""
    mf = mido.MidiFile(file=BytesIO(data))
    tpb = mf.ticks_per_beat or 480
    sec_at = make_tick_to_sec(build_tempo_points(mf), tpb)

    tracks_notes = []
    tracks_info = []
    for idx, track in enumerate(mf.tracks):
        tick = 0
        opened = {}
        notes = []
        for msg in track:
            tick += msg.time
            if msg.is_meta:
                continue
            if getattr(msg, "channel", 9) == 9:  # 跳过鼓组通道
                continue
            if msg.type == "note_on" and msg.velocity > 0:
                opened.setdefault(msg.note, []).append((sec_at(tick), msg.velocity))
            elif msg.type == "note_off" or (msg.type == "note_on" and msg.velocity == 0):
                stack = opened.get(msg.note)
                if stack:
                    start, vel = stack.pop(0)
                    notes.append((start, sec_at(tick), msg.note, vel))
        end_sec = sec_at(tick)
        for note, stack in opened.items():
            for start, vel in stack:
                notes.append((start, end_sec, note, vel))
        notes.sort()
        tracks_notes.append(notes)
        tracks_info.append({
            "index": idx,
            "name": track.name or f"轨道 {idx + 1}",
            "notes": sum(1 for n in notes if n[3] >= min_velocity),
        })

    if track_index is not None and 0 <= int(track_index) < len(tracks_notes):
        selected = list(tracks_notes[int(track_index)])
    else:
        selected = [n for notes in tracks_notes for n in notes]

    selected = [n for n in selected if n[3] >= min_velocity]
    selected.sort()

    return {
        "notes": selected,
        "tracks": tracks_info,
        "duration": float(mf.length or 0.0),
        "range": (
            [min(n[2] for n in selected), max(n[2] for n in selected)]
            if selected else None
        ),
    }


def build_plan(notes, kmap: dict, transpose: int = 0, fold: bool = True,
               speed: float = 1.0):
    """把音符转换成按键计划 [(秒, 'down'/'up', 音高, 标签, Ctrl)]，并返回跳过的音符数。"""
    low, high = min(kmap), max(kmap)
    events = []
    skipped = 0
    speed = max(0.1, min(4.0, float(speed or 1.0)))

    for start, end, note, _vel in notes:
        target = note + transpose
        if target not in kmap:
            if not fold:
                skipped += 1
                continue
            folded = target
            while folded > high:
                folded -= 12
            while folded < low:
                folded += 12
            if folded not in kmap:
                skipped += 1
                continue
            target = folded
        label, ctrl = kmap[target]
        end = max(end, start + 0.04)  # 避免按键时间过短
        events.append((start / speed, 1, target, label, ctrl))   # 1 = 按下
        events.append((end / speed, 0, target, label, ctrl))     # 0 = 抬起，同一时刻先抬起

    events.sort(key=lambda e: (e[0], e[1]))

    ref = Counter()
    plan = []
    for t, kind, target, label, ctrl in events:
        base, need_shift = label_to_base(label)
        combo = (base, need_shift, ctrl)
        if kind == 0:
            if ref[combo] > 0:
                ref[combo] -= 1
                if ref[combo] == 0:
                    plan.append((t, "up", target, label, ctrl))
        else:
            if ref[combo] == 0:
                plan.append((t, "down", target, label, ctrl))
            ref[combo] += 1
    return plan, skipped


# ---------------------------------------------------------------------------
# 播放器
# ---------------------------------------------------------------------------
DEFAULT_OPTIONS = {
    "preset": "piano88",
    "track": None,
    "speed": 1.0,
    "transpose": 0,
    "delay": 3,
    "min_velocity": 1,
    "fold": True,
    "mode": "scan",
    "silent": False,
}


class Player:
    def __init__(self):
        self.lock = threading.RLock()
        self.raw = None
        self.name = ""
        self.session_id = ""
        self.duration = 0.0
        self.options = dict(DEFAULT_OPTIONS)
        self.kb_scan = Keyboard("scan")
        self.kb_vk = Keyboard("vk")
        self.kb = self.kb_scan
        self.stop_evt = threading.Event()
        self.thread = None
        self.playing = False
        self.countdown_until = 0.0
        self.started_at = 0.0
        self.elapsed = 0.0
        self.total = 0.0
        self.active = {}
        self.message = ""
        self.plan = []
        self.skipped = 0
        self.note_count = 0
        self.shift_down = False
        self.ctrl_down = False

    # --- 文件 ---
    def load(self, data: bytes, name: str) -> dict:
        self.stop()
        parsed = parse_midi(data, None, 1)
        with self.lock:
            self.raw = data
            self.name = name
            self.session_id = uuid.uuid4().hex
            self.duration = float(parsed["duration"])
            self.total = 0.0
            self.elapsed = 0.0
            self.plan = []
            self.skipped = 0
            self.note_count = 0
            self.message = ""
        lowest, highest = (parsed["range"] or [None, None])
        return {
            "id": self.session_id,
            "name": name,
            "duration": round(parsed["duration"], 3),
            "notes": len(parsed["notes"]),
            "tracks": parsed["tracks"],
            "range": parsed["range"],
            "range_text": (
                f"{NOTE_NAMES[lowest % 12]}{lowest // 12 - 1}"
                f" – {NOTE_NAMES[highest % 12]}{highest // 12 - 1}"
                if parsed["range"] else "无音符"
            ),
        }

    def set_options(self, opts: dict) -> dict:
        with self.lock:
            for k, v in (opts or {}).items():
                if k in self.options:
                    self.options[k] = v
        return dict(self.options)

    # --- 播放 ---
    def play(self, opts: dict | None = None) -> dict:
        if opts:
            self.set_options(opts)
        if not self.raw:
            raise ValueError("请先加载 MIDI 文件")

        with self.lock:
            options = dict(self.options)
        preset = options.get("preset")
        if preset not in PRESETS:
            preset = "piano88"
        kmap = preset_map(preset)

        track = options.get("track")
        if track in ("", "all", None):
            track = None
        else:
            track = int(track)

        parsed = parse_midi(self.raw, track, int(options.get("min_velocity") or 1))
        plan, skipped = build_plan(
            parsed["notes"], kmap,
            transpose=int(options.get("transpose") or 0),
            fold=bool(options.get("fold", True)),
            speed=float(options.get("speed") or 1.0),
        )
        if not plan:
            raise ValueError("没有可演奏的音符：音域超出该布局，或力度阈值过滤掉了全部音符")

        self.stop()

        mode = "vk" if options.get("mode") == "vk" else "scan"
        silent = bool(options.get("silent"))
        kb = self.kb_vk if mode == "vk" else self.kb_scan
        delay = max(0.0, min(30.0, float(options.get("delay") or 0)))
        total = plan[-1][0]
        evt = threading.Event()

        with self.lock:
            self.options.update({"preset": preset, "track": track, "mode": mode})
            self.kb = kb
            self.stop_evt = evt
            self.plan = plan
            self.total = total
            self.elapsed = 0.0
            self.skipped = skipped
            self.note_count = len(parsed["notes"]) - skipped
            self.playing = False
            self.countdown_until = time.perf_counter() + delay if delay else 0.0
            self.message = f"已就绪：{len(plan) // 2} 个按键事件，{delay:.0f} 秒后开始" if delay else ""
            self.thread = threading.Thread(
                target=self._run, args=(delay, plan, silent, kb, evt), daemon=True,
            )
            self.thread.start()

        return {
            "ok": True,
            "total": round(total, 3),
            "notes": self.note_count,
            "skipped": skipped,
            "delay": delay,
        }

    def _run(self, delay: float, plan, silent: bool, kb: Keyboard, evt: threading.Event):
        try:
            end = time.perf_counter() + delay
            while True:
                left = end - time.perf_counter()
                if left <= 0:
                    break
                if evt.wait(min(left, 0.05)):
                    return
            with self.lock:
                self.started_at = time.perf_counter()
                self.playing = True
                self.countdown_until = 0.0
                self.elapsed = 0.0

            for t, kind, target, label, ctrl in plan:
                if evt.is_set():
                    break
                self._sleep_until(self.started_at + t, evt)
                if evt.is_set():
                    break
                if not silent:
                    base, need_shift = label_to_base(label)
                    if kind == "down":
                        # 修饰键只在按键瞬间点按，不随音符一直按住（与游戏交互方式一致）
                        if ctrl:
                            kb.set_ctrl(True)
                        if need_shift:
                            kb.set_shift(True)
                        kb.down(base)
                        time.sleep(0.001)
                        if need_shift:
                            kb.set_shift(False)
                        if ctrl:
                            kb.set_ctrl(False)
                        with self.lock:
                            self.active[target] = base
                    else:
                        kb.up(base)
                        with self.lock:
                            self.active.pop(target, None)
                with self.lock:
                    self.elapsed = t
            with self.lock:
                if not evt.is_set():
                    self.elapsed = self.total
                    self.message = f"演奏完成（跳过 {self.skipped} 个超范围音符）" if self.skipped else "演奏完成"
        finally:
            for base in list(self.active.values()):
                kb.up(base)
            if self.shift_down:
                kb.set_shift(False)
            if self.ctrl_down:
                kb.set_ctrl(False)
            with self.lock:
                self.active.clear()
                self.shift_down = False
                self.ctrl_down = False
                self.playing = False
                self.countdown_until = 0.0

    @staticmethod
    def _sleep_until(target: float, evt: threading.Event):
        while True:
            remain = target - time.perf_counter()
            if remain <= 0:
                return
            if evt.is_set():
                return
            if remain > 0.004:
                time.sleep(min(remain - 0.001, 0.02))
            else:
                time.sleep(0.0005)

    def stop(self) -> None:
        evt = self.stop_evt
        evt.set()
        thread = self.thread
        if thread and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=1.0)
        kb = self.kb
        for base in list(self.active.values()):
            kb.up(base)
        if self.shift_down:
            kb.set_shift(False)
        if self.ctrl_down:
            kb.set_ctrl(False)
        with self.lock:
            self.active.clear()
            self.shift_down = False
            self.ctrl_down = False
            self.playing = False
            self.countdown_until = 0.0
            self.thread = None
            if self.plan:
                self.message = "已停止"

    def status(self) -> dict:
        now = time.perf_counter()
        with self.lock:
            countdown = max(0.0, self.countdown_until - now) if self.countdown_until else 0.0
            if self.playing:
                elapsed = max(self.elapsed, min(self.total, now - self.started_at))
            else:
                elapsed = min(self.elapsed, self.total) if self.total else 0.0
            fail = self.kb.fail_count if self.kb else 0
            return {
                "loaded": bool(self.raw),
                "name": self.name,
                "playing": self.playing,
                "countdown": round(countdown, 2),
                "elapsed": round(elapsed, 3),
                "total": round(self.total, 3),
                "duration": round(self.duration, 3),
                "active": sorted(self.active),
                "message": self.message,
                "warning": (
                    "按键注入失败，目标窗口权限可能更高（请以管理员身份运行）"
                    if fail else ""
                ),
                "options": dict(self.options),
            }

    def start_with_current_options(self) -> dict:
        try:
            return self.play(None)
        except Exception as exc:  # noqa: BLE001
            self.message = f"无法开始: {exc}"
            return {"ok": False, "error": str(exc)}


# ---------------------------------------------------------------------------
# 全局热键（F8 开始 / F9 停止），无需浏览器保持焦点
# ---------------------------------------------------------------------------
def hotkey_loop(player: Player, stop_flag: threading.Event):
    if os.name != "nt":
        return
    user32 = ctypes.windll.user32
    prev = {0x77: False, 0x78: False}
    while not stop_flag.is_set():
        for code, action in ((0x77, "start"), (0x78, "stop")):
            down = bool(user32.GetAsyncKeyState(code) & 0x8000)
            if down and not prev[code]:
                if action == "start":
                    if player.raw:
                        player.start_with_current_options()
                else:
                    player.stop()
            prev[code] = down
        time.sleep(0.03)


# ---------------------------------------------------------------------------
# Web 服务
# ---------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    server_version = "MidiQwerty/1.0"
    player: Player = None  # type: ignore

    def log_message(self, fmt, *args):  # 静默访问日志
        pass

    # --- 输出工具 ---
    def _send(self, code: int, ctype: str, body: bytes):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, obj, code: int = 200):
        self._send(code, "application/json; charset=utf-8",
                   json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    def _send_file(self, file_path: str, ctype: str):
        try:
            with open(file_path, "rb") as fh:
                body = fh.read()
        except OSError:
            self._json({"error": "not found"}, 404)
            return
        self._send(200, ctype, body)

    def _read_body(self, limit: int = 30 * 1024 * 1024) -> bytes:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return b""
        if length > limit:
            raise ValueError("文件超过 30MB 限制")
        return self.rfile.read(length)

    # --- GET ---
    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/":
            self._send(200, "text/html; charset=utf-8", HTML.encode("utf-8"))
        elif path == "/favicon.ico":
            self._send(204, "image/x-icon", b"")
        elif path == "/background.jpg":
            self._send_file(BACKGROUND_PATH, "image/jpeg")
        elif path == "/api/presets":
            presets = []
            for pid, p in PRESETS.items():
                item = {
                    "id": pid,
                    "name": p["name"],
                    "kind": p.get("kind", "rows"),
                    "hint": p.get("hint", ""),
                }
                layout = preset_layout(pid)
                if layout:
                    item["kind"] = "piano"
                    item.update(layout)
                else:
                    item["rows"] = [{"start": s, "keys": k} for s, k in p["rows"]]
                presets.append(item)
            self._json(presets)
        elif path == "/api/status":
            self._json(self.player.status())
        else:
            self._json({"error": "not found"}, 404)

    # --- POST ---
    def do_POST(self):
        parsed = urlparse(self.path)
        try:
            if parsed.path == "/api/upload":
                qs = parse_qs(parsed.query)
                name = (qs.get("name") or ["untitled.mid"])[0]
                data = self._read_body()
                if not data:
                    raise ValueError("未收到文件内容")
                self._json(self.player.load(data, name))
            elif parsed.path == "/api/play":
                body = self._read_body()
                opts = json.loads(body.decode("utf-8") or "{}")
                fid = opts.pop("id", None)
                if fid and fid != self.player.session_id:
                    raise ValueError("文件已失效，请重新上传")
                self._json(self.player.play(opts))
            elif parsed.path == "/api/stop":
                self.player.stop()
                self._json({"ok": True})
            elif parsed.path == "/api/options":
                body = self._read_body()
                opts = json.loads(body.decode("utf-8") or "{}")
                self._json(self.player.set_options(opts))
            else:
                self._json({"error": "not found"}, 404)
        except Exception as exc:  # noqa: BLE001
            self._json({"error": str(exc)}, 400)


# ---------------------------------------------------------------------------
# 前端页面
# ---------------------------------------------------------------------------
HTML = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>MIDI → QWERTY 演奏器</title>
<style>
:root{
  --bg:#0b1020; --panel:#141b2f; --line:#27314f; --text:#e8ecff; --muted:#93a0c4;
  --accent:#6c8cff; --accent2:#37e0b0; --warn:#ffb454;
}
*{box-sizing:border-box}
html,body{margin:0;min-height:100%}
body{
  font-family:"Segoe UI","Microsoft YaHei",system-ui,sans-serif;
  color:var(--text);
  background:
    linear-gradient(180deg,rgba(6,10,22,.68),rgba(6,10,22,.86)),
    radial-gradient(1100px 600px at 15% -10%,rgba(29,42,85,.5) 0%,transparent 60%),
    radial-gradient(900px 500px at 110% 5%,rgba(18,58,58,.4) 0%,transparent 55%),
    url("/background.jpg") center/cover no-repeat fixed,
    var(--bg);
}
.app{max-width:1180px;margin:0 auto;padding:26px 20px 60px}
.header{display:flex;align-items:flex-end;justify-content:space-between;gap:16px;margin-bottom:22px;flex-wrap:wrap;text-shadow:0 2px 14px rgba(0,0,0,.65)}
.brand{display:flex;align-items:center;gap:12px}
.logo{width:42px;height:42px;border-radius:13px;background:linear-gradient(135deg,#6c8cff,#37e0b0);display:grid;place-items:center;font-weight:800;color:#08112a;font-size:15px}
h1{font-size:22px;margin:0;letter-spacing:.4px}
.sub{color:var(--muted);font-size:12.5px;margin-top:4px}
.chips{display:flex;gap:8px;flex-wrap:wrap}
.chip{border:1px solid var(--line);background:rgba(8,12,26,.55);padding:6px 10px;border-radius:999px;font-size:12px;color:var(--muted);backdrop-filter:blur(8px)}
.chip b{color:var(--text);font-weight:600}
.grid{display:grid;grid-template-columns:392px minmax(0,1fr);gap:18px;align-items:start}
@media (max-width:920px){.grid{grid-template-columns:1fr}}
.card{background:linear-gradient(180deg,rgba(14,21,40,.84),rgba(9,14,28,.8));border:1px solid rgba(94,110,160,.34);border-radius:16px;padding:18px;backdrop-filter:blur(14px);box-shadow:0 18px 50px rgba(0,0,0,.35)}
.card h2{font-size:13px;letter-spacing:1.2px;color:var(--muted);text-transform:uppercase;margin:0 0 14px;font-weight:600}
.drop{border:1.5px dashed #34406a;border-radius:14px;padding:24px 16px;text-align:center;cursor:pointer;transition:.18s;background:rgba(10,16,34,.4)}
.drop:hover,.drop.over{border-color:var(--accent);background:rgba(108,140,255,.09)}
.drop .big{font-size:14px;font-weight:600;margin-bottom:4px}
.drop .small{font-size:12px;color:var(--muted)}
.drop .icon{font-size:26px;margin-bottom:8px;opacity:.9}
#file{display:none}
.meta{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin-top:12px}
.meta div{background:rgba(10,16,34,.55);border:1px solid var(--line);border-radius:11px;padding:9px 10px}
.meta span{display:block;font-size:11px;color:var(--muted);margin-bottom:3px}
.meta b{font-size:13.5px;font-weight:600;word-break:break-all}
.row{margin:13px 0}
.row .lab{display:flex;justify-content:space-between;align-items:center;font-size:12.5px;color:var(--muted);margin-bottom:6px}
.row .lab b{color:var(--text);font-weight:600}
select,input[type=number]{
  width:100%;background:#0e1528;border:1px solid var(--line);color:var(--text);
  border-radius:9px;padding:8px 10px;font-size:13px;outline:none;font-family:inherit;
}
select:focus,input:focus{border-color:#4c63a8}
select:disabled{opacity:.5}
input[type=range]{width:100%;accent-color:var(--accent);margin:2px 0 0}
.two{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.check{display:flex;align-items:center;gap:8px;font-size:12.5px;color:var(--muted);margin:10px 0}
.check input{accent-color:var(--accent);width:15px;height:15px}
details{margin-top:6px;border-top:1px solid var(--line);padding-top:10px}
summary{cursor:pointer;font-size:12.5px;color:var(--muted);outline:none;user-select:none}
summary:hover{color:var(--text)}
.actions{display:grid;grid-template-columns:1fr 116px;gap:10px;margin-top:16px}
button{border:0;border-radius:11px;padding:12px 16px;font-size:14px;font-weight:600;cursor:pointer;transition:.15s;font-family:inherit}
.btn-play{background:linear-gradient(135deg,#6c8cff,#8f6cff);color:#fff;box-shadow:0 10px 26px rgba(108,140,255,.28)}
.btn-play:hover:not(:disabled){transform:translateY(-1px)}
.btn-play:disabled{opacity:.4;cursor:not-allowed;box-shadow:none}
.btn-stop{background:#2a1d33;color:#ff9fb0;border:1px solid #4c2a3d}
.btn-stop:hover:not(:disabled){background:#372440}
.btn-stop:disabled{opacity:.4;cursor:not-allowed}
.hint{font-size:11.5px;color:var(--muted);margin-top:10px;line-height:1.6}
.msg{margin-top:12px;font-size:12.5px;color:var(--muted);min-height:19px}
.msg.err{color:#ff8a9b}
.msg.ok{color:var(--accent2)}
.kb-wrap{overflow-x:auto;padding:4px 2px 10px}
.kb{display:flex;flex-direction:column;gap:8px;min-width:max-content}
.kb-row{display:flex;gap:6px}
.key{
  position:relative;width:46px;height:66px;border-radius:10px;border:1px solid #2f3a5e;
  background:linear-gradient(180deg,#f4f7ff,#c9d3ee);color:#111a2e;
  display:flex;flex-direction:column;justify-content:flex-end;align-items:center;
  padding-bottom:7px;transition:transform .06s,box-shadow .06s,background .06s;
  user-select:none;flex:0 0 auto;
}
.key.black{background:linear-gradient(180deg,#39426b,#1d2440);color:#dfe6ff;border-color:#4a5688}
.key .kc{font-weight:700;font-size:14px;line-height:1}
.key .kn{font-size:9.5px;opacity:.55;margin-top:3px}
.key.on{transform:translateY(3px) scale(.97);background:linear-gradient(180deg,#a9bcff,#6c8cff);color:#0b1020;box-shadow:0 0 18px rgba(108,140,255,.7),inset 0 0 0 2px rgba(108,140,255,.9)}
.key.black.on{background:linear-gradient(180deg,#7c93ff,#4058c8);color:#fff}
.piano{position:relative;display:flex;width:100%;height:200px;user-select:none}
.pkey{position:relative;display:flex;flex-direction:column;justify-content:flex-end;align-items:center;padding-bottom:9px;transition:background .06s,box-shadow .06s}
.pkey.white{flex:1 1 0;background:linear-gradient(180deg,#f8faff,#d6dcee);color:#1b2337;border-left:1px solid #a9b3cd;border-radius:0 0 8px 8px}
.pkey.white:last-child{border-right:1px solid #a9b3cd}
.pkey.black{position:absolute;top:0;height:62%;z-index:2;background:linear-gradient(180deg,#3b4054,#151822);color:#dfe5ff;border:1px solid #05070d;border-radius:0 0 6px 6px;transform:translateX(-50%);box-shadow:0 6px 12px rgba(0,0,0,.4);padding-bottom:6px}
.pkey .kc{font-size:13px;font-weight:600;line-height:1;letter-spacing:.5px}
.pkey .kc.ctrl{text-decoration:underline;text-decoration-thickness:1.5px;text-underline-offset:3px}
.pkey .kn{font-size:8.5px;opacity:.5;margin-top:3px}
.pkey.black .kc{font-size:11.5px}
.pkey.black .kn{display:none}
.pkey.on{background:linear-gradient(180deg,#b3c4ff,#6c8cff);color:#0b1020;box-shadow:inset 0 0 0 2px rgba(108,140,255,.9),0 0 16px rgba(108,140,255,.7)}
.pkey.black.on{background:linear-gradient(180deg,#7c93ff,#4058c8);color:#fff}
@media (max-width:760px){
  .pkey .kc{font-size:10px;letter-spacing:0}
  .pkey .kn{display:none}
}
.player-top{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
.status{display:flex;align-items:center;gap:9px;font-size:12.5px;color:var(--muted)}
.dot{width:8px;height:8px;border-radius:50%;background:#4a5678;box-shadow:0 0 0 3px rgba(74,86,120,.15)}
.dot.live{background:var(--accent2);box-shadow:0 0 0 3px rgba(55,224,176,.18),0 0 12px var(--accent2);animation:pulse 1.2s infinite}
@keyframes pulse{50%{opacity:.55}}
.progress{height:6px;background:#101830;border-radius:99px;overflow:hidden;margin-top:14px;border:1px solid rgba(255,255,255,.04)}
.progress i{display:block;height:100%;width:0;background:linear-gradient(90deg,#6c8cff,#37e0b0);transition:width .12s linear}
.time{font-variant-numeric:tabular-nums;color:var(--muted);font-size:12px;margin-top:8px;display:flex;justify-content:space-between}
.legend{display:flex;gap:14px;font-size:11.5px;color:var(--muted);margin-top:12px}
.legend i{display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:5px;vertical-align:-1px}
#overlay{position:fixed;inset:0;background:rgba(6,10,22,.8);backdrop-filter:blur(3px);display:none;place-items:center;z-index:50;text-align:center;padding:20px}
#overlay.show{display:grid}
#cd{font-size:100px;font-weight:800;line-height:1;background:linear-gradient(135deg,#6c8cff,#37e0b0);-webkit-background-clip:text;background-clip:text;color:transparent}
#overlay .o1{font-size:18px;font-weight:700;margin-top:6px}
#overlay .o2{font-size:13px;color:var(--muted);margin-top:8px}
</style>
</head>
<body>
<div class="app">
  <div class="header">
    <div class="brand">
      <div class="logo">♪</div>
      <div>
        <h1>MIDI → QWERTY 演奏器</h1>
        <div class="sub">把 MIDI 时间轴变成键盘按键，驱动网页钢琴 / 游戏钢琴 / BongoCat 等</div>
      </div>
    </div>
    <div class="chips">
      <div class="chip">开始 / 重启 <b>F8</b></div>
      <div class="chip">停止 <b>F9</b></div>
    </div>
  </div>

  <div class="grid">
    <section class="card">
      <h2>1 · 载入 MIDI</h2>
      <div class="drop" id="drop">
        <div class="icon">📥</div>
        <div class="big">点击选择或拖入 .mid / .midi 文件</div>
        <div class="small">解析后会显示时长、轨道与音域</div>
      </div>
      <input type="file" id="file" accept=".mid,.midi,audio/midi">
      <div class="meta" id="meta" style="display:none">
        <div><span>时长</span><b id="m-dur">–</b></div>
        <div><span>音符</span><b id="m-notes">–</b></div>
        <div><span>音域</span><b id="m-range">–</b></div>
      </div>

      <h2 style="margin-top:20px">2 · 演奏设置</h2>
      <div id="controls">
        <div class="row">
          <div class="lab">键盘布局</div>
          <select id="preset"></select>
        </div>
        <div class="row">
          <div class="lab">轨道</div>
          <select id="track"><option value="all">全部轨道</option></select>
        </div>
        <div class="row">
          <div class="lab">速度 <b id="v-speed">1.00×</b></div>
          <input type="range" id="speed" min="0.5" max="2" step="0.05" value="1">
        </div>
        <div class="two">
          <div class="row" style="margin:0">
            <div class="lab">移调 <b id="v-transpose">0</b></div>
            <input type="range" id="transpose" min="-12" max="12" step="1" value="0">
          </div>
          <div class="row" style="margin:0">
            <div class="lab">预备倒计时 <b id="v-delay">3s</b></div>
            <input type="range" id="delay" min="0" max="10" step="1" value="3">
          </div>
        </div>
        <label class="check"><input type="checkbox" id="fold" checked>超出音域时自动升降八度</label>

        <details>
          <summary>高级选项</summary>
          <div class="row" style="margin-bottom:8px">
            <div class="lab">最低力度（过滤弱音） <b id="v-minvel">1</b></div>
            <input type="range" id="minvel" min="1" max="100" step="1" value="1">
          </div>
          <div class="row" style="margin-bottom:8px">
            <div class="lab">按键注入方式</div>
            <select id="mode">
              <option value="scan">扫描码（推荐，兼容游戏）</option>
              <option value="vk">虚拟键码（部分程序需要）</option>
            </select>
          </div>
          <label class="check" style="margin-bottom:4px"><input type="checkbox" id="silent">静默模式（只走时间轴，不发送按键）</label>
        </details>
      </div>

      <div class="actions">
        <button class="btn-play" id="play" disabled>开始演奏</button>
        <button class="btn-stop" id="stop" disabled>停止</button>
      </div>
      <div class="msg" id="msg"></div>
      <div class="hint">
        点击“开始演奏”后请在倒计时内切换到目标窗口；也可以在目标窗口直接按 <b>F8</b> 开始、<b>F9</b> 停止。
      </div>
    </section>

    <section class="card">
      <h2>3 · 键盘视图</h2>
      <div class="player-top">
        <div class="status"><i class="dot" id="dot"></i><span id="state">等待载入 MIDI</span></div>
        <div class="status" id="song" style="max-width:60%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap"></div>
      </div>
      <div class="progress"><i id="bar"></i></div>
      <div class="time"><span id="t-cur">0:00</span><span id="t-total">0:00</span></div>
      <div class="kb-wrap"><div class="kb" id="kb"></div></div>
      <div class="legend">
        <span><i style="background:linear-gradient(180deg,#f8faff,#d6dcee)"></i>白键</span>
        <span><i style="background:linear-gradient(180deg,#3b4054,#151822)"></i>黑键（Shift）</span>
        <span><i style="background:linear-gradient(180deg,#b3c4ff,#6c8cff)"></i>正在按下</span>
      </div>
      <div class="hint" id="layoutHint"></div>
    </section>
  </div>
</div>

<div id="overlay">
  <div>
    <div id="cd">3</div>
    <div class="o1">请切换到演奏窗口</div>
    <div class="o2">倒计时结束后会自动开始发送按键</div>
  </div>
</div>

<script>
const NOTE_NAMES = ["C","C#","D","D#","E","F","F#","G","G#","A","A#","B"];
const state = { presets: [], fileId: null, keyEls: {}, playing: false };
const $ = id => document.getElementById(id);

function fmtTime(sec){
  sec = Math.max(0, Math.round(sec || 0));
  const m = Math.floor(sec / 60), s = sec % 60;
  return m + ":" + String(s).padStart(2, "0");
}
function isBlack(note){ return [1,3,6,8,10].includes(note % 12); }
function noteName(note){ return NOTE_NAMES[note % 12] + (Math.floor(note / 12) - 1); }

async function api(path, opts){
  const res = await fetch(path, opts);
  let data = {};
  try { data = await res.json(); } catch(e){}
  if (!res.ok || data.error) throw new Error(data.error || ("HTTP " + res.status));
  return data;
}

function renderKeyboard(presetId){
  const p = state.presets.find(x => x.id === presetId);
  const wrap = $("kb");
  wrap.innerHTML = "";
  state.keyEls = {};
  if (!p) return;
  $("layoutHint").textContent = p.hint || (p.kind === "piano"
    ? "白键：1–0 / QWERTY / ASDF / ZXCVBNM；黑键：Shift + 左侧白键（例如 ! = Shift+1）"
    : "按键按半音顺序排列，每一行从起始音高开始递增");
  if (p.kind === "piano") {
    renderPiano(p, wrap);
    return;
  }
  wrap.className = "kb";
  p.rows.forEach(row => {
    const r = document.createElement("div");
    r.className = "kb-row";
    [...row.keys].forEach((ch, i) => {
      const note = row.start + i;
      const el = document.createElement("div");
      el.className = "key" + (isBlack(note) ? " black" : "");
      el.innerHTML = '<span class="kc">' + ch.toUpperCase() + '</span>' +
                     '<span class="kn">' + noteName(note) + '</span>';
      state.keyEls[note] = el;
      r.appendChild(el);
    });
    wrap.appendChild(r);
  });
}

function renderPiano(p, wrap){
  wrap.className = "piano";
  const total = p.whites.length;
  p.whites.forEach(w => {
    const el = document.createElement("div");
    el.className = "pkey white";
    el.innerHTML = '<span class="kc' + (w.ctrl ? ' ctrl' : '') + '">' + w.label + '</span>' +
                   '<span class="kn">' + noteName(w.note) + '</span>';
    state.keyEls[w.note] = el;
    wrap.appendChild(el);
  });
  p.blacks.forEach(b => {
    const el = document.createElement("div");
    el.className = "pkey black";
    el.style.left = ((b.after + 1) * 100 / total) + "%";
    el.style.width = "calc(100% / " + total + " * 0.62)";
    el.innerHTML = '<span class="kc' + (b.ctrl ? ' ctrl' : '') + '">' + b.label + '</span>' +
                   '<span class="kn">' + noteName(b.note) + '</span>';
    state.keyEls[b.note] = el;
    wrap.appendChild(el);
  });
}

function collectOptions(){
  const t = $("track").value;
  return {
    preset: $("preset").value,
    track: (t === "all" || t === "") ? null : parseInt(t, 10),
    speed: parseFloat($("speed").value),
    transpose: parseInt($("transpose").value, 10),
    delay: parseInt($("delay").value, 10),
    min_velocity: parseInt($("minvel").value, 10),
    fold: $("fold").checked,
    mode: $("mode").value,
    silent: $("silent").checked
  };
}

let saveTimer = null;
function saveOptions(){
  clearTimeout(saveTimer);
  saveTimer = setTimeout(() => {
    fetch("/api/options", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(collectOptions())
    }).catch(() => {});
  }, 200);
}

function updateLabels(){
  $("v-speed").textContent = parseFloat($("speed").value).toFixed(2) + "×";
  $("v-transpose").textContent = $("transpose").value;
  $("v-delay").textContent = $("delay").value + "s";
  $("v-minvel").textContent = $("minvel").value;
}

function setMsg(text, kind){
  const el = $("msg");
  el.textContent = text || "";
  el.className = "msg" + (kind ? " " + kind : "");
}

async function upload(file){
  if (!file) return;
  setMsg("正在解析 MIDI…");
  try {
    const info = await api("/api/upload?name=" + encodeURIComponent(file.name),
                           { method: "POST", body: file });
    state.fileId = info.id;
    $("meta").style.display = "grid";
    $("m-dur").textContent = fmtTime(info.duration);
    $("m-notes").textContent = info.notes;
    $("m-range").textContent = info.range_text;
    const trackSel = $("track");
    trackSel.innerHTML = '<option value="all">全部轨道</option>' +
      info.tracks.map(t => '<option value="' + t.index + '">' +
        (t.index + 1) + " · " + (t.name || "轨道") + "（" + t.notes + " 音符）</option>").join("");
    $("song").textContent = info.name;
    $("play").disabled = false;
    $("state").textContent = "已就绪";
    $("t-total").textContent = fmtTime(info.duration);
    setMsg("已载入：" + info.name, "ok");
  } catch (err) {
    setMsg(err.message, "err");
  }
}

async function play(){
  if (!state.fileId) { setMsg("请先载入 MIDI 文件", "err"); return; }
  const body = Object.assign({ id: state.fileId }, collectOptions());
  try {
    const res = await api("/api/play", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(body)
    });
    let text = "开始演奏：" + res.notes + " 个音";
    if (res.skipped) text += "（跳过 " + res.skipped + " 个超范围音符）";
    setMsg(text, "ok");
  } catch (err) {
    setMsg(err.message, "err");
  }
}

async function stop(){
  try { await api("/api/stop", { method: "POST" }); } catch(e){}
}

async function poll(){
  let s;
  try { s = await (await fetch("/api/status")).json(); } catch(e){ return; }
  const active = new Set((s.active || []).map(Number));
  for (const n in state.keyEls){
    state.keyEls[n].classList.toggle("on", active.has(Number(n)));
  }
  const total = (s.total && s.total > 0) ? s.total : (s.duration || 0);
  const elapsed = s.elapsed || 0;
  $("bar").style.width = total ? Math.min(100, elapsed / total * 100) + "%" : "0%";
  $("t-cur").textContent = fmtTime(elapsed);
  $("t-total").textContent = fmtTime(total);
  $("dot").classList.toggle("live", !!s.playing);
  if (s.countdown > 0){
    $("overlay").classList.add("show");
    $("cd").textContent = Math.ceil(s.countdown);
    $("state").textContent = "倒计时中…";
  } else {
    $("overlay").classList.remove("show");
    if (s.playing) $("state").textContent = "演奏中";
    else if (s.loaded) $("state").textContent = s.message || "已就绪";
  }
  $("play").disabled = !s.loaded || s.countdown > 0;
  $("stop").disabled = !(s.playing || s.countdown > 0);
  if (s.warning) setMsg(s.warning, "err");
  else if (!s.playing && s.countdown <= 0 && s.message && s.message.indexOf("完成") >= 0)
    setMsg(s.message, "ok");
}

async function init(){
  state.presets = await (await fetch("/api/presets")).json();
  const presetSel = $("preset");
  presetSel.innerHTML = state.presets.map(p =>
    '<option value="' + p.id + '">' + p.name + "</option>").join("");
  if ([...presetSel.options].some(o => o.value === "piano88")) presetSel.value = "piano88";
  renderKeyboard(presetSel.value);

  $("drop").addEventListener("click", () => $("file").click());
  $("file").addEventListener("change", e => upload(e.target.files[0]));
  ["dragenter","dragover"].forEach(ev => $("drop").addEventListener(ev, e => {
    e.preventDefault(); $("drop").classList.add("over");
  }));
  ["dragleave","drop"].forEach(ev => $("drop").addEventListener(ev, e => {
    e.preventDefault(); $("drop").classList.remove("over");
  }));
  $("drop").addEventListener("drop", e => {
    if (e.dataTransfer.files.length) upload(e.dataTransfer.files[0]);
  });

  $("play").addEventListener("click", play);
  $("stop").addEventListener("click", stop);

  $("controls").addEventListener("input", e => {
    if (e.target && e.target.id === "preset") renderKeyboard(e.target.value);
    updateLabels();
    saveOptions();
  });

  updateLabels();
  saveOptions();
  setInterval(poll, 150);
  poll();
}

init().catch(err => setMsg("初始化失败：" + err.message, "err"));
</script>
</body>
</html>
"""


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description="MIDI → QWERTY 演奏器（WebUI）")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址")
    parser.add_argument("--port", type=int, default=8765, help="监听端口")
    parser.add_argument("--open", action="store_true", help="启动后自动打开浏览器")
    parser.add_argument("--no-hotkeys", action="store_true", help="禁用 F8/F9 全局热键")
    args = parser.parse_args()

    player = Player()
    Handler.player = player
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    server.daemon_threads = True

    stop_flag = threading.Event()
    if not args.no_hotkeys:
        threading.Thread(target=hotkey_loop, args=(player, stop_flag), daemon=True).start()

    url = f"http://{args.host}:{args.port}/"
    print("=" * 56)
    print(" MIDI → QWERTY 演奏器")
    print(f" 打开: {url}")
    print(" 热键: F8 开始/重启   F9 停止")
    print(" 关闭此窗口或按 Ctrl+C 退出")
    print("=" * 56)

    if args.open:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop_flag.set()
        player.stop()
        server.shutdown()
        print("已退出")


if __name__ == "__main__":
    main()
