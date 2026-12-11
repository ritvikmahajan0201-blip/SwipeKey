# SwipeKey installer: Start menu + Desktop shortcut (to pin on taskbar), tray, autostart
$dir    = Split-Path -Parent $MyInvocation.MyCommand.Path
$script = Join-Path $dir 'swipekey.py'
$icon   = Join-Path $dir 'swipekey.ico'

$py = (Get-Command pythonw.exe, pyw.exe -ErrorAction SilentlyContinue | Select-Object -First 1).Source
if (-not $py) {
    Write-Host 'Python was not found. Install it from https://www.python.org/downloads/ (tick "Add python.exe to PATH") and run this again.' -ForegroundColor Red
    Read-Host 'Press Enter to close'; exit 1
}

# close any SwipeKey that is already running (e.g. the previous version)
Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like '*swipekey.py*' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

$ws = New-Object -ComObject WScript.Shell
function New-Link($path, $arguments) {
    $s = $ws.CreateShortcut($path)
    $s.TargetPath       = $py
    $s.Arguments        = $arguments
    $s.WorkingDirectory = $dir
    $s.IconLocation     = "$icon,0"
    $s.Description      = 'SwipeKey - swipe typing keyboard'
    $s.Save()
}
$startMenu = Join-Path ([Environment]::GetFolderPath('Programs')) 'SwipeKey.lnk'
$desktop   = Join-Path ([Environment]::GetFolderPath('Desktop'))  'SwipeKey.lnk'
New-Link $startMenu "`"$script`""
New-Link $desktop   "`"$script`""

# remove the old startup shortcut from the previous version
$old = Join-Path ([Environment]::GetFolderPath('Startup')) 'SwipeKey.lnk'
if (Test-Path $old) { Remove-Item $old -Force }

# start with Windows, hidden in the tray
Set-ItemProperty -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run' -Name 'SwipeKey' -Value "`"$py`" `"$script`" --tray"

Start-Process -FilePath $py -ArgumentList "`"$script`"" -WorkingDirectory $dir

Write-Host ''
Write-Host '  SwipeKey is installed and running!' -ForegroundColor Green
Write-Host ''
Write-Host '  1) TRAY ICON (next to the clock): click = show/hide, right-click = menu.'
Write-Host '     Windows 11 may hide it under the ^ arrow. In the Settings window that'
Write-Host '     just opened: "Other system tray icons" -> turn SwipeKey ON.'
Write-Host ''
Write-Host '  2) PIN TO TASKBAR: right-click the new "SwipeKey" icon on your Desktop'
Write-Host '     -> Show more options -> Pin to taskbar.'
Write-Host ''
Write-Host '  3) SHORTCUT: Ctrl+Alt+K shows/hides the keyboard from anywhere.'
Write-Host ''
Start-Process 'ms-settings:taskbar'
Read-Host 'Press Enter to close'
