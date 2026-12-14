# 生成修改器图标 rc_trainer.ico（256x256 PNG-in-ICO：深色圆角底 + 红十字 + 蓝色无限符号）
Add-Type -AssemblyName System.Drawing

$out  = 'D:\mwj\rc-bakery-trainer\rc_trainer.ico'
$prev = 'D:\mwj\rc-bakery-trainer\icon_preview.png'
$size = 256

$bmp = New-Object System.Drawing.Bitmap($size, $size)
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
$g.Clear([System.Drawing.Color]::Transparent)

# ---- 圆角深色底 ----
$rad = 44
$m = 8
$w = $size - $m
$h = $size - $m
$path = New-Object System.Drawing.Drawing2D.GraphicsPath
$path.AddArc($m, $m, $rad, $rad, 180, 90)
$path.AddArc(($w - $rad), $m, $rad, $rad, 270, 90)
$path.AddArc(($w - $rad), ($h - $rad), $rad, $rad, 0, 90)
$path.AddArc($m, ($h - $rad), $rad, $rad, 90, 90)
$path.CloseFigure()

$p1 = New-Object System.Drawing.Point($m, $m)
$p2 = New-Object System.Drawing.Point($w, $h)
$c1 = [System.Drawing.Color]::FromArgb(255, 40, 54, 72)
$c2 = [System.Drawing.Color]::FromArgb(255, 16, 22, 30)
$bg = New-Object System.Drawing.Drawing2D.LinearGradientBrush($p1, $p2, $c1, $c2)
$g.FillPath($bg, $path)

# ---- 红十字 ----
$red = New-Object System.Drawing.SolidBrush ([System.Drawing.Color]::FromArgb(255, 226, 62, 72))
$thick = 54
$arm = 136
$cx = [int]($size / 2)
$cy = [int]($size / 2) - 10
$g.FillRectangle($red, [int]($cx - $thick / 2), [int]($cy - $arm / 2), $thick, $arm)
$g.FillRectangle($red, [int]($cx - $arm / 2), [int]($cy - $thick / 2), $arm, $thick)

# ---- 蓝色 ∞ ----
$blue = New-Object System.Drawing.Pen ([System.Drawing.Color]::FromArgb(255, 110, 195, 255)), 15
$blue.StartCap = [System.Drawing.Drawing2D.LineCap]::Round
$blue.EndCap   = [System.Drawing.Drawing2D.LineCap]::Round
$yy = 212
$g.DrawArc($blue, 72, ($yy - 17), 56, 34, 180, 180)
$g.DrawArc($blue, 128, ($yy - 17), 56, 34, 0, 180)

$g.Dispose()

# ---- 预览 PNG ----
$bmp.Save($prev, [System.Drawing.Imaging.ImageFormat]::Png)

# ---- 统计像素，确认不是空白 ----
$opaque = 0; $redPx = 0; $bluePx = 0
for ($y = 0; $y -lt $size; $y += 3) {
    for ($x = 0; $x -lt $size; $x += 3) {
        $c = $bmp.GetPixel($x, $y)
        if ($c.A -gt 200) {
            $opaque++
            if ($c.R -gt 170 -and $c.G -lt 110 -and $c.B -lt 120) { $redPx++ }
            if ($c.B -gt 170 -and $c.R -lt 160) { $bluePx++ }
        }
    }
}

# ---- 打包成 ICO（PNG 压缩）----
$ms = New-Object System.IO.MemoryStream
$bmp.Save($ms, [System.Drawing.Imaging.ImageFormat]::Png)
$bmp.Dispose()
$png = $ms.ToArray()
$ms.Dispose()

$fs = [System.IO.File]::Create($out)
$bw = New-Object System.IO.BinaryWriter($fs)
$bw.Write([UInt16]0)
$bw.Write([UInt16]1)
$bw.Write([UInt16]1)
$bw.Write([byte]0)
$bw.Write([byte]0)
$bw.Write([byte]0)
$bw.Write([byte]0)
$bw.Write([UInt16]1)
$bw.Write([UInt16]32)
$bw.Write([UInt32]$png.Length)
$bw.Write([UInt32]22)
$bw.Write($png)
$bw.Flush(); $bw.Close(); $fs.Close()

"图标: $out ($([int]((Get-Item $out).Length/1KB)) KB)"
"预览: $prev"
"像素统计（3px 抽样）: 不透明=$opaque 红色=$redPx 蓝色=$bluePx"
