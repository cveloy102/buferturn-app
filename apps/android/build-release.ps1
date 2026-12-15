# Offline Windows release builder. Creates an unsigned APK; never signs, installs or publishes.
[CmdletBinding()]
param(
    [string] $Sdk = $env:ANDROID_HOME,
    [string] $Platform = 'android-35', [string] $PlatformJarOverride,
    [string] $BuildTools = '36.0.0',
    [string] $KotlinHome = $env:KOTLIN_HOME,
    [Parameter(Mandatory)][string] $D8Jar,
    [ValidateSet('off','github-digest')][string] $UpdateMode = 'off'
)
$ErrorActionPreference = 'Stop'
if (!$Sdk) { $Sdk = Join-Path $env:LOCALAPPDATA 'Android\Sdk' }
if (!$env:JAVA_HOME) { throw 'Set JAVA_HOME to a JDK (17 or later).' }
$java = Join-Path $env:JAVA_HOME 'bin\java.exe'
$javac = Join-Path $env:JAVA_HOME 'bin\javac.exe'
$keytool = Join-Path $env:JAVA_HOME 'bin\keytool.exe'
$bt = Join-Path $Sdk "build-tools\$BuildTools"
$platformJar = if ($PlatformJarOverride) { (Resolve-Path -LiteralPath $PlatformJarOverride).Path } else { Join-Path $Sdk "platforms\$Platform\android.jar" }
$stubs = Join-Path $bt 'core-lambda-stubs.jar'
$main = Join-Path $PSScriptRoot 'app\src\main'
$build = Join-Path $PSScriptRoot 'build'
$work = Join-Path $build ([Guid]::NewGuid().ToString('N'))
$classes = Join-Path $work 'classes'
$dex = Join-Path $work 'dex'
$ktVersion = '2.2.10'
$qaId = 'io.buferturn.app'
$label = 'BuferTURN'
$UpdateMode = $UpdateMode.ToLowerInvariant()
$properties = Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot 'version.properties') | ConvertFrom-StringData
$name = $properties.versionName
$buildProperty = $properties.versionCode
if ($name -cnotmatch '^(?:0|[1-9][0-9]{0,9})(?:\.(?:0|[1-9][0-9]{0,9})){2}(?:-rc\.[1-9][0-9]{0,9})?$' -or
    $buildProperty -cnotmatch '^[1-9][0-9]{0,9}$') { throw 'Invalid release version properties.' }
[int]$VersionCode = 0
if (![int]::TryParse($buildProperty,[ref]$VersionCode) -or $VersionCode -le 0) { throw 'Invalid Android versionCode.' }
foreach($part in ($name -split '-rc\.|\.')){
  [int]$n=0
  if (![int]::TryParse($part,[ref]$n) -or $n -lt 0) { throw 'Version exceeds supported numeric limits.' }
}
$channel = if ($name -cmatch '-rc\.') { 'rc' } else { 'stable' }
$D8Jar = (Resolve-Path -LiteralPath $D8Jar).Path
$expectedD8 = 'BBDF3F6431AF895D72A5F4BED6FBDDE2B43241EC98B36992C554CE4A6DD7892B'
if ((Get-FileHash -Algorithm SHA256 -LiteralPath $D8Jar).Hash -cne $expectedD8) { throw 'Unexpected D8/R8 tool checksum' }
if (((& $java -cp $D8Jar com.android.tools.r8.D8 --version) -join ' ') -notmatch '^D8 8\.10\.21 \(' -or $LASTEXITCODE) { throw 'Unexpected D8 version' }
$configSource = Join-Path $main 'res/values/update_config.xml'
[xml]$config = [IO.File]::ReadAllText($configSource)
function UpdateField([string] $Name) {
  $nodes = $config.SelectNodes("/resources/string[@name='$Name']")
  if ($nodes.Count -ne 1) { throw "Invalid release updater field: $Name" }
  $nodes[0]
}
if ((UpdateField 'update_mode').InnerText -cne 'off' -or
    (UpdateField 'update_repository').InnerText -cne 'cveloy102/buferturn-app' -or
    (UpdateField 'update_rsa_spki').InnerText -ne '') {
    throw 'Tracked Android defaults must stay off, on the fixed public repository, and without a pinned RSA key.'
}

