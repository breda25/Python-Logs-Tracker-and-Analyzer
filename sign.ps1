param(
  [Parameter(Mandatory = $true)]
  [string] $ExecutablePath,
  [Parameter(Mandatory = $true)]
  [string] $PfxPath,
  [Parameter(Mandatory = $true)]
  [string] $PfxPassword,
  [string] $SigntoolPath,
  [string] $TimestampUrl = 'http://timestamp.digicert.com',
  [switch] $Append
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Resolve-Signtool {
  param([string] $GivenPath)
  if ($GivenPath) {
    if (Test-Path -LiteralPath $GivenPath) { return $GivenPath }
    throw "signtool not found at '$GivenPath'"
  }
  # Try PATH
  $cmd = Get-Command signtool -ErrorAction SilentlyContinue
  if ($cmd) { return $cmd.Source }
  # Try Windows 10/11 SDK locations
  $kits = @(
    Join-Path "$env:ProgramFiles(x86)" 'Windows Kits\10\bin',
    Join-Path "$env:ProgramFiles(x86)" 'Windows Kits\8.1\bin'
  ) | Where-Object { Test-Path $_ }
  foreach ($root in $kits) {
    $found = Get-ChildItem -Path $root -Recurse -Filter 'signtool.exe' -ErrorAction SilentlyContinue |
      Sort-Object FullName -Descending |
      Select-Object -First 1 -ExpandProperty FullName
    if ($found) { return $found }
  }
  throw "signtool.exe not found. Install 'Windows 10/11 SDK' or Visual Studio Build Tools and retry."
}

function Assert-File([string] $Path, [string] $Label) {
  if (-not (Test-Path -LiteralPath $Path)) {
    throw "$Label not found: $Path"
  }
}

Assert-File -Path $ExecutablePath -Label 'Executable'
Assert-File -Path $PfxPath -Label 'PFX'

try {
  $signtool = Resolve-Signtool -GivenPath $SigntoolPath
  Write-Host "Using signtool: $signtool"

  # Perform signing via signtool
  $args = @('sign', '/fd', 'SHA256', '/tr', $TimestampUrl, '/td', 'SHA256', '/f', $PfxPath, '/p', $PfxPassword)
  if ($Append.IsPresent) { $args += '/as' }
  $args += $ExecutablePath

  & $signtool @args
  if ($LASTEXITCODE -ne 0) { throw "Signing failed with exit code $LASTEXITCODE" }

  # Verify signature
  & $signtool verify /pa /v $ExecutablePath | Out-Host
  if ($LASTEXITCODE -ne 0) { throw "Signature verification failed with exit code $LASTEXITCODE" }
}
catch {
  Write-Warning "signtool not available or failed. Falling back to Set-AuthenticodeSignature... ($_)"
  $flags = [System.Security.Cryptography.X509Certificates.X509KeyStorageFlags]::Exportable -bor [System.Security.Cryptography.X509Certificates.X509KeyStorageFlags]::UserKeySet
  $cert = [System.Security.Cryptography.X509Certificates.X509Certificate2]::new($PfxPath, $PfxPassword, $flags)
  $sig = Set-AuthenticodeSignature -FilePath $ExecutablePath -Certificate $cert -TimestampServer $TimestampUrl -HashAlgorithm SHA256
  if ($sig.Status -ne 'Valid') {
    throw "Set-AuthenticodeSignature failed: $($sig.Status) $($sig.StatusMessage)"
  }
}

Write-Host "Signed: $ExecutablePath"
