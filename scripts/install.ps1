#requires -Version 7.2
<#
.SYNOPSIS
  Installs Takt into your Azure subscription, or applies changed settings to an
  installation that exists.

.DESCRIPTION
  Reads takt.settings.json and the secrets (takt.secrets.json or environment variables),
  then:
    1. creates the resource group, the registry, storage, logs and the environment
    2. builds the Takt image from this repository, in the registry (no Docker needed here)
    3. starts the application from that image
    4. registers the address sign-in returns to, on the sign-in app registration
    5. runs verify.ps1

  Safe to run again: it changes what differs. It always sends the secrets it finds, so run
  it from a place that has them, or a secret in use is replaced by the word "unset".

  -SkipBuild        do not build. Alone: apply changed settings and secrets to the
                    installation, keeping the image it runs. With -ImageTag: start that
                    image, which must be in the registry
  -ImageTag <tag>   tag to build or start. Default: the date and time, e.g. 20270104-0915
#>
param(
    [switch] $SkipBuild,
    [string] $ImageTag = ''
)
. "$PSScriptRoot/common.ps1"
$s = Read-TaktSettings
if ($SkipBuild -and -not $ImageTag) {
    # settings only: keep the image that is running
    $running = Get-TaktApp $s
    if (-not $running) { throw '-SkipBuild without -ImageTag changes the settings of an installation that exists, and there is none yet.' }
    $ImageTag = $running.properties.template.containers[0].image.Split(':')[-1]
}
if (-not $ImageTag) { $ImageTag = Get-Date -Format 'yyyyMMdd-HHmm' }

Write-Step 'Where'
Use-TaktSubscription $s | Out-Null
$bcSecret = Get-TaktSecret 'bcClientSecret'
$entraSecret = Get-TaktSecret 'entraClientSecret'
$aiKey = Get-TaktSecret 'azureAiApiKey'
if ($s.businessCentral.clientId -and -not $bcSecret) { throw 'businessCentral.clientId is set but there is no Business Central client secret (takt.secrets.json or TAKT_BC_CLIENT_SECRET).' }
if ($s.signIn.clientId -and -not $entraSecret) { throw 'signIn.clientId is set but there is no sign-in client secret (takt.secrets.json or TAKT_ENTRA_CLIENT_SECRET).' }
if ($s.signIn.clientId -and $s.signIn.tenantId -notmatch '^[0-9a-fA-F-]{36}$') { throw 'signIn.tenantId must be your tenant id (a GUID), not a domain name.' }
if (-not $s.signIn.clientId) { Write-Note 'NO SIGN-IN: anyone who can reach the address will be able to use Takt. Fine for a first look, not for real data.' }
if (-not $s.businessCentral.clientId) { Write-Note 'No Business Central connection: Takt will start on its built-in demo data.' }

function Deploy([bool] $withApp) {
    # Parameters go through a file, so no secret is on a command line. The file is removed.
    $values = [ordered]@{
        name = $s.name; location = $s.location; deployApp = $withApp; imageTag = $ImageTag
        modules = $s.modules; timeZone = $s.timeZone; publicUrl = "$($s.publicUrl)".TrimEnd('/')
        bcTenantId = "$($s.businessCentral.tenantId)"; bcEnvironment = "$($s.businessCentral.environment)"
        bcCompany = "$($s.businessCentral.company)"; bcClientId = "$($s.businessCentral.clientId)"
        bcClientSecret = if ($withApp) { $bcSecret } else { '' }
        entraClientId = "$($s.signIn.clientId)"; entraTenantId = "$($s.signIn.tenantId)"
        entraClientSecret = if ($withApp) { $entraSecret } else { '' }
        azureAiEndpoint = "$($s.azureAi.endpoint)"; azureAiDeployment = "$($s.azureAi.deployment)"
        azureAiApiKey = if ($withApp) { $aiKey } else { '' }
    }
    $parameters = [ordered]@{}
    foreach ($key in $values.Keys) { $parameters[$key] = @{ value = $values[$key] } }
    $file = Join-Path ([IO.Path]::GetTempPath()) "takt-parameters-$PID.json"
    @{ '$schema' = 'https://schema.management.azure.com/schemas/2019-04-01/deploymentParameters.json#'
        contentVersion = '1.0.0.0'; parameters = $parameters } | ConvertTo-Json -Depth 5 | Set-Content $file -Encoding utf8
    try {
        Invoke-Az deployment group create -g $s.resourceGroup -n "takt-$(if ($withApp) { 'app' } else { 'base' })" `
            -f (Join-Path $script:Root 'infra/main.bicep') --parameters "@$file" --query properties.outputs -o json | ConvertFrom-Json
    } finally {
        Remove-Item $file -Force -ErrorAction SilentlyContinue
    }
}

Write-Step "1. Resource group $($s.resourceGroup), registry, storage, logs, environment"
Invoke-Az group create -n $s.resourceGroup -l $s.location --output none
$base = Deploy $false
$registry = $base.registryName.value
Write-Ok "Registry $registry"

if ($SkipBuild) {
    Write-Step "2. Using image takt:$ImageTag"
    $tags = @(Invoke-Az acr repository show-tags -n $registry --repository takt -o tsv)
    if ($tags -notcontains $ImageTag) { throw "takt:$ImageTag is not in $registry. There: $($tags -join ', ')" }
} else {
    Write-Step "2. Building takt:$ImageTag in the registry (a minute or two)"
    Build-TaktImage $registry $ImageTag
    Write-Ok "Built takt:$ImageTag"
}

Write-Step "3. Starting Takt ($(if ($s.modules -eq 'warehouse') { 'Takt Warehouse on its own' } else { 'the whole product' }))"
$out = Deploy $true
$url = if ($s.publicUrl) { "$($s.publicUrl)".TrimEnd('/') } else { $out.url.value }
Write-Ok "Running at $url"

if ($s.signIn.clientId) {
    Write-Step '4. Sign-in return address'
    $callback = "$url/auth/callback"
    $existing = @(& az ad app show --id $s.signIn.clientId --query 'web.redirectUris' -o tsv 2>$null)
    if ($LASTEXITCODE -ne 0) {
        Write-Bad "Could not read the sign-in app registration with this Azure sign-in. Someone who can must add this Web redirect URI to it: $callback"
    } elseif ($existing -contains $callback) {
        Write-Ok "$callback is registered"
    } else {
        Invoke-Az ad app update --id $s.signIn.clientId --web-redirect-uris @(@($existing) + $callback | Where-Object { $_ }) --output none
        Write-Ok "Registered $callback"
    }
}

Write-Step '5. Checks'
& "$PSScriptRoot/verify.ps1"
$ok = $LASTEXITCODE -eq 0
Write-Host ''
Write-Host "Takt: $url" -ForegroundColor Green
if ($s.modules -eq 'all') { Write-Host "Warehouse: $url/warehouse" }
Write-Host "Handheld: $url/warehouse/tasks"
if (Test-Path $script:SecretsFile) { Write-Note 'takt.secrets.json still holds the secrets in plain text. Move them to your password vault and delete the file.' }
if (-not $ok) { exit 1 }
