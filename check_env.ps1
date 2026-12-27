<#
  Curren_QwertyPiano 环境检测
  ------------------------------------------------------------------
  检查: 1) Python 是否在 PATH 中可用（需要 3.8+）
        2) mido 依赖是否已安装
  用法: check_env.bat            交互式检查，缺 mido 时可一键安装
        check_env.bat /fix       缺 mido 时自动安装
        check_env.bat /nopause   检查完不等待按键
  返回码: 0 = 环境就绪, 1 = 存在缺失项, 2 = 缺少 ps1
#>
[CmdletBinding()]
param(
    [switch]$Fix,
    [switch]$NoPause
)

$ErrorActionPreference = 'SilentlyContinue'

$Script:Missing = 0

function Write-Ok([string]$m) { Write-Host "  [ok]   $m" -ForegroundColor Green }
function Write-Skip([string]$m) { Write-Host "  [skip] $m" -ForegroundColor DarkGray }
function Write-Fail([string]$m) { Write-Host "  [fail] $m" -ForegroundColor Red }
function Write-Do([string]$m) { Write-Host "  [do]   $m" -ForegroundColor Cyan }
function Write-Warn([string]$m) { Write-Host "  [!] $m" -ForegroundColor Yellow }
function Write-Hint([string]$m) { Write-Host "    $m" -ForegroundColor Gray }
function Write-Sub([string]$m) { Write-Host "        $m" -ForegroundColor DarkGray }
function Write-Section([string]$m) { Write-Host ""; Write-Host "== $m ==" -ForegroundColor White }
function Write-Row([string]$Label, [string]$Value) {
    if ([string]::IsNullOrWhiteSpace($Value)) { $Value = '(未定位)' }
    Write-Host ("  " + $Label + ": ") -ForegroundColor DarkGray -NoNewline
    Write-Host $Value -ForegroundColor White
}

function Invoke-Py {
    param($Py, [string]$Code)
    $argv = @($Py.Prefix) + @('-c', $Code)
    $out = & $Py.Run @argv 2>$null
    if ($LASTEXITCODE -ne 0 -or $null -eq $out) { return $null }
    return (($out | Out-String).Trim())
}

function Find-Python {
    $firstOnPath = (Get-Command python -ErrorAction SilentlyContinue).Source
    $stub = $null
    $cands = @(
        @{ Name = 'python'; Prefix = @() },
        @{ Name = 'py';     Prefix = @('-3') }
    )
    foreach ($c in $cands) {
        if (-not (Get-Command $c.Name -ErrorAction SilentlyContinue)) { continue }
        $argv = @($c.Prefix) + @('-c', 'import sys;print(sys.executable)')
        $out = & $c.Name @argv 2>$null
        if ($LASTEXITCODE -ne 0 -or $null -eq $out) { continue }
        $exe = ((($out | Out-String) -split "`r?`n")[0]).Trim()
        if ([string]::IsNullOrWhiteSpace($exe)) { continue }
        if ($exe -like '*\WindowsApps\*') { $stub = $exe; continue }
        return [pscustomobject]@{ Run = $c.Name; Prefix = $c.Prefix; Exe = $exe; Stub = $stub; FirstOnPath = $firstOnPath }
    }
    return [pscustomobject]@{ Run = $null; Prefix = @(); Exe = $null; Stub = $stub; FirstOnPath = $firstOnPath }
}

# ---------------- 检测 ----------------
$py = Find-Python
$pyVer = $null
$pyOk = $false
if ($py.Run) {
    $pyVer = Invoke-Py $py 'import sys;print(sys.version.split()[0])'
    if ($pyVer) {
        $v = $null
        if ([version]::TryParse($pyVer, [ref]$v)) { $pyOk = ($v -ge [version]'3.8') }
    }
}

$midoVer = $null
if ($pyOk) { $midoVer = Invoke-Py $py 'import mido;print(mido.version_info)' }

$pipVer = $null
if ($pyOk) {
    $argv = @($py.Prefix) + @('-m', 'pip', '--version')
    $out = & $py.Run @argv 2>$null
    if ($LASTEXITCODE -eq 0 -and $out) {
        $tok = (($out | Out-String).Trim() -split '\s+')
        if ($tok.Count -ge 2) { $pipVer = "$($tok[0]) $($tok[1])" }
    }
}

