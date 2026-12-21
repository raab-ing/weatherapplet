# Remove Weather: stop the applet, drop the Run key, let LGS prune
# the applet entry (it disappears next time LGS starts).
$runKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"
Remove-ItemProperty -Path $runKey -Name "Weather" -ErrorAction SilentlyContinue
Get-Process Weather -ErrorAction SilentlyContinue | Stop-Process -Force
Write-Output "Weather removed (autostart + process)."
Write-Output "The lcd.applets entry self-prunes on next LGS restart."