function Invoke-Checked {
    param([string] $Executable, [string[]] $ArgList)
    & $Executable @ArgList
    if ($LASTEXITCODE -ne 0) { throw "Tool failed: $(Split-Path -Leaf $Executable) ($LASTEXITCODE)" }
}
function Find-PinnedJar([string] $Group, [string] $Artifact, [string] $Version) {
    $dir = Join-Path $HOME ".gradle\caches\modules-2\files-2.1\$Group\$Artifact\$Version"
    $result = Get-ChildItem -LiteralPath $dir -Filter "$Artifact-$Version.jar" -Recurse -ErrorAction SilentlyContinue |
        Sort-Object FullName | Select-Object -First 1
    if (!$result) { throw "$Artifact-$Version.jar not found. Set KOTLIN_HOME to Kotlin $ktVersion." }
    return $result.FullName
}

foreach ($p in @($java,$javac,$keytool,$platformJar,$stubs)) {
    if (!(Test-Path -LiteralPath $p -PathType Leaf)) { throw "Toolchain component missing: $p" }
}
[IO.Directory]::CreateDirectory($classes) | Out-Null
[IO.Directory]::CreateDirectory($dex) | Out-Null
$env:PATH = (Join-Path $env:JAVA_HOME 'bin') + ';' + $env:PATH
$manifest = (Get-Content -Raw -Encoding UTF8 (Join-Path $main 'AndroidManifest.xml')).Replace('<manifest ', "<manifest package=""$qaId"" ").Replace(('$' + '{applicationId}'), $qaId).Replace(('$' + '{buferLabel}'), $label)
[IO.File]::WriteAllText((Join-Path $work 'AndroidManifest.xml'),$manifest,[Text.UTF8Encoding]::new($false))
$rzip = Join-Path $work 'res.zip'
$base = Join-Path $work 'base.apk'
$aligned = Join-Path $work 'aligned.apk'


if ($KotlinHome) {
    $stdlib = Join-Path $KotlinHome 'lib\kotlin-stdlib.jar'
    $compiler = Join-Path $KotlinHome 'bin\kotlinc.bat'
    if (!(Test-Path -LiteralPath $stdlib) -or !(Test-Path -LiteralPath $compiler)) { throw 'Invalid KOTLIN_HOME' }
} else {
    $stdlib = Find-PinnedJar org.jetbrains.kotlin kotlin-stdlib $ktVersion
    $jars = @(
        Find-PinnedJar org.jetbrains.kotlin kotlin-compiler-embeddable $ktVersion
        $stdlib
        Find-PinnedJar org.jetbrains.kotlin kotlin-script-runtime $ktVersion
        Find-PinnedJar org.jetbrains.kotlin kotlin-reflect '1.6.10'
        Find-PinnedJar org.jetbrains.kotlin kotlin-daemon-embeddable $ktVersion
        Find-PinnedJar org.jetbrains.kotlinx kotlinx-coroutines-core-jvm '1.8.0'
        Find-PinnedJar org.jetbrains annotations '13.0'
    )
    $compilerCp = [string]::Join(';', $jars)
}
$javaSources = @(Get-ChildItem (Join-Path $main 'java') -Filter '*.java' -Recurse | ForEach-Object FullName)
$kotlinSources = @(Get-ChildItem (Join-Path $main 'kotlin') -Filter '*.kt' -Recurse | ForEach-Object FullName)
$cp = "$platformJar;$classes;$stdlib"

$res = Join-Path $main 'res'
if ($UpdateMode -eq 'github-digest') {
  $res = Join-Path $work 'res'
  Copy-Item -LiteralPath (Join-Path $main 'res') -Destination $res -Recurse
  (UpdateField 'update_mode').InnerText = 'github-digest'
  (UpdateField 'update_channel').InnerText = $channel
  (UpdateField 'update_build').InnerText = [string]$VersionCode
  $config.Save((Join-Path $res 'values/update_config.xml'))
}
$assets = Join-Path $main 'assets'
$licenses = Join-Path $assets 'licenses'
$noticeNames = @('BuferTURN-MIT.txt','Inter-OFL-1.1.txt','JetBrainsMono-OFL-1.1.txt',
                 'Kotlin-2.2.10-COPYRIGHT.txt','Kotlin-2.2.10-LICENSE.txt','Kotlin-2.2.10-NOTICE.txt')
