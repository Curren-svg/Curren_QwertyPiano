# Curren_QwertyPiano

导入 MIDI，自动在游戏钢琴上弹出来。

一个轻量 WebUI：把 MIDI 文件转换成 QWERTY 按键，在游戏钢琴（如 Roblox）上自动演奏。

## 功能

- 完整 88 键：C2–C7（这是61键的音域，肥鱼全责）
- 速度、移调、轨道选择、力度过滤
- 拖拽导入 MIDI，实时高亮正在按下的键
- 快捷键：F8 开始 / F9 停止
（就快捷键有点用）

## 环境检测

`check_env.bat` 检查 Python 是否在 PATH 里、`mido` 是否装了：

```bat
check_env.bat           :: 交互式检查，缺 mido 会问要不要装
check_env.bat /fix      :: 缺 mido 直接装
check_env.bat /nopause  :: 检查完不等按键
```

返回码 `0` = 就绪，`1` = 有缺失。`check_env.bat` 和 `check_env.ps1` 必须放在同一目录。

## 运行

双击 `start.bat`，或python输入：

```bat
python midi_qwerty.py --open
```

然后打开 <http://127.0.0.1:8765/>。
（实际会自动打开，肥鱼又吞上下文）

## 使用

1. 把 `.mid` 文件拖进页面
2. 选择布局、轨道、速度和移调（实际上啥都不用动）
3. 点击开始，在倒计时内切到游戏窗口，或在任意窗口按 F8 / F9 控制

仅支持 Windows，按键通过 `SendInput` 发送。
