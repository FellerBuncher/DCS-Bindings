# Builds dist\DCS-Bindings.exe and dist\DCS-ButtonBox.exe (single files, no Python needed).
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$python = '.venv\Scripts\python.exe'
if (-not (Test-Path $python)) { throw 'Run run.bat once first to create .venv.' }

& $python -c "import PyInstaller" 2>$null
if ($LASTEXITCODE -ne 0) { & $python -m pip install pyinstaller }

# The version shown in each exe's file properties comes from dcskb\__init__.py.
$version = & $python -c "import dcskb; print(dcskb.__version__)"
New-Item -ItemType Directory -Force build | Out-Null

foreach ($tool in @(@('DCS-Bindings', 'main.py'), @('DCS-ButtonBox', 'buttonbox.py'))) {
    $name, $entry = $tool
    & $python tools\version_info.py $name $version "build\$name.version"
    if ($LASTEXITCODE -ne 0) { throw "Version details failed for $name." }
    & $python -m PyInstaller --noconfirm --clean --onefile --windowed `
        --name $name `
        --icon "$PSScriptRoot\dcskb\data\app.ico" `
        --version-file "$PSScriptRoot\build\$name.version" `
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
