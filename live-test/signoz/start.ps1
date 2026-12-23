# SigNoz on this PC for local end-to-end tests (8 Dec, WP-G6). The same release as the server (v0.129.0, the
# last one with Docker Compose files; infra/server/README.md section 5), from SigNoz's own compose file.
#
#   powershell -File live-test\signoz\start.ps1            # first time: downloads, then starts (several minutes)
#   powershell -File live-test\signoz\start.ps1 -Stop      # stops it (the data stays)
#   powershell -File live-test\signoz\start.ps1 -Dir D:\signoz
#
# Then open http://localhost:8080 and create the admin account FIRST: until an organisation exists the collector
# does not open port 4318 and the app's logs go nowhere. The live stack already sends to
# http://host.docker.internal:4318 (live.yml, KX_APP_OTLP_ENDPOINT). SigNoz needs about 4 to 8 GB of memory.
param(
    [string]$Dir = "F:\signoz",
    [switch]$Stop
)
$ErrorActionPreference = "Stop"
$tag = "v0.129.0"
$compose = Join-Path $Dir "deploy\docker\docker-compose.yaml"
if (-not (Test-Path $compose)) {
    Write-Host "Downloading SigNoz $tag into $Dir ..."
    git clone --depth 1 --branch $tag https://github.com/SigNoz/signoz.git $Dir
    if (-not $?) { throw "git clone failed" }
}
Push-Location (Split-Path $compose)
try {
    if ($Stop) {
        docker compose stop
    } else {
        docker compose up -d
        Write-Host ""
        Write-Host "SigNoz: http://localhost:8080 (create the admin account first)."
        Write-Host "Logs of one deal: Logs -> filter  deal_ref = <deal id>.  Errors: severity_text IN (WARNING, ERROR)."
    }
} finally {
    Pop-Location
}
