<#
  Reverse Collapse: Code Name Bakery —— 存档备份脚本
  作用：把当前存档完整复制到本目录，生成 SHA256 清单并打包 zip；只读复制，不修改原存档。

  用法：双击运行；或
        powershell -ExecutionPolicy Bypass -File "backup\BACKUP-存档备份.ps1"
#>
$ErrorActionPreference = 'Stop'
$SaveDir = Join-Path $env:USERPROFILE 'AppData\LocalLow\SunBorn\ReverseCollapse'
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$Stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$Dest = Join-Path $Here "save-$Stamp"

Write-Host "存档目录 : $SaveDir"
Write-Host "备份到   : $Dest"

if (-not (Test-Path $SaveDir)) { Write-Host "[失败] 找不到存档目录" -ForegroundColor Red; exit 1 }

$proc = Get-Process ReverseCollapse -ErrorAction SilentlyContinue
if ($proc) {
    Write-Host "[提示] 游戏正在运行，备份的是当前时刻的存档文件（建议退出游戏后再备份一次最稳妥）。" -ForegroundColor Yellow
}

New-Item -ItemType Directory -Force -Path $Dest | Out-Null
# Player*.log 被游戏占用且不是存档内容，直接排除
robocopy $SaveDir $Dest /E /COPY:DAT /R:1 /W:1 /XF "Player.log" "Player-prev.log" /NFL /NDL /NJH /NJS | Out-Null
if ($LASTEXITCODE -ge 8) { Write-Host "[失败] 复制出错，代码 $LASTEXITCODE" -ForegroundColor Red; exit 1 }

$files = Get-ChildItem $SaveDir -Recurse -File |
         Where-Object { $_.Name -notin @('Player.log', 'Player-prev.log') }

$man = foreach ($f in $files) {
    $h = $null
    try { $h = (Get-FileHash $f.FullName -Algorithm SHA256).Hash } catch { $h = 'LOCKED' }
    [pscustomobject]@{
        Rel       = $f.FullName.Substring($SaveDir.Length + 1)
        Size      = $f.Length
        Sha256    = $h
        LastWrite = $f.LastWriteTimeUtc.ToString('o')
    }
}
$man | Export-Csv (Join-Path $Dest 'manifest.csv') -NoTypeInformation -Encoding UTF8
$man | Export-Csv (Join-Path $Here 'save-manifest-latest.csv') -NoTypeInformation -Encoding UTF8

$bad = 0
foreach ($row in $man) {
    if ($row.Sha256 -eq 'LOCKED') { continue }
    $p = Join-Path $Dest $row.Rel
    if (-not (Test-Path $p)) { Write-Host "  缺失 $($row.Rel)" -ForegroundColor Red; $bad++; continue }
    if ((Get-FileHash $p -Algorithm SHA256).Hash -ne $row.Sha256) {
        Write-Host "  哈希不符 $($row.Rel)" -ForegroundColor Red; $bad++
    }
}

$zip = Join-Path $Here "save-$Stamp.zip"
Compress-Archive -Path (Join-Path $Dest '*') -DestinationPath $zip -CompressionLevel Optimal

Write-Host ""
if ($bad -eq 0) {
    Write-Host "[成功] $($man.Count) 个文件，全部校验一致。" -ForegroundColor Green
    Write-Host "        目录：$Dest"
    Write-Host "        压缩包：$zip"
    Write-Host "        清单：$Dest\manifest.csv"
} else {
    Write-Host "[警告] $bad 个文件校验失败，请关闭游戏后重试。" -ForegroundColor Red
}
Write-Host ""
Write-Host "要还原存档请运行：RESTORE-存档复原.ps1" -ForegroundColor Cyan
Start-Sleep -Seconds 2
