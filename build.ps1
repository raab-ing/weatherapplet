# Build Weather.exe (single file, no console) into .\dist
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
Push-Location $here
python -m PyInstaller --noconfirm --clean --onefile --noconsole `
    --icon weather.ico --add-data "weather.ico;." `
    --name Weather main.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed ($LASTEXITCODE)" }
Write-Output "built: $here\dist\Weather.exe"
Pop-Location
