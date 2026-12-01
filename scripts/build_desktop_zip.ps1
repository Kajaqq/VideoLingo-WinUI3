# ------------
# Build a release zip of the desktop app with the Python backend beside it:
#
#   VideoLingo/
#     VideoLingo.exe ...        native AOT publish (desktop/publish/win-x64-aot)
#     videolingo/               the backend: start.py, api.py, core/, ... (git-tracked files)
#
# The app finds videolingo/ next to VideoLingo.exe (AppSettings.ResolveRepo) and installs its
# environment on first start (uv run start.py --install). The AOT app needs the Windows App SDK
# runtime installed, and the AOT build needs the Visual Studio C++ build tools.
#
#   scripts/build_desktop_zip.ps1                 # publish, then zip to dist/VideoLingo-win-x64-aot.zip
#   scripts/build_desktop_zip.ps1 -SkipPublish    # zip the existing publish folder
# ------------
[CmdletBinding()]
param(
    [string]$Output,
    [switch]$SkipPublish
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$root = Split-Path -Parent $PSScriptRoot
$publishDir = Join-Path $root 'desktop/publish/win-x64-aot'
$distDir = Join-Path $root 'dist'
if (-not $Output) { $Output = Join-Path $distDir 'VideoLingo-win-x64-aot.zip' }
$Output = [IO.Path]::GetFullPath($Output)

# Top-level paths of the repository that the backend does not need
$excluded = @('desktop', 'tests', '.cursorrules', '.dockerignore', 'Dockerfile', 'VideoLingo_colab.ipynb', 'AGENTS.md')

# ------------
# Publish the app
# ------------
if (-not $SkipPublish) {
    # The AOT link step calls vswhere.exe, which only a Developer PowerShell has on PATH
    $installer = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer'
    if (-not (Get-Command vswhere.exe -ErrorAction SilentlyContinue) -and (Test-Path (Join-Path $installer 'vswhere.exe'))) {
        $env:PATH = "$installer;$env:PATH"
    }
    Write-Host "Publishing the desktop app (win-x64-aot)..."
    & dotnet publish (Join-Path $root 'desktop/src/VideoLingo.Desktop') -p:PublishProfile=win-x64-aot
    if ($LASTEXITCODE -ne 0) { throw "dotnet publish failed with exit code $LASTEXITCODE." }
}
if (-not (Test-Path (Join-Path $publishDir 'VideoLingo.exe'))) {
    throw "No VideoLingo.exe in $publishDir. Run without -SkipPublish."
}

# ------------
# Stage the app and the backend
# ------------
$staging = Join-Path $distDir 'staging'
$appDir = Join-Path $staging 'VideoLingo'
$backendDir = Join-Path $appDir 'videolingo'
if (Test-Path $staging) { Remove-Item -Recurse -Force $staging }
New-Item -ItemType Directory -Force $backendDir | Out-Null

Write-Host "Copying the app from $publishDir..."
Copy-Item -Path (Join-Path $publishDir '*') -Destination $appDir -Recurse -Force

Write-Host "Copying the backend (git-tracked files)..."
$files = & git -C $root ls-files --cached
if ($LASTEXITCODE -ne 0) { throw "git ls-files failed; the script must run inside the repository." }
$count = 0
foreach ($file in $files) {
    $top = ($file -split '/')[0]
    if ($excluded -contains $top) { continue }
    $source = Join-Path $root $file
    if (-not (Test-Path -LiteralPath $source -PathType Leaf)) { continue }  # deleted in the working tree
    $target = Join-Path $backendDir $file
    New-Item -ItemType Directory -Force (Split-Path -Parent $target) | Out-Null
    Copy-Item -LiteralPath $source -Destination $target
    $count++
}
foreach ($required in 'start.py', 'api.py', 'pyproject.toml', 'uv.lock', 'config.yaml.example') {
    if (-not (Test-Path (Join-Path $backendDir $required))) { throw "The backend is missing $required." }
}
Write-Host "  $count files."

# ------------
# Zip
# ------------
New-Item -ItemType Directory -Force (Split-Path -Parent $Output) | Out-Null
if (Test-Path $Output) { Remove-Item -Force $Output }
Add-Type -AssemblyName System.IO.Compression.FileSystem
[IO.Compression.ZipFile]::CreateFromDirectory($appDir, $Output, [IO.Compression.CompressionLevel]::Optimal, $true)
Remove-Item -Recurse -Force $staging

$size = (Get-Item $Output).Length / 1MB
Write-Host ("Created {0} ({1:N1} MB)." -f $Output, $size)
