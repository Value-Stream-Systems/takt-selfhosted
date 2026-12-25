#requires -Version 7.2
<#
.SYNOPSIS
  Gives a person (or a security group) a Takt role, or lists who has one.

.DESCRIPTION
  Roles: Admin, Planner, Supervisor, Viewer. A role takes effect at the person's next
  sign-in (sessions last 12 hours). Needs the Azure CLI signed in to your tenant with
  rights to manage the "Takt" enterprise application.

.EXAMPLE
  ./scripts/assign-role.ps1 -User dana@example.com -Role Supervisor
  ./scripts/assign-role.ps1 -Group "Warehouse leads" -Role Supervisor
  ./scripts/assign-role.ps1 -List
#>
param(
    [string] $User = '',
    [string] $Group = '',
    [ValidateSet('Admin', 'Planner', 'Supervisor', 'Viewer')] [string] $Role = 'Viewer',
    [switch] $List
)
. "$PSScriptRoot/common.ps1"
$s = Read-TaktSettings
if (-not $s.signIn.clientId) { throw 'No sign-in app in takt.settings.json. Run setup-entra.ps1 -SignIn first.' }

$sp = Invoke-Az ad sp show --id $s.signIn.clientId --query '{id:id, roles:appRoles[].{id:id, value:value}}' -o json | ConvertFrom-Json
$graph = "https://graph.microsoft.com/v1.0/servicePrincipals/$($sp.id)/appRoleAssignedTo"

if ($List -or (-not $User -and -not $Group)) {
    $rows = (Invoke-Az rest --method GET --url $graph -o json | ConvertFrom-Json).value
    if (-not $rows) { Write-Host 'Nobody has a Takt role yet.'; return }
    $rows | ForEach-Object {
        $id = $_.appRoleId
        $role = ($sp.roles | Where-Object id -eq $id).value
        [pscustomobject]@{ Who = $_.principalDisplayName; Kind = $_.principalType; Role = if ($role) { $role } else { '(none: cannot use Takt)' } }
    } | Sort-Object Role, Who | Format-Table -AutoSize
    return
}

$roleId = ($sp.roles | Where-Object value -eq $Role).id
if (-not $roleId) { throw "The Takt application has no role '$Role'." }
if ($Group) {
    $who = @(Invoke-Az ad group list --display-name $Group --query "[?displayName=='$Group'].id" -o tsv)
    if ($who.Count -ne 1) { throw "Found $($who.Count) groups named '$Group'." }
    $principal, $label = $who[0].Trim(), "group $Group"
} else {
    $principal = & az ad user show --id $User --query id -o tsv 2>$null
    if (-not $principal) { throw "No user '$User' in this tenant." }
    $principal, $label = $principal.Trim(), $User
}

$body = Join-Path ([IO.Path]::GetTempPath()) "takt-role-$PID.json"
@{ principalId = $principal; resourceId = $sp.id; appRoleId = $roleId } | ConvertTo-Json | Set-Content $body -Encoding utf8
try {
    $out = & az rest --method POST --url $graph --headers 'Content-Type=application/json' --body "@$body" 2>&1
    if ($LASTEXITCODE -eq 0) { Write-Ok "$label is now Takt $Role" }
    elseif ("$out" -match 'already exists') { Write-Ok "$label already is Takt $Role" }
    else { throw "Could not assign the role: $out" }
} finally {
    Remove-Item $body -ErrorAction SilentlyContinue
}
