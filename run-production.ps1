param(
    [ValidateSet("Init", "Process", "Build", "All")]
    [string]$Step = "All",
    [string]$Reference = ""
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$Pipeline = Join-Path $ProjectRoot "tools\pet_production.py"
$Atlas = Join-Path $ProjectRoot "pipeline\output\lingyin-atlas-hd.png"
$BackendDir = Join-Path $ProjectRoot "assistant\backend"
$BackendPython = Join-Path $BackendDir ".venv\Scripts\python.exe"
$UiDir = Join-Path $ProjectRoot "assistant\ui"

if ($Step -ne "Init" -and -not [string]::IsNullOrWhiteSpace($Reference)) {
    throw "-Reference is only valid with -Step Init. Approve all regenerated action sources before running Process or All."
}

if ($Step -eq "Init") {
    if ([string]::IsNullOrWhiteSpace($Reference)) { throw "Init requires -Reference <action-sheet.png>." }
    & python -B $Pipeline init --reference $Reference --force
    if ($LASTEXITCODE -ne 0) { throw "Pipeline initialization failed." }
    Write-Host "Initialization completed. Inspect and approve each regenerated action source before running -Step All."
    exit 0
}

if ($Step -eq "Process" -or $Step -eq "All") {
    if (-not (Test-Path -LiteralPath $BackendPython -PathType Leaf)) {
        & python -m venv (Join-Path $BackendDir ".venv")
        if ($LASTEXITCODE -ne 0) { throw "Creating backend virtual environment failed." }
    }
    & $BackendPython -m pip install --disable-pip-version-check -r (Join-Path $BackendDir "requirements.txt")
    if ($LASTEXITCODE -ne 0) { throw "Installing backend test dependencies failed." }
    & $BackendPython -m compileall -q (Join-Path $BackendDir "app") (Join-Path $BackendDir "server.py") (Join-Path $BackendDir "tests")
    if ($LASTEXITCODE -ne 0) { throw "Backend compilation check failed." }
    Push-Location $BackendDir
    try {
        & $BackendPython -m unittest discover -s "tests" -p "test_*.py" -v
        $BackendTestExitCode = $LASTEXITCODE
    } finally {
        Pop-Location
    }
    if ($BackendTestExitCode -ne 0) { throw "Backend tests failed." }
    if (-not (Test-Path -LiteralPath (Join-Path $UiDir "node_modules"))) {
        & npm.cmd --prefix $UiDir ci
        if ($LASTEXITCODE -ne 0) { throw "Installing assistant UI dependencies failed." }
    }
    & npm.cmd --prefix $UiDir test
    if ($LASTEXITCODE -ne 0) { throw "Assistant UI tests failed." }
    & npm.cmd --prefix $UiDir run typecheck
    if ($LASTEXITCODE -ne 0) { throw "Assistant UI typecheck failed." }
    & python -B -m unittest discover -s (Join-Path $ProjectRoot "tests") -v
    if ($LASTEXITCODE -ne 0) { throw "Production tests failed." }
    & python -B $Pipeline all
    if ($LASTEXITCODE -ne 0) { throw "Frame processing failed." }
}

if ($Step -eq "Build" -or $Step -eq "All") {
    if (-not (Test-Path -LiteralPath $Atlas)) {
        throw "HD atlas not found: $Atlas"
    }
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $ProjectRoot "build.ps1") -Atlas $Atlas
    if ($LASTEXITCODE -ne 0) { throw "Desktop assistant build failed." }
}

Write-Host "Production step completed: $Step"
