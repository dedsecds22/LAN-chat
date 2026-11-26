$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
$web = Join-Path $root "web\lan_webrtc\examples\lan_webrtc_example\build\web"
if (-not (Test-Path (Join-Path $web "index.html"))) {
    throw "Web build missing. Follow the build instructions in web\README.md first."
}

$work = Join-Path $root "build\pyinstaller"
$dist = Join-Path $root "dist"
New-Item -ItemType Directory -Force -Path $work, $dist | Out-Null
Push-Location $root
try {
    python -m PyInstaller --noconfirm --clean --onedir --windowed `
        --name LANChat `
        --distpath $dist --workpath $work --specpath $work `
        --collect-all flet --collect-all flet_desktop `
        --collect-all aiortc --collect-all aioice `
        --add-data "${web};web\lan_webrtc\examples\lan_webrtc_example\build\web" `
        lan_chat_flet.py
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller failed with exit code $LASTEXITCODE."
    }
} finally {
    Pop-Location
}