foreach ($notice in $noticeNames) {
    if (!(Test-Path -LiteralPath (Join-Path $licenses $notice) -PathType Leaf)) {
        throw "Missing packaged license: $notice"
    }
}
Invoke-Checked (Join-Path $bt 'aapt2.exe') @('compile','--dir',$res,'-o',$rzip)
Invoke-Checked (Join-Path $bt 'aapt2.exe') @('link','-I',$platformJar,'-o',$base,'--manifest',
    (Join-Path $work 'AndroidManifest.xml'),'--min-sdk-version','26','--target-sdk-version','35',
    '--version-code',([string]$VersionCode),'--version-name',$name,$rzip)
Invoke-Checked $javac (@('-source','8','-target','8','-encoding','UTF-8','-Xlint:-options','-bootclasspath',
    "$platformJar;$stubs",'-d',$classes) + $javaSources)
$kArgs = @('-no-stdlib','-no-reflect','-jvm-target','1.8','-classpath',$cp,'-d',$classes) + $kotlinSources
if ($KotlinHome) { Invoke-Checked $compiler $kArgs }
else { Invoke-Checked $java (@('-cp',$compilerCp,'org.jetbrains.kotlin.cli.jvm.K2JVMCompiler') + $kArgs) }

# A Windows batch has a short command-line limit; pass compiled classes as one JAR.
$programJar = Join-Path $work 'compiled.jar'
Invoke-Checked (Join-Path $env:JAVA_HOME 'bin\jar.exe') @('cf',$programJar,'-C',$classes,'.')
Invoke-Checked $java @('-cp',$D8Jar,'com.android.tools.r8.D8','--release','--min-api','26','--lib',$platformJar,'--output',$dex,$stdlib,$programJar)
Add-Type -AssemblyName System.IO.Compression.FileSystem
$apk = [IO.Compression.ZipFile]::Open($base,[IO.Compression.ZipArchiveMode]::Update)
try {
    foreach ($f in (Get-ChildItem -LiteralPath $dex -Filter '*.dex' | Sort-Object Name)) {
        $entry = [IO.Compression.ZipFileExtensions]::CreateEntryFromFile($apk,$f.FullName,$f.Name)
        $entry.LastWriteTime = [DateTimeOffset]::new(2000,1,1,0,0,0,[TimeSpan]::Zero)
    }
    # Windows AAPT2 -A encodes nested assets with backslashes. Use canonical
    # ZIP entry paths explicitly, with the same fixed timestamp as DEX.
    foreach ($notice in $noticeNames) {
        $entry = [IO.Compression.ZipFileExtensions]::CreateEntryFromFile(
            $apk,(Join-Path $licenses $notice),"assets/licenses/$notice")
        $entry.LastWriteTime = [DateTimeOffset]::new(2000,1,1,0,0,0,[TimeSpan]::Zero)
    }
} finally { $apk.Dispose() }
Invoke-Checked (Join-Path $bt 'zipalign.exe') @('-f','-p','4',$base,$aligned)
Invoke-Checked (Join-Path $bt 'zipalign.exe') @('-c','4',$aligned)
$badging = (& (Join-Path $bt 'aapt2.exe') dump badging $aligned) -join "\n"
if ($LASTEXITCODE -ne 0 -or !$badging.Contains("package: name='$qaId' versionCode='$VersionCode' versionName='$name'") -or !$badging.Contains("application-label:'$label'") -or $badging.Contains('application-debuggable')) {
    throw 'Release APK identity did not verify; never install it.'
}
$variantDir = Join-Path $build "release-$UpdateMode"
[IO.Directory]::CreateDirectory($variantDir) | Out-Null
$out = Join-Path $variantDir "BuferTURN-$name-android-unsigned.apk"
if (Test-Path -LiteralPath $out) { throw 'Refusing to replace a previously built candidate.' }
Move-Item -LiteralPath $aligned -Destination $out
$resolved = (Resolve-Path -LiteralPath $work).Path
$safe = (Resolve-Path -LiteralPath $build).Path + [IO.Path]::DirectorySeparatorChar
if (!$resolved.StartsWith($safe,[StringComparison]::OrdinalIgnoreCase) -or
    (Split-Path -Leaf $resolved) -notmatch '^[a-f0-9]{32}$') { throw 'Unexpected scratch path' }
Remove-Item -LiteralPath $resolved -Recurse -Force
Get-FileHash -LiteralPath $out -Algorithm SHA256
