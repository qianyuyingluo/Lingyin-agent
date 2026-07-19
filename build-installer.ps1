$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$Dist = Join-Path $ProjectRoot "dist"
$Source = Join-Path $ProjectRoot "installer\LingyinInstaller.cs"
$ObjectDir = Join-Path $ProjectRoot "installer\obj"
$Payload = Join-Path $ObjectDir "payload.zip"
$Output = Join-Path $ProjectRoot "LingyinOfficeAssistant-Setup.exe"
$Compiler = "C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
$Icon = Join-Path $ObjectDir "lingyin.ico"
$PreparedAtlas = Join-Path $ObjectDir "lingyin-atlas.png"
$SourceAtlas = Join-Path $ProjectRoot "pipeline\output\lingyin-atlas-hd.png"

if (-not (Test-Path -LiteralPath (Join-Path $Dist "LingyinOfficeAssistant.exe"))) { throw "Build dist first." }
if (-not (Test-Path -LiteralPath $Compiler)) { throw "C# compiler not found: $Compiler" }
if (Test-Path -LiteralPath $ObjectDir) { Remove-Item -LiteralPath $ObjectDir -Recurse -Force }
New-Item -ItemType Directory -Force -Path $ObjectDir | Out-Null
& python (Join-Path $ProjectRoot "tools\prepare_assets.py") $SourceAtlas $PreparedAtlas $Icon
if ($LASTEXITCODE -ne 0) { throw "Preparing installer icon failed." }
Compress-Archive -Path (Join-Path $Dist "*") -DestinationPath $Payload -CompressionLevel Optimal
if (Test-Path -LiteralPath $Output) { Remove-Item -LiteralPath $Output -Force }

$Arguments = @(
    "/nologo", "/target:winexe", "/optimize+", "/platform:x64",
    "/reference:System.dll", "/reference:System.Core.dll", "/reference:System.Drawing.dll", "/reference:System.Windows.Forms.dll",
    "/reference:System.IO.Compression.dll", "/reference:System.IO.Compression.FileSystem.dll",
    "/resource:$Payload,LingyinPayload", "/out:$Output"
)
$Arguments += "/win32icon:$Icon"
$Arguments += $Source
& $Compiler $Arguments
if ($LASTEXITCODE -ne 0) { throw "Installer compilation failed." }
$SelfTest = Start-Process -FilePath $Output -ArgumentList "--self-test" -WindowStyle Hidden -Wait -PassThru
if ($SelfTest.ExitCode -ne 0) { throw "Installer self-test failed: $($SelfTest.ExitCode)" }
Remove-Item -LiteralPath $ObjectDir -Recurse -Force
Write-Host "Installer: $Output"
