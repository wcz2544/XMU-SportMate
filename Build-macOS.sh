#!/usr/bin/env bash
set -euo pipefail

if [[ "$(uname -s)" != Darwin ]]; then
  echo "Build this package on a native macOS runner." >&2
  exit 1
fi

project="$(cd "$(dirname "$0")" && pwd)"
build_dir="${1:-$project/.mac-build}"
release_dir="${2:-$project/release}"
mkdir -p "$build_dir" "$release_dir"
build_dir="$(cd "$build_dir" && pwd)"
release_dir="$(cd "$release_dir" && pwd)"
python="${PYTHON:-python3}"
arch="$(uname -m)"
case "$arch" in
  arm64) electron_arch=arm64 ;;
  x86_64) electron_arch=x64 ;;
  *) echo "Unsupported architecture: $arch" >&2; exit 1 ;;
esac

"$python" -m venv "$build_dir/venv"
python="$build_dir/venv/bin/python"
"$python" -c 'import platform, sys; assert sys.version_info[:2] == (3,12), sys.version; assert platform.machine() == sys.argv[1]' "$arch"
[[ "$(node -p process.arch)" == "$electron_arch" ]]
"$python" -m pip install --disable-pip-version-check -r "$project/requirements-dev.txt" pyinstaller==6.22.3
npm --prefix "$project/frontend" ci --no-audit --no-fund
npm --prefix "$project/frontend" run build
(
  cd "$project"
  "$python" -B -m pytest -q -p no:cacheprovider
)

export MACOSX_DEPLOYMENT_TARGET=13.0
"$python" -m PyInstaller --noconfirm --onedir --name SportMateBackend   --target-arch "$arch" --codesign-identity - --paths "$project"   --distpath "$build_dir/backend-dist" --workpath "$build_dir/pyinstaller-work" --specpath "$build_dir"   --add-data "$project/frontend/dist:frontend/dist"   --collect-data ddddocr --collect-binaries onnxruntime   --collect-submodules keyring.backends.macOS --copy-metadata keyring   --hidden-import uvicorn.logging --hidden-import uvicorn.loops.asyncio   --hidden-import uvicorn.protocols.http.h11_impl --hidden-import uvicorn.lifespan.on   "$project/desktop/backend_entry.py"
"$build_dir/backend-dist/SportMateBackend/SportMateBackend" --check-ocr

export SPORTMATE_BACKEND_DIST="$build_dir/backend-dist/SportMateBackend"
export SPORTMATE_RELEASE_DIR="$release_dir"
export CSC_IDENTITY_AUTO_DISCOVERY=false

(
  cd "$project/desktop"
  npm ci --no-audit --no-fund
  node node_modules/electron/install.js
  npm run package:mac -- "--$electron_arch" --config.electronDist="$project/desktop/node_modules/electron/dist"
)

app="$(find "$release_dir" -maxdepth 2 -type d -name 'XMU SportMate.app' -print -quit)"
[[ -n "$app" ]]
backend="$app/Contents/Resources/backend/SportMateBackend"
[[ -x "$backend" ]]
"$backend" --check-ocr
file "$backend" "$app/Contents/MacOS/XMU SportMate"
codesign --verify --deep --strict "$app"
dmg="$(find "$release_dir" -maxdepth 1 -type f -name "*.dmg" -print -quit)"
[[ -n "$dmg" ]]
hdiutil verify "$dmg"
(
  cd "$release_dir"
  shasum -a 256 "$(basename "$dmg")" > "SHA256SUMS-macOS-$electron_arch.txt"
)
