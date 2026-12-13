param(
  [Parameter(Mandatory=$true)][string]$Out,
  [string]$Process = 'WhatsApp.Root'
)
<#
Grab ONLY one desktop app's main window rectangle (physical pixels) to a PNG: nothing else on the screen.
Used for the "mobile view" of a desktop app (WhatsApp Desktop narrowed to a phone shape, WebView zoom 150%).

  powershell -NoProfile -ExecutionPolicy Bypass -File tools/window_grab.ps1 -Out work/<slug>/media/web/raw/01.png [-Process WhatsApp.Root]

Then import the PNG like any shot:
  python -I tools/chrome_shots.py import work/<slug> work/<slug>/media/web/raw/01.png --name bot_01 --kind app
Measured 13.12.2026: WhatsApp window 860x1370 on a 2560x1440 screen at zoom 150% -> single-pane phone layout;
chat pane cropped to 755x1302. The window must be on screen and not covered (CopyFromScreen copies what is visible).
#>
Add-Type -AssemblyName System.Drawing
Add-Type @'
using System; using System.Runtime.InteropServices;
public class GW {
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  public struct RECT { public int L, T, R, B; }
}
'@
$p = Get-Process -Name $Process -ErrorAction Stop | Where-Object { $_.MainWindowHandle -ne 0 } | Select-Object -First 1
if (-not $p) { throw "no visible main window for process '$Process'" }
$h = $p.MainWindowHandle
$r = New-Object GW+RECT; [void][GW]::GetWindowRect($h, [ref]$r)
$w = $r.R - $r.L; $hh = $r.B - $r.T
$bmp = New-Object System.Drawing.Bitmap $w, $hh
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.CopyFromScreen($r.L, $r.T, 0, 0, (New-Object System.Drawing.Size $w, $hh))
$g.Dispose()
$dir = Split-Path -Parent $Out; if ($dir -and -not (Test-Path $dir)) { New-Item -ItemType Directory -Force $dir | Out-Null }
$bmp.Save($Out, [System.Drawing.Imaging.ImageFormat]::Png); $bmp.Dispose()
"saved $Out  rect $($r.L),$($r.T) size ${w}x${hh}"
