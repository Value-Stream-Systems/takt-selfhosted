#requires -Version 7.2
<#
.SYNOPSIS
  Checks that this machine and this Azure sign-in can install Takt. Changes nothing
  unless -Register is given.

.DESCRIPTION
  Looks at: the Azure CLI and Bicep, the sign-in, the subscription, the resource providers
  Takt's resources need, and the rights on the resource group. Exits 1 when something
  would stop the installation.

  -Register   register the resource providers that are missing (needs rights on the
              subscription; it can take a few minutes).
#>
param([switch] $Register)
. "$PSScriptRoot/common.ps1"
$failed = 0

Write-Step 'Tools'
if (Get-Command az -ErrorAction SilentlyContinue) { Write-Ok 'Azure CLI found' } else { Write-Bad 'Azure CLI (az) is not installed: https://aka.ms/azure-cli'; exit 1 }
& az bicep version *> $null
if ($LASTEXITCODE -eq 0) { Write-Ok 'Bicep available' } else { Write-Note 'Bicep is not installed yet; az installs it on first use (az bicep install)' }
& az containerapp --help *> $null
if ($LASTEXITCODE -eq 0) { Write-Ok 'az containerapp commands available' } else { Write-Bad 'az containerapp is not available: az extension add -n containerapp'; $failed++ }

Write-Step 'Settings'
$s = Read-TaktSettings
Write-Ok "takt.settings.json reads: '$($s.name)' in $($s.resourceGroup), $($s.location), modules=$($s.modules), time zone $($s.timeZone)"
if (-not $s.signIn.clientId) { Write-Note 'No sign-in app yet (signIn.clientId): run setup-entra.ps1 -SignIn, or the installation is open to anyone with the address' }
if (-not $s.businessCentral.clientId) { Write-Note 'No Business Central connection yet (businessCentral.clientId): Takt will start on demo data' }

Write-Step 'Azure sign-in'
& az account show *> $null
if ($LASTEXITCODE -ne 0) { Write-Bad 'Not signed in. Run: az login'; exit 1 }
$account = Use-TaktSubscription $s

Write-Step 'Resource providers'
foreach ($ns in 'Microsoft.App', 'Microsoft.ContainerRegistry', 'Microsoft.OperationalInsights', 'Microsoft.Storage', 'Microsoft.ManagedIdentity') {
    $state = Invoke-Az provider show -n $ns --query registrationState -o tsv
    if ($state -eq 'Registered') { Write-Ok $ns; continue }
    if ($Register) {
        Invoke-Az provider register -n $ns --wait | Out-Null
        Write-Ok "$ns registered"
    } else {
        Write-Bad "$ns is $state. Run this script with -Register, or: az provider register -n $ns --wait"
        $failed++
    }
}

Write-Step 'Rights'
$scope = "/subscriptions/$($account.id)/resourceGroups/$($s.resourceGroup)"
$exists = (Invoke-Az group exists -n $s.resourceGroup) -eq 'true'
$me = & az ad signed-in-user show --query id -o tsv 2>$null
if (-not $me) {
    Write-Note 'Signed in as an application, not a person: rights are not checked here. It needs Owner on the resource group.'
} else {
    $roles = @(Invoke-Az role assignment list --assignee $me --scope $scope --include-inherited --include-groups --query '[].roleDefinitionName' -o tsv)
    $canAssign = $roles | Where-Object { $_ -in 'Owner', 'User Access Administrator', 'Role Based Access Control Administrator' }
    $canDeploy = $roles | Where-Object { $_ -in 'Owner', 'Contributor' }
    if ($canDeploy -and $canAssign) { Write-Ok "Roles here: $(($roles | Sort-Object -Unique) -join ', ')" }
    else {
        Write-Bad "Roles here: $(($roles | Sort-Object -Unique) -join ', '). Needed: Owner, or Contributor plus Role Based Access Control Administrator."
        if (-not $exists) { Write-Note "The resource group $($s.resourceGroup) does not exist yet, so the rights must come from the subscription." }
        $failed++
    }
}
if ($exists) { Write-Ok "Resource group $($s.resourceGroup) exists" } else { Write-Note "Resource group $($s.resourceGroup) will be created in $($s.location)" }

Write-Host ''
if ($failed) { Write-Host "$failed thing(s) to fix before installing." -ForegroundColor Red; exit 1 }
Write-Host 'Ready to install.' -ForegroundColor Green
