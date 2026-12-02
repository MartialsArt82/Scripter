#!/usr/bin/env bash
set -euo pipefail

root=$(cd "$(dirname "$0")/.." && pwd)
cd "$root"
mkdir -p "${1:?Ausgabeordner fehlt}"
output=$(cd "$1" && pwd)
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
runtime="$scratch/runtime"
mkdir -p "$runtime"

fetch() {
  local filename=$1 checksum=$2 url=$3
  curl --fail --location --silent --show-error --retry 3 "$url" --output "$runtime/$filename"
  echo "$checksum  $runtime/$filename" | shasum -a 256 --check
}

electron=https://github.com/electron/electron/releases/download/v40.10.6
pandoc=https://github.com/jgm/pandoc/releases/download/3.14
fetch darwin-arm64.zip 24e3b1a13ff7243f6b9036ebb743b6f62b19e4a925242d27eaa2be90de90a691 "$electron/electron-v40.10.6-darwin-arm64.zip"
fetch darwin-x64.zip f5f0ea7d8392645241c584646ffa94ccf0646919ba254cafbb747690acc32ad5 "$electron/electron-v40.10.6-darwin-x64.zip"
fetch darwin-arm64-pandoc.zip 58d6593884fec9d4424b641b92503c316d9c36decb2891ff8d73ae74dd3b6304 "$pandoc/pandoc-3.14-arm64-macOS.zip"
fetch darwin-x64-pandoc.zip 891708579061e7b1c1a6ce0df30ebb3cb2b6d0ca045ed3c8554ab830c1e0c270 "$pandoc/pandoc-3.14-x86_64-macOS.zip"
fetch pandoc-COPYING.md 3ebfbf9235b049d384cdba5a66a1a3434bb544391e720b76faa8e1b3ee61a4e5 https://raw.githubusercontent.com/jgm/pandoc/3.14/COPYING.md

ELECTRON_SKIP_BINARY_DOWNLOAD=1 npm ci
npm run pack -- "$scratch/build"
python3 tools/package.py darwin-arm64 "$scratch/build" "$runtime" "$output"
python3 tools/package.py darwin-x64 "$scratch/build" "$runtime" "$output"

version=$(node -p "require('./package.json').version")
for label in Apple-Silicon Intel; do
  ditto -x -k "$output/Scripter-$version-macOS-$label.zip" "$scratch/verify-$label"
  bundle="$scratch/verify-$label/Scripter.app"
  codesign --verify --deep --strict --verbose=2 "$bundle"
  if [[ "$label" == Apple-Silicon && "$(uname -m)" == arm64 ]]; then
    profile="$scratch/smoke-profile"
    mkdir "$profile"
    ROMAN_TEST_DIR="$profile" "$bundle/Contents/MacOS/Electron" > "$scratch/launch.log" 2>&1 &
    pid=$!
    for attempt in $(seq 1 12); do
      if [[ -s "$profile/Beispielprojekt/roman.json" ]] || ! kill -0 "$pid" 2>/dev/null; then break; fi
      sleep 2
    done
    cat "$scratch/launch.log"
    if ! kill -0 "$pid" 2>/dev/null; then exit 1; fi
    kill "$pid" 2>/dev/null || true
    wait "$pid" 2>/dev/null || true
    test -s "$profile/Beispielprojekt/roman.json"
  fi
done
