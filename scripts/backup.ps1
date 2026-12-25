#requires -Version 7.2
<#
.SYNOPSIS
  Takes a copy of Takt's own data: a snapshot of its file share, and optionally a
  download of it.

.DESCRIPTION
  Takt's data is a handful of small files on one Azure file share (taktdata): planner
  pins and settings, shop-floor capture, warehouse work and license plates, scanner
  pairings and PIN hashes. Business Central data is not in it.

  A snapshot stays in the storage account and costs only what changes after it.

  -Download <folder>   also copy the snapshot's files to a folder on this machine
  -List                list the snapshots that exist
  -Keep <n>            delete all but the newest n snapshots (default: keep everything)
  -Restore <folder>    put a downloaded copy back. Takt is stopped for it, a snapshot of
                       what is there now is taken first, and Takt is started again.
                       Everything done in Takt since that copy was taken is lost.
#>
param(
    [string] $Download = '',
    [switch] $List,
    [int] $Keep = 0,
    [string] $Restore = ''
)
. "$PSScriptRoot/common.ps1"
$s = Read-TaktSettings
Use-TaktSubscription $s | Out-Null
$account = (Invoke-Az storage account list -g $s.resourceGroup --query "[?starts_with(name, '$($s.name)')].name | [0]" -o tsv)
if (-not $account) { throw "No Takt storage account in $($s.resourceGroup)." }
$account = $account.Trim()
$key = (Invoke-Az storage account keys list -n $account -g $s.resourceGroup --query '[0].value' -o tsv).Trim()
$env:AZURE_STORAGE_ACCOUNT, $env:AZURE_STORAGE_KEY = $account, $key  # for this process only; not on a command line
try {
    function Snapshots {
        @(Invoke-Az storage share list --include-snapshots --query "[?name=='taktdata' && snapshot!=null].snapshot" -o tsv | Sort-Object)
    }
    if ($List) { Snapshots; return }

    if ($Restore) {
        if (-not (Get-ChildItem $Restore -File -ErrorAction SilentlyContinue)) { throw "$Restore has no files in it." }
        $before = (Invoke-Az storage share snapshot -n taktdata --query snapshot -o tsv).Trim()
        Write-Ok "Snapshot $before of what is there now"
        $revision = (Invoke-Az containerapp show -n $s.name -g $s.resourceGroup --query properties.latestRevisionName -o tsv).Trim()
        Invoke-Az containerapp revision deactivate -n $s.name -g $s.resourceGroup --revision $revision --output none
        Write-Ok 'Takt stopped'
        try {
            Start-Sleep -Seconds 20  # the copy that was running lets go of its files
            Invoke-Az storage file upload-batch --destination taktdata --source $Restore --output none
            Write-Ok "Files from $Restore put back"
        } finally {
            Invoke-Az containerapp revision activate -n $s.name -g $s.resourceGroup --revision $revision --output none
            Write-Ok 'Takt started'
        }
        & "$PSScriptRoot/verify.ps1"
        return
    }

    $snapshot = (Invoke-Az storage share snapshot -n taktdata --query snapshot -o tsv).Trim()
    Write-Ok "Snapshot $snapshot of taktdata in $account"

    if ($Download) {
        $target = Join-Path $Download ("takt-" + ($snapshot -replace '[:.]', '-'))
        New-Item -ItemType Directory -Force $target | Out-Null
        Invoke-Az storage file download-batch --source taktdata --snapshot $snapshot --destination $target --output none
        Write-Ok "Copied to $target ($((Get-ChildItem $target -Recurse -File).Count) files)"
    }

    if ($Keep -gt 0) {
        $old = Snapshots | Select-Object -SkipLast $Keep
        foreach ($snap in $old) { Invoke-Az storage share delete -n taktdata --snapshot $snap --output none }
        if ($old) { Write-Ok "Removed $(@($old).Count) older snapshot(s)" }
    }
} finally {
    Remove-Item Env:AZURE_STORAGE_ACCOUNT, Env:AZURE_STORAGE_KEY -ErrorAction SilentlyContinue
}
