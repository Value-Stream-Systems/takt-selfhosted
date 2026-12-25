#requires -Version 7.2
<#
.SYNOPSIS
  Puts a new version of Takt into an installation: builds the image from this repository
  and switches the application to it. Settings and secrets are not touched.

.DESCRIPTION
  Bring this repository to the new version first (git pull), then run this. Takt is away
  for about a minute while the new copy starts. The schedule on the board is held in
  memory, so press Re-run schedule afterwards.

  If the new version came with a newer Takt Connector (see VERSION and dist/), upload it
  in Business Central first: Takt works with an older connector, but says what it could
  not read.

  -Back <tag>   go back to an image that is still in the registry, without building
  -List         list the image tags in the registry
#>
param(
    [string] $ImageTag = (Get-Date -Format 'yyyyMMdd-HHmm'),
    [string] $Back = '',
    [switch] $List
)
. "$PSScriptRoot/common.ps1"
$s = Read-TaktSettings
Use-TaktSubscription $s | Out-Null
$app = Get-TaktApp $s
if (-not $app) { throw "No container app '$($s.name)' in $($s.resourceGroup). Use install.ps1 for a first installation." }
$server = $app.properties.configuration.registries[0].server
$registry = $server.Split('.')[0]
$now = $app.properties.template.containers[0].image.Split(':')[-1]

if ($List) {
    Write-Host "Running: takt:$now"
    Invoke-Az acr repository show-tags -n $registry --repository takt --orderby time_desc -o tsv
    return
}

if ($Back) {
    $tags = @(Invoke-Az acr repository show-tags -n $registry --repository takt -o tsv)
    if ($tags -notcontains $Back) { throw "takt:$Back is not in the registry. There: $($tags -join ', ')" }
    $ImageTag = $Back
    Write-Step "Going back from takt:$now to takt:$ImageTag"
} else {
    Write-Step "Building takt:$ImageTag (running now: takt:$now)"
    Build-TaktImage $registry $ImageTag
    Write-Ok "Built takt:$ImageTag"
}

Write-Step 'Switching'
Invoke-Az containerapp update -n $s.name -g $s.resourceGroup --image "$server/takt:$ImageTag" --output none
& "$PSScriptRoot/verify.ps1"
if ($LASTEXITCODE -ne 0) {
    Write-Note "To go back: ./scripts/upgrade.ps1 -Back $now"
    exit 1
}
Write-Host "Now running takt:$ImageTag. To go back: ./scripts/upgrade.ps1 -Back $now"
