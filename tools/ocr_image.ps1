# tools/ocr_image.ps1
# Offline image OCR for VV-Agent, using the built-in Windows.Media.Ocr engine.
# No network, no third-party binaries: Windows 10/11 OCR (installed language pack, e.g. zh-Hans-CN).
#
# Usage:
#   powershell.exe -NoProfile -ExecutionPolicy Bypass -File tools\ocr_image.ps1 -Path <image> -Out <txt>
#   powershell.exe -NoProfile -ExecutionPolicy Bypass -File tools\ocr_image.ps1 -Path shot.png -Out shot.txt -Language zh-Hans-CN
#
# Notes:
#   - Input: png / jpg / jpeg / bmp / tif / tiff / gif / webp (whatever Windows imaging can decode).
#   - Output: UTF-8 (no BOM) plain text, one OCR line per line.
#   - Small images are upscaled (bicubic) before OCR to improve accuracy; -Scale 0 = auto.
#   - On success a single ASCII-safe JSON line goes to stdout:
#       {"ok":true,"out":"...","chars":123,"lines":12,"language":"zh-Hans-CN","scale":2}
#   - On failure: Chinese-free error text on stderr, exit code 1.
#   - This file is intentionally ASCII-only so Windows PowerShell 5.1 (ANSI default) parses it reliably.

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$Path,

    [Parameter(Mandatory = $true)]
    [string]$Out,

    # OCR language tag. Empty = user profile languages.
    [string]$Language = 'zh-Hans-CN',

    # 0 = auto (upscale small images to ~1600px wide, cap 4000px), 1 = no scaling, >1 = explicit factor.
    [double]$Scale = 0,

    # Keep the temporary upscaled image next to the output (for debugging).
    [switch]$KeepTemp,

    # Do not strip spaces that Windows OCR inserts between CJK characters.
    [switch]$NoCleanup
)

$ErrorActionPreference = 'Stop'

function Write-Err([string]$msg) {
    [Console]::Error.WriteLine($msg)
}

function Fail([string]$msg, [int]$code = 1) {
    Write-Err $msg
    exit $code
}

# ---------------------------------------------------------------- validate input
$imgPath = $null
try {
    $imgPath = (Resolve-Path -LiteralPath $Path -ErrorAction Stop).ProviderPath
} catch {
    Fail "input image not found: $Path"
}
if (-not (Test-Path -LiteralPath $imgPath -PathType Leaf)) { Fail "input is not a file: $imgPath" }

$outPath = $Out
$outDir = Split-Path -Parent $outPath
if ([string]::IsNullOrEmpty($outDir)) { $outDir = (Get-Location).ProviderPath }
if (-not (Test-Path -LiteralPath $outDir)) { New-Item -ItemType Directory -Force -Path $outDir | Out-Null }
$outPath = [System.IO.Path]::GetFullPath($outPath)

# ---------------------------------------------------------------- WinRT plumbing
Add-Type -AssemblyName System.Runtime.WindowsRuntime
Add-Type -AssemblyName System.Drawing

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
        $_.Name -eq 'AsTask' -and
        $_.GetParameters().Count -eq 1 -and
        $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
    })[0]
if ($null -eq $asTaskGeneric) { Fail 'System.Runtime.WindowsRuntime AsTask(IAsyncOperation<T>) not found' }

function Await-Op($op, [Type]$resultType) {
    $task = $asTaskGeneric.MakeGenericMethod($resultType).Invoke($null, @($op))
    [void]$task.Wait(-1)
    return $task.Result
}

# force WinRT type resolution (ContentType=WindowsRuntime projections)
[Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime] | Out-Null
[Windows.Storage.FileAccessMode, Windows.Storage, ContentType = WindowsRuntime] | Out-Null
[Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType = WindowsRuntime] | Out-Null
[Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics.Imaging, ContentType = WindowsRuntime] | Out-Null
[Windows.Media.Ocr.OcrEngine, Windows.Media.Ocr, ContentType = WindowsRuntime] | Out-Null
[Windows.Globalization.Language, Windows.Globalization, ContentType = WindowsRuntime] | Out-Null

