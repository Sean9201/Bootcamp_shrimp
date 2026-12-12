# Share the running demo with teammates through a Cloudflare quick tunnel (no account needed).
# Usage (PowerShell, repo root, after start-demo.ps1):  powershell -ExecutionPolicy Bypass -File .\start-tunnel.ps1
# - Opens a new window running cloudflared; closing that window ends the sharing.
# - The address (https://xxxx.trycloudflare.com) changes every time.
# - Quick tunnels do not pass Server-Sent Events; the page switches to batch polling by itself after 4 s.
$root = $PSScriptRoot
$exe = Join-Path $root ".tools\cloudflared.exe"
$log = Join-Path $root ".tools\tunnel.log"
if (-not (Test-Path $exe)) {
    Write-Host "cloudflared not found. Download it into .tools\cloudflared.exe from:"
    Write-Host "  https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe"
    exit 1
}
# Dev mode serves the page on 5500; "start-demo.ps1 -Build" serves everything from the backend on 8000
$port = $null
foreach ($p in 5500, 8000) {
    try { Invoke-WebRequest "http://localhost:$p/" -UseBasicParsing -TimeoutSec 3 | Out-Null; $port = $p; break } catch {}
}
if (-not $port) { Write-Host "The demo is not running (5500 or 8000). Run start-demo.ps1 first."; exit 1 }

Remove-Item $log -ErrorAction SilentlyContinue
Start-Process powershell -ArgumentList "-NoExit", "-Command",
  "Write-Host 'Sharing http://localhost:$port - close this window to stop.'; & '$exe' tunnel --no-autoupdate --url http://localhost:$port --logfile '$log'"

Write-Host "Starting tunnel..."
$url = $null
for ($i = 0; $i -lt 60 -and -not $url; $i++) {
    Start-Sleep -Milliseconds 750
    if (Test-Path $log) {
        $m = Select-String -Path $log -Pattern "https://[a-z0-9-]+\.trycloudflare\.com" | Select-Object -First 1
        if ($m) { $url = $m.Matches[0].Value }
    }
}
if ($url) { Write-Host ""; Write-Host "Share this address: $url"; Set-Clipboard $url; Write-Host "(copied to clipboard)" }
else { Write-Host "Could not read the address. Look in the tunnel window." }
