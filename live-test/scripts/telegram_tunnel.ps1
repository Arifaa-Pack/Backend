<#
.SYNOPSIS
  #315 (16 Dec): point the Telegram bot at the local stack through a Cloudflare quick tunnel, so Telegram itself
  delivers the bot's messages to the product's real webhook (POST /webhooks/telegram), as on the server.

.DESCRIPTION
  An admin step, like setting the webhook on the server: it changes no product code and sits in no message's
  path. It reads the tunnel's public address from the `cloudflared` container's log and runs the product's own
  command `kx telegram set-webhook` with that address. A quick tunnel gets a new address at every start, so run
  this again after `docker compose ... up -d cloudflared`.

  powershell -ExecutionPolicy Bypass -File live-test\scripts\telegram_tunnel.ps1                 (project kxlocal)
  powershell -ExecutionPolicy Bypass -File live-test\scripts\telegram_tunnel.ps1 -Project kxuser

  Prints the public address and the bot's webhook state; never the bot token or the webhook secret.
#>
param(
  [string]$Project = 'kxlocal',   # the Docker Compose project (containers <project>-api-1 ...)
  [int]$WaitSeconds = 60          # how long to wait for the tunnel to print its address
)
$ErrorActionPreference = 'Stop'
$api = "$Project-api-1"
$tunnel = "$Project-cloudflared-1"

$url = $null
$deadline = (Get-Date).AddSeconds($WaitSeconds)
while (-not $url -and (Get-Date) -lt $deadline) {
  # cloudflared logs to stderr; under 'Stop', Windows PowerShell 5.1 turns each stderr line of `2>&1` into an error
  $ErrorActionPreference = 'Continue'
  $logs = (docker logs $tunnel 2>&1 | ForEach-Object { "$_" }) -join "`n"
  $ErrorActionPreference = 'Stop'
  $m = [regex]::Match($logs, 'https://[a-z0-9-]+\.trycloudflare\.com')
  if ($m.Success) { $url = $m.Value } else { Start-Sleep -Seconds 2 }
}
if (-not $url) {
  Write-Error "No tunnel address in the log of $tunnel after $WaitSeconds s. Is it running? (docker compose -p $Project --profile tunnel up -d cloudflared)"
}
Write-Host "Tunnel address: $url"

# The product's own command, with the tunnel as its public address for this one call
docker exec -e "KX_AUTO_PUBLIC_BASE_URL=$url" $api kx telegram set-webhook
if ($LASTEXITCODE -ne 0) { Write-Error "kx telegram set-webhook failed (see the line above)" }
docker exec $api kx telegram info
