param(
  [string]$TitleLike = 'Hybrid Probe',
  [string]$OutDir = (Join-Path $PSScriptRoot 'evidence'),
  [switch]$ListOnly,
  [switch]$PrintWindow
)
# Windows-host-side probe: enumerate top-level Win32 windows whose title matches the
# probe app and capture ONLY that window's rectangle from the desktop.
# Context: WSLg presents Wayland/X11 Linux windows as Windows windows; this tests whether
# a host-side screenshot fallback is possible for WSLg (not portable to plain Linux).
Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName System.Windows.Forms
Add-Type @"
using System;
using System.Text;
using System.Collections.Generic;
using System.Runtime.InteropServices;
public class WinProbe {
  public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc cb, IntPtr lParam);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowText(IntPtr hWnd, StringBuilder sb, int max);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetClassName(IntPtr hWnd, StringBuilder sb, int max);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hWnd);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT r);
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint pid);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
  [DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr hWnd, IntPtr hdcBlt, uint nFlags);
  public struct RECT { public int Left, Top, Right, Bottom; }
  public static List<string> Find(string titleLike) {
    var res = new List<string>();
    EnumWindows((h, l) => {
      if (!IsWindowVisible(h)) return true;
      var sb = new StringBuilder(1024);
      GetWindowText(h, sb, 1024);
      string t = sb.ToString();
      if (t.IndexOf(titleLike, StringComparison.OrdinalIgnoreCase) >= 0) {
        var cn = new StringBuilder(256); GetClassName(h, cn, 256);
        RECT r; GetWindowRect(h, out r);
        uint pid; GetWindowThreadProcessId(h, out pid);
        res.Add(string.Format("{0}\t{1}\t{2}\t{3}\t{4}\t{5}\t{6}\t{7}", h.ToInt64(), pid, cn.ToString(), r.Left, r.Top, r.Right, r.Bottom, t));
      }
      return true;
    }, IntPtr.Zero);
    return res;
  }
}
"@
$found = [WinProbe]::Find($TitleLike)
if ($found.Count -eq 0) {
  Write-Output "NO WINDOWS matching '$TitleLike'"
  exit 0
}
$rows = @()
foreach ($line in $found) {
  $p = $line -split "`t", 9
  $row = [pscustomobject]@{ Handle = $p[0]; Pid = $p[1]; Class = $p[2]; Left = [int]$p[3]; Top = [int]$p[4]; Right = [int]$p[5]; Bottom = [int]$p[6]; Width = [int]$p[5] - [int]$p[3]; Height = [int]$p[6] - [int]$p[4]; Title = $p[7] }
  $rows += $row
}
$rows | Format-Table -AutoSize | Out-String | Write-Output
$jsonPath = Join-Path $OutDir 'winhost-windows.json'
$rows | ConvertTo-Json -Depth 3 | Set-Content -Encoding UTF8 $jsonPath
Write-Output "WROTE $jsonPath"
if ($ListOnly) { exit 0 }
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
foreach ($r in $rows) {
  if ($r.Width -le 20 -or $r.Height -le 20) { continue }
  $safe = ($r.Title -replace '[^A-Za-z0-9_-]', '_')
  if ($safe.Length -gt 60) { $safe = $safe.Substring(0, 60) }
  $prefix = if ($PrintWindow) { 'winhost-printwindow' } else { 'winhost-copyscreen' }
  $path = Join-Path $OutDir ("{0}-{1}.png" -f $prefix, $safe)
  try {
    $bmp = New-Object System.Drawing.Bitmap($r.Width, $r.Height)
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    if ($PrintWindow) {
      $hdc = $g.GetHdc()
      $ok = [WinProbe]::PrintWindow([IntPtr][long]$r.Handle, $hdc, 2)  # PW_RENDERFULLCONTENT
      $g.ReleaseHdc($hdc)
      Write-Output "PrintWindow(handle=$($r.Handle)) returned $ok"
    } else {
      $g.CopyFromScreen($r.Left, $r.Top, 0, 0, (New-Object System.Drawing.Size($r.Width, $r.Height)))
    }
    $g.Dispose()
    $bmp.Save($path, [System.Drawing.Imaging.ImageFormat]::Png)
    # quick non-black stats so we can tell a blank/occluded frame without opening it
    $small = New-Object System.Drawing.Bitmap($bmp, 40, 30)
    $sum = 0; $n = 0
    for ($yy = 0; $yy -lt 30; $yy += 3) { for ($xx = 0; $xx -lt 40; $xx += 3) { $c = $small.GetPixel($xx, $yy); $sum += ($c.R + $c.G + $c.B); $n++ } }
    $small.Dispose(); $bmp.Dispose()
    Write-Output "CAPTURED $path  ($($r.Width)x$($r.Height)) meanRGB=$( [math]::Round($sum / (3 * $n), 1))  window '$($r.Title)' pid=$($r.Pid) class=$($r.Class) rect=($($r.Left),$($r.Top))"
  } catch {
    Write-Output "CAPTURE FAILED for '$($r.Title)': $_"
  }
}
