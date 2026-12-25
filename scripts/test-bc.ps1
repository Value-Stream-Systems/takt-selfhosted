#requires -Version 7.2
<#
.SYNOPSIS
  Proves the Business Central side is ready, from this machine, before Takt is installed
  or when it says it cannot reach Business Central. Reads only.

.DESCRIPTION
  Signs in as the Takt Connector application and asks Business Central four things:
  does it let this application in, is the Takt Connector extension published, is the
  company there, and what can it see. Each failure says what to fix. Exits 1 on failure.
#>
. "$PSScriptRoot/common.ps1"
$s = Read-TaktSettings
$bc = $s.businessCentral
foreach ($key in 'tenantId', 'environment', 'company', 'clientId') {
    if (-not $bc.$key) { throw "businessCentral.$key is empty in takt.settings.json." }
}
$secret = Get-TaktSecret 'bcClientSecret'
if (-not $secret) { throw 'No Business Central client secret: takt.secrets.json has none and TAKT_BC_CLIENT_SECRET is not set.' }

function Read-Error($err) {
    try { ($err.ErrorDetails.Message | ConvertFrom-Json).error.message } catch { "$($err.Exception.Message)" }
}

Write-Step 'Sign in as the Takt Connector application'
try {
    $token = (Invoke-RestMethod -Method Post -Uri "https://login.microsoftonline.com/$($bc.tenantId)/oauth2/v2.0/token" -Body @{
            grant_type = 'client_credentials'; client_id = $bc.clientId; client_secret = $secret
            scope = 'https://api.businesscentral.dynamics.com/.default'
        }).access_token
    Write-Ok 'Microsoft Entra issued a token'
} catch {
    Write-Bad "No token: $(try { ($_.ErrorDetails.Message | ConvertFrom-Json).error_description.Split("`n")[0] } catch { $_.Exception.Message })"
    Write-Note 'Check the client id, the secret (expired?) and the tenant id.'
    exit 1
}
$headers = @{ Authorization = "Bearer $token"; Accept = 'application/json' }
$api = "https://api.businesscentral.dynamics.com/v2.0/$($bc.tenantId)/$($bc.environment)/api/vss/takt/v1.0"

Write-Step "Business Central environment '$($bc.environment)'"
try {
    $companies = (Invoke-RestMethod -Uri "$api/companies" -Headers $headers).value
    Write-Ok "Reached it: $($companies.Count) companies"
} catch {
    $code = [int]$_.Exception.Response.StatusCode
    Write-Bad "HTTP ${code}: $(Read-Error $_)"
    switch ($code) {
        401 { Write-Note 'Business Central does not know this application. Register it under Microsoft Entra Applications (State: Enabled), and check that administrator consent was granted for API.ReadWrite.All.' }
        403 { Write-Note 'The application is known but may not read this. Give it the permission sets TAKT CONN and D365 BASIC.' }
        404 { Write-Note "No such environment or no Takt API there. Check the environment name ('$($bc.environment)') and that the Takt Connector extension is published in it." }
        default { Write-Note 'See the message above.' }
    }
    exit 1
}

$company = $companies | Where-Object { $_.name -eq $bc.company -or $_.id -eq $bc.company -or $_.displayName -eq $bc.company } | Select-Object -First 1
if (-not $company) {
    Write-Bad "No company '$($bc.company)'. There: $(($companies | ForEach-Object name) -join ', ')"
    exit 1
}
Write-Ok "Company '$($company.name)'"
$base = "$api/companies($($company.id))"

Write-Step 'Takt Connector extension'
$meta = Invoke-RestMethod -Uri "$api/`$metadata" -Headers @{ Authorization = "Bearer $token" }
$text = if ($meta -is [xml]) { $meta.OuterXml } else { "$meta" }
if ($text -notmatch 'taktWhseLocations') { Write-Bad 'The Takt API is there but has no warehouse pages: the connector is older than 1.0.0.12.'; exit 1 }
if ($text -match 'useAsInTransit') { Write-Ok 'Version 1.0.0.22 or later' }
else { Write-Bad 'Older than 1.0.0.22. Upload dist/TaktConnector_*.app in Business Central (Extension Management > Upload Extension).'; exit 1 }

Write-Step 'What the application can read'
$failed = 0
$checks = @(
    @{ set = 'taktItems'; what = 'items' }
    @{ set = 'taktWhseLocations'; what = 'locations' }
    @{ set = 'taktWhseBins'; what = 'bins' }
    @{ set = 'taktSalesLines'; what = 'open sales lines' }
)
if ($s.modules -eq 'all') { $checks += @{ set = 'taktWorkCenters'; what = 'work centers' }, @{ set = 'taktProductionOrders'; what = 'production orders' } }
foreach ($c in $checks) {
    try {
        $rows = (Invoke-RestMethod -Uri "$base/$($c.set)?`$top=1" -Headers $headers).value
        if ($rows.Count) { Write-Ok "$($c.what): yes" } else { Write-Note "$($c.what): none found (allowed to read, but the company has none)" }
    } catch {
        Write-Bad "$($c.what): HTTP $([int]$_.Exception.Response.StatusCode) $(Read-Error $_)"
        $failed++
    }
}
try {
    $locations = (Invoke-RestMethod -Uri "$base/taktWhseLocations?`$select=code,name,binMandatory,directedPutAwayAndPick,useAsInTransit" -Headers $headers).value
    $withBins = @($locations | Where-Object binMandatory)
    if ($withBins) { Write-Ok "Locations with bins, where Takt Warehouse can work: $(($withBins | ForEach-Object { "$($_.code)$(if ($_.directedPutAwayAndPick) { ' (directed put-away and pick)' })" }) -join ', ')" }
    else { Write-Note 'No location has Bin Mandatory. Takt Warehouse needs a location with bins.' }
} catch { $failed++ }

Write-Host ''
if ($failed) { Write-Host 'Business Central is reachable but the application is missing permissions. See above.' -ForegroundColor Red; exit 1 }
Write-Host 'Business Central is ready for Takt.' -ForegroundColor Green
