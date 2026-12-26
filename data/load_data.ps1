<#
.SYNOPSIS
  Loads this data folder into a running Kairox Docker stack (default: kxuser), in the right order:
    1. CMS: the website's content, published  -> also fills the AI's site map and knowledge base
    2. waits for the worker to pass the CMS events to the CRM and the AI
    3. CRM: Arifa's ERP stock list (items, stock, links to the website products; this copy has no costs, #259)
    4. CRM: made-up TEST prices for the items that have no price yet (they become quotable)
    5. test WhatsApp / e-mail channel accounts and message templates (the e-mail account is the stack's own
       sending address, KX_AUTO_SES__FROM_ADDRESS in its .env, or -SalesEmail)
    6. prints what is in the databases now, and the priced items the website does not show (#381)
  Every step is safe to run again: what is already there is left alone.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File data\load_data.ps1
  powershell -ExecutionPolicy Bypass -File data\load_data.ps1 -Project kxlive -SkipChannels
  powershell -ExecutionPolicy Bypass -File data\load_data.ps1 -Project kxlocal      # the test stack of RUN_FROM_SCRATCH
  pwsh data/load_data.ps1 -Project kxlocal                                          # PowerShell 7 on macOS / Linux
#>
param(
  [string]$Project = 'kxuser',                  # the Docker Compose project: containers <project>-api-1 ...
  [string]$ApiUrl = 'http://localhost:38000',   # where the API answers on this PC
  [string]$DbPrefix = 'pack_',                  # database names: pack_cms, pack_crm, pack_agents ...
  [switch]$SkipPrices,
  [switch]$SkipChannels,
  [string]$SalesEmail = '',                     # the test sales e-mail account; empty = the stack's KX_AUTO_SES__FROM_ADDRESS
  [int]$WaitSeconds = 240
)

$ErrorActionPreference = 'Continue'   # (Stop would abort on any docker stderr line in PowerShell 5.1)
$api = "$Project-api-1"
$pg = "$Project-postgres-1"
$box = '/tmp/kx-data'          # where the folder is copied inside the API container
$here = $PSScriptRoot

function Step([string]$title) { Write-Host ""; Write-Host "== $title" -ForegroundColor Cyan }

function Check([string]$what) {
  # after a docker / kx command: stop the script when it failed
  if ($LASTEXITCODE -ne 0) { throw "$what failed (exit $LASTEXITCODE)" }
}

function Count([string]$db, [string]$sql) {
  $out = docker exec $pg psql -U postgres -d "$DbPrefix$db" -Atc $sql
  if ($LASTEXITCODE -ne 0) { return -1 }
  return [int]("$out".Trim())
}

# ---------------------------------------------------------------- 0. checks
Step "0. Checks"
foreach ($c in @($api, $pg, "$Project-worker-1")) {
  $state = docker inspect -f '{{.State.Status}}' $c
  if ($state -ne 'running') { throw "container $c is not running (docker ps). Start the stack first." }
  Write-Host "  $c running"
}
if ((docker inspect -f '{{.State.Status}}' "$Project-worker-ai-1") -ne 'running') {
  Write-Host "  WARNING: $Project-worker-ai-1 is not running: the AI knowledge base may not fill." -ForegroundColor Yellow
}
$catalogue = Get-Content -Raw -Encoding UTF8 (Join-Path $here 'cms\catalogue.json') | ConvertFrom-Json
$expected = @($catalogue.products).Count
Write-Host "  data folder: $here ($expected website products)"

# ---------------------------------------------------------------- copy the folder into the API container
Step "Copy the data folder into $api ($box)"
# The API container's own disk is read-only (so `docker cp` is refused); /tmp is its writable memory disk.
# The folder goes in as a tar stream. The pipe runs in cmd (sh on macOS / Linux): PowerShell 5.1 would corrupt
# the bytes.
docker exec $api sh -c "rm -rf $box && mkdir -p $box"; Check 'preparing the folder in the container'
$pipe = "tar -cf - --exclude=__pycache__ . | docker exec -i $api tar -xf - -C $box"
Push-Location $here
try {
  if ($PSVersionTable.PSEdition -eq 'Core' -and -not $IsWindows) { sh -c $pipe } else { cmd /c $pipe }
  Check 'copying (tar)'
}
finally { Pop-Location }
docker exec $api test -f "$box/crm/test-prices.xlsx"; Check 'checking the copy'
Write-Host "  copied"

# ---------------------------------------------------------------- 1. CMS
Step "1. CMS: website content (pages, families, products, tour chapters, clients, Arabic) - published"
docker exec $api kx content import-site `
  --catalogue "$box/cms/catalogue.json" --clients "$box/cms/clients.json" `
  --seed "$box/cms/cms_seed.json" --arabic "$box/cms/arabic.json"
Check 'kx content import-site' 

# ---------------------------------------------------------------- 2. wait for the worker
Step "2. Waiting for the worker: CMS events -> CRM website products and the AI knowledge base"
$deadline = (Get-Date).AddSeconds($WaitSeconds)
$lastKb = -1; $ready = $false
while ((Get-Date) -lt $deadline) {
  $pending = Count 'cms' "select count(*) from cms.outbox_events where published_at is null"
  $web = Count 'crm' "select count(*) from crm.website_products"
  $kb = Count 'agents' "select count(*) from agents.kb_documents"
  Write-Host ("  CMS events not yet sent: {0,4}   CRM website products: {1,3}/{2}   AI knowledge documents: {3}" -f $pending, $web, $expected, $kb)
  if ($pending -eq 0 -and $web -ge $expected -and $kb -gt 0 -and $kb -eq $lastKb) { $ready = $true; break }
  $lastKb = $kb
  Start-Sleep -Seconds 5
}
if (-not $ready) {
  Write-Host "  WARNING: not finished after $WaitSeconds s. Carrying on; run this script again later to complete the links." -ForegroundColor Yellow
}

# ---------------------------------------------------------------- 3. CRM: ERP
Step "3. CRM: Arifa's ERP stock list (items, stock, links to the website products; no costs in this copy)"
docker exec $api kx catalogue import-erp "$box/crm/erp-stock.xlsx"; Check 'kx catalogue import-erp' 

# ---------------------------------------------------------------- 4. CRM: prices
if ($SkipPrices) {
  Step "4. CRM prices: skipped (-SkipPrices)"
} else {
  Step "4. CRM: made-up TEST prices (only items without a price; never Arifa's real prices)"
  docker exec $api python "$box/loaders/load_prices.py" "$box/crm/test-prices.xlsx"; Check 'load_prices.py' 
}

# ---------------------------------------------------------------- 5. channels and templates
if ($SkipChannels) {
  Step "5. Channels and templates: skipped (-SkipChannels)"
} else {
  Step "5. Test channel accounts and message templates"
  $listed = (docker exec $api kx channels list) -join "`n"
  $channels = (Get-Content -Raw -Encoding UTF8 (Join-Path $here 'automation\channels.json') | ConvertFrom-Json).channels
  if (-not $SalesEmail) { $SalesEmail = "$(docker exec $api printenv KX_AUTO_SES__FROM_ADDRESS)".Trim() }
  foreach ($c in $channels) {
    if ($c.address -eq '{sales_email}') {
      # #259: no real address is kept in the data folder: the stack's own sending address is the test account
      if (-not $SalesEmail) {
        Write-Host "  skipped the test e-mail account: no sales address (KX_AUTO_SES__FROM_ADDRESS in .env, or -SalesEmail)" -ForegroundColor Yellow
        continue
      }
      $c.address = $SalesEmail; $c.external_id = $SalesEmail
    }
    if ($listed -match ('(?m)^' + [regex]::Escape($c.channel) + '\s+' + [regex]::Escape($c.purpose) + '\s+' + [regex]::Escape($c.address) + '\s')) {
      Write-Host "  already there: $($c.channel) $($c.purpose) $($c.address)"
      continue
    }
    $argv = @('exec', $api, 'kx', 'channels', 'add', '--channel', $c.channel, '--provider', $c.provider,
              '--external-id', $c.external_id, '--name', $c.name, '--address', $c.address,
              '--purpose', $c.purpose, '--secret-ref', $c.secret_ref)
    if ($c.region) { $argv += @('--region', $c.region) }
    if ($c.countries) { $argv += @('--countries', $c.countries) }
    if ($c.default) { $argv += '--default' }
    & docker @argv
    if ($LASTEXITCODE -ne 0) { Write-Host "  could not add $($c.address) (see above)" -ForegroundColor Yellow }
  }
  docker exec $api kx templates import "$box/automation/templates.json"; Check 'kx templates import' 
}

# ---------------------------------------------------------------- 6. summary
Step "6. What the databases hold now"
$rows = @(
  @('CMS documents (published content)', (Count 'cms' "select count(*) from cms.documents")),
  @('CRM website products', (Count 'crm' "select count(*) from crm.website_products")),
  @('CRM items (all ERP rows)', (Count 'crm' "select count(*) from crm.products")),
  @('CRM items for sale', (Count 'crm' "select count(*) from crm.products where sellable")),
  @('CRM items linked to a website product', (Count 'crm' "select count(*) from crm.products where cms_product_id is not null")),
  @('CRM items quotable (priced)', (Count 'crm' "select count(*) from crm.products where is_quotable")),
  @('AI knowledge documents', (Count 'agents' "select count(*) from agents.kb_documents")),
  @('AI knowledge chunks', (Count 'agents' "select count(*) from agents.kb_chunks")),
  @('Channel accounts', (Count 'automation' "select count(*) from automation.channel_accounts")),
  @('Message templates', (Count 'automation' "select count(*) from automation.message_templates"))
)
foreach ($r in $rows) { Write-Host ("  {0,-42} {1}" -f $r[0], $r[1]) }
try {
  $m = Invoke-RestMethod -Uri "$ApiUrl/v1/content/manifest" -TimeoutSec 15
  Write-Host ("  AI site map (GET /v1/content/manifest): revision {0}, {1} pages, {2} families, {3} products, {4} tour chapters" -f `
    $m.revision, @($m.pages).Count, @($m.families).Count, @($m.products).Count, @($m.chapters).Count)
} catch {
  Write-Host "  AI site map: could not read $ApiUrl/v1/content/manifest ($($_.Exception.Message))" -ForegroundColor Yellow
}
# #381: a priced item without a published website page: the AI cannot offer it (the 8325 of the 23 Dec tests)
$gaps = docker exec $api kx catalogue not-on-website
if ($LASTEXITCODE -ne 0) {
  Write-Host "  Priced items not on the website: not checked (this image has no such command yet)" -ForegroundColor Yellow
} elseif (@($gaps).Count -gt 1) {
  Write-Host "  WARNING: the AI cannot offer these items: they have a price, but the website does not show them." -ForegroundColor Yellow
  $gaps | ForEach-Object { Write-Host "  $_" -ForegroundColor Yellow }
  Write-Host "  Publish the page in the CMS, or link the item to its page on the CRM's catalogue screen." -ForegroundColor Yellow
} else { Write-Host "  $gaps" }
Write-Host ""
Write-Host "Done. Reload the website and start a NEW chat: the assistant can now move the pages." -ForegroundColor Green
