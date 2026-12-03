# Backend contract tests (Windows PowerShell). Run from repo root.
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
Set-Location $root

$py = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
    Write-Host "Run scripts\dev-backend.ps1 first to create the environment." -ForegroundColor Yellow
    exit 1
}

$env:PYTHONPATH = $root
& $py -m pytest app/tests -q
