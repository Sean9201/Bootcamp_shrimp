# Bootcamp_shrimp launcher: ONE backend (8000) serves both sound (hydrophone) and video (YOLO) analysis.
# Usage (PowerShell, repo root):
#   powershell -ExecutionPolicy Bypass -File .\start-demo.ps1          # dev: backend + frontend dev server (5500, hot reload)
#   powershell -ExecutionPolicy Bypass -File .\start-demo.ps1 -Build   # deploy: build the frontend once, backend alone serves everything on 8000
#   powershell -ExecutionPolicy Bypass -File .\start-demo.ps1 -Build -Share   # + public share address (Cloudflare quick tunnel)
#   Presentation day: double-click start-presentation.bat (= -Build).
# First run installs missing Python packages (ultralytics, openvino, opencv, lap ...) into ..\.venv by itself.
# Needs: ai/artifacts (click CNN + baselines, YOLO model in ai/artifacts/yolo), data_pipeline/data (demo WAVs, videos/), backend/.env (Gemini key, optional).
param([switch]$Build, [switch]$Share)
$root = $PSScriptRoot
$py = Join-Path $root "..\.venv\Scripts\python.exe"
if (-not (Test-Path $py)) { Write-Host "Python venv not found: $py"; exit 1 }

# 1) Python packages: install only when something is missing
& $py -c "import fastapi, langgraph, soundfile, torch, cv2, ultralytics, openvino, lap, shrimp_ai.vision" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "Installing missing Python packages (first time only, takes a few minutes)..."
    & $py -m pip install -r "$root\backend\requirements.txt" -r "$root\ai\requirements.txt"
    & $py -m pip install -e "$root\ai"
    & $py -c "import ultralytics, openvino, cv2, lap, shrimp_ai.vision"
    if ($LASTEXITCODE -ne 0) { Write-Host "Package install failed. Video analysis will be off; sound analysis still works." }
}

# 2) Frontend packages / build
if (-not (Test-Path "$root\frontend\node_modules")) { Push-Location "$root\frontend"; npm ci; Pop-Location }
if ($Build) {
    Push-Location "$root\frontend"; npm run build; $ok = $LASTEXITCODE -eq 0; Pop-Location
    if (-not $ok) { Write-Host "Frontend build failed."; exit 1 }
}

# 3) Servers
Start-Process powershell -ArgumentList "-NoExit", "-Command", "Set-Location '$root\backend'; `$env:SHRIMP_YOLO_WARMUP='true'; & '$py' -m uvicorn app.main:app --port 8000"
if (-not $Build) {
    Start-Process powershell -ArgumentList "-NoExit", "-Command", "Set-Location '$root\frontend'; npm run dev"
}

Write-Host "Waiting for backend (model loading takes a few seconds)..."
$ok = $false
for ($i = 0; $i -lt 90; $i++) {
    try { Invoke-RestMethod http://127.0.0.1:8000/health -TimeoutSec 2 | Out-Null; $ok = $true; break }
    catch { Start-Sleep -Seconds 1 }
}
if (-not $ok) { Write-Host "Backend did not start. Check the backend window for errors."; exit 1 }
Write-Host "Backend ready."

# 4) YOLO warm-up (first GPU compile ~40 s) so the first video analysis starts at once
Write-Host "Preparing YOLO on the GPU (first time ~40 s)..."
for ($i = 0; $i -lt 120; $i++) {
    try { $w = (Invoke-RestMethod http://127.0.0.1:8000/health -TimeoutSec 2).vision.warm } catch { $w = $null }
    if ($w -ne "warming") { break }
    Start-Sleep -Seconds 1
}
Write-Host "YOLO: $w  (ready = video analysis starts immediately)"
if ($Share) { & "$root\start-tunnel.ps1" }
if ($Build) { Start-Process "http://localhost:8000/" }
else {
    # The dev server needs a moment after the backend
    for ($i = 0; $i -lt 30; $i++) {
        try { Invoke-WebRequest http://localhost:5500/ -UseBasicParsing -TimeoutSec 2 | Out-Null; break }
        catch { Start-Sleep -Seconds 1 }
    }
    Start-Process "http://localhost:5500/"
}
