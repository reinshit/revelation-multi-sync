# Build a standalone Revelation Multi Sync.exe (no Python needed to run it).
# Requires: pip install pyinstaller  +  native\syncinput.dll already built.
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $MyInvocation.MyCommand.Path)

if (-not (Test-Path native\syncinput.dll)) {
    throw "native\syncinput.dll is missing - run native\build.ps1 first."
}

python -m PyInstaller --noconfirm --clean --onefile --windowed `
    --name "Revelation Multi Sync" `
    --collect-all customtkinter `
    --add-data "native\syncinput.dll;native" `
    main.py

if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed." }
Write-Host ""
Write-Host "Done -> dist\Revelation Multi Sync.exe"
Get-Item "dist\Revelation Multi Sync.exe" | Select-Object Name, @{N='MB';E={[math]::Round($_.Length/1MB,1)}}
