# Build Loadout for Windows (run from the repo root in PowerShell, Python 3.12 x64 installed).
$ErrorActionPreference = "Stop"
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
# --require-hashes: refuse any package whose hash doesn't match the lock file (supply-chain check)
.\.venv\Scripts\python.exe -m pip install --require-hashes --no-deps -r requirements\lock.txt
.\.venv\Scripts\pyinstaller.exe --noconfirm --clean packaging\loadout.spec
Compress-Archive -Force -Path dist\Loadout -DestinationPath dist\Loadout-windows.zip
Write-Host "Built dist\Loadout\Loadout.exe (zip: dist\Loadout-windows.zip)"