# ---------------------------------------------------------------- optional upscale
$ocrInput = $imgPath
$tmpImage = $null
$usedScale = 1.0
try {
    $bmp = [System.Drawing.Image]::FromFile($imgPath)
    $w = $bmp.Width
    $h = $bmp.Height
    $bmp.Dispose()

    if ($Scale -le 0) {
        if ($w -lt 900) { $usedScale = 2.0 }
        elseif ($w -lt 1600) { $usedScale = 1.5 }
        else { $usedScale = 1.0 }
        # never exceed the OCR engine hard limit
        while (($w * $usedScale) -gt 9000 -or ($h * $usedScale) -gt 9000) { $usedScale = $usedScale / 2.0 }
    } else {
        $usedScale = $Scale
    }

    if ($usedScale -gt 1.001) {
        $tmpImage = [System.IO.Path]::Combine($outDir, ([System.IO.Path]::GetFileNameWithoutExtension($outPath) + '.ocr-tmp.png'))
        $src = [System.Drawing.Image]::FromFile($imgPath)
        $nw = [int][math]::Round($src.Width * $usedScale)
        $nh = [int][math]::Round($src.Height * $usedScale)
        $scaled = New-Object System.Drawing.Bitmap $nw, $nh
        $g = [System.Drawing.Graphics]::FromImage($scaled)
        $g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
        $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::HighQuality
        $g.PixelOffsetMode = [System.Drawing.Drawing2D.PixelOffsetMode]::HighQuality
        $g.DrawImage($src, 0, 0, $nw, $nh)
        $g.Dispose()
        $src.Dispose()
        $scaled.Save($tmpImage, [System.Drawing.Imaging.ImageFormat]::Png)
        $scaled.Dispose()
        $ocrInput = $tmpImage
    }
} catch {
    # scaling is best-effort; fall back to the original file
    if ($tmpImage -and (Test-Path -LiteralPath $tmpImage)) { Remove-Item -LiteralPath $tmpImage -Force -ErrorAction SilentlyContinue }
    $tmpImage = $null
    $ocrInput = $imgPath
    $usedScale = 1.0
}

# ---------------------------------------------------------------- pick OCR engine
$engine = $null
$usedLanguage = ''
try {
    if ($Language) {
        $lang = New-Object Windows.Globalization.Language($Language)
        $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
        if ($null -ne $engine) { $usedLanguage = $Language }
    }
} catch {
    $engine = $null
}
if ($null -eq $engine) {
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
    $usedLanguage = 'user-profile'
}
if ($null -eq $engine) {
    Fail 'no OCR engine available: install a Windows language pack with OCR support (Settings > Time & Language)'
}

# ---------------------------------------------------------------- run OCR
try {
    $file = Await-Op ([Windows.Storage.StorageFile]::GetFileFromPathAsync($ocrInput)) ([Windows.Storage.StorageFile])
    $stream = Await-Op ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
    $decoder = Await-Op ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $softwareBitmap = Await-Op ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    $result = Await-Op ($engine.RecognizeAsync($softwareBitmap)) ([Windows.Media.Ocr.OcrResult])

    $lines = New-Object System.Collections.Generic.List[string]
    foreach ($line in $result.Lines) {
        $t = $line.Text
        if ($null -ne $t) { [void]$lines.Add($t) }
    }
    $text = [string]::Join("`r`n", $lines)

    # Windows OCR inserts a space between every Chinese character; drop only the
    # intra-line spaces between CJK characters / CJK punctuation (never touch line breaks).
    # All CJK punctuation is written as \uXXXX escapes so this file stays ASCII-only.
    if (-not $NoCleanup) {
        $cjk = '[\u4e00-\u9fff]'
        $cjkPunct = '[\uFF0C\u3002\uFF01\uFF1F\uFF1B\uFF1A\u3001\uFF09\u300D\u300F\u3011\u300B\u2026\u2014]'
        $cjkOpen = '[\uFF08\u300C\u300E\u3010\u300A]'
        $text = [regex]::Replace($text, '(?<=' + $cjk + ')[ \t]+(?=' + $cjk + ')', '')
        $text = [regex]::Replace($text, '(?<=' + $cjk + ')[ \t]+(?=' + $cjkPunct + ')', '')
        $text = [regex]::Replace($text, '(?<=' + $cjkPunct + ')[ \t]+(?=' + $cjk + ')', '')
        $text = [regex]::Replace($text, '(?<=' + $cjkOpen + ')[ \t]+(?=' + $cjk + ')', '')
        $text = [regex]::Replace($text, '(?<=' + $cjkPunct + ')[ \t]+(?=[A-Za-z0-9])', '')
        $text = [regex]::Replace($text, '(?<=[A-Za-z0-9])[ \t]+(?=' + $cjkPunct + ')', '')
    }

    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($outPath, $text, $utf8NoBom)

    if ($null -ne $tmpImage -and (Test-Path -LiteralPath $tmpImage) -and -not $KeepTemp) {
        Remove-Item -LiteralPath $tmpImage -Force -ErrorAction SilentlyContinue
    }

    $payload = [ordered]@{
        ok       = $true
        out      = $outPath
        chars    = $text.Length
        lines    = $lines.Count
        language = $usedLanguage
        scale    = $usedScale
    }
    Write-Output ($payload | ConvertTo-Json -Compress)
    exit 0
} catch {
    if ($null -ne $tmpImage -and (Test-Path -LiteralPath $tmpImage) -and -not $KeepTemp) {
        Remove-Item -LiteralPath $tmpImage -Force -ErrorAction SilentlyContinue
    }
    Fail ("OCR failed: " + $_.Exception.Message)
}
