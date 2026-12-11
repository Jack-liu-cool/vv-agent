# tools/photoshop_auto.ps1
# VV-Agent "compose an image with instructions" helper.
#
# It talks to the installed Adobe Photoshop 2020 through COM (ProgID Photoshop.Application),
# builds the layout with ExtendScript (app.DoJavaScript), and exports a PNG (and optional PSD).
#
# Usage (Windows PowerShell 5.1):
#   powershell.exe -NoProfile -ExecutionPolicy Bypass -File tools\photoshop_auto.ps1 -Spec layout.json -Out out.png
#   powershell.exe -NoProfile -ExecutionPolicy Bypass -File tools\photoshop_auto.ps1 -Spec layout.json -Out out.png -Psd out.psd
#   powershell.exe -NoProfile -ExecutionPolicy Bypass -File tools\photoshop_auto.ps1 -Spec layout.json -Out out.png -DryRunJsx
#
# spec JSON (UTF-8):
# {
#   "width": 1600, "height": 1000,
#   "background": "#0b0f17",              // #RRGGBB or "white"/"black"/"transparent"
#   "title": "VV-Agent",                  // optional, drawn top-left, size 48
#   "images": [ {"path": "a.png", "x": 40, "y": 140, "w": 480, "h": 300}, ... ],
#   "texts":  [ {"text": "hello", "x": 40, "y": 60, "size": 28, "color": "#8ab4ff"}, ... ]
# }
# Relative image paths are resolved against the spec file directory (then the current directory).
#
# Behaviour:
#   - Layers: background (filled) -> images (in array order) -> texts (in array order).
#   - Image w/h <= 0 means "keep natural size"; x/y is the top-left corner of the placed image.
#   - Successful run prints one ASCII-safe JSON line to stdout:
#       {"ok":true,"out":"...","psd":"...","jsx":"...","images":3,"texts":2,"width":1600,"height":1000,"elapsedSec":42.1}
#   - The generated ExtendScript is always written next to -Out (same base name, .jsx) so it can be
#     re-run manually in Photoshop (File > Scripts > Browse...) if COM automation is unavailable:
#       {"ok":false,"error":"...","hresult":"...","jsx":"...","fallback":"open the .jsx in Photoshop ..."}
#   - Exit codes: 0 ok, 1 layout/execution error, 2 COM automation unavailable (JSX fallback written), 3 bad arguments.
#   - Cleanup: when this script launched Photoshop itself, it terminates that process with
#     taskkill /PID <pid> /T /F right after the script finishes (COM app.Quit() can hang forever on
#     machines with Adobe security components, so it is intentionally not used). If Photoshop was
#     already running before the call, it is left untouched unless -QuitPhotoshop is given.
#   - A watchdog job force-kills the launched Photoshop if app.DoJavaScript hangs longer than -TimeoutSec.
#   - This file is ASCII-only so Windows PowerShell 5.1 (ANSI default) parses it reliably.

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$Spec,

    [Parameter(Mandatory = $true)]
    [string]$Out,

    [string]$Psd = '',

    # How long to wait for Photoshop COM start + script execution (seconds); a watchdog
    # job force-kills the launched Photoshop if app.DoJavaScript hangs past this.
    [int]$TimeoutSec = 240,

    # Only generate the ExtendScript file, do not launch Photoshop.
    [switch]$DryRunJsx,

    # Do not terminate the Photoshop process even if this script started it.
    [switch]$KeepPhotoshop,

    # Also terminate Photoshop even if it was already running before this call
    # (DANGEROUS: may discard the user's open documents / unsaved work).
    [switch]$QuitPhotoshop,

    # Do not delete the temp .jsx (it is kept by default for debugging; this switch is reserved).
    [switch]$KeepJsx
)

$ErrorActionPreference = 'Stop'
$script:ElapsedWatch = [System.Diagnostics.Stopwatch]::StartNew()

function Write-Err([string]$msg) { [Console]::Error.WriteLine($msg) }

function Fail([string]$msg, [int]$code = 1) {
    Write-Err $msg
    exit $code
}

