[CmdletBinding()]
param(
  [Parameter(Mandatory)][string] $Apk,
  [Parameter(Mandatory)][string] $Keystore,
  [Parameter(Mandatory)][string] $PasswordFile,
  [Parameter(Mandatory)][ValidatePattern('^[a-fA-F0-9]{64}$')][string] $CertificateSha256,
  [Parameter(Mandatory)][ValidateSet('io.buferturn.app','io.buferturn.app.rehearsal')][string] $ApplicationId,
  [string] $Sdk = $env:ANDROID_HOME
)
$ErrorActionPreference = 'Stop'
if (!$Sdk) { $Sdk = Join-Path $env:LOCALAPPDATA 'Android/Sdk' }
if (!$env:JAVA_HOME) { throw 'Set JAVA_HOME first.' }
$bt = Join-Path $Sdk 'build-tools/36.0.0'
$env:PATH = (Join-Path $env:JAVA_HOME 'bin')+';'+$env:PATH
$signer = Join-Path $bt 'apksigner.bat'
$aapt = Join-Path $bt 'aapt2.exe'
$align = Join-Path $bt 'zipalign.exe'
$root = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '../..')).TrimEnd([IO.Path]::DirectorySeparatorChar) + [IO.Path]::DirectorySeparatorChar
function PrivateFile([string] $Path) {
  $p = Get-Item -LiteralPath $Path
  if ($p.PSIsContainer -or $p.FullName.StartsWith($root,[StringComparison]::OrdinalIgnoreCase) -or ($p.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
    throw 'Signing inputs must be protected files outside the checkout.'
  }
  $principal = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
  foreach($rule in (Get-Acl -LiteralPath $p.FullName).GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier])) {
    if ($rule.AccessControlType -eq 'Allow' -and $rule.IdentityReference.Value -notin @($principal,'S-1-5-18','S-1-5-32-544')) {
      throw 'Signing inputs allow access to unrelated principals. Fix their ACL before signing.'
    }
  }
  $p.FullName
}
$Apk = (Resolve-Path -LiteralPath $Apk).Path
$Keystore = PrivateFile $Keystore
$PasswordFile = PrivateFile $PasswordFile
if (!$Apk.EndsWith('-unsigned.apk',[StringComparison]::OrdinalIgnoreCase)) { throw 'Expected closed-build unsigned APK' }
$badging = (& $aapt dump badging $Apk) -join [char]10
if ($LASTEXITCODE -or !$badging.Contains("package: name='$ApplicationId'") -or $badging.Contains('application-debuggable')) { throw 'Wrong package or debug input' }
$out = $Apk.Substring(0,$Apk.Length - '-unsigned.apk'.Length)+'.apk'
if (Test-Path -LiteralPath $out) { throw 'Refusing to overwrite signed APK' }
$tmp = Join-Path (Split-Path -Parent $out) ('.verify-'+[guid]::NewGuid().ToString('N')+'.apk')
try {
  & $signer sign --ks $Keystore --ks-type PKCS12 --ks-pass "file:$PasswordFile" --ks-key-alias 'buferturn' --v1-signing-enabled false --v2-signing-enabled true --v3-signing-enabled true --v4-signing-enabled false --out $tmp $Apk
  if ($LASTEXITCODE) { throw 'Could not sign APK' }
  $verify = (& $signer verify --min-sdk-version 26 --verbose --print-certs $tmp) -join [char]10
  if ($LASTEXITCODE -or $verify -notmatch '(?m)^Number of signers: 1$' -or $verify -notmatch ('(?im)^Signer #1 certificate SHA-256 digest: ' + $CertificateSha256 + '$') -or $verify -notmatch '(?m)^Verified using v2 .+: true$' -or $verify -notmatch '(?m)^Verified using v3 .+: true$') {
    throw 'Expected certificate and schemes did not verify. No signed APK retained.'
  }
  & $align -c 4 $tmp
  if ($LASTEXITCODE) { throw 'APK alignment verification failed' }
  Move-Item -LiteralPath $tmp -Destination $out
  Get-FileHash -LiteralPath $out -Algorithm SHA256
} finally {
  if (Test-Path -LiteralPath $tmp -PathType Leaf) { Remove-Item -LiteralPath $tmp -Force }
}
