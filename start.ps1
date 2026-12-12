# Starts the whole local system: Docker (Qdrant + WordPress), Ollama, FastAPI + Telegram bot.
# Run:  double-click start.bat   (or: powershell -ExecutionPolicy Bypass -File start.ps1)
# Stop: press Ctrl+C in this window (Docker containers keep running; that's fine).

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

function Step($text) { Write-Host "`n==> $text" -ForegroundColor Cyan }
function Ok($text)   { Write-Host "    $text" -ForegroundColor Green }

# Make sure the docker command is found even in an old terminal.
$dockerBin = "C:\Program Files\Docker\Docker\resources\bin"
if (-not (Get-Command docker -ErrorAction SilentlyContinue) -and (Test-Path $dockerBin)) {
    $env:Path = "$dockerBin;$env:Path"
}

# 1. Port 8000 must be free (otherwise the app/bot is already running somewhere).
Step "Checking port 8000"
if (Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue) {
    Write-Host "    Port 8000 is already in use - the app is probably already running." -ForegroundColor Yellow
    Write-Host "    Close the other window first (two copies would fight over Telegram messages)."
    exit 1
}
Ok "free"

# 2. Docker Desktop
Step "Starting Docker"
docker info *> $null
if ($LASTEXITCODE -ne 0) {
    Start-Process "C:\Program Files\Docker\Docker\Docker Desktop.exe"
    Write-Host "    Waiting for Docker Desktop (can take 1-2 minutes)..."
    for ($i = 0; $i -lt 90; $i++) {
        Start-Sleep 2
        docker info *> $null
        if ($LASTEXITCODE -eq 0) { break }
    }
    if ($LASTEXITCODE -ne 0) { throw "Docker did not start. Open Docker Desktop and check for errors." }
}
docker compose --profile wordpress up -d
if ($LASTEXITCODE -ne 0) { throw "docker compose failed." }
Ok "Qdrant + WordPress are running (WordPress: http://127.0.0.1:8080/wp-admin)"

# 3. Ollama
Step "Starting Ollama"
try { Invoke-RestMethod http://127.0.0.1:11434/api/tags -TimeoutSec 3 | Out-Null }
catch {
    Start-Process -WindowStyle Hidden "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe" -ArgumentList "serve"
    for ($i = 0; $i -lt 30; $i++) {
        Start-Sleep 1
        try { Invoke-RestMethod http://127.0.0.1:11434/api/tags -TimeoutSec 2 | Out-Null; break } catch {}
    }
}
Ok "Ollama is running"

# 4. Wait until WordPress answers (the database needs a few seconds after a reboot).
Step "Waiting for WordPress"
for ($i = 0; $i -lt 30; $i++) {
    try { Invoke-WebRequest http://127.0.0.1:8080/wp-json/ -UseBasicParsing -TimeoutSec 3 | Out-Null; break }
    catch { Start-Sleep 2 }
}
Ok "ready"

# 5. FastAPI + Telegram bot (runs in this window; logs appear below)
Step "Starting API + Telegram bot on http://127.0.0.1:8000  (Ctrl+C to stop)"
& .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
