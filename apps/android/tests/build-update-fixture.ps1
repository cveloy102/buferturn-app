param([Parameter(Mandatory=$true)][string] $Scratch, [string]$Platform='android-35', [string]$BuildTools='35.0.0', [switch]$Digest, [string]$PinnedD8, [string]$PlatformJar)
$ErrorActionPreference='Stop'
$android=(Resolve-Path (Join-Path $PSScriptRoot '..')).Path
if (Test-Path -LiteralPath $Scratch) { throw 'Use a new disposable scratch directory.' }
[IO.Directory]::CreateDirectory($Scratch)|Out-Null
$Scratch=(Resolve-Path -LiteralPath $Scratch).Path
Copy-Item -LiteralPath (Join-Path $android 'app') -Destination $Scratch -Recurse
foreach($name in 'build-qa.ps1','version.properties'){Copy-Item -LiteralPath (Join-Path $android $name) -Destination $Scratch}
function Write-FixtureFile([string]$path,[string]$s){[IO.File]::WriteAllText($path,$s,[Text.UTF8Encoding]::new($false))}
$p=Join-Path $Scratch 'build-qa.ps1'
$builder=[IO.File]::ReadAllText($p).Replace("'io.buferturn.app.qa'","'io.buferturn.app.updatefixture'").Replace('BuferTURN QA','BuferTURN Update Fixture')
if ($PinnedD8 -or $PlatformJar) {
 if (!$PinnedD8 -or !$PlatformJar) { throw 'Use both PinnedD8 and PlatformJar, or neither.' }
 $env:BUFER_FIXTURE_D8=(Resolve-Path -LiteralPath $PinnedD8).Path
 $env:BUFER_FIXTURE_ANDROID_JAR=(Resolve-Path -LiteralPath $PlatformJar).Path
 if ((Get-FileHash -LiteralPath $env:BUFER_FIXTURE_D8 -Algorithm SHA256).Hash -cne 'BBDF3F6431AF895D72A5F4BED6FBDDE2B43241EC98B36992C554CE4A6DD7892B') { throw 'D8 checksum mismatch.' }
 $builder=$builder.Replace('$platformJar = Join-Path $Sdk "platforms\$Platform\android.jar"', '$platformJar = $env:BUFER_FIXTURE_ANDROID_JAR')
 $builder=$builder.Replace("Invoke-Checked (Join-Path "+'$'+"bt 'd8.bat') @(", ("Invoke-Checked "+'$'+"java @('-cp',"+'$'+"env:BUFER_FIXTURE_D8,'com.android.tools.r8.D8',"))
}
$main=Join-Path $Scratch 'app/src/main'
$src=Join-Path $main 'kotlin/io/buferturn/app'
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'update-fixture/UpdateFixture.kt') -Destination $src
$p=Join-Path $src 'AndroidUpdates.kt'
$activity=[IO.File]::ReadAllText($p).Replace('{ GitHubUpdates() }','{ LocalFixtureSource(host) }')
$activity=$activity.Replace('{ GitHubUpdates(digestMode = true) }','{ LocalFixtureSource(host, digest = true) }')
Write-FixtureFile $p $activity
$p=Join-Path $main 'AndroidManifest.xml'
Write-FixtureFile $p ([IO.File]::ReadAllText($p).Replace('    </application>', '<activity android:name="io.buferturn.app.UpdateFixtureProfile" android:exported="true"/></application>'))
$rsa=if (!$Digest) { [Security.Cryptography.RSA]::Create(3072) }
try{
 $pin=if ($rsa) { [Convert]::ToBase64String($rsa.ExportSubjectPublicKeyInfo()) } else { '' }
 $config=Join-Path $main 'res/values/update_config.xml'
 $base=[IO.File]::ReadAllText($config)
 $first=$base.Replace('>off<','>github-public<').Replace('name="update_channel" translatable="false"></string>','name="update_channel" translatable="false">qa</string>').Replace('name="update_build" translatable="false"></string>','name="update_build" translatable="false">9901</string>').Replace('name="update_rsa_spki" translatable="false"></string>',('name="update_rsa_spki" translatable="false">'+$pin+'</string>'))
 if ($Digest) { $first=$first.Replace('>github-public<','>github-digest<') }
 Write-FixtureFile $config $first
 Write-FixtureFile (Join-Path $Scratch 'build-qa.ps1') $builder
 & (Join-Path $Scratch 'build-qa.ps1') -Platform $Platform -BuildTools $BuildTools
 $out=Join-Path $Scratch 'build/BuferTURN-android-feed-QA.apk'
 Copy-Item -LiteralPath $out -Destination (Join-Path $Scratch 'fixture-v1.apk')
 Write-FixtureFile $config $base
 $props=Join-Path $Scratch 'version.properties'
 Write-FixtureFile $props ([IO.File]::ReadAllText($props).Replace('versionCode=9901','versionCode=9902'))
 Write-FixtureFile (Join-Path $Scratch 'build-qa.ps1') ($builder.Replace('-feed.qa.1','-feed.qa.2'))
 & (Join-Path $Scratch 'build-qa.ps1') -Platform $Platform -BuildTools $BuildTools
 $target=Join-Path $Scratch 'fixture-v2.apk'
 Copy-Item -LiteralPath $out -Destination $target
 $hash=(Get-FileHash -LiteralPath $target).Hash.ToLowerInvariant()
 if ($Digest) {
   $asset=[ordered]@{id=1;state='uploaded';name='BuferTURN-1.0.0-rc.1-feed.qa.2-android.apk';size=(Get-Item -LiteralPath $target).Length;digest=('sha256:'+$hash)}
   $release=[ordered]@{id=2;tag_name='v1.0.0-rc.1-feed.qa.2';draft=$false;prerelease=$true;assets=@($asset)}
   $json=ConvertTo-Json -InputObject @($release) -Depth 4 -Compress
   Write-FixtureFile (Join-Path $Scratch 'releases.json') $json
   Write-FixtureFile (Join-Path $Scratch 'no-digest.json') ($json.Replace('sha256:'+$hash,''))
   'Digest fixture, no manifest signer; both APKs share the disposable fixture APK certificate.'
   return
 }
 $lines=@('buferturn-update-v1','repo=cveloy102/buferturn-app','channel=qa','version=1.0.0-rc.1-feed.qa.2','platform=android','arch=universal','build=9902','asset=BuferTURN-1.0.0-rc.1-feed.qa.2-android.apk',('size='+(Get-Item -LiteralPath $target).Length),('sha256='+$hash))
 $text=($lines -join [char]10)+[char]10
 $sig=$rsa.SignData([Text.Encoding]::ASCII.GetBytes($text),[Security.Cryptography.HashAlgorithmName]::SHA256,[Security.Cryptography.RSASignaturePadding]::Pkcs1)
 Write-FixtureFile (Join-Path $Scratch 'manifest.txt') ($text+'signature='+[Convert]::ToBase64String($sig)+[char]10)
 Write-FixtureFile (Join-Path $Scratch 'tampered.txt') ($text.Replace('build=9902','build=9903')+'signature='+[Convert]::ToBase64String($sig)+[char]10)
 'Private RSA manifest key discarded; fixture-v1 and fixture-v2 signed by same disposable Android key.'
} finally { if ($rsa) { $rsa.Dispose() } }
