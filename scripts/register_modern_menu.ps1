<#
.SYNOPSIS
  Registers Flicker's Windows 11 modern context menu for development builds.

.DESCRIPTION
  The modern menu needs a signed "sparse" MSIX package. Release installers sign it with
  Flicker's real code-signing certificate. For a development checkout this script:
    1. creates a self-signed code-signing certificate "CN=Flicker Dev" in your user store
       (only if it doesn't exist yet),
    2. adds that certificate to the machine's "Trusted People" store - the ONE step that
       needs administrator rights (you'll see a UAC prompt),
    3. builds and signs build\sparse\Flicker-ContextMenu.msix,
    4. registers it for your user account, pointing at this folder.

  Run with -Remove to unregister the package and delete the development certificate.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\register_modern_menu.ps1
  powershell -ExecutionPolicy Bypass -File scripts\register_modern_menu.ps1 -Remove
#>
param([switch]$Remove)
$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $Root ".venv\Scripts\python.exe"
$Msix = Join-Path $Root "build\sparse\Flicker-ContextMenu.msix"
$Subject = "CN=Flicker Dev"
$Package = "Flicker.ShellExtension"

function Invoke-Elevated([string]$Command) {
    # Runs one command as administrator (UAC prompt) and waits for it.
    $p = Start-Process powershell -Verb RunAs -Wait -PassThru -WindowStyle Hidden `
        -ArgumentList "-NoProfile", "-Command", $Command
    if ($p.ExitCode -ne 0) { throw "The elevated step failed (exit code $($p.ExitCode))." }
}

if ($Remove) {
    Get-AppxPackage -Name $Package | Remove-AppxPackage
    $certs = Get-ChildItem Cert:\CurrentUser\My | Where-Object Subject -eq $Subject
    $thumbs = @($certs | ForEach-Object Thumbprint)
    $certs | Remove-Item
    if ($thumbs.Count) {
        $list = ($thumbs | ForEach-Object { "'$_'" }) -join ","
        Invoke-Elevated "Get-ChildItem Cert:\LocalMachine\TrustedPeople | Where-Object { @($list) -contains `$_.Thumbprint } | Remove-Item"
    }
    Write-Host "Flicker modern context menu removed."
    exit 0
}

# 1. Development signing certificate (per user, no admin needed).
$cert = Get-ChildItem Cert:\CurrentUser\My | Where-Object Subject -eq $Subject |
    Sort-Object NotAfter -Descending | Select-Object -First 1
if (-not $cert) {
    Write-Host "Creating development signing certificate..."
    $cert = New-SelfSignedCertificate -Type CodeSigningCert -Subject $Subject `
        -CertStoreLocation Cert:\CurrentUser\My -FriendlyName "Flicker development signing" `
        -KeyUsage DigitalSignature -NotAfter (Get-Date).AddYears(3) `
        -TextExtension @("2.5.29.19={text}")
}

# 2. Trust it machine-wide (admin, once).
$trusted = Get-ChildItem Cert:\LocalMachine\TrustedPeople |
    Where-Object Thumbprint -eq $cert.Thumbprint
if (-not $trusted) {
    Write-Host "Asking Windows to trust the certificate (UAC prompt)..."
    $cer = Join-Path $env:TEMP "flicker-dev.cer"
    Export-Certificate -Cert $cert -FilePath $cer | Out-Null
    Invoke-Elevated "Import-Certificate -FilePath '$cer' -CertStoreLocation Cert:\LocalMachine\TrustedPeople | Out-Null"
    Remove-Item $cer
}

# 3. Build and sign the package.
Write-Host "Building package..."
& $Python -c "from flicker.shell.modern import build_package, write_menu_files; write_menu_files(); build_package()"
if ($LASTEXITCODE) { throw "Building the package failed." }
$signtool = Get-ChildItem "${env:ProgramFiles(x86)}\Windows Kits\10\bin\10.*\x64\signtool.exe" |
    Sort-Object FullName | Select-Object -Last 1
& $signtool.FullName sign /q /fd SHA256 /sha1 $cert.Thumbprint $Msix
if ($LASTEXITCODE) { throw "Signing failed." }

# 4. Register for this user (replaces an older registration).
Get-AppxPackage -Name $Package | Remove-AppxPackage
Add-AppxPackage -Path $Msix -ExternalLocation $Root
Write-Host "Done. Right-click a video ('Flicker') or a photo ('Shutter'): both are now on the first page of the Windows 11 menu."
