[CmdletBinding()]
param(
    [switch]$Setup, [switch]$Dev, [switch]$Run, [switch]$UseExistingNative,
    [string]$PythonPath, [string]$InnoCompiler
)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
# The runtime and installer read this same, non-executable release declaration.
$versionLine = Get-Content -LiteralPath (Join-Path $root 'hurma_overlay\__init__.py') -Encoding UTF8 -TotalCount 1
if ($versionLine -cnotmatch '^__version__ = "((?:0|[1-9][0-9]{0,4})(?:\.(?:0|[1-9][0-9]{0,4})){2})"$') {
    throw 'Expected stable X.Y.Z in the first __version__ assignment of hurma_overlay/__init__.py.'
}
$version = $Matches[1]
foreach ($part in $version.Split('.')) {
    if ([int]$part -gt 65535) { throw 'Each release version component must fit Windows version metadata (0..65535).' }
}
$logDir = Join-Path $root 'build\logs'
$log = Join-Path $logDir ("release-{0:yyyyMMdd-HHmmss-fff}.log" -f (Get-Date))

function Require-File([string]$path) {
    if (!(Test-Path -LiteralPath $path -PathType Leaf) -or (Get-Item -LiteralPath $path).Length -eq 0) {
        throw "Missing or empty release input: $path"
    }
}

function Write-ReleaseHashes([string]$output, [string[]]$assets) {
    $sums = Join-Path $output 'SHA256SUMS.txt'
    $tmp = "$sums.$([guid]::NewGuid()).tmp"
    $lines = foreach ($asset in $assets) {
        Require-File $asset
        (Get-FileHash -Algorithm SHA256 -LiteralPath $asset).Hash.ToLowerInvariant() + '  ' + [IO.Path]::GetFileName($asset)
    }
    try {
        [IO.File]::WriteAllLines($tmp, [string[]]@($lines), [Text.Encoding]::ASCII)
        if (Test-Path -LiteralPath $sums) { [IO.File]::Replace($tmp, $sums, [Management.Automation.Language.NullString]::Value) }
        else { [IO.File]::Move($tmp, $sums) }
    } finally { if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp } }
    Write-Host "Asset hashes: $sums"
}

function Find-Compiler {
    if ($InnoCompiler) {
        Require-File $InnoCompiler
        return (Resolve-Path -LiteralPath $InnoCompiler).Path
    }
    $command = Get-Command ISCC.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($command) { return $command.Source }
    foreach ($base in @([Environment]::GetEnvironmentVariable('ProgramFiles(x86)'), $env:ProgramFiles, "$env:LOCALAPPDATA\Programs")) {
        if (!$base) { continue }
        $candidate = Join-Path $base 'Inno Setup 6\ISCC.exe'
        if (Test-Path -LiteralPath $candidate -PathType Leaf) { return $candidate }
    }
}

