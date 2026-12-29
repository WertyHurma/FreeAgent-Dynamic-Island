param([switch]$Setup, [switch]$Dev, [switch]$Run)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$python = "$PWD\.venv\Scripts\python.exe"
if ($Setup) {
    if (!(Test-Path -LiteralPath $python)) {
        if (Get-Command py -ErrorAction SilentlyContinue) { py -3.12 -m venv .venv }
        else { python -m venv .venv }
        if ($LASTEXITCODE) {throw 'Install Python 3.12 x64'}
    }
    & $python -m pip install -r requirements.txt
    if ($LASTEXITCODE) {throw 'Python dependency installation failed'}
}
if (!(Test-Path -LiteralPath $python)) {throw 'Run .\build-freeagent.ps1 -Setup -Dev first'}
if (!(Get-Command cargo -ErrorAction SilentlyContinue)) {throw 'Install Rust stable x64 MSVC'}
$env:CARGO_TARGET_DIR="$PWD\.check\rust-target"
if ($Setup -or !(Test-Path .check/speech/model/am/final.mdl) -or !(Test-Path .check/speech/vosk/libvosk.dll)) {
    & $python prepare-speech.py
    if ($LASTEXITCODE) {throw 'Speech assets failed verification'}
}
if ((Get-FileHash vendor/PresentMon.exe).Hash -ne '809c339627136cb618b1c702a330045614d90bed42a9a4c74f0d817d8142845a') {throw 'Unexpected PresentMon version'}
Copy-Item vendor/PresentMon.exe,vendor/PresentMon-LICENSE.txt -Destination .check -Force
cargo build --locked --release --manifest-path native/Cargo.toml
if ($LASTEXITCODE) {throw 'Rust build failed'}
if ($Run) {
    & $python main.py
    if ($LASTEXITCODE) {throw 'Application exited with an error'}
    return
}
cargo test --locked --release --manifest-path native/Cargo.toml
if ($LASTEXITCODE) {throw 'Rust tests failed'}
& $python -m unittest discover -s tests
if ($LASTEXITCODE) {throw 'Python tests failed'}
if ($Dev) {return}
& $python -m PyInstaller --name FreeAgent --icon "$PWD\FreeAgent.ico" --onefile --windowed --distpath .check/rust-release --workpath .build --specpath .build --noconfirm --log-level ERROR --collect-submodules winrt --collect-submodules pycaw --hidden-import comtypes.stream --hidden-import win32timezone --add-data "$PWD\.check\speech;speech" --add-data "$PWD\hurma_overlay\gigachat_ca.pem;hurma_overlay" --add-binary "$PWD\.check\rust-target\release\freeagent.dll;." --add-binary "$PWD\.check\PresentMon.exe;." --add-data "$PWD\.check\PresentMon-LICENSE.txt;." main.py
if ($LASTEXITCODE) {throw 'Packaging failed'}
