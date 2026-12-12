# Final check before commit / push / deploy: all tests + frontend production build.
# Usage (PowerShell, repo root):  powershell -ExecutionPolicy Bypass -File .\check.ps1
# Runs: ai pytest, backend pytest, frontend vitest, frontend build (frontend/dist, served by the backend on 8000).
$root = $PSScriptRoot
$py = Join-Path $root "..\.venv\Scripts\python.exe"
$results = [ordered]@{}

function Step($name, $dir, [scriptblock]$cmd) {
    Write-Host "`n=== $name ===" -ForegroundColor Cyan
    Push-Location $dir
    & $cmd
    $results[$name] = ($LASTEXITCODE -eq 0)
    Pop-Location
}

Step "ai tests"       "$root\ai"       { & $py -m pytest -q }
Step "backend tests"  "$root\backend"  { & $py -m pytest -q }
Step "frontend tests" "$root\frontend" { npm test }
Step "frontend build" "$root\frontend" { npm run build }

Write-Host "`n=== Summary ===" -ForegroundColor Cyan
$fail = $false
foreach ($k in $results.Keys) {
    if ($results[$k]) { Write-Host "  OK    $k" -ForegroundColor Green }
    else { Write-Host "  FAIL  $k" -ForegroundColor Red; $fail = $true }
}
if ($fail) { exit 1 }
Write-Host "All good. Deploy: start-demo.ps1 -Build  (one server on http://localhost:8000)"