function Test-Onedir([string]$bundle) {
    Require-File (Join-Path $bundle 'FreeAgent.exe')
    $internal = Join-Path $bundle '_internal'
    foreach ($file in @('FreeAgent.ico','freeagent.dll','PresentMon.exe','PresentMon-LICENSE.txt',
                         'hurma_overlay\gigachat_ca.pem','hurma_overlay\russian_root.pem',
                         'speech\model\am\final.mdl','speech\model\graph\HCLr.fst',
                         'speech\vosk\libvosk.dll','speech\vosk\libwinpthread-1.dll',
                         'speech\vosk\libstdc++-6.dll','speech\vosk\libgcc_s_seh-1.dll',
                         'PyQt6\Qt6\plugins\platforms\qwindows.dll','PyQt6\Qt6\resources\icudtl.dat',
                         'PyQt6\Qt6\resources\qtwebengine_resources.pak',
                         'PyQt6\Qt6\translations\qtwebengine_locales\en-US.pak')) {
        Require-File (Join-Path $internal $file)
    }
    $calendarDoc = Join-Path $internal 'googleapiclient\discovery_cache\documents\calendar.v3.json'
    Require-File $calendarDoc
    $discovery = Get-Content -Raw -Encoding UTF8 -LiteralPath $calendarDoc | ConvertFrom-Json
    if ($discovery.id -ne 'calendar:v3' -or !$discovery.resources.events.methods.list) {
        throw 'Bundled Calendar v3 discovery document is not valid.'
    }
    $client = Join-Path $root 'credentials.json'
    $packaged = Join-Path $internal 'credentials.json'
    if (Test-Path -LiteralPath $client) {
        Require-File $packaged
        if ((Get-FileHash -LiteralPath $client).Hash -ne (Get-FileHash -LiteralPath $packaged).Hash) {
            throw 'Bundled desktop OAuth client does not match the validated release input.'
        }
    } elseif (Test-Path -LiteralPath $packaged) {
        throw 'Unexpected OAuth client in a release built without credentials.json.'
    }
    $private = Get-ChildItem -LiteralPath $bundle -File -Recurse | Where-Object {
        ($_.Name -eq 'credentials.json' -and $_.FullName -ne $packaged) -or
        $_.Name -match '^(google_calendar_token\.json(?:\..*)?|token\.json(?:\..*)?|token\.pickle|client_secret.*\.json|service_account.*\.json|authorized_user.*\.json)$'
    } | Select-Object -First 1
    if ($private) { throw 'Unapproved OAuth credential or token file in release bundle.' }
    $qt = Join-Path $internal 'PyQt6\Qt6'
    if (!(Get-ChildItem -LiteralPath $qt -Recurse -File -Filter 'QtWebEngineProcess.exe' | Where-Object Length -gt 0)) {
        throw 'Missing QtWebEngineProcess.exe'
    }
}

