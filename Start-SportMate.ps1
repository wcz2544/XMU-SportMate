$ErrorActionPreference = 'Stop'
$project = $PSScriptRoot
$python = Join-Path $project '.venv\Scripts\python.exe'
if (!(Test-Path -LiteralPath $python)) {
    python -m venv (Join-Path $project '.venv')
    if ($LASTEXITCODE -ne 0) { throw 'Python virtual environment creation failed.' }
}

& $python -c 'import fastapi, uvicorn, requests, win32crypt, ddddocr' 2>$null
if ($LASTEXITCODE -ne 0) {
    $env:NO_PROXY = '*'
    & $python -m pip install --disable-pip-version-check -r (Join-Path $project 'requirements.txt')
    if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
}

if (!(Test-Path -LiteralPath (Join-Path $project 'frontend\dist\index.html'))) {
    throw 'Frontend build is missing. Run npm ci and npm run build in the frontend folder.'
}
Set-Location -LiteralPath $project
$env:PYTHONUTF8 = '1'
Write-Host 'SportMate V1.2 is starting. Open http://127.0.0.1:8769/ in your browser.'
& $python -B -m uvicorn backend.main:app --host 127.0.0.1 --port 8769 --no-access-log --log-level warning
