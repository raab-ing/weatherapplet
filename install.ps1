# Install Weather as a Logitech G15 LCD applet.
#
# How LGS applet registration works (observed, LGS 9.04.49):
#   * any running program that calls LogiLcdInit() appears in
#     settings.json -> lcd.applets, is enabled by default, and joins
#     the LCD's app rotation
#   * entries for applets that are NOT running are pruned when LGS
#     (re)starts
# So the way to keep the applet listed is simply to keep Weather.exe
# running - we register it under HKCU ...\Run so it starts at login and
# reconnects whenever LGS is up.
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$exe = Join-Path $here "dist\Weather.exe"

if (-not (Test-Path $exe)) { throw "Weather.exe not found - run build.ps1 first" }

# 1. autostart at login
$runKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"
Set-ItemProperty -Path $runKey -Name "Weather" -Value "`"$exe`""
Write-Output "Run key set: $runKey\Weather -> $exe"

# 2. start it now (so LGS registers it immediately)
if (-not (Get-Process Weather -ErrorAction SilentlyContinue)) {
    Start-Process $exe
    Write-Output "Weather.exe started"
} else {
    Write-Output "Weather.exe already running"
}

# 3. make sure LGS is up (it registers the applet on connect)
if (-not (Get-Process LCore -ErrorAction SilentlyContinue)) {
    Write-Output "starting LGS..."
    Start-Process "C:\Program Files\Logitech Gaming Software\LCore.exe"
}
Start-Sleep -Seconds 6

$settingsJson = Join-Path $env:LOCALAPPDATA "Logitech\Logitech Gaming Software\settings.json"
try {
    $d = Get-Content $settingsJson -Raw | ConvertFrom-Json
    $mine = $d.lcd.applets.PSObject.Properties |
        Where-Object { $_.Value.name -eq "Weather" }
    foreach ($p in $mine) {
        $en = $d.lcd.devices.'Logitech.Gaming.Keyboard.G15.v2'.applets.($p.Name).enabled
        Write-Output ("LGS applet id {0} : name={1} enabled={2}" -f $p.Name, $p.Value.name, $en)
    }
    if (-not $mine) { Write-Output "note: not registered yet - it appears once LGS sees the applet" }
} catch {
    Write-Output "could not read settings.json: $_"
}
Write-Output "done. Cycle LCD apps with the round button under the G15 screen."
Write-Output "Configure a location:  Weather.exe --settings"
