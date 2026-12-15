param(
    [Parameter(Mandatory)][string]$Out,
    [Parameter(Mandatory)][string]$Version,
    [Parameter(Mandatory)][ValidateRange(1,2147483647)][int]$Build,
    [ValidateSet('off','github-public','github-digest')][string]$UpdateMode='off',
    [ValidateSet('stable','rc','qa')][string]$Channel='qa',
    [string]$TrustedReleaseSpkiBase64='',
    [switch]$IsolatedQa,
    [string]$NuGetSource=''
)
$ErrorActionPreference='Stop'
if ($Version -cnotmatch '^(0|[1-9][0-9]{0,9})\.(0|[1-9][0-9]{0,9})\.(0|[1-9][0-9]{0,9})(-(rc\.[1-9][0-9]{0,9}|(rc\.[1-9][0-9]{0,9}-)?feed\.qa\.[1-9][0-9]{0,9}|qa\.[1-9][0-9]{0,9}))?$'){
    throw 'Use a canonical BuferTURN release version.'
}
if ($IsolatedQa -and $UpdateMode -ne 'off'){throw 'Isolated test installers cannot enable the updater.'}
if ($UpdateMode -ne 'off'){
    $expectedChannel = if ($Version -cmatch '-rc\.[1-9][0-9]*$') {'rc'} elseif ($Version.Contains('-')) {'qa'} else {'stable'}
    if ($Channel -cne $expectedChannel) {throw 'Enabled update mode needs the channel encoded by the package version.'}
}
if ($UpdateMode -eq 'github-public' -and [string]::IsNullOrWhiteSpace($TrustedReleaseSpkiBase64)){throw 'Signed-manifest updater requires the production SPKI pin.'}
if ($UpdateMode -eq 'github-digest' -and $TrustedReleaseSpkiBase64 -ne ''){throw 'GitHub digest updater does not accept an SPKI pin.'}
$win=Split-Path -Parent $PSScriptRoot
$repository=Split-Path -Parent (Split-Path -Parent $win)
$projectLicense=Join-Path $repository 'LICENSE'
if (![IO.File]::Exists($projectLicense)){throw 'Missing reviewed root LICENSE; refusing to package.'}
$out = [IO.Path]::GetFullPath($Out)
if (Test-Path -LiteralPath $Out) {
    if ((Get-Item -LiteralPath $Out).Attributes -band [IO.FileAttributes]::ReparsePoint){throw 'Output must not be a junction.'}
} else {
    [void](New-Item -ItemType Directory -Path $Out)
}
$dest=Join-Path $out ("BuferTURN-$Version-windows-x64-setup.exe")
if (Test-Path -LiteralPath $dest){throw 'Refusing to overwrite an existing release candidate.'}
$scratch=Join-Path ([IO.Path]::GetTempPath()) ('BuferTURN-SetupPack-'+[guid]::NewGuid().ToString('N'))
[void](New-Item -ItemType Directory -Path $scratch)
$app=Join-Path $scratch 'app'
$body=Join-Path $scratch 'payload'
$buildSetup=Join-Path $scratch 'setup'
$archive=Join-Path $scratch 'payload.zip'
$source=@(); if($NuGetSource){$source=@('--source',$NuGetSource)}
$pub=@('-c','Release','-r','win-x64','--self-contained','true','-p:NuGetAudit=false')
& dotnet publish (Join-Path $win 'App\BuferTurn.csproj') @pub @source -o $app "-p:Version=$Version" "-p:BuferUpdateVersion=$Version" "-p:BuferUpdateBuild=$Build" "-p:BuferUpdateChannel=$Channel" "-p:BuferUpdateMode=$UpdateMode" "-p:BuferUpdateKey=$TrustedReleaseSpkiBase64"
if($LASTEXITCODE -ne 0){throw 'App publish failed.'}
[void](New-Item -ItemType Directory -Path (Join-Path $body 'licenses'))
[IO.File]::Copy((Join-Path $app 'BuferTURN.exe'),(Join-Path $body 'BuferTURN.exe'))
[IO.File]::Copy((Join-Path $win 'Setup\INSTALLED-START.txt'),(Join-Path $body 'START.txt'))
[IO.File]::Copy((Join-Path $win 'Setup\NOTICE.txt'),(Join-Path $body 'licenses\NOTICE.txt'))
[IO.File]::Copy($projectLicense,(Join-Path $body 'licenses\BuferTURN-MIT.txt'))
foreach($file in @(Get-ChildItem -LiteralPath (Join-Path $app 'licenses') -Filter '*.txt' -File)){
    [IO.File]::Copy($file.FullName,(Join-Path (Join-Path $body 'licenses') $file.Name))
}
[IO.Compression.ZipFile]::CreateFromDirectory($body,$archive,[IO.Compression.CompressionLevel]::Optimal,$false)
& dotnet publish (Join-Path $win 'Setup\BuferTurn.Setup.csproj') @pub @source -o $buildSetup "-p:SetupVersion=$Version" "-p:SetupBuild=$Build" "-p:SetupPayload=$archive" "-p:BuferSetupQa=$($IsolatedQa.ToString().ToLowerInvariant())"
if($LASTEXITCODE -ne 0){throw 'Setup publish failed.'}
$built=Join-Path $buildSetup 'BuferTURN-Setup.exe'
if ((Get-Item -LiteralPath $built).Length -gt 536870912){throw 'Setup exceeds the 512 MiB package size limit.'}
[IO.File]::Copy($built,$dest,$false)
Get-FileHash -LiteralPath $dest -Algorithm SHA256
"Payload build files retained at $scratch"