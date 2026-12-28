param(
  [string]$TitleLike = 'Hybrid Probe',
  [switch]$Restore,
  [string]$StateFile = (Join-Path $PSScriptRoot 'evidence\winhost-foreground.json')
)
# Bring a WSLg RAIL window to the Windows foreground (and optionally restore the previous
# foreground window). Used to test whether xdotool keyboard input needs the WSLg window
# to be the *active* window (WSLg gives XWayland focus based on the active RAIL window).
Add-Type @"
using System;
using System.Text;
using System.Runtime.InteropServices;
public class WinForeground {
  public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc cb, IntPtr lParam);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowText(IntPtr hWnd, StringBuilder sb, int max);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetClassName(IntPtr hWnd, StringBuilder sb, int max);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hWnd);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
  [DllImport("user32.dll")] public static extern bool BringWindowToTop(IntPtr hWnd);
  [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr hWnd);
  [DllImport("user32.dll")] public static extern void keybd_event(byte vk, byte scan, uint flags, UIntPtr extra);
  public static IntPtr Find(string titleLike) {
    IntPtr found = IntPtr.Zero;
    EnumWindows((h, l) => {
      if (!IsWindowVisible(h)) return true;
      var sb = new StringBuilder(1024); GetWindowText(h, sb, 1024);
      if (sb.ToString().IndexOf(titleLike, StringComparison.OrdinalIgnoreCase) >= 0) { found = h; return false; }
      return true;
    }, IntPtr.Zero);
    return found;
  }
  public static string Describe(IntPtr h) {
    if (h == IntPtr.Zero) return "<null>";
    var sb = new StringBuilder(1024); GetWindowText(h, sb, 1024);
    var cn = new StringBuilder(256); GetClassName(h, cn, 256);
    return string.Format("handle={0} class={1} title={2}", h.ToInt64(), cn, sb);
  }
  public static bool Activate(IntPtr h) {
    if (IsIconic(h)) ShowWindow(h, 9); // SW_RESTORE
    // Alt-key nudge is the classic workaround for foreground-lock restrictions.
    keybd_event(0x12, 0, 0, UIntPtr.Zero); keybd_event(0x12, 0, 2, UIntPtr.Zero);
    BringWindowToTop(h);
    return SetForegroundWindow(h);
  }
}
"@
New-Item -ItemType Directory -Force -Path (Split-Path $StateFile) | Out-Null
$prev = [WinForeground]::GetForegroundWindow()
if ($Restore) {
  if (Test-Path $StateFile) {
    $st = Get-Content $StateFile -Raw | ConvertFrom-Json
    $h = [IntPtr][long]$st.PreviousHandle
    $ok = [WinForeground]::Activate($h)
    Start-Sleep -Milliseconds 400
    Write-Output "RESTORE to $($st.PreviousTitle): activate=$ok now=$([WinForeground]::Describe([WinForeground]::GetForegroundWindow()))"
  } else { Write-Output "no state file to restore" }
  exit 0
}
Write-Output "BEFORE foreground: $([WinForeground]::Describe($prev))"
$h = [WinForeground]::Find($TitleLike)
if ($h -eq [IntPtr]::Zero) { Write-Output "NO WINDOW matching '$TitleLike'"; exit 1 }
$prevTitle = [WinForeground]::Describe($prev)
@"
{"PreviousHandle": $($prev.ToInt64()), "PreviousTitle": $(ConvertTo-Json $prevTitle)}
"@ | Set-Content -Encoding UTF8 $StateFile
$ok = [WinForeground]::Activate($h)
Start-Sleep -Milliseconds 500
Write-Output "ACTIVATE $([WinForeground]::Describe($h)) returned=$ok"
Write-Output "AFTER foreground: $([WinForeground]::Describe([WinForeground]::GetForegroundWindow()))"
