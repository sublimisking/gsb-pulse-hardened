# Clean build from uv.lock: tests, one-folder app, installer, portable EXE, SHA-256. Run: powershell -File packaging\build.ps1
# -SkipTests: only when the tests have just passed on the same source.
param([switch]$SkipTests)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

function Invoke-Checked([string]$program, [string[]]$arguments) {
    $ErrorActionPreference = "Continue"  # tools log to stderr; only the exit code counts
    & $program @arguments
    if ($LASTEXITCODE -ne 0) { throw "$program failed with exit code $LASTEXITCODE" }
}

$iscc = @($env:ISCC, "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe") |
    Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
if (-not $iscc) { throw "Inno Setup 6 (ISCC.exe) not found; set the ISCC environment variable." }

foreach ($folder in "build", "dist") {
    if (Test-Path $folder) { Remove-Item $folder -Recurse -Force }
}
Invoke-Checked "uv" @("sync", "--locked")
$python = Join-Path $root ".venv\Scripts\python.exe"
if (-not $SkipTests) { Invoke-Checked $python @("-m", "pytest", "-q") }
Invoke-Checked $python @("-m", "PyInstaller", "--noconfirm", "--clean", "--distpath", "build\app", "--workpath", "build\work", "packaging\gsb_pulse.spec")
$version = & $python -c "from pulse.version import __version__; print(__version__)"
Invoke-Checked $iscc @("/Qp", "/DMyAppVersion=$version", "packaging\gsb_pulse.iss")

$installer = Join-Path $root "dist\GSB-Pulse-Hardened-Setup.exe"
$portable = Join-Path $root "dist\GSB-Pulse-Hardened-Tasinabilir.exe"
Copy-Item "build\app\GSB-Pulse-Hardened-Tasinabilir.exe" $portable
# The in-app update installs only what carries this signature; without the key the build cannot be released.
if (Test-Path "$env:USERPROFILE\.gsb-pulse-signing\release.pem") {
    Invoke-Checked $python @("packaging\sign_release.py", $installer)
    Write-Host "$installer.sig"
} else { Write-Warning "No release key: installer is not signed, do not publish it." }
foreach ($file in $installer, $portable) {
    $hash = (Get-FileHash $file -Algorithm SHA256).Hash.ToLower()
    [IO.File]::WriteAllText("$file.sha256", "$hash *$(Split-Path -Leaf $file)`n")  # LF, for sha256sum -c
    Write-Host "$file`nSHA-256 $hash"
}
