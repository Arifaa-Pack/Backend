<#
.SYNOPSIS
  #315 (16 Dec): point the Telegram bot at the local stack through a Cloudflare quick tunnel, so Telegram itself
  delivers the bot's messages to the product's real webhook (POST /webhooks/telegram), as on the server.

.DESCRIPTION
  An admin step, like setting the webhook on the server: it changes no product code and sits in no message's
  path. It reads the tunnel's public address from the `cloudflared` container's log, waits until the product
  answers at it, and runs the product's own command `kx telegram set-webhook` with that address. A quick tunnel
  gets a new address at every start, so run this again after every start of the tunnel or of Docker.
  28 Dec (fix.md 21): the log keeps the addresses of earlier starts, and the first one was taken: the bot was
  connected to an address that no longer existed. Now the newest one counts, and only when it works.

  powershell -ExecutionPolicy Bypass -File live-test\scripts\telegram_tunnel.ps1                 (project kxlocal)
  powershell -ExecutionPolicy Bypass -File live-test\scripts\telegram_tunnel.ps1 -Project kxuser

  Prints the public address and the bot's webhook state; never the bot token or the webhook secret.
#>
param(
  [string]$Project = 'kxlocal',   # the Docker Compose project (containers <project>-api-1 ...)
  [int]$WaitSeconds = 120         # how long to wait until the product answers at the tunnel's address
)
$ErrorActionPreference = 'Stop'
$api = "$Project-api-1"
$tunnel = "$Project-cloudflared-1"

function Test-TunnelAddress([string]$Address) {
  # Windows remembers for a while that a brand-new name was not known yet, so the second try asks Cloudflare
  foreach ($lookup in @(), @('--doh-url', 'https://1.1.1.1/dns-query')) {
    $code = & curl.exe -s -o NUL -w '%{http_code}' --max-time 5 @lookup "$Address/healthz"
    if ($code -eq '200') { return $true }
  }
  return $false
}

$url = $null
$newest = $null
$deadline = (Get-Date).AddSeconds($WaitSeconds)
while (-not $url -and (Get-Date) -lt $deadline) {
  # cloudflared logs to stderr; under 'Stop', Windows PowerShell 5.1 turns each stderr line of `2>&1` into an error
  $ErrorActionPreference = 'Continue'
  $logs = (docker logs $tunnel 2>&1 | ForEach-Object { "$_" }) -join "`n"
  $ErrorActionPreference = 'Stop'
  $all = [regex]::Matches($logs, 'https://[a-z0-9]+(?:-[a-z0-9]+)+\.trycloudflare\.com')
  if ($all.Count) { $newest = $all[$all.Count - 1].Value }
  if ($newest -and (Test-TunnelAddress $newest)) { $url = $newest } else { Start-Sleep -Seconds 2 }
}
if (-not $newest) {
  Write-Error "No tunnel address in the log of $tunnel after $WaitSeconds s. Is it running? (docker compose -p $Project --profile tunnel up -d cloudflared)"
}
if (-not $url) {
  Write-Error "The product does not answer at $newest after $WaitSeconds s. Is $api running? If it is: docker compose -p $Project --profile tunnel restart cloudflared, then run this again. The bot's address was not changed."
}
Write-Host "Tunnel address: $url"

# The product's own command, with the tunnel as its public address for this one call
docker exec -e "KX_AUTO_PUBLIC_BASE_URL=$url" $api kx telegram set-webhook
if ($LASTEXITCODE -ne 0) { Write-Error "kx telegram set-webhook failed (see the line above)" }
docker exec $api kx telegram info
