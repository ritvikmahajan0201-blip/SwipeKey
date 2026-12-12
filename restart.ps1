# Fully closes every running SwipeKey (old versions too) and starts the current one.
$dir    = Split-Path -Parent $MyInvocation.MyCommand.Path
$script = Join-Path $dir 'swipekey.py'
$procs = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like '*swipekey.py*' }
foreach ($p in $procs) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }
Write-Host ("Closed {0} running SwipeKey process(es)." -f @($procs).Count)
Start-Sleep -Milliseconds 800
$py = (Get-Command pythonw.exe, pyw.exe -ErrorAction SilentlyContinue | Select-Object -First 1).Source
if (-not $py) { Write-Host 'Python not found.' -ForegroundColor Red; Read-Host 'Press Enter'; exit 1 }
Start-Process -FilePath $py -ArgumentList "`"$script`"" -WorkingDirectory $dir
Write-Host 'SwipeKey restarted. Now click your mouse scroll wheel to test.' -ForegroundColor Green
Start-Sleep -Seconds 3
