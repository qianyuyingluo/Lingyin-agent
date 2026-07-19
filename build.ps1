param(
    [string]$Atlas = "pipeline\output\lingyin-atlas-hd.png",
    [switch]$SkipAgentBackendBuild
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
if ([System.IO.Path]::IsPathRooted($Atlas)) {
    $AtlasPath = [System.IO.Path]::GetFullPath($Atlas)
} else {
    $AtlasPath = [System.IO.Path]::GetFullPath((Join-Path $ProjectRoot $Atlas))
}
$BuildDir = Join-Path $ProjectRoot "build"
$DistDir = Join-Path $ProjectRoot "dist"
$AtlasPng = Join-Path $BuildDir "lingyin-atlas.png"
$Icon = Join-Path $BuildDir "lingyin.ico"
$Sources = Get-ChildItem -LiteralPath (Join-Path $ProjectRoot "src") -Filter "*.cs" -File | Select-Object -ExpandProperty FullName
$Output = Join-Path $DistDir "LingyinOfficeAssistant.exe"
$Compiler = "C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
$WebView2Version = "1.0.4078.44"
$WebView2Root = Join-Path $ProjectRoot "vendor\Microsoft.Web.WebView2\$WebView2Version"
$WebView2PackageRoot = Split-Path -Parent $WebView2Root
$WebView2Archive = Join-Path $WebView2PackageRoot "$WebView2Version.zip"
$WebView2Core = Join-Path $WebView2Root "lib\net462\Microsoft.Web.WebView2.Core.dll"
$WebView2WinForms = Join-Path $WebView2Root "lib\net462\Microsoft.Web.WebView2.WinForms.dll"
$WebView2Loader = Join-Path $WebView2Root "runtimes\win-x64\native\WebView2Loader.dll"
$BubbleUiDir = Join-Path $ProjectRoot "assistant\ui"
$BubbleUiIndex = Join-Path $BubbleUiDir "dist\index.html"
$AgentBackendBuildScript = Join-Path $ProjectRoot "assistant\backend\build.ps1"
$AgentBackendDist = Join-Path $ProjectRoot "assistant\backend\dist\LingyinAgentBackend"
$AgentBackendDir = Join-Path $ProjectRoot "assistant\backend"
$AgentBackendPython = Join-Path $AgentBackendDir ".venv\Scripts\python.exe"

if (-not (Test-Path -LiteralPath $AtlasPath)) { throw "Atlas not found: $AtlasPath" }
if (-not (Test-Path -LiteralPath $Compiler)) { throw "C# compiler not found: $Compiler" }
if (-not (Test-Path -LiteralPath $WebView2Core)) {
    New-Item -ItemType Directory -Force -Path $WebView2PackageRoot | Out-Null
    $PackageUrl = "https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/$WebView2Version/microsoft.web.webview2.$WebView2Version.nupkg"
    Invoke-WebRequest -Uri $PackageUrl -OutFile $WebView2Archive -UseBasicParsing
    Expand-Archive -LiteralPath $WebView2Archive -DestinationPath $WebView2Root -Force
}
foreach ($Dependency in @($WebView2Core, $WebView2WinForms, $WebView2Loader)) {
    if (-not (Test-Path -LiteralPath $Dependency)) { throw "WebView2 dependency not found: $Dependency" }
}

$ProductionAtlas = [System.IO.Path]::GetFullPath((Join-Path $ProjectRoot "pipeline\output\lingyin-atlas-hd.png"))
if ($AtlasPath -eq $ProductionAtlas) {
    $ValidationPath = Join-Path $ProjectRoot "pipeline\output\validation.json"
    if (-not (Test-Path -LiteralPath $ValidationPath)) { throw "Production validation is missing: $ValidationPath" }
    $Validation = Get-Content -Raw -LiteralPath $ValidationPath | ConvertFrom-Json
    if (-not $Validation.ok) { throw "Production atlas validation did not pass." }
    if ($Validation.total_frames -ne 73) { throw "Production runtime atlas must contain 73 used frames." }
    if ($Validation.codex_total_frames -ne 57) { throw "Production Codex atlas must contain 57 used frames." }
    if ($Validation.grid[0] -ne 16 -or $Validation.grid[1] -ne 9) { throw "Production runtime atlas must use a 16x9 grid." }
    if ($Validation.codex_grid[0] -ne 8 -or $Validation.codex_grid[1] -ne 9) { throw "Production Codex atlas must use an 8x9 grid." }
    $CurrentAtlasHash = (Get-FileHash -LiteralPath $AtlasPath -Algorithm SHA256).Hash.ToLowerInvariant()
    if (-not $Validation.atlas_sha256 -or $Validation.atlas_sha256 -ne $CurrentAtlasHash) {
        throw "Production atlas hash does not match validation.json. Run the production pipeline again."
    }
    if (-not $Validation.transparent_rgb_zero -or -not $Validation.unused_cells_transparent) {
        throw "Production HD atlas transparency validation did not pass."
    }
    if (-not $Validation.codex_transparent_rgb_zero -or -not $Validation.codex_unused_cells_transparent) {
        throw "Production Codex atlas transparency validation did not pass."
    }
}

if (-not $SkipAgentBackendBuild) {
    if (-not (Test-Path -LiteralPath $AgentBackendPython -PathType Leaf)) {
        & python -m venv (Join-Path $AgentBackendDir ".venv")
        if ($LASTEXITCODE -ne 0) { throw "Creating backend virtual environment failed." }
    }
    & $AgentBackendPython -m pip install --disable-pip-version-check -r (Join-Path $AgentBackendDir "requirements.txt")
    if ($LASTEXITCODE -ne 0) { throw "Installing Office Agent dependencies failed." }
    if (-not (Test-Path -LiteralPath (Join-Path $BubbleUiDir "node_modules"))) {
        & npm.cmd --prefix $BubbleUiDir ci
        if ($LASTEXITCODE -ne 0) { throw "Installing bubble UI dependencies failed." }
    }
    & npm.cmd --prefix $BubbleUiDir run build
    if ($LASTEXITCODE -ne 0) { throw "Building bubble UI failed." }
    & powershell -NoProfile -ExecutionPolicy Bypass -File $AgentBackendBuildScript
    if ($LASTEXITCODE -ne 0) { throw "Building Office Agent backend failed." }
}
if (-not (Test-Path -LiteralPath $BubbleUiIndex -PathType Leaf)) { throw "Bubble UI build is missing: $BubbleUiIndex" }
if (-not (Test-Path -LiteralPath (Join-Path $AgentBackendDist "LingyinAgentBackend.exe") -PathType Leaf)) {
    throw "Packaged Office Agent backend is missing: $AgentBackendDist"
}

$ResolvedProjectRoot = [System.IO.Path]::GetFullPath($ProjectRoot).TrimEnd('\')
$ResolvedBuildDir = [System.IO.Path]::GetFullPath($BuildDir).TrimEnd('\')
$ResolvedDistDir = [System.IO.Path]::GetFullPath($DistDir).TrimEnd('\')
if ((Split-Path -Parent $ResolvedBuildDir) -ne $ResolvedProjectRoot -or (Split-Path -Leaf $ResolvedBuildDir) -ne 'build') {
    throw "Refusing to clean unexpected build directory: $ResolvedBuildDir"
}
if ((Split-Path -Parent $ResolvedDistDir) -ne $ResolvedProjectRoot -or (Split-Path -Leaf $ResolvedDistDir) -ne 'dist') {
    throw "Refusing to clean unexpected dist directory: $ResolvedDistDir"
}
if (Test-Path -LiteralPath $ResolvedBuildDir) {
    Remove-Item -LiteralPath $ResolvedBuildDir -Recurse -Force
}
if (Test-Path -LiteralPath $ResolvedDistDir) {
    Get-ChildItem -LiteralPath $ResolvedDistDir -Force | Remove-Item -Recurse -Force
}
New-Item -ItemType Directory -Force -Path $BuildDir, $DistDir | Out-Null
& python (Join-Path $ProjectRoot "tools\prepare_assets.py") $AtlasPath $AtlasPng $Icon
if ($LASTEXITCODE -ne 0) { throw "Asset preparation failed." }

& $Compiler /nologo /target:winexe /optimize+ /platform:x64 "/win32icon:$Icon" "/resource:$AtlasPng,LingyinAtlas" "/resource:$Icon,LingyinIcon" /reference:System.dll /reference:System.Core.dll /reference:System.Drawing.dll /reference:System.Windows.Forms.dll "/reference:$WebView2Core" "/reference:$WebView2WinForms" "/out:$Output" $Sources
if ($LASTEXITCODE -ne 0) { throw "Compilation failed." }

Copy-Item -LiteralPath $WebView2Core -Destination $DistDir -Force
Copy-Item -LiteralPath $WebView2WinForms -Destination $DistDir -Force
Copy-Item -LiteralPath $WebView2Loader -Destination $DistDir -Force
Copy-Item -LiteralPath (Join-Path $WebView2Root "LICENSE.txt") -Destination (Join-Path $DistDir "WebView2-LICENSE.txt") -Force
Copy-Item -LiteralPath (Join-Path $WebView2Root "NOTICE.txt") -Destination (Join-Path $DistDir "WebView2-NOTICE.txt") -Force
Copy-Item -LiteralPath $AgentBackendDist -Destination (Join-Path $DistDir "backend") -Recurse -Force

$SelfTest = Start-Process -FilePath $Output -ArgumentList "--self-test" -WindowStyle Hidden -Wait -PassThru
if ($SelfTest.ExitCode -ne 0) { throw "Desktop assistant self-test failed: $($SelfTest.ExitCode)" }

Copy-Item -LiteralPath (Join-Path $ProjectRoot "README.md") -Destination (Join-Path $DistDir "README.md") -Force
$PortableZip = Join-Path $ProjectRoot "LingyinOfficeAssistant-portable.zip"
if (Test-Path -LiteralPath $PortableZip) { Remove-Item -LiteralPath $PortableZip -Force }
Compress-Archive -Path (Join-Path $DistDir "*") -DestinationPath $PortableZip -CompressionLevel Optimal
Remove-Item -LiteralPath $ResolvedBuildDir -Recurse -Force

Write-Host "Built: $Output"
Write-Host "Portable: $PortableZip"
