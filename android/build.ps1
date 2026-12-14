# Build APK on Windows without bash/zip (equivalent of build.sh)
$ErrorActionPreference = 'Stop'

$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$Sdk = $env:ANDROID_SDK
if (-not $Sdk) { $Sdk = $env:ANDROID_HOME }
if (-not $Sdk) { throw 'Set ANDROID_SDK or ANDROID_HOME first' }

$BT = Join-Path $Sdk 'android-14'
$AndroidJar = Join-Path $Sdk 'platforms\android-34\android.jar'
if (-not (Test-Path $AndroidJar)) { $AndroidJar = Join-Path $Sdk 'android-34\android.jar' }
$Out = Join-Path $Here 'build'
$ApkName = 'egx33-bot-1.3.0.apk'

if (-not (Test-Path (Join-Path $BT 'aapt2.exe'))) { throw "build-tools not found: $BT" }
if (-not (Test-Path $AndroidJar)) { throw "android.jar not found: $AndroidJar" }

Write-Host 'Cleaning'
if (Test-Path $Out) { Remove-Item $Out -Recurse -Force }
New-Item -ItemType Directory -Force -Path (Join-Path $Out 'res'), (Join-Path $Out 'classes'), (Join-Path $Out 'dex'), (Join-Path $Out 'gen') | Out-Null

Write-Host '1/6 aapt2 compile'
& (Join-Path $BT 'aapt2.exe') compile --dir (Join-Path $Here 'res') -o (Join-Path $Out 'res\res.zip')
if ($LASTEXITCODE -ne 0) { throw 'aapt2 compile failed' }

Write-Host '2/6 aapt2 link'
& (Join-Path $BT 'aapt2.exe') link `
  -o (Join-Path $Out 'base.apk') `
  -I $AndroidJar `
  --manifest (Join-Path $Here 'AndroidManifest.xml') `
  -A (Join-Path $Here 'assets') `
  --java (Join-Path $Out 'gen') `
  --min-sdk-version 26 `
  --target-sdk-version 34 `
  --version-code 4 `
  --version-name 1.3.0 `
  (Join-Path $Out 'res\res.zip')
if ($LASTEXITCODE -ne 0) { throw 'aapt2 link failed' }

Write-Host '3/6 javac'
$javaFiles = @(Join-Path $Here 'java\com\egx33\bot\MainActivity.java')
$javaFiles += Get-ChildItem (Join-Path $Out 'gen') -Filter '*.java' -Recurse | ForEach-Object { $_.FullName }
& javac -source 8 -target 8 -nowarn -encoding UTF-8 `
  -bootclasspath $AndroidJar `
  -classpath $AndroidJar `
  -d (Join-Path $Out 'classes') $javaFiles
if ($LASTEXITCODE -ne 0) { throw 'javac failed' }

Write-Host '4/6 d8'
$d8 = Join-Path $BT 'd8.bat'
if (-not (Test-Path $d8)) { $d8 = Join-Path $BT 'd8' }
$classes = Get-ChildItem (Join-Path $Out 'classes') -Filter '*.class' -Recurse | ForEach-Object { $_.FullName }
& $d8 --lib $AndroidJar --min-api 26 --release --output (Join-Path $Out 'dex') $classes
if ($LASTEXITCODE -ne 0) { throw 'd8 failed' }

Write-Host '5/6 adding classes.dex to APK'
$dexFile = Join-Path $Out 'dex\classes.dex'
$baseApk = Join-Path $Out 'base.apk'
if (-not (Test-Path $dexFile)) { throw 'classes.dex not found' }
$pyScript = @'
import sys, zipfile
apk, dex = sys.argv[1], sys.argv[2]
with zipfile.ZipFile(apk, 'a', compression=zipfile.ZIP_DEFLATED) as z:
    z.write(dex, 'classes.dex')
'@
$pyScript | python - $baseApk $dexFile
if ($LASTEXITCODE -ne 0) { throw 'adding classes.dex failed' }

$keystore = Join-Path $Here 'egx33bot.keystore'
if (-not (Test-Path $keystore)) {
  Write-Host 'Creating signing keystore'
  & keytool -genkeypair -keystore $keystore -storepass egx332026 -keypass egx332026 -alias egx33bot `
    -dname 'CN=EGX33 Bot, OU=EGX33, O=EGX33 Bot, L=Cairo, C=EG' `
    -keyalg RSA -keysize 2048 -validity 10950 | Out-Null
}

$aligned = Join-Path $Out 'aligned.apk'
& (Join-Path $BT 'zipalign.exe') -f -p 4 $baseApk $aligned
if ($LASTEXITCODE -ne 0) { throw 'zipalign failed' }

$signer = Join-Path $BT 'apksigner.bat'
if (-not (Test-Path $signer)) { $signer = Join-Path $BT 'apksigner' }
$finalApk = Join-Path $Here $ApkName
& $signer sign --ks $keystore --ks-pass pass:egx332026 --key-pass pass:egx332026 `
  --v1-signing-enabled true --v2-signing-enabled true --v3-signing-enabled true `
  --out $finalApk $aligned
if ($LASTEXITCODE -ne 0) { throw 'apksigner sign failed' }

Write-Host '6/6 verifying signature'
& $signer verify --print-certs $finalApk | Select-Object -First 6
if ($LASTEXITCODE -ne 0) { throw 'apksigner verify failed' }

Write-Host ""
Write-Host "DONE: $finalApk"
Get-Item $finalApk | Select-Object Name, Length, LastWriteTime
