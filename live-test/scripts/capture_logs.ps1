# Save one test run's backend logs to a file, all containers merged in time order (8 Dec, WP-G6).
#
#   powershell -File live-test\scripts\capture_logs.ps1 -Name email-negotiation
#   powershell -File live-test\scripts\capture_logs.ps1 -Name email-negotiation -Deal 0b1c... -Since 30m
#
# Writes live-test\results\logs\<date>_<name>.log (git-ignored: it holds test buyer texts). With -Deal it also
# writes <date>_<name>_deal.log with only the lines that name that deal (deal_ref) and prints them. Run it with
# the debug add-on on (live-test\compose\debug.yml) to get every step; how to read it: live-test\DEBUGGING.md.
param(
    [Parameter(Mandatory = $true)][string]$Name,
    [string]$Deal = "",
    [string]$Since = "",
    [string]$Project = "kxuser"
)
$ErrorActionPreference = "Stop"
$services = @("api", "worker", "worker-ai", "beat")
$dir = Join-Path $PSScriptRoot "..\results\logs"
New-Item -ItemType Directory -Force $dir | Out-Null
$stamp = Get-Date -Format "yyyy-MM-dd_HHmm"
$file = Join-Path $dir ("{0}_{1}.log" -f $stamp, $Name)

$lines = New-Object System.Collections.Generic.List[string]
foreach ($service in $services) {
    $container = "$Project-$service-1"
    $sinceArg = if ($Since) { "--since $Since" } else { "" }
    # cmd /c: Windows PowerShell 5.1 turns a program's stderr lines into error records; docker logs uses both
    $out = cmd /c "docker logs --timestamps $sinceArg $container 2>&1"
    foreach ($line in $out) {
        $text = [string]$line
        $cut = $text.IndexOf(" ")
        if ($cut -gt 0) {
            # "<docker time> <line>" -> "<docker time> [service] <line>", so the merged file says who wrote it
            $lines.Add($text.Substring(0, $cut) + " [" + $service + "] " + $text.Substring($cut + 1))
        }
    }
}
$merged = $lines | Sort-Object   # docker's RFC 3339 times sort as text
$merged | Out-File -Encoding utf8 $file
Write-Host ("{0} lines -> {1}" -f $merged.Count, (Resolve-Path $file))

if ($Deal) {
    $dealFile = Join-Path $dir ("{0}_{1}_deal.log" -f $stamp, $Name)
    $mine = $merged | Where-Object { $_.Contains($Deal) }
    $mine | Out-File -Encoding utf8 $dealFile
    Write-Host ("{0} lines name deal {1} -> {2}" -f @($mine).Count, $Deal, (Resolve-Path $dealFile))
    $mine | ForEach-Object { Write-Host $_ }
}
