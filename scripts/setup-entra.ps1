#requires -Version 7.2
<#
.SYNOPSIS
  Creates Takt's two app registrations in YOUR Microsoft Entra tenant.

.DESCRIPTION
  Run with the Azure CLI signed in to the tenant your Business Central and your users are
  in (az login --tenant <id>). The account needs to be able to create app registrations;
  granting consent needs Global Administrator, Privileged Role Administrator or Cloud
  Application Administrator.

  -Connector    "Takt Connector": how Takt reads and writes Business Central. Gets the
                application permission Dynamics 365 Business Central > API.ReadWrite.All
                and, if you may, administrator consent.
  -SignIn       "Takt": how your people sign in. Accounts of this tenant only, with the
                four Takt roles (Admin, Planner, Supervisor, Viewer).
  -Admin <upn>  with -SignIn: give this person the Takt Admin role.

  The ids are written to takt.settings.json and the client secrets to takt.secrets.json.
  Neither secret is shown. Running it again finds the registrations by name and adds a new
  secret beside the old one.

.EXAMPLE
  ./scripts/setup-entra.ps1 -Connector -SignIn -Admin dana@example.com
#>
param(
    [switch] $Connector,
    [switch] $SignIn,
    [string] $Admin = '',
    [string] $ConnectorName = 'Takt Connector',
    [string] $SignInName = 'Takt',
    [ValidateRange(1, 2)] [int] $SecretYears = 1
)
. "$PSScriptRoot/common.ps1"
if (-not $Connector -and -not $SignIn) { Get-Help $PSCommandPath -Detailed; return }

$s = Read-TaktSettings
$tenant = (Invoke-Az account show --query tenantId -o tsv).Trim()
Write-Host "Microsoft Entra tenant: $tenant"

function Get-OrCreateApp([string] $displayName, [string[]] $extra) {
    $found = @(Invoke-Az ad app list --display-name $displayName --query "[?displayName=='$displayName'].appId" -o tsv)
    if ($found.Count -gt 1) { throw "There are $($found.Count) app registrations named '$displayName'. Remove the ones not in use, or pass another name." }
    if ($found.Count -eq 1) { Write-Ok "'$displayName' exists ($($found[0]))"; return $found[0] }
    $appId = (Invoke-Az ad app create --display-name $displayName --sign-in-audience AzureADMyOrg @extra --query appId -o tsv).Trim()
    Write-Ok "'$displayName' created ($appId)"
    $appId
}

function Get-OrCreateServicePrincipal([string] $appId) {
    $id = & az ad sp show --id $appId --query id -o tsv 2>$null
    if (-not $id) { $id = Invoke-Az ad sp create --id $appId --query id -o tsv }
    $id.Trim()
}

function New-Secret([string] $appId) {
    # --append: a secret already in use by a running installation keeps working
    (Invoke-Az ad app credential reset --id $appId --display-name "Takt $(Get-Date -Format yyyy-MM-dd)" --years $SecretYears --append --query password -o tsv).Trim()
}

if ($Connector) {
    Write-Step 'Takt Connector: the application Business Central will know Takt as'
    $role = & az ad sp show --id $script:BcApi --query "appRoles[?value=='API.ReadWrite.All'].id | [0]" -o tsv 2>$null
    if (-not $role) { throw 'This tenant has no "Dynamics 365 Business Central" application. Is this the tenant your Business Central is in?' }
    $appId = Get-OrCreateApp $ConnectorName @()
    Get-OrCreateServicePrincipal $appId | Out-Null
    $have = @(Invoke-Az ad app show --id $appId --query "requiredResourceAccess[?resourceAppId=='$($script:BcApi)'].resourceAccess[].id" -o tsv)
    if ($have -notcontains $role.Trim()) {
        Invoke-Az ad app permission add --id $appId --api $script:BcApi --api-permissions "$($role.Trim())=Role" --only-show-errors | Out-Null
    }
    Write-Ok 'Permission: Dynamics 365 Business Central > API.ReadWrite.All (application)'
    $consented = $false
    foreach ($try in 1..4) {  # a registration made seconds ago is not always known everywhere yet
        & az ad app permission admin-consent --id $appId --only-show-errors *> $null
        if ($LASTEXITCODE -eq 0) { $consented = $true; break }
        Start-Sleep -Seconds 10
    }
    if ($consented) { Write-Ok 'Administrator consent granted' }
    else {
        Write-Bad 'Administrator consent was NOT granted (this account may not, or Entra was not ready).'
        Write-Note "An administrator grants it here: https://login.microsoftonline.com/$tenant/adminconsent?client_id=$appId"
    }
    Save-TaktSecret 'bcClientSecret' (New-Secret $appId)
    $s.businessCentral.clientId = $appId
    if (-not $s.businessCentral.tenantId) { $s.businessCentral.tenantId = $tenant }
    Save-TaktSettings $s
    Write-Ok "Secret stored in takt.secrets.json, valid $SecretYears year(s). Put the expiry in a calendar."
    Write-Host ''
    Write-Host 'Next, in Business Central (a person with SUPER does this):'
    Write-Host "  Microsoft Entra Applications > New > Client ID $appId, State Enabled,"
    Write-Host '  then give it the permission sets  TAKT CONN  and  D365 BASIC.'
}

if ($SignIn) {
    Write-Step 'Takt: the application your people sign in to'
    $roles = @(
        @{ value = 'Admin'; displayName = 'Takt Admin'; description = 'Everything in Takt.' }
        @{ value = 'Planner'; displayName = 'Takt Planner'; description = 'Runs the schedule and writes plan changes to Business Central.' }
        @{ value = 'Supervisor'; displayName = 'Takt Supervisor'; description = 'Runs the warehouse: releases waves, pairs scanners, sets worker PINs.' }
        @{ value = 'Viewer'; displayName = 'Takt Viewer'; description = 'Sees everything, changes nothing.' }
    ) | ForEach-Object { $_ + @{ id = [guid]::NewGuid().ToString(); isEnabled = $true; allowedMemberTypes = @('User') } }
    $rolesFile = Join-Path ([IO.Path]::GetTempPath()) "takt-roles-$PID.json"
    ConvertTo-Json @($roles) -Depth 4 | Set-Content $rolesFile -Encoding utf8
    try { $appId = Get-OrCreateApp $SignInName @('--app-roles', "@$rolesFile") }
    finally { Remove-Item $rolesFile -ErrorAction SilentlyContinue }
    $spId = Get-OrCreateServicePrincipal $appId
    # only people who were given a Takt role get as far as Takt
    Invoke-Az ad sp update --id $spId --set appRoleAssignmentRequired=true --only-show-errors | Out-Null
    Write-Ok 'Only people with a Takt role can sign in (Assignment required: Yes)'
    Save-TaktSecret 'entraClientSecret' (New-Secret $appId)
    $s.signIn.clientId = $appId
    $s.signIn.tenantId = $tenant
    Save-TaktSettings $s
    Write-Ok "Secret stored in takt.secrets.json, valid $SecretYears year(s). Put the expiry in a calendar."
    if ($Admin) { & "$PSScriptRoot/assign-role.ps1" -User $Admin -Role Admin }
    Write-Host ''
    Write-Host 'install.ps1 registers the address sign-in returns to. Give people their roles with'
    Write-Host '  ./scripts/assign-role.ps1 -User someone@example.com -Role Supervisor'
}
