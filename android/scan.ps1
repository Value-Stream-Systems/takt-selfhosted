<#
.SYNOPSIS
  Simulate a barcode scan on an emulator or a device connected over adb, the way
  Honeywell's scan service delivers one to the Takt Warehouse app.

.EXAMPLE
  .\scan.ps1 2002                 # a badge
  .\scan.ps1 08-03-2              # a bin
  .\scan.ps1 'takt://pair?u=http://10.0.2.2:8770&c=ABCD2345'   # the pairing QR code
#>
param([Parameter(Mandatory)] [string] $Text)
$adb = "$env:LOCALAPPDATA\Android\Sdk\platform-tools\adb.exe"
if (-not (Test-Path $adb)) { $adb = 'adb' }
$quoted = "'" + $Text.Replace("'", "'\''") + "'"
& $adb shell "am broadcast -a com.valuestreamsystems.takt.scanner.BARCODE --es data $quoted --ei version 1" | Out-Null
Write-Host "Scanned: $Text"
