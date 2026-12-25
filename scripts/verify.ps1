#requires -Version 7.2
<#
.SYNOPSIS
  Checks a Takt installation from the outside. Reads only. Exits 1 if anything fails.

.DESCRIPTION
  Looks at: the application in Azure (running, healthy, which image), the address (does
  it answer, is sign-in on as the settings say, does it serve the modules the settings
  say), and the last log lines for errors.

  It cannot look inside a signed-in session. After it passes, a person signs in and looks
  at the screen: AGENT-SETUP.md, step 7.
#>
. "$PSScriptRoot/common.ps1"
$s = Read-TaktSettings
$failed = 0
function Check([bool] $ok, [string] $good, [string] $bad) {
    if ($ok) { Write-Ok $good } else { Write-Bad $bad; $script:failed++ }
}

$app = Get-TaktApp $s
if (-not $app) { Write-Bad "No container app '$($s.name)' in $($s.resourceGroup). Is Takt installed, and is this the right subscription?"; exit 1 }
$container = $app.properties.template.containers[0]
$url = if ($s.publicUrl) { "$($s.publicUrl)".TrimEnd('/') } else { "https://$($app.properties.configuration.ingress.fqdn)" }
Write-Host "  $url   image $($container.image.Split('/')[-1])"

$revisions = Invoke-Az containerapp revision list -n $s.name -g $s.resourceGroup --query "[?properties.active].{name:name, health:properties.healthState, state:properties.runningState}" -o json | ConvertFrom-Json
$current = $revisions | Where-Object name -eq $app.properties.latestRevisionName
Check ($current.health -eq 'Healthy' -and $current.state -like 'Running*') "Revision $($current.name) is healthy and running" `
    "Revision $($app.properties.latestRevisionName) is $($current.health) / $($current.state)"
$scale = $app.properties.template.scale
Check ($scale.minReplicas -eq 1 -and $scale.maxReplicas -eq 1) 'Exactly one copy runs' "Scale is $($scale.minReplicas)..$($scale.maxReplicas); Takt must run as exactly one copy"

function Ask([string] $path) {
    try { Invoke-WebRequest "$url$path" -MaximumRedirection 0 -SkipHttpErrorCheck -TimeoutSec 60 -ErrorAction Stop }
    catch { $null }
}
$status = $null
foreach ($try in 1..12) {  # a new revision takes a moment to take the traffic
    $status = Ask '/api/auth/status'
    if ($status -and $status.StatusCode -eq 200) { break }
    Start-Sleep -Seconds 10
}
Check ($status -and $status.StatusCode -eq 200) 'The address answers over HTTPS' "The address does not answer (HTTP $($status.StatusCode))"
if ($status -and $status.StatusCode -eq 200) {
    $mode = ($status.Content | ConvertFrom-Json).auth
    $want = if ($s.signIn.clientId) { 'entra' } else { 'off' }
    Check ($mode -eq $want) "Sign-in is $(if ($mode -eq 'entra') { 'on' } else { 'OFF: anyone with the address can use Takt' })" "Sign-in is '$mode' but the settings say '$want'"

    $front = Ask '/'
    $to = "$($front.Headers.Location)"
    if ($s.modules -eq 'warehouse') {
        Check ($front.StatusCode -eq 302 -and $to -eq '/warehouse') 'Opens on Takt Warehouse' "/ answered $($front.StatusCode) $to, expected a redirect to /warehouse"
        $board = Ask '/api/schedule/board'
        Check ($board.StatusCode -eq 404 -and $board.Content -match 'Warehouse only') 'The scheduler is not served' "/api/schedule/board answered $($board.StatusCode); the scheduler should not be there"
    } elseif ($mode -eq 'entra') {
        Check ($front.StatusCode -eq 302 -and $to -like '/auth/login*') 'A visitor who is not signed in is sent to sign in' "/ answered $($front.StatusCode) $to"
        $board = Ask '/api/schedule/board'
        Check ($board.StatusCode -eq 401) 'The API refuses a caller who is not signed in' "/api/schedule/board answered $($board.StatusCode) without sign-in"
    } else {
        Check ($front.StatusCode -eq 200) 'The scheduler page loads' "/ answered $($front.StatusCode)"
    }
    $tasks = Ask '/warehouse/tasks'
    Check ($tasks.StatusCode -eq 200) 'The handheld page loads (scanners pair here)' "/warehouse/tasks answered $($tasks.StatusCode)"
    if ($mode -eq 'entra') {
        $login = Ask '/auth/login'
        $where = "$($login.Headers.Location)"
        Check ($login.StatusCode -eq 302 -and $where -like "*/$($s.signIn.tenantId)/oauth2/v2.0/authorize*") 'Sign-in goes to your own tenant' "/auth/login answered $($login.StatusCode) $where"
        Check ($where -like "*redirect_uri=$([uri]::EscapeDataString("$url/auth/callback"))*") 'Sign-in returns to this address' 'Sign-in would return to another address: check publicUrl'
    }
}

$log = & az containerapp logs show -n $s.name -g $s.resourceGroup --tail 200 --format text 2>$null
$errors = @($log | Select-String -Pattern 'Traceback|ERROR|database is locked')
Check ($errors.Count -eq 0) 'No errors in the last 200 log lines' "$($errors.Count) error line(s) in the log, the last: $("$($errors | Select-Object -Last 1)".Trim())"

Write-Host ''
if ($failed) { Write-Host "$failed check(s) failed." -ForegroundColor Red; exit 1 }
Write-Host 'All checks passed.' -ForegroundColor Green
exit 0
