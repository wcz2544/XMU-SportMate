param(
    [Parameter(Mandatory=$true)][string]$Python,
    [Parameter(Mandatory=$true)][string]$BuildDirectory,
    [string]$ReleaseDirectory = (Join-Path $PSScriptRoot 'release')
)
$ErrorActionPreference = 'Stop'
$project = $PSScriptRoot
$Python = (Resolve-Path -LiteralPath $Python).Path
New-Item -ItemType Directory -Force -Path $BuildDirectory,$ReleaseDirectory | Out-Null
$build = (Resolve-Path -LiteralPath $BuildDirectory).Path
$release = (Resolve-Path -LiteralPath $ReleaseDirectory).Path

& $Python -m pip install -r (Join-Path $project 'requirements.txt') pyinstaller==6.22.3
if ($LASTEXITCODE -ne 0) { throw 'Python dependency installation failed.' }
npm --prefix (Join-Path $project 'frontend') ci
if ($LASTEXITCODE -ne 0) { throw 'Frontend dependency installation failed.' }
npm --prefix (Join-Path $project 'frontend') run build
if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed.' }

& $Python -m PyInstaller --noconfirm --onedir --name SportMateBackend --paths $project --distpath (Join-Path $build 'backend-dist') --workpath (Join-Path $build 'pyinstaller-work') --specpath $build --add-data "$project/frontend/dist;frontend/dist" --collect-data ddddocr --collect-binaries onnxruntime --hidden-import win32crypt --hidden-import uvicorn.logging --hidden-import uvicorn.loops.asyncio --hidden-import uvicorn.protocols.http.h11_impl --hidden-import uvicorn.lifespan.on (Join-Path $project 'desktop/backend_entry.py')
if ($LASTEXITCODE -ne 0) { throw 'Backend packaging failed.' }

$env:SPORTMATE_BACKEND_DIST = Join-Path $build 'backend-dist/SportMateBackend'
$env:SPORTMATE_RELEASE_DIR = $release
$env:CSC_IDENTITY_AUTO_DISCOVERY = 'false'
$env:ELECTRON_BUILDER_CACHE = Join-Path $build 'electron-builder-cache'
Push-Location (Join-Path $project 'desktop')
try {
    npm ci
    if ($LASTEXITCODE -ne 0) { throw 'Desktop dependency installation failed.' }
    node node_modules/electron/install.js
    if ($LASTEXITCODE -ne 0) {
        # The direct GitHub asset download is an alternate path for Windows certificate revocation availability.
        $package = Get-Content -LiteralPath 'node_modules/electron/package.json' -Raw | ConvertFrom-Json
        $version = $package.version
        $asset = "electron-v$version-win32-x64.zip"
        $archive = Join-Path $build $asset
        $checksums = Get-Content -LiteralPath 'node_modules/electron/checksums.json' -Raw | ConvertFrom-Json
        curl.exe --ssl-revoke-best-effort --fail --location --retry 2 --output $archive "https://github.com/electron/electron/releases/download/v$version/$asset"
        if ($LASTEXITCODE -ne 0 -or (Get-FileHash -Algorithm SHA256 -LiteralPath $archive).Hash.ToLower() -ne $checksums.$asset) {
            throw 'Electron download or SHA-256 verification failed.'
        }
        Expand-Archive -LiteralPath $archive -DestinationPath 'node_modules/electron/dist' -Force
        Set-Content -LiteralPath 'node_modules/electron/path.txt' -Value 'electron.exe' -NoNewline -Encoding ascii
    }
    npm run package -- --config.electronDist="$(Join-Path $project 'desktop/node_modules/electron/dist')"
    if ($LASTEXITCODE -ne 0) { throw 'Installer build failed.' }
} finally {
    Pop-Location
}
