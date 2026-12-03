# Start backend + frontend together (Windows PowerShell).
# Run from repo root:
#   .\scripts\dev-all.ps1
#
# Backend:  http://127.0.0.1:8000/healthz
# Frontend: http://localhost:5173  (Vite proxies /api + /healthz to :8000)
#
# Ctrl+C stops both.

$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
Set-Location $root

$env:PIP_CACHE_DIR = Join-Path $root ".cache\pip"
$env:NPM_CONFIG_CACHE = Join-Path $root ".cache\npm"
$env:PYTHONPATH = $root

# ---- Python / venv ----
$py = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
    Write-Host "[council-ai] Creating virtualenv .venv ..." -ForegroundColor Cyan
    python -m venv .venv
    if (-not (Test-Path $py)) { throw "python venv failed; is Python on PATH?" }
}

Write-Host "[council-ai] Ensuring backend deps ..." -ForegroundColor Cyan
& $py -m pip install -q --upgrade pip
& $py -m pip install -q -r (Join-Path $root "app\requirements.txt")

# ---- Node / frontend ----
if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
    Write-Host "[council-ai] ERROR: npm not found. Install Node.js LTS, reopen PowerShell." -ForegroundColor Red
    exit 1
}
$web = Join-Path $root "web"
if (-not (Test-Path (Join-Path $web "node_modules"))) {
    Write-Host "[council-ai] npm install (first run) ..." -ForegroundColor Cyan
    Push-Location $web
    try { npm install } finally { Pop-Location }
}

# Keep backend static fallback in sync with the current UI
$dist = Join-Path $web "dist"
New-Item -ItemType Directory -Force -Path $dist | Out-Null
Copy-Item (Join-Path $web "index.html") (Join-Path $dist "index.html") -Force

Write-Host ""
Write-Host "[council-ai] backend  -> http://127.0.0.1:8000" -ForegroundColor Green
Write-Host "[council-ai] frontend -> http://localhost:5173" -ForegroundColor Green
Write-Host "[council-ai] open http://localhost:5173 in your browser" -ForegroundColor DarkGray
Write-Host "[council-ai] Ctrl+C to stop both" -ForegroundColor DarkGray
Write-Host ""

$backend = $null
$frontend = $null
try {
    $backend = Start-Process -FilePath $py `
        -ArgumentList @("-m", "uvicorn", "app.main:app", "--reload", "--host", "127.0.0.1", "--port", "8000") `
        -WorkingDirectory $root `
        -PassThru -NoNewWindow

    Start-Sleep -Seconds 1

    $frontend = Start-Process -FilePath "npm.cmd" `
        -ArgumentList @("run", "dev") `
        -WorkingDirectory $web `
        -PassThru -NoNewWindow

    while ($true) {
        if ($backend.HasExited) {
            Write-Host "[council-ai] backend exited (code $($backend.ExitCode))" -ForegroundColor Yellow
            break
        }
        if ($frontend.HasExited) {
            Write-Host "[council-ai] frontend exited (code $($frontend.ExitCode))" -ForegroundColor Yellow
            break
        }
        Start-Sleep -Milliseconds 400
    }
}
finally {
    foreach ($p in @($frontend, $backend)) {
        if ($null -ne $p -and -not $p.HasExited) {
            try {
                Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue
                Get-CimInstance Win32_Process -Filter "ParentProcessId=$($p.Id)" -ErrorAction SilentlyContinue |
                    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
            } catch {}
        }
    }
    Write-Host "[council-ai] stopped." -ForegroundColor Cyan
}
