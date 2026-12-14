<#
  Reverse Collapse: Code Name Bakery —— 存档一键复原脚本
  作用：把 %USERPROFILE%\AppData\LocalLow\SunBorn\ReverseCollapse 恢复成备份时刻的原样，
        并逐文件校验 SHA256。

  用法（任选其一）：
    1) 右键 →「使用 PowerShell 运行」
    2) powershell -ExecutionPolicy Bypass -File "backup\RESTORE-存档复原.ps1"
    3) 只预览不写入：加 -WhatIfPreview
    4) 指定某次备份：加 -BackupDir "backup\save-20261024-160639"

  默认复原到 ORIGINAL.txt 里登记的「动手前的原始备份」。
  注意：复原前请完全退出游戏；最好也退出 Steam（避免云同步把旧存档再覆盖回去）。
#>

param(
    [string]$BackupDir,
    [switch]$WhatIfPreview,
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
$SaveDir = Join-Path $env:USERPROFILE 'AppData\LocalLow\SunBorn\ReverseCollapse'
$Here    = Split-Path -Parent $MyInvocation.MyCommand.Path

function Fail($msg) { Write-Host "[失败] $msg" -ForegroundColor Red; exit 1 }

# ---- 0. 选择备份 -------------------------------------------------------------
if (-not $BackupDir) {
    $origFile = Join-Path $Here 'ORIGINAL.txt'
    if (Test-Path $origFile) {
        $name = (Get-Content $origFile -Raw).Trim()
        if ($name) { $BackupDir = Join-Path $Here $name }
    }
}
if (-not $BackupDir -or -not (Test-Path $BackupDir)) {
    $BackupDir = Get-ChildItem $Here -Directory -Filter 'save-*' -ErrorAction SilentlyContinue |
                 Sort-Object Name | Select-Object -First 1 -ExpandProperty FullName
}
if (-not $BackupDir -or -not (Test-Path $BackupDir)) { Fail "找不到备份目录，请用 -BackupDir 指定。" }

$Manifest = Join-Path $BackupDir 'manifest.csv'
if (-not (Test-Path $Manifest)) { $Manifest = Join-Path $Here 'save-manifest-original.csv' }
if (-not (Test-Path $Manifest)) { Fail "缺少校验清单 manifest.csv。" }

Write-Host "备份来源 : $BackupDir"
Write-Host "校验清单 : $Manifest"
Write-Host "复原目标 : $SaveDir"
Write-Host ""

# ---- 1. 安全前置检查 --------------------------------------------------------
$proc = Get-Process ReverseCollapse -ErrorAction SilentlyContinue
if ($proc -and -not $Force) {
    Fail ("游戏正在运行 (PID $($proc.Id -join ',') )。请先完全退出游戏再复原；确认要强行复原请加 -Force。")
}
if ($proc) { Write-Host "[警告] 游戏在运行，-Force 已指定，继续……" -ForegroundColor Yellow }

if (-not (Test-Path $SaveDir)) {
    New-Item -ItemType Directory -Force -Path $SaveDir | Out-Null
    Write-Host "[提示] 目标目录不存在，已创建。"
}

if (-not $WhatIfPreview) {
    $safety = Join-Path $Here ("pre-restore-" + (Get-Date -Format 'yyyyMMdd-HHmmss'))
    New-Item -ItemType Directory -Force -Path $safety | Out-Null
    robocopy $SaveDir $safety /E /COPY:DAT /R:1 /W:1 /XF "Player.log" "Player-prev.log" /NFL /NDL /NJH /NJS | Out-Null
    Write-Host "[安全] 复原前的当前存档已另存到: $safety"
}

# ---- 2. 复原（镜像拷贝）----------------------------------------------------
if ($WhatIfPreview) {
    robocopy $BackupDir $SaveDir /MIR /IS /L /COPY:DAT /XF "manifest.csv" /NFL /NDL /NJH /NJS | Out-Host
    Write-Host ""
    Write-Host "[预览] 以上为将要发生的改动，未实际写入。" -ForegroundColor Cyan
    exit 0
}

# /IS 表示"即使大小和时间相同也复制"，避免存档块大小固定、时间未变导致漏拷
robocopy $BackupDir $SaveDir /MIR /IS /COPY:DAT /R:2 /W:1 /XF "manifest.csv" /NFL /NDL /NJH /NJS | Out-Null
$rc = $LASTEXITCODE
if ($rc -ge 8) { Fail "robocopy 失败，退出码 $rc" }
Write-Host "[完成] 文件已镜像复原 (robocopy code $rc)"

# 兜底：凡哈希与清单不符的，直接从备份目录强制覆盖
$rows0 = Import-Csv $Manifest
$fixed = 0
foreach ($r in $rows0) {
    if (-not $r.Sha256 -or $r.Sha256 -eq 'LOCKED') { continue }
    $dst = Join-Path $SaveDir $r.Rel
    $src = Join-Path $BackupDir $r.Rel
    $need = $true
    if (Test-Path $dst) {
        try {
            if ((Get-FileHash $dst -Algorithm SHA256).Hash -eq $r.Sha256) { $need = $false }
        } catch { }
    }
    if ($need -and (Test-Path $src)) {
        New-Item -ItemType Directory -Force -Path (Split-Path $dst) | Out-Null
        Copy-Item -LiteralPath $src -Destination $dst -Force
        $fixed++
    }
}
if ($fixed) { Write-Host "[补写] $fixed 个文件按清单强制覆盖完成" -ForegroundColor Yellow }

# ---- 3. 逐文件 SHA256 校验 --------------------------------------------------
$rows = Import-Csv $Manifest
$bad = 0
$checked = 0
foreach ($r in $rows) {
    if (-not $r.Sha256 -or $r.Sha256 -eq 'LOCKED') { continue }
    $p = Join-Path $SaveDir $r.Rel
    if (-not (Test-Path $p)) { Write-Host "  缺失: $($r.Rel)" -ForegroundColor Red; $bad++; continue }
    $h = (Get-FileHash $p -Algorithm SHA256).Hash
    $checked++
    if ($h -ne $r.Sha256) {
        Write-Host "  哈希不符: $($r.Rel)" -ForegroundColor Red
        Write-Host "    期望 $($r.Sha256)" -ForegroundColor DarkGray
        Write-Host "    实际 $h" -ForegroundColor DarkGray
        $bad++
    }
}

$extra = Get-ChildItem $SaveDir -Recurse -File | ForEach-Object {
    $rel = $_.FullName.Substring($SaveDir.Length + 1)
    if (-not ($rows.Rel -contains $rel)) { $rel }
}
if ($extra) {
    Write-Host "[注意] 以下文件不在备份中（未删除）:" -ForegroundColor Yellow
    $extra | ForEach-Object { "  $_" }
}

Write-Host ""
if ($bad -eq 0) {
    Write-Host "[成功] 已校验 $checked 个文件，哈希全部一致，存档已复原为备份时刻的原样。" -ForegroundColor Green
    Write-Host "提示：若 Steam 开着且启用了云存档，可能弹同步选择框；选『本机文件』即可保留复原结果。" -ForegroundColor Yellow
} else {
    Write-Host "[失败] $bad 个文件校验不通过。" -ForegroundColor Red
    exit 1
}