function Invoke-IsolatedCheck([scriptblock]$test) {
    $oldApp = $env:APPDATA; $oldLocal = $env:LOCALAPPDATA; $oldPython = $env:PYTHONPATH
    $scratch = Join-Path $root ("build\test-data\" + [guid]::NewGuid())
    $app = Join-Path $scratch 'Roaming'; $local = Join-Path $scratch 'Local'
    New-Item -ItemType Directory -Force -Path $app,$local | Out-Null
    Push-Location -LiteralPath $scratch
    try {
        $env:APPDATA = $app; $env:LOCALAPPDATA = $local
        $env:PYTHONPATH = if ($oldPython) { "$root;$oldPython" } else { $root }
        & $test
    } finally {
        $env:APPDATA = $oldApp; $env:LOCALAPPDATA = $oldLocal; $env:PYTHONPATH = $oldPython
        Pop-Location
    }
}

New-Item -ItemType Directory -Force -Path $logDir | Out-Null
Start-Transcript -Path $log | Out-Null
Push-Location -LiteralPath $root
$oldCargoTarget = $env:CARGO_TARGET_DIR
try {
    $python = if ($PythonPath) { $PythonPath } else { Join-Path $root '.venv\Scripts\python.exe' }
    if ($Setup) {
        if (!(Test-Path -LiteralPath $python)) {
            if ($PythonPath) { throw "Requested Python interpreter not found: $PythonPath" }
            $base = Get-Command python.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($base) { & $base.Source -m venv .venv } else { & py -3.12 -m venv .venv }
            if ($LASTEXITCODE) { throw 'Install Python 3.12 x64 and rerun -Setup.' }
        }
        & $python -m pip install -r requirements.txt
        if ($LASTEXITCODE) { throw 'Python dependency installation failed.' }
    }
    if (!(Test-Path -LiteralPath $python)) { throw 'No build interpreter. Run .\build-freeagent.ps1 -Setup or supply -PythonPath.' }
    $python = (Resolve-Path -LiteralPath $python).Path
    if (!$UseExistingNative -and !(Get-Command cargo -ErrorAction SilentlyContinue)) {
        throw 'Install Rust stable x64 MSVC, or pass -UseExistingNative for a verified current DLL.'
    }
    $env:CARGO_TARGET_DIR = Join-Path $root '.check\rust-target'
    if ($Setup -or (!$Run -and !$Dev) -or !(Test-Path .check/speech/model/am/final.mdl) -or !(Test-Path .check/speech/vosk/libvosk.dll)) {
        & $python prepare-speech.py
        if ($LASTEXITCODE) { throw 'Speech assets failed verification.' }
    }
    if ((Get-FileHash vendor/PresentMon.exe).Hash -ne '809c339627136cb618b1c702a330045614d90bed42a9a4c74f0d817d8142845a') {
        throw 'Unexpected PresentMon version.'
    }
    Copy-Item vendor/PresentMon.exe,vendor/PresentMon-LICENSE.txt -Destination .check -Force
    if ($UseExistingNative) {
        Require-File '.check\rust-target\release\freeagent.dll'
        Write-Warning 'Using existing native DLL. Rust compilation and Rust tests skipped.'
    } else {
        & cargo build --locked --release --manifest-path native/Cargo.toml
        if ($LASTEXITCODE) { throw 'Rust build failed.' }
    }
    if ($Run) {
        & $python main.py
        if ($LASTEXITCODE) { throw 'Application exited with an error.' }
        return
    }
    if (!$UseExistingNative) {
        & cargo test --locked --release --manifest-path native/Cargo.toml
        if ($LASTEXITCODE) { throw 'Rust tests failed.' }
    }
    Invoke-IsolatedCheck {
        & $python -m unittest discover -s "$root\tests"
        if ($LASTEXITCODE) { throw 'Python tests failed.' }
    }
    if ($Dev) { return }

    & $python -c 'from PyQt6.QtWebEngineWidgets import QWebEngineView'
    if ($LASTEXITCODE) { throw 'Install PyQt6-WebEngine with -Setup before packaging.' }
    & $python -m PyInstaller --distpath "$root\dist" --workpath "$root\build\pyinstaller" --noconfirm --log-level INFO "$root\FreeAgent.spec"
    if ($LASTEXITCODE) { throw 'PyInstaller failed.' }
    $bundle = Join-Path $root 'dist\FreeAgent'
    Test-Onedir $bundle
    foreach ($diagnostic in @('--check-agent', '--check-google-calendar', '--check-updater')) {
        Invoke-IsolatedCheck {
            $proc = Start-Process -FilePath "$bundle\FreeAgent.exe" -ArgumentList $diagnostic -WorkingDirectory (Get-Location).Path -WindowStyle Hidden -PassThru
            try {
                if (!$proc.WaitForExit(90000)) { $proc.Kill(); throw "Packaged $diagnostic timed out after 90 seconds." }
                if ($proc.ExitCode -ne 0) { throw "Packaged $diagnostic failed with exit code $($proc.ExitCode)." }
                Write-Host "PASS: packaged $diagnostic"
            } finally { $proc.Dispose() }
        }
    }

    $output = Join-Path $root 'Output'
    New-Item -ItemType Directory -Force -Path $output | Out-Null
    $zip = Join-Path $output "FreeAgent-Portable-v$version.zip"
    $tmpZip = "$zip.$([guid]::NewGuid()).tmp"
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    try {
        [IO.Compression.ZipFile]::CreateFromDirectory($bundle, $tmpZip, [IO.Compression.CompressionLevel]::Optimal, $true)
        if (Test-Path -LiteralPath $zip) { [IO.File]::Replace($tmpZip, $zip, [Management.Automation.Language.NullString]::Value) }
        else { [IO.File]::Move($tmpZip, $zip) }
    } finally {
        if (Test-Path -LiteralPath $tmpZip) { Remove-Item -LiteralPath $tmpZip }
    }
    Write-ReleaseHashes $output @($zip)
    Write-Host "Portable ZIP: $zip"
    $compiler = Find-Compiler
    if (!$compiler) {
        Write-Warning 'Inno Setup 6 (ISCC.exe) not found: no installer was built. Install from https://jrsoftware.org/isdl.php or pass -InnoCompiler; the portable ZIP is ready.'
        return
    }
    & $compiler "/O$output" "$root\installer.iss"
    if ($LASTEXITCODE) { throw 'Inno Setup failed; the portable ZIP remains available.' }
    $setupExe = Join-Path $output "FreeAgent-Setup-v$version.exe"
    Require-File $setupExe
    if ((Get-Item -LiteralPath $setupExe).VersionInfo.ProductVersion.Trim() -ne $version) {
        throw 'Installer version differs from the application release version.'
    }
    Write-ReleaseHashes $output @($setupExe, $zip)
    Write-Host "Installer: $setupExe"
} finally {
    $env:CARGO_TARGET_DIR = $oldCargoTarget
    Pop-Location
    Stop-Transcript | Out-Null
    Write-Host "Build log: $log"
}
