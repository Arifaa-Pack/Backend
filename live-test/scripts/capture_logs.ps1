# Save one test run's backend logs, all containers merged in time order, and pull out every error and warning
# (8 Dec, WP-G6; errors file and summary 9 Dec).
#
#   powershell -File live-test\scripts\capture_logs.ps1 -Name email-negotiation
#   powershell -File live-test\scripts\capture_logs.ps1 -Name email-negotiation -Deal 0b1c... -Since 30m
#
# Writes to live-test\results\logs\ (git-ignored: it holds test buyer texts):
#   <date>_<name>.log          everything, in time order, each line tagged [api] / [worker] / [worker-ai] / [beat]
#   <date>_<name>_errors.log   only WARNING / ERROR / CRITICAL lines, each with its stack trace underneath
#   <date>_<name>_deal.log     with -Deal: only that deal's lines (with their stack traces)
# and prints a summary: how many errors and warnings, and which kinds. Run it with the debug add-on on
# (live-test\compose\debug.yml); how to read the lines: live-test\DEBUGGING.md, section "Errors and warnings".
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
$dir = (Resolve-Path $dir).Path
$stamp = Get-Date -Format "yyyy-MM-dd_HHmm"
$base = Join-Path $dir ("{0}_{1}" -f $stamp, $Name)

# a log line of ours or of a library: readable "[error    ]" or JSON "level": "error"
$levelRe = '\[(debug|info|warning|error|critical)\s*\]|"level":\s*"(debug|info|warning|error|critical)"'
$badRe = '\[(warning|error|critical)\s*\]|"level":\s*"(warning|error|critical)"'
$errorRe = '\[(error|critical)\s*\]|"level":\s*"(error|critical)"'

# 1. read every container; keep docker's own order inside one container (Seq) for lines with the same time
$rows = New-Object System.Collections.Generic.List[object]
$seq = 0
foreach ($service in $services) {
    $container = "$Project-$service-1"
    $sinceArg = if ($Since) { "--since $Since" } else { "" }
    # cmd /c: Windows PowerShell 5.1 turns a program's stderr lines into error records; docker logs uses both
    $out = cmd /c "docker logs --timestamps $sinceArg $container 2>&1"
    foreach ($line in $out) {
        $text = [string]$line
        $cut = $text.IndexOf(" ")
        if ($cut -le 0) { continue }
        $seq++
        $rows.Add([pscustomobject]@{
            Time = $text.Substring(0, $cut); Seq = $seq; Service = $service; Text = $text.Substring($cut + 1)
        })
    }
}
$sorted = $rows | Sort-Object Time, Seq   # docker's RFC 3339 times sort as text

# 2. blocks: a leveled line plus the lines under it from the same container (a stack trace, a multi-line text)
$current = @{}
foreach ($r in $sorted) {
    if ($r.Text -match $levelRe) {
        $current[$r.Service] = $r
        $r | Add-Member Head $r
    } else {
        $head = $current[$r.Service]
        $r | Add-Member Head $(if ($head) { $head } else { $r })
    }
}
function Write-Rows($items, $path) {
    $items | ForEach-Object { "{0} [{1}] {2}" -f $_.Time, $_.Service, $_.Text } | Out-File -Encoding utf8 $path
}

Write-Rows $sorted "$base.log"
Write-Host ("{0} lines -> {1}.log" -f @($sorted).Count, $base)

$bad = @($sorted | Where-Object { $_.Head.Text -match $badRe })
Write-Rows $bad "${base}_errors.log"
$heads = @($bad | Where-Object { $_.Head -eq $_ })
$errors = @($heads | Where-Object { $_.Text -match $errorRe }).Count
$warnings = $heads.Count - $errors
Write-Host ""
Write-Host ("ERRORS: {0}   WARNINGS: {1}   -> {2}_errors.log" -f $errors, $warnings, $base) -ForegroundColor $(if ($errors) { "Red" } elseif ($warnings) { "Yellow" } else { "Green" })
if ($heads.Count) {
    # which kinds: the event name after the level (ours: job.retry, outbound.refused ...; libraries: the text)
    $heads | ForEach-Object {
        $t = $_.Text
        if ($t -match '\]\s+(.+?)\s+\[([a-z_][\w.]*)\]') {
            # a library line: "<message> [celery.app.trace]" -> "celery.app.trace: <message>"
            $msg = $Matches[1]
            "{0}: {1}  [{2}]" -f $Matches[2], $msg.Substring(0, [Math]::Min(50, $msg.Length)), $_.Service
        } elseif ($t -match '\]\s+(\S+)') {
            "{0}  [{1}]" -f $Matches[1], $_.Service   # ours: job.retry, outbound.refused ...
        } else {
            $t.Substring(0, [Math]::Min(60, $t.Length))
        }
    } | Group-Object | Sort-Object Count -Descending | ForEach-Object { Write-Host ("  {0,4} x {1}" -f $_.Count, $_.Name) }
}

if ($Deal) {
    $mine = @($sorted | Where-Object { $_.Head.Text.Contains($Deal) })
    Write-Rows $mine "${base}_deal.log"
    Write-Host ""
    Write-Host ("{0} lines name deal {1} -> {2}_deal.log" -f $mine.Count, $Deal, $base)
    $mine | ForEach-Object { Write-Host ("{0} [{1}] {2}" -f $_.Time, $_.Service, $_.Text) }
}
