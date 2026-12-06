# Install the com0com virtual null-modem driver and create one connected pair
# of serial ports, so that the serial transport's tests can run over real
# Windows serial handles with modem lines.
#
# Usage (elevated PowerShell): install-com0com.ps1 [-PortA COM10] [-PortB COM11]
#
# Adapted from pyserial-asyncio's .github/scripts/install-com0com.ps1, under
# its licence:
#
# Copyright (c) 2015-2021 pySerial-team (see CREDITS.rst)
# All Rights Reserved.
#
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the following conditions are
# met:
#
#   * Redistributions of source code must retain the above copyright
#     notice, this list of conditions and the following disclaimer.
#
#   * Redistributions in binary form must reproduce the above
#     copyright notice, this list of conditions and the following
#     disclaimer in the documentation and/or other materials provided
#     with the distribution.
#
#   * Neither the name of the copyright holder nor the names of its
#     contributors may be used to endorse or promote products derived
#     from this software without specific prior written permission.
#
# THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS
# "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT
# LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR
# A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT
# HOLDER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL,
# SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT
# LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE,
# DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY
# THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
# (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
# OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.

param(
    [string]$PortA = "COM10",
    [string]$PortB = "COM11"
)
$ErrorActionPreference = "Stop"

# com0com 2.2.2.0 is the most recent release with a driver signed for 64-bit
# Windows. Pin the archive by hash.
$url = "https://downloads.sourceforge.net/project/com0com/com0com/2.2.2.0/com0com-2.2.2.0-x64-fre-signed.zip"
$sha256 = "3BC7313E8577774CE78CFF4D1C816FAF96CFA48C485BBCC5527D4569F7D5E373"
$installDirpath = Join-Path $env:ProgramFiles "com0com"

$workDirpath = Join-Path ([IO.Path]::GetTempPath()) ("com0com-" + [Guid]::NewGuid())
New-Item -ItemType Directory $workDirpath | Out-Null
$zipFilepath = Join-Path $workDirpath "com0com.zip"

Write-Host "Downloading $url"
for ($attempt = 1; ; $attempt++) {
    try {
        Invoke-WebRequest -UseBasicParsing -UserAgent "Wget" -Uri $url -OutFile $zipFilepath
        break
    } catch {
        if ($attempt -ge 3) { throw }
        Write-Host "Download failed ($($_.Exception.Message)); retrying"
        Start-Sleep -Seconds (5 * $attempt)
    }
}
$actual = (Get-FileHash $zipFilepath -Algorithm SHA256).Hash
if ($actual -ne $sha256) {
    throw "com0com archive hash mismatch: expected $sha256, got $actual"
}

Expand-Archive $zipFilepath -DestinationPath $workDirpath
$setupFilepath = Get-ChildItem -Path $workDirpath -Recurse -Filter setup.exe | Select-Object -First 1 -ExpandProperty FullName

# A silent install copies the driver files but creates no port pairs.
Write-Host "Installing com0com to $installDirpath"
$process = Start-Process -FilePath $setupFilepath -ArgumentList "/S", "/D=$installDirpath" -PassThru -Wait
if ($process.ExitCode -ne 0) { throw "com0com setup.exe failed with exit code $($process.ExitCode)" }

# Trust the driver's publisher, so that creating ports does not wait on a
# "Would you like to install this device software?" prompt nobody can answer.
$catalogFilepath = Join-Path $installDirpath "com0com.cat"
$signature = Get-AuthenticodeSignature $catalogFilepath
if ($signature.Status -ne "Valid") { throw "com0com.cat signature is $($signature.Status)" }
$store = New-Object System.Security.Cryptography.X509Certificates.X509Store("TrustedPublisher", "LocalMachine")
$store.Open("ReadWrite")
$store.Add($signature.SignerCertificate)
$store.Close()

Write-Host "Creating port pair $PortA <-> $PortB"
Push-Location $installDirpath
try {
    & .\setupc.exe --silent install "PortName=$PortA" "PortName=$PortB"
    if ($LASTEXITCODE) { throw "setupc.exe install failed with exit code $LASTEXITCODE" }
    & .\setupc.exe list
} finally {
    Pop-Location
}

# Windows starts the new devices asynchronously, so the ports can appear a
# little after setupc.exe returns.
$deadline = (Get-Date).AddSeconds(60)
while ($true) {
    $ports = [System.IO.Ports.SerialPort]::GetPortNames()
    $missing = @($PortA, $PortB | Where-Object { $ports -notcontains $_ })
    if (-not $missing) { break }
    if ((Get-Date) -gt $deadline) {
        throw "$($missing -join ', ') did not appear within 60 s; ports present: $($ports -join ', ')"
    }
    Start-Sleep -Milliseconds 500
}
Write-Host "Serial ports present: $($ports -join ', ')"
