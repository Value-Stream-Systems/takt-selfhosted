# Shared by the scripts in this folder. Dot-source it: . "$PSScriptRoot/common.ps1"
$ErrorActionPreference = 'Stop'
$script:Root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$script:SettingsFile = Join-Path $script:Root 'takt.settings.json'
$script:SecretsFile = Join-Path $script:Root 'takt.secrets.json'
$script:BcApi = '996def3d-b36c-4153-8607-a6fd3c01b89f'  # "Dynamics 365 Business Central" in every Entra tenant

function Write-Step([string] $text) { Write-Host "`n== $text" -ForegroundColor Cyan }
function Write-Ok([string] $text) { Write-Host "  ok    $text" -ForegroundColor Green }
function Write-Bad([string] $text) { Write-Host "  FAIL  $text" -ForegroundColor Red }
function Write-Note([string] $text) { Write-Host "  note  $text" -ForegroundColor Yellow }

function Invoke-Az {
    # Runs az and stops on failure. Warnings go to the screen; the answer is returned.
    $out = & az @args
    if ($LASTEXITCODE -ne 0) { throw "az $($args[0..2] -join ' ') failed (exit $LASTEXITCODE). See the message above." }
    $out
}

function Read-TaktSettings {
    if (-not (Test-Path $script:SettingsFile)) {
        throw "No takt.settings.json. Copy takt.settings.example.json to takt.settings.json and fill it in."
    }
    $s = Get-Content $script:SettingsFile -Raw | ConvertFrom-Json
    if ($s.name -cnotmatch '^[a-z][a-z0-9]{1,15}$') { throw '"name" must be 2 to 16 lower-case letters and digits, starting with a letter.' }
    if ($s.modules -notin 'all', 'warehouse') { throw '"modules" must be "all" or "warehouse".' }
    foreach ($key in 'resourceGroup', 'location', 'timeZone') {
        if (-not $s.$key) { throw "`"$key`" is empty in takt.settings.json." }
    }
    $s
}

function Save-TaktSettings($settings) {
    $settings | ConvertTo-Json -Depth 6 | Set-Content $script:SettingsFile -Encoding utf8
}

function Get-TaktSecret([string] $name) {
    # An environment variable wins (TAKT_BC_CLIENT_SECRET, TAKT_ENTRA_CLIENT_SECRET,
    # TAKT_AZURE_AI_API_KEY); otherwise takt.secrets.json. Never printed.
    $env = @{ bcClientSecret = 'TAKT_BC_CLIENT_SECRET'; entraClientSecret = 'TAKT_ENTRA_CLIENT_SECRET'; azureAiApiKey = 'TAKT_AZURE_AI_API_KEY' }[$name]
    $value = [Environment]::GetEnvironmentVariable($env)
    if ($value) { return $value }
    if (Test-Path $script:SecretsFile) {
        $value = (Get-Content $script:SecretsFile -Raw | ConvertFrom-Json).$name
        if ($value) { return $value }
    }
    ''
}

function Save-TaktSecret([string] $name, [string] $value) {
    $all = if (Test-Path $script:SecretsFile) { Get-Content $script:SecretsFile -Raw | ConvertFrom-Json } else { [pscustomobject]@{} }
    $all | Add-Member -NotePropertyName $name -NotePropertyValue $value -Force
    $all | ConvertTo-Json | Set-Content $script:SecretsFile -Encoding utf8
}

function Use-TaktSubscription($settings) {
    if ($settings.subscription) { Invoke-Az account set --subscription $settings.subscription | Out-Null }
    $account = Invoke-Az account show -o json | ConvertFrom-Json
    Write-Host "  Azure subscription: $($account.name) ($($account.id)), tenant $($account.tenantId), signed in as $($account.user.name)"
    $account
}

function Get-TaktApp($settings) {
    # The running application, or $null when it is not installed.
    $json = & az containerapp show -n $settings.name -g $settings.resourceGroup -o json 2>$null
    if ($LASTEXITCODE -ne 0 -or -not $json) { return $null }
    $json | ConvertFrom-Json
}

function New-TaktBuildContext {
    # What the image is built from, and nothing else: the Dockerfile's inputs copied to a
    # folder of their own. Settings, secrets and anything else in this folder cannot end up
    # in the upload to the registry.
    $dir = Join-Path ([IO.Path]::GetTempPath()) "takt-build-$PID"
    if (Test-Path $dir) { Remove-Item $dir -Recurse -Force }
    New-Item -ItemType Directory (Join-Path $dir 'data'), (Join-Path $dir 'frontend') -Force | Out-Null
    Copy-Item (Join-Path $script:Root 'Dockerfile'), (Join-Path $script:Root 'requirements.txt') $dir
    Copy-Item (Join-Path $script:Root 'src') (Join-Path $dir 'src') -Recurse
    Copy-Item (Join-Path $script:Root 'data/sample') (Join-Path $dir 'data/sample') -Recurse
    Get-ChildItem (Join-Path $script:Root 'frontend') -Force | Where-Object Name -notin 'node_modules', 'dist' |
        Copy-Item -Destination (Join-Path $dir 'frontend') -Recurse
    Get-ChildItem $dir -Recurse -Directory -Filter '__pycache__' | Remove-Item -Recurse -Force
    $dir
}

function Build-TaktImage([string] $registry, [string] $tag) {
    $context = New-TaktBuildContext
    try { Invoke-Az acr build -r $registry -t "takt:$tag" $context --no-logs --output none }
    finally { Remove-Item $context -Recurse -Force -ErrorAction SilentlyContinue }
}