$pyRunText = if ($py.Run) { ((@($py.Run) + $py.Prefix) -join ' ').Trim() } else { $null }

# ---------------- 标题 ----------------
Write-Host ""
Write-Host "  ================================================" -ForegroundColor DarkCyan
Write-Host "        Curren_QwertyPiano  /  环境检测" -ForegroundColor White
Write-Host "    Python 解释器 · mido 依赖 · 启动前自检" -ForegroundColor DarkGray
Write-Host "  ================================================" -ForegroundColor DarkCyan
Write-Row "Python    " $py.Exe
Write-Row "版本      " $pyVer
Write-Row "启动命令  " $pyRunText
Write-Row "mido      " $(if (-not $pyOk) { '(已跳过)' } elseif ($midoVer) { $midoVer } else { '(未安装)' })
Write-Host "  ------------------------------------------------" -ForegroundColor DarkGray
if ($Fix) { Write-Host "  模式: 自动修复（缺 mido 时安装）" -ForegroundColor Yellow }

# ---------------- 检查 ----------------
Write-Section "检查"

if (-not $py.Run) {
    Write-Fail "未找到可用的 Python"
    Write-Hint "[!] 安装 Python 3.8 或更高版本时勾选「Add python.exe to PATH」"
    Write-Sub "https://www.python.org/downloads/"
    $Script:Missing++
} elseif (-not $pyOk) {
    Write-Fail "Python $pyVer 版本过低，需要 3.8 或更高"
    Write-Hint "[!] 升级 Python 后重新运行本脚本"
    Write-Sub "https://www.python.org/downloads/"
    $Script:Missing++
} else {
    Write-Ok "Python $pyVer"
    if ($py.Stub) {
        Write-Warn "PATH 中的 python 是 Microsoft Store 别名: $($py.Stub)"
        Write-Sub "在命令行直接运行 python 可能弹出应用商店，建议调整 PATH 顺序"
    }
}

if (-not $pyOk) {
    Write-Skip "mido 依赖：需要先解决 Python"
} elseif ($midoVer) {
    Write-Ok "mido $midoVer"
} else {
    Write-Fail "mido 未安装"
    $Script:Missing++
    if ($pipVer) { Write-Hint "包管理器: $pipVer" } else { Write-Hint "包管理器: 不可用，先修复 pip" }

    $doInstall = $false
    $silent = $false
    if ($Fix) {
        $doInstall = $true
    } elseif (-not [Console]::IsInputRedirected) {
        Write-Host "  现在安装 mido? [y/N] " -NoNewline -ForegroundColor Yellow
        $ans = Read-Host
        if ($ans -match '^(y|yes|Y)$') { $doInstall = $true }
    } else {
        $silent = $true
    }

    if ($doInstall) {
        Write-Do "安装 mido: $pyRunText -m pip install mido"
        $argv = @($py.Prefix) + @('-m', 'pip', 'install', '--disable-pip-version-check', '-q', 'mido')
        & $py.Run @argv
        if ($LASTEXITCODE -ne 0) {
            Write-Fail "安装失败，检查网络或代理后重试"
            Write-Sub "手动安装: $pyRunText -m pip install mido"
        } else {
            $midoVer = Invoke-Py $py 'import mido;print(mido.version_info)'
            if ($midoVer) {
                Write-Ok "mido $midoVer"
                $Script:Missing--
            } else {
                Write-Fail "安装完成但导入失败，请手动检查"
                Write-Sub "检查: $pyRunText -c import mido"
            }
        }
    } else {
        Write-Hint "安装: $pyRunText -m pip install mido"
        if ($silent) { Write-Sub "非交互环境未询问，可加 /fix 自动安装" }
        else { Write-Sub "或运行: check_env.bat /fix 自动安装" }
    }
}

# ---------------- 结论 ----------------
Write-Section "结论"
if ($Script:Missing -eq 0) {
    Write-Ok "环境就绪，双击 start.bat 即可启动"
} else {
    Write-Fail "存在 $($Script:Missing) 项需要处理，见上方说明"
}
Write-Host ""

if ($Script:Missing -eq 0) { exit 0 } else { exit 1 }
