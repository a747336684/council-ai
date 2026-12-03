# Frontend launcher (Windows PowerShell). Run from repo root. Do NOT use bash/WSL.
# node_modules + npm cache both live inside the project (D: drive); nothing lands on C:.
# Requires Node.js (see WINDOWS-Setup.md).
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
$web = Join-Path $root "web"

# Check Node.js / npm is installed
if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
    Write-Host "" 
    Write-Host "[council-ai] ERROR: 'npm' not found -> Node.js is not installed (or terminal not restarted)." -ForegroundColor Red
    Write-Host "  1. Install Node.js LTS from https://nodejs.org/en/download" -ForegroundColor Yellow
    Write-Host "     (you may set the install folder to D:\Program Files\nodejs to keep it off C:)" -ForegroundColor Yellow
    Write-Host "  2. Close this terminal and open a NEW PowerShell, then run: node -v ; npm -v" -ForegroundColor Yellow
    Write-Host "  3. Re-run: .\scripts\dev-frontend.ps1" -ForegroundColor Yellow
    Write-Host ""
    Write-Host "  Note: the backend does NOT need Node. You can verify L0 backend now via" -ForegroundColor DarkGray
    Write-Host "        .\scripts\dev-backend.ps1  then open http://127.0.0.1:8000/healthz" -ForegroundColor DarkGray
    exit 1
}

Set-Location $web
# npm cache -> project-local (D:)
$env:NPM_CONFIG_CACHE = Join-Path $root ".cache\npm"

if (-not (Test-Path (Join-Path $web "node_modules"))) {
    Write-Host "[council-ai] Installing frontend dependencies (npm install) ..." -ForegroundColor Cyan
    npm install
}

Write-Host "[council-ai] Starting frontend -> http://localhost:5173" -ForegroundColor Green
npm run dev
