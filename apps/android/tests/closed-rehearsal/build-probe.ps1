[CmdletBinding()]
param(
  [Parameter(Mandatory)][string] $D8Jar,
  [Parameter(Mandatory)][string] $PlatformJar,
  [Parameter(Mandatory)][string] $RehearsalKeystore,
  [Parameter(Mandatory)][string] $RehearsalPasswordFile,
  [Parameter(Mandatory)][ValidatePattern('^[0-9A-Fa-f]{64}$')][string] $RehearsalCertificateSha256,
  [string] $Sdk = $env:ANDROID_HOME
)
$ErrorActionPreference='Stop'
if (!$Sdk) { $Sdk = Join-Path $env:LOCALAPPDATA 'Android/Sdk' }
if (!$env:JAVA_HOME) { throw 'Set JAVA_HOME first.' }
$env:PATH="$env:JAVA_HOME/bin;"+$env:PATH
$bt="$Sdk/build-tools/36.0.0"
$androidRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../..')).Path
$D8Jar=(Resolve-Path -LiteralPath $D8Jar).Path
$plat=(Resolve-Path -LiteralPath $PlatformJar).Path
if ((Get-FileHash -Algorithm SHA256 -LiteralPath $D8Jar).Hash -cne 'BBDF3F6431AF895D72A5F4BED6FBDDE2B43241EC98B36992C554CE4A6DD7892B') { throw 'Unrecognized D8 tool' }
$RehearsalKeystore=(Resolve-Path -LiteralPath $RehearsalKeystore).Path
$RehearsalPasswordFile=(Resolve-Path -LiteralPath $RehearsalPasswordFile).Path
$tmp=Join-Path $androidRoot 'build/closed-probe'
if (Test-Path -LiteralPath $tmp) { throw 'Use a fresh probe work directory; retain previous evidence unchanged.' }
New-Item -ItemType Directory -Force "$tmp/classes","$tmp/dex" | Out-Null
$mf=@'
<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="io.buferturn.app.rehearsal.probe">
  <application android:label="Closed BuferTURN Rehearsal Probe"/>
  <instrumentation android:name="io.buferturn.app.RehearsalProbe" android:targetPackage="io.buferturn.app.rehearsal"/>
</manifest>
'@
[IO.File]::WriteAllText("$tmp/AndroidManifest.xml",$mf,[Text.UTF8Encoding]::new($false))
function checked([string]$cmd,[string[]]$args2) { & $cmd @args2; if($LASTEXITCODE){throw "Failed $cmd with $LASTEXITCODE"} }
$j=@(Get-ChildItem (Join-Path $androidRoot 'app/src/main/java') -Recurse -Filter '*.java' | ForEach FullName); $probe=(Join-Path $PSScriptRoot 'RehearsalProbe.java')
checked "$env:JAVA_HOME/bin/javac.exe" (@('-source','8','-target','8','-encoding','UTF-8','-Xlint:-options','-bootclasspath',"$plat;$bt/core-lambda-stubs.jar",'-d',"$tmp/classes",$probe)+$j)
checked "$env:JAVA_HOME/bin/java.exe" @('-cp',$D8Jar,'com.android.tools.r8.D8','--release','--min-api','26','--lib',$plat,'--classpath',"$tmp/classes",'--output',"$tmp/dex","$tmp/classes/io/buferturn/app/RehearsalProbe.class")
checked "$bt/aapt2.exe" @('link','-I',$plat,'-o',"$tmp/probe-base.apk",'--manifest',"$tmp/AndroidManifest.xml",'--min-sdk-version','26','--target-sdk-version','35')
Add-Type -AssemblyName System.IO.Compression.FileSystem
$zip=[IO.Compression.ZipFile]::Open("$tmp/probe-base.apk",[IO.Compression.ZipArchiveMode]::Update); try{[IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip,"$tmp/dex/classes.dex",'classes.dex')|Out-Null}finally{$zip.Dispose()}
checked "$bt/zipalign.exe" @('-f','4',"$tmp/probe-base.apk","$tmp/probe-aligned.apk")
checked "$bt/apksigner.bat" @('sign','--ks',$RehearsalKeystore,'--ks-pass',"file:$RehearsalPasswordFile",'--ks-key-alias','buferturn','--v1-signing-enabled','false','--v2-signing-enabled','true','--v3-signing-enabled','true','--v4-signing-enabled','false','--out',"$tmp/probe.apk","$tmp/probe-aligned.apk")
$cert = (& "$bt/apksigner.bat" verify --print-certs "$tmp/probe.apk") -join [char]10
if ($LASTEXITCODE -or $cert -notmatch ('(?im)^Signer #1 certificate SHA-256 digest: ' + $RehearsalCertificateSha256 + '$')) { throw 'Probe signer did not verify' }
Get-FileHash "$tmp/probe.apk" -Algorithm SHA256
