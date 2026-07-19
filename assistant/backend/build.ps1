param(
    [switch]$SkipInstall
)

$ErrorActionPreference = "Stop"
$BackendDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$Python = Join-Path $BackendDir ".venv\Scripts\python.exe"
$Spec = Join-Path $BackendDir "packaging\backend.spec"
$UiIndex = Join-Path (Split-Path -Parent $BackendDir) "ui\dist\index.html"
$WorkDir = Join-Path $BackendDir "build"
$DistDir = Join-Path $BackendDir "dist"

if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
    throw "Backend virtual environment is missing: $Python"
}
if (-not (Test-Path -LiteralPath $UiIndex -PathType Leaf)) {
    throw "Assistant UI build is missing: $UiIndex"
}

if (-not $SkipInstall) {
    & $Python -m pip install --disable-pip-version-check -r (Join-Path $BackendDir "requirements-build.txt")
    if ($LASTEXITCODE -ne 0) { throw "Installing backend build dependencies failed." }
    & $Python -m pip install --disable-pip-version-check -r (Join-Path $BackendDir "sandbox-requirements.txt")
    if ($LASTEXITCODE -ne 0) { throw "Installing portable analysis dependencies failed." }
}

$ResolvedBackend = [System.IO.Path]::GetFullPath($BackendDir).TrimEnd('\')
foreach ($Target in @($WorkDir, $DistDir)) {
    $ResolvedTarget = [System.IO.Path]::GetFullPath($Target).TrimEnd('\')
    if ((Split-Path -Parent $ResolvedTarget) -ne $ResolvedBackend) {
        throw "Refusing to clean unexpected directory: $ResolvedTarget"
    }
    if (Test-Path -LiteralPath $ResolvedTarget) {
        Remove-Item -LiteralPath $ResolvedTarget -Recurse -Force
    }
}

& $Python -m PyInstaller --noconfirm --clean --workpath $WorkDir --distpath $DistDir $Spec
if ($LASTEXITCODE -ne 0) { throw "Office backend packaging failed." }

$Output = Join-Path $DistDir "LingyinAgentBackend\LingyinAgentBackend.exe"
if (-not (Test-Path -LiteralPath $Output -PathType Leaf)) {
    throw "Packaged backend executable is missing: $Output"
}

$SmokeTest = Join-Path $BackendDir "tests\portable_analysis_smoke.py"
& $Python $SmokeTest $Output
if ($LASTEXITCODE -ne 0) { throw "Packaged Python analysis smoke test failed." }

Write-Host "Built Office backend: $Output"
Write-Host "Verified portable Python analysis: probe + pandas/matplotlib/openpyxl outputs"
