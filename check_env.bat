@echo off
chcp 65001 >nul
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0"

title Curren_QwertyPiano - 环境检测

if not exist "check_env.ps1" (
    echo [x] 缺少 check_env.ps1 - 两个文件要放在同一目录
    pause
    exit /b 2
)

set "PSEXE=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
if not exist "%PSEXE%" set "PSEXE=powershell.exe"

set "ARGS="
set "WAIT=1"
if not "%~1"=="" for %%A in (%*) do (
    if /i "%%~A"=="/fix" set "ARGS=!ARGS! -Fix"
    if /i "%%~A"=="/y"   set "ARGS=!ARGS! -Fix"
    if /i "%%~A"=="/nopause" set "WAIT=0"
)

"%PSEXE%" -NoProfile -ExecutionPolicy Bypass -File "%~dp0check_env.ps1" !ARGS!

set "RC=%ERRORLEVEL%"
echo === 完成 - 可以关闭此窗口 ===
if "%WAIT%"=="1" pause >nul
endlocal & exit /b %RC%
