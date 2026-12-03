# Backend launcher (Windows PowerShell). Run from repo root. Do NOT use bash/WSL.
# venv + pip cache both live inside the project (D: drive); nothing lands on C:.
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
Set-Location $root

# pip cache -> project-local (D:)
$env:PIP_CACHE_DIR = Join-Path $root ".cache\pip"

$py = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
    Write-Host "[council-ai] Creating virtualenv .venv (on D:) ..." -ForegroundColor Cyan
    python -m venv .venv
}

Write-Host "[council-ai] Installing/updating backend dependencies ..." -ForegroundColor Cyan
& $py -m pip install --upgrade pip
& $py -m pip install -r (Join-Path $root "app\requirements.txt")

$env:PYTHONPATH = $root
Write-Host "[council-ai] Starting backend -> http://127.0.0.1:8000/healthz" -ForegroundColor Green
& $py -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
