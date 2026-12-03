# Builds dist\DCS-Bindings.exe and dist\DCS-ButtonBox.exe (single files, no Python needed).
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$python = '.venv\Scripts\python.exe'
if (-not (Test-Path $python)) { throw 'Run run.bat once first to create .venv.' }

& $python -c "import PyInstaller" 2>$null
if ($LASTEXITCODE -ne 0) { & $python -m pip install pyinstaller }

foreach ($tool in @(@('DCS-Bindings', 'main.py'), @('DCS-ButtonBox', 'buttonbox.py'))) {
    $name, $entry = $tool
    & $python -m PyInstaller --noconfirm --clean --onefile --windowed `
        --name $name `
        --icon "$PSScriptRoot\dcskb\data\app.ico" `
        --add-data "$PSScriptRoot\dcskb\data;dcskb\data" `
        --hidden-import lupa.lua51 `
        --exclude-module pytest `
        --exclude-module tkinter `
        --exclude-module PySide6.QtWebEngineCore `
        --exclude-module PySide6.QtWebEngineWidgets `
        --exclude-module PySide6.QtQml `
        --exclude-module PySide6.QtQuick `
        --specpath build `
        $entry
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed for $name." }
}
Get-Item dist\DCS-Bindings.exe, dist\DCS-ButtonBox.exe |
    Select-Object FullName, @{n = 'MB'; e = { [math]::Round($_.Length / 1MB) } }