# ------------------------------------------------------------------ helpers
function ConvertTo-JsLiteral([string]$s) {
    if ($null -eq $s) { return '""' }
    $escaped = $s.Replace('\', '\\')
    $escaped = $escaped.Replace('"', '\"')
    $escaped = $escaped.Replace("`r", '\r')
    $escaped = $escaped.Replace("`n", '\n')
    $escaped = $escaped.Replace("`t", '\t')
    return '"' + $escaped + '"'
}

function ConvertTo-JsNumber($v, [double]$default = 0) {
    $d = 0.0
    if ($null -eq $v) { return $default.ToString([System.Globalization.CultureInfo]::InvariantCulture) }
    if (-not [double]::TryParse([string]$v, [System.Globalization.NumberStyles]::Float, [System.Globalization.CultureInfo]::InvariantCulture, [ref]$d)) {
        return $default.ToString([System.Globalization.CultureInfo]::InvariantCulture)
    }
    return $d.ToString([System.Globalization.CultureInfo]::InvariantCulture)
}

function ConvertTo-JsPath([string]$p) {
    return (ConvertTo-JsLiteral ($p.Replace('\', '/')))
}

function ConvertTo-HexColor([string]$color, [string]$default = 'FFFFFF') {
    if ([string]::IsNullOrWhiteSpace($color)) { return $default }
    $c = $color.Trim()
    $named = @{
        'white'       = 'FFFFFF'
        'black'       = '000000'
        'red'         = 'FF0000'
        'green'       = '00FF00'
        'blue'        = '0000FF'
        'gray'        = '808080'
        'grey'        = '808080'
        'transparent' = ''
    }
    $lower = $c.ToLowerInvariant()
    if ($named.ContainsKey($lower)) { return $named[$lower] }
    if ($c.StartsWith('#')) {
        $h = $c.Substring(1).ToUpperInvariant()
        $re = '^[0-9A-F]{3}$|^[0-9A-F]{6}$|^[0-9A-F]{8}$'
        if ($h -match $re) {
            if ($h.Length -eq 3) { $h = '' + $h[0] + $h[0] + $h[1] + $h[1] + $h[2] + $h[2] }
            if ($h.Length -eq 8) { $h = $h.Substring(0, 6) }
            return $h
        }
    }
    return $default
}

function Resolve-ImagePath([string]$p, [string]$specDir) {
    if ([string]::IsNullOrWhiteSpace($p)) { return '' }
    $candidate = $p
    if (-not [System.IO.Path]::IsPathRooted($candidate)) {
        $candidate = Join-Path $specDir $p
    }
    $candidate = [System.IO.Path]::GetFullPath($candidate)
    if (-not (Test-Path -LiteralPath $candidate -PathType Leaf)) { return '' }
    return $candidate
}

# ------------------------------------------------------------------ read + validate spec
try {
    $specFull = (Resolve-Path -LiteralPath $Spec -ErrorAction Stop).ProviderPath
} catch {
    Fail "spec not found: $Spec" 3
}
try {
    $raw = [System.IO.File]::ReadAllText($specFull, [System.Text.Encoding]::UTF8)
    $specObj = $raw | ConvertFrom-Json
} catch {
    Fail ("spec is not valid JSON: " + $_.Exception.Message) 3
}
if ($null -eq $specObj) { Fail 'spec is empty' 3 }

$specDir = Split-Path -Parent $specFull
$width = [double]($specObj.width)
$height = [double]($specObj.height)
if ($width -le 0 -or $height -le 0) { Fail 'spec.width / spec.height must be positive numbers' 3 }
if ($width -gt 30000 -or $height -gt 30000) { Fail 'spec.width / spec.height must be <= 30000' 3 }

$bgHex = ConvertTo-HexColor ([string]$specObj.background) 'FFFFFF'
$bgTransparent = $false
if ($specObj.background -and ([string]$specObj.background).Trim().ToLowerInvariant() -eq 'transparent') { $bgTransparent = $true }

$outFull = [System.IO.Path]::GetFullPath($Out)
$outDir = Split-Path -Parent $outFull
if (-not (Test-Path -LiteralPath $outDir)) { New-Item -ItemType Directory -Force -Path $outDir | Out-Null }
if ([System.IO.Path]::GetExtension($outFull).ToLowerInvariant() -ne '.png') { $outFull = $outFull + '.png' }

$psdFull = ''
if (-not [string]::IsNullOrWhiteSpace($Psd)) {
    $psdFull = [System.IO.Path]::GetFullPath($Psd)
    $psdDir = Split-Path -Parent $psdFull
    if (-not (Test-Path -LiteralPath $psdDir)) { New-Item -ItemType Directory -Force -Path $psdDir | Out-Null }
    if ([System.IO.Path]::GetExtension($psdFull).ToLowerInvariant() -ne '.psd') { $psdFull = $psdFull + '.psd' }
}

$images = @()
if ($specObj.images) {
    foreach ($im in @($specObj.images)) {
        $p = Resolve-ImagePath ([string]$im.path) $specDir
        if ([string]::IsNullOrEmpty($p)) { Fail ("image not found: " + [string]$im.path + " (resolved from " + $specDir + ")") 3 }
        $images += [ordered]@{
            path = $p
            x    = [double]$im.x
            y    = [double]$im.y
            w    = [double]$im.w
            h    = [double]$im.h
        }
    }
}
$texts = @()
if ($specObj.texts) {
    foreach ($tx in @($specObj.texts)) {
        if ([string]::IsNullOrEmpty([string]$tx.text)) { continue }
        $texts += [ordered]@{
            text  = [string]$tx.text
            x     = [double]$tx.x
            y     = [double]$tx.y
            size  = if ($tx.size) { [double]$tx.size } else { 24.0 }
            color = ConvertTo-HexColor ([string]$tx.color) 'FFFFFF'
        }
    }
}
$title = ''
if ($specObj.title) { $title = [string]$specObj.title }

# ------------------------------------------------------------------ build the ExtendScript
$jsx = New-Object System.Text.StringBuilder
# NOTE: no "#target photoshop" line on purpose - the file is UTF-8 with BOM (for Chinese
# text) and #target must be the very first characters; running via File > Scripts or
# app.DoJavaScript() does not need it.
[void]$jsx.AppendLine('(function () {')
[void]$jsx.AppendLine('  var oldDialogs = app.displayDialogs;')
[void]$jsx.AppendLine('  var oldUnits = app.preferences.rulerUnits;')
[void]$jsx.AppendLine('  try {')
[void]$jsx.AppendLine('    app.displayDialogs = DialogModes.NO;')
[void]$jsx.AppendLine('    app.preferences.rulerUnits = Units.PIXELS;')
$mode = if ($bgTransparent) { 'NewDocumentMode.RGB, DocumentFill.TRANSPARENT' } else { 'NewDocumentMode.RGB, DocumentFill.WHITE' }
[void]$jsx.AppendLine(('    var doc = app.documents.add({0}, {1}, 72, "VV-Agent Compose", {2}, 1.0, BitsPerChannelType.EIGHT, "sRGB IEC61966-2.1");' -f `
            (ConvertTo-JsNumber $width), (ConvertTo-JsNumber $height), $mode))
[void]$jsx.AppendLine('    function hexColor(hex) { var c = new SolidColor(); try { c.rgb.hexValue = hex; } catch (e) { c.rgb.hexValue = "FFFFFF"; } return c; }')
[void]$jsx.AppendLine('    function fillBackground(hex) {')
[void]$jsx.AppendLine('      var layer = doc.artLayers.add();')
[void]$jsx.AppendLine('      layer.name = "background";')
[void]$jsx.AppendLine('      doc.selection.selectAll();')
[void]$jsx.AppendLine('      doc.selection.fill(hexColor(hex));')
[void]$jsx.AppendLine('      doc.selection.deselect();')
[void]$jsx.AppendLine('    }')
[void]$jsx.AppendLine('    function placeImage(path, x, y, w, h, idx) {')
[void]$jsx.AppendLine('      var f = new File(path);')
[void]$jsx.AppendLine('      if (!f.exists) throw new Error("image not found: " + path);')
[void]$jsx.AppendLine('      var src = app.open(f);')
[void]$jsx.AppendLine('      app.displayDialogs = DialogModes.NO;')
[void]$jsx.AppendLine('      src.selection.selectAll();')
[void]$jsx.AppendLine('      src.selection.copy();')
[void]$jsx.AppendLine('      src.close(SaveOptions.DONOTSAVECHANGES);')
[void]$jsx.AppendLine('      app.activeDocument = doc;')
[void]$jsx.AppendLine('      doc.paste();')
[void]$jsx.AppendLine('      var layer = doc.activeLayer;')
[void]$jsx.AppendLine('      layer.name = "image-" + idx;')
[void]$jsx.AppendLine('      var b = layer.bounds;')
[void]$jsx.AppendLine('      var cw = b[2].as("px") - b[0].as("px");')
[void]$jsx.AppendLine('      var ch = b[3].as("px") - b[1].as("px");')
[void]$jsx.AppendLine('      if (w > 0 && h > 0 && cw > 0 && ch > 0) {')
[void]$jsx.AppendLine('        layer.resize(new UnitValue(w / cw * 100, "percent"), new UnitValue(h / ch * 100, "percent"));')
[void]$jsx.AppendLine('      }')
[void]$jsx.AppendLine('      var b2 = layer.bounds;')
[void]$jsx.AppendLine('      layer.translate(new UnitValue(x - b2[0].as("px"), "px"), new UnitValue(y - b2[1].as("px"), "px"));')
[void]$jsx.AppendLine('      return layer;')
[void]$jsx.AppendLine('    }')
[void]$jsx.AppendLine('    function addText(txt, x, y, size, hex, name) {')
[void]$jsx.AppendLine('      var layer = doc.artLayers.add();')
[void]$jsx.AppendLine('      layer.kind = LayerKind.TEXT;')
[void]$jsx.AppendLine('      layer.name = name;')
[void]$jsx.AppendLine('      var ti = layer.textItem;')
[void]$jsx.AppendLine('      ti.kind = TextType.POINTTEXT;')
[void]$jsx.AppendLine('      ti.contents = txt;')
[void]$jsx.AppendLine('      ti.size = new UnitValue(size, "px");')
[void]$jsx.AppendLine('      ti.color = hexColor(hex);')
[void]$jsx.AppendLine('      ti.justification = Justification.LEFT;')
[void]$jsx.AppendLine('      ti.position = [new UnitValue(x, "px"), new UnitValue(y, "px")];')
[void]$jsx.AppendLine('      return layer;')
[void]$jsx.AppendLine('    }')

if (-not $bgTransparent) {
    [void]$jsx.AppendLine(('    fillBackground({0});' -f (ConvertTo-JsLiteral $bgHex)))
}

$imgIdx = 0
foreach ($im in $images) {
    $imgIdx++
    [void]$jsx.AppendLine(('    placeImage({0}, {1}, {2}, {3}, {4}, {5});' -f `
                (ConvertTo-JsPath $im.path), (ConvertTo-JsNumber $im.x), (ConvertTo-JsNumber $im.y), `
                (ConvertTo-JsNumber $im.w), (ConvertTo-JsNumber $im.h), $imgIdx))
}

if ($title) {
    [void]$jsx.AppendLine(('    addText({0}, 40, 40, 48, "FFFFFF", "title");' -f (ConvertTo-JsLiteral $title)))
}
$textIdx = 0
foreach ($tx in $texts) {
    $textIdx++
    [void]$jsx.AppendLine(('    addText({0}, {1}, {2}, {3}, {4}, "text-{5}");' -f `
                (ConvertTo-JsLiteral $tx.text), (ConvertTo-JsNumber $tx.x), (ConvertTo-JsNumber $tx.y), `
                (ConvertTo-JsNumber $tx.size), (ConvertTo-JsLiteral $tx.color), $textIdx))
}

[void]$jsx.AppendLine(('    var pngFile = new File({0});' -f (ConvertTo-JsPath $outFull)))
[void]$jsx.AppendLine('    var pngOpts = new ExportOptionsSaveForWeb();')
[void]$jsx.AppendLine('    pngOpts.format = SaveDocumentType.PNG;')
[void]$jsx.AppendLine('    pngOpts.PNG8 = false;')
[void]$jsx.AppendLine('    pngOpts.transparency = true;')
[void]$jsx.AppendLine('    doc.exportDocument(pngFile, ExportType.SAVEFORWEB, pngOpts);')
if ($psdFull) {
    [void]$jsx.AppendLine(('    var psdFile = new File({0});' -f (ConvertTo-JsPath $psdFull)))
    [void]$jsx.AppendLine('    var psdOpts = new PhotoshopSaveOptions();')
    [void]$jsx.AppendLine('    psdOpts.layers = true;')
    [void]$jsx.AppendLine('    psdOpts.embedColorProfile = true;')
    [void]$jsx.AppendLine('    doc.saveAs(psdFile, psdOpts, true, Extension.LOWERCASE);')
}
[void]$jsx.AppendLine('    doc.close(SaveOptions.DONOTSAVECHANGES);')
[void]$jsx.AppendLine('    app.preferences.rulerUnits = oldUnits;')
[void]$jsx.AppendLine('    app.displayDialogs = oldDialogs;')
[void]$jsx.AppendLine('    return "OK";')
[void]$jsx.AppendLine('  } catch (e) {')
[void]$jsx.AppendLine('    try { app.preferences.rulerUnits = oldUnits; } catch (e2) {}')
[void]$jsx.AppendLine('    try { app.displayDialogs = oldDialogs; } catch (e3) {}')
[void]$jsx.AppendLine('    return "ERR:" + e.message + " (line " + (e.line || 0) + ")";')
[void]$jsx.AppendLine('  }')
[void]$jsx.AppendLine('})();')
$jsxText = $jsx.ToString()

$jsxPath = [System.IO.Path]::Combine($outDir, ([System.IO.Path]::GetFileNameWithoutExtension($outFull) + '.jsx'))
$jsxEncoding = New-Object System.Text.UTF8Encoding($true)
[System.IO.File]::WriteAllText($jsxPath, $jsxText, $jsxEncoding)

if ($DryRunJsx) {
    $payload = [ordered]@{ ok = $true; dryRun = 'jsx-only'; jsx = $jsxPath; images = $images.Count; texts = $texts.Count; width = $width; height = $height }
    Write-Output ($payload | ConvertTo-Json -Compress)
    exit 0
}

# ------------------------------------------------------------------ run through COM
$psWasRunning = $false
$psPidsBefore = @()
try {
    $psPidsBefore = @(Get-Process Photoshop -ErrorAction SilentlyContinue | ForEach-Object { $_.Id })
    $psWasRunning = $psPidsBefore.Count -gt 0
} catch { }

$app = $null
try {
    $app = New-Object -ComObject Photoshop.Application
} catch {
    $ex = $_.Exception
    $hr = ''
    try { $hr = ('0x{0:X8}' -f $ex.HResult) } catch { }
    $payload = [ordered]@{
        ok      = $false
        error   = 'Photoshop COM automation unavailable: ' + $ex.Message
        hresult = $hr
        jsx     = $jsxPath
        fallback = 'Open Photoshop > File > Scripts > Browse, select the generated .jsx file, then run it manually.'
    }
    Write-Output ($payload | ConvertTo-Json -Compress)
    Write-Err ('Photoshop COM unavailable: ' + $ex.Message + ' hresult=' + $hr)
    exit 2
}

# Photoshop 2020 can block forever on app.Quit() on machines with Adobe security components
# (observed on this host), so: run synchronously, then terminate the launched process with
# taskkill. A watchdog job kills it too if app.DoJavaScript hangs longer than -TimeoutSec.
$newPsPids = @()
try { $newPsPids = @(Get-Process Photoshop -ErrorAction SilentlyContinue | Where-Object { $psPidsBefore -notcontains $_.Id } | ForEach-Object { $_.Id }) } catch { }
if ($newPsPids.Count -eq 0) {
    Start-Sleep -Milliseconds 1000
    try { $newPsPids = @(Get-Process Photoshop -ErrorAction SilentlyContinue | Where-Object { $psPidsBefore -notcontains $_.Id } | ForEach-Object { $_.Id }) } catch { }
}

$watchdog = $null
if ($newPsPids.Count -gt 0) {
    try {
        $watchdog = Start-Job -ScriptBlock {
            param($pids, $seconds)
            Start-Sleep -Seconds $seconds
            foreach ($p in $pids) {
                try { Start-Process -FilePath 'taskkill.exe' -ArgumentList @('/PID', [string]$p, '/T', '/F') -WindowStyle Hidden -Wait | Out-Null } catch { }
            }
        } -ArgumentList $newPsPids, ([math]::Max(30, $TimeoutSec))
    } catch { $watchdog = $null }
}

$resultText = ''
$comError = $null
try {
    $resultText = [string]$app.DoJavaScript($jsxText, $null, 1)
} catch {
    $comError = $_
} finally {
    if ($null -ne $watchdog) {
        try { Stop-Job -Job $watchdog -ErrorAction SilentlyContinue } catch { }
        try { Remove-Job -Job $watchdog -Force -ErrorAction SilentlyContinue } catch { }
    }
}

# terminate the Photoshop process(es) started by this script (same logic for success and failure)
$killedPids = @()
$wantKill = ((-not $psWasRunning) -and (-not $KeepPhotoshop)) -or $QuitPhotoshop
if ($wantKill) {
    $targets = @()
    if ($QuitPhotoshop) { $targets = @(Get-Process Photoshop -ErrorAction SilentlyContinue) }
    else { $targets = @(Get-Process Photoshop -ErrorAction SilentlyContinue | Where-Object { $psPidsBefore -notcontains $_.Id }) }
    foreach ($psProc in $targets) {
        try {
            Start-Process -FilePath 'taskkill.exe' -ArgumentList @('/PID', [string]$psProc.Id, '/T', '/F') -WindowStyle Hidden -Wait | Out-Null
            $killedPids += $psProc.Id
        } catch { Write-Err ('Photoshop cleanup failed (ignored): ' + $_.Exception.Message) }
    }
}
try { [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($app) } catch { }

if ($null -ne $comError) {
    $ex = $comError.Exception
    $hr = ''
    try { $hr = ('0x{0:X8}' -f $ex.HResult) } catch { }
    $payload = [ordered]@{
        ok      = $false
        error   = 'Photoshop DoJavaScript failed: ' + $ex.Message
        hresult = $hr
        jsx     = $jsxPath
        fallback = 'Open Photoshop > File > Scripts > Browse, select the generated .jsx file, then run it manually.'
    }
    Write-Output ($payload | ConvertTo-Json -Compress)
    Write-Err ('Photoshop DoJavaScript failed: ' + $ex.Message + ' hresult=' + $hr)
    exit 1
}

$ok = ($resultText -eq 'OK') -or ($resultText -like 'OK*')
if (-not $ok) {
    $payload = [ordered]@{
        ok       = $false
        error    = 'ExtendScript error: ' + [string]$resultText
        jsx      = $jsxPath
        psd      = $psdFull
        photoshopKilled = $killedPids.Count
        fallback = 'Open Photoshop > File > Scripts > Browse, select the generated .jsx file, then run it manually.'
    }
    Write-Output ($payload | ConvertTo-Json -Compress)
    Write-Err ('ExtendScript error: ' + [string]$resultText)
    exit 1
}

$outInfo = Get-Item -LiteralPath $outFull -ErrorAction SilentlyContinue
$payload = [ordered]@{
    ok         = $true
    out        = $outFull
    outSize    = if ($outInfo) { $outInfo.Length } else { 0 }
    psd        = $psdFull
    jsx        = $jsxPath
    images     = $images.Count
    texts      = $texts.Count
    width      = $width
    height     = $height
    photoshopKilled = $killedPids.Count
    elapsedSec = [math]::Round($script:ElapsedWatch.Elapsed.TotalSeconds, 1)
}
Write-Output ($payload | ConvertTo-Json -Compress)
exit 0
