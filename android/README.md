# Takt Warehouse — Android scanner app

A small app for Honeywell Android mobile computers. It pairs the scanner with a
Takt instance, keeps the device token in the Android Keystore, takes barcodes
straight from the built-in scanner, and shows the handheld task screens.

The task screens themselves are served by Takt (`/warehouse/tasks`), so the app
does not need updating when they change.

## What it does

- **Pairing.** On first start, scan the QR code a supervisor shows under
  *Scanners & PINs* in Takt Warehouse, or type the Takt address and code.
- **Scanning.** Uses Honeywell's Data Collection Intent API: the app claims the
  scanner while it is on screen and receives each barcode as a broadcast. No
  Honeywell SDK is bundled. Scans work on every screen without a focused field.
- **Staying put.** The screen stays on, Back does nothing, and the WebView will
  not leave the paired Takt address.
- **Revocation.** When a supervisor revokes the scanner, it forgets its pairing
  and returns to the pairing screen at its next request.
- **HTTPS only** in release builds. Debug builds may use plain HTTP for a
  development server.

To move a scanner to another Takt instance, revoke it (or clear the app's data)
and pair again.

## Build

Needs JDK 17 and the Android SDK (platform 34, build-tools 34). `local.properties`
points at the SDK (`sdk.dir=…`); it is not committed.

```powershell
$env:JAVA_HOME = "$env:USERPROFILE\.jdks\temurin-17"
.\gradlew.bat testDebugUnitTest assembleDebug
```

The debug APK is `app\build\outputs\apk\debug\app-debug.apk`.

A **release** APK must be signed with your own key before it can be installed
on client devices; no signing key is in this repository:

```powershell
.\gradlew.bat assembleRelease   # produces an unsigned APK
```

Sign it with `apksigner` and your keystore, or add a `signingConfig` that reads
the keystore from outside the repository.

## Try it on an emulator

```powershell
$sdk = "$env:LOCALAPPDATA\Android\Sdk"
& "$sdk\emulator\emulator.exe" -avd takt_scanner          # the virtual device created for testing
& "$sdk\platform-tools\adb.exe" install -r app\build\outputs\apk\debug\app-debug.apk
```

From the emulator, the PC's `localhost` is `10.0.2.2`. A scan can be simulated:

```powershell
adb shell "am broadcast -a com.valuestreamsystems.takt.scanner.BARCODE --es data '08-03-2' --ei version 1"
```

## Not verified

- **On a real Honeywell device.** The claim / release calls and the `DPR_WEDGE`
  setting follow Honeywell's documentation but have only been exercised with
  simulated broadcasts on an emulator.
- **Other makes.** Zebra and Datalogic use different scan services. Their
  scanners still work in keyboard mode, where the scan types into the focused
  field.

## Notes

- Any app on the device could send the scan broadcast. It can only supply the
  text of a scan (a bin, a badge, a pairing code); PINs are typed, not scanned.
- `minSdk` is 26 (Android 8).
