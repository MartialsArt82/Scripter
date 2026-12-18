#!/usr/bin/env bash
set -euo pipefail

root=$(cd "$(dirname "$0")/.." && pwd)
cd "$root"
output=$(realpath -m "${1:?Ausgabeordner fehlt}")
mode=${2:-}
if [[ -n "$mode" && "$mode" != --rpm-only ]]; then
  echo "Unbekannter Build-Modus: $mode" >&2
  exit 2
fi
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
runtime="${SCRIPTER_RUNTIME_DIR:-$scratch/runtime}"
mkdir -p "$runtime" "$output"

fetch() {
  local filename=$1 checksum=$2 url=$3
  local destination="$runtime/$filename"
  if [[ ! -f "$destination" ]]; then
    curl --fail --location --silent --show-error --retry 3 --output "$destination.part" "$url"
    mv -- "$destination.part" "$destination"
  fi
  echo "$checksum  $destination" | sha256sum --check
}

electron=https://github.com/electron/electron/releases/download/v45.8.2
pandoc=https://github.com/jgm/pandoc/releases/download/3.14
fetch linux-x64.zip fac4e412c83c71d4fe78c098aba46486db84e76e7511bce28dfe914ee2c737a3 "$electron/electron-v45.8.2-linux-x64.zip"
fetch linux-x64-pandoc.tar.gz c5f4720cdefb3f7bdc5d07202ef579feef0d1370773c873804dd8fdaa8c4f1b8 "$pandoc/pandoc-3.14-linux-amd64.tar.gz"
fetch pandoc-COPYING.md 3ebfbf9235b049d384cdba5a66a1a3434bb544391e720b76faa8e1b3ee61a4e5 https://raw.githubusercontent.com/jgm/pandoc/3.14/COPYING.md
if [[ "$mode" != --rpm-only ]]; then
  fetch win32-x64.zip 995589212d0daceb6e37e828dcc565765c343aba9bf2b7acbc4f912c8b1be3b3 "$electron/electron-v45.8.2-win32-x64.zip"
  fetch win32-x64-pandoc.zip 0144b96e8c7b023fd382ec5ef5bdc475e873f1019d6fa72502492df2c9a94a3b "$pandoc/pandoc-3.14-windows-x86_64.zip"
fi

ELECTRON_SKIP_BINARY_DOWNLOAD=1 npm ci
node --check main.cjs
node --check app.js
npm run pack -- "$scratch/build"

if [[ "$mode" == --rpm-only ]]; then
  python3 tools/package.py linux-x64 "$scratch/build" "$runtime" "$scratch"
  bash tools/release-rpm.sh "$scratch" "${SCRIPTER_RPM_RELEASE:-1}"
  rpmfiles=("$scratch/"*.rpm)
  cp "${rpmfiles[@]}" "$output/"
  (
    cd "$output"
    sha256sum "${rpmfiles[0]##*/}" > SHA256SUMS.txt
  )
  exit 0
fi

pids=()
for target in linux-x64 win32-x64; do
  python3 tools/package.py "$target" "$scratch/build" "$runtime" "$output" &
  pids+=("$!")
done
failed=0
for pid in "${pids[@]}"; do
  wait "$pid" || failed=1
done
if ((failed)); then
  exit 1
fi

bash tools/release-rpm.sh "$output"
bash tools/release-deb.sh "$output"
bash tools/release-android.sh "$output"

version=$(node -p "require('./package.json').version")
test -s "$output/Scripter-$version-macOS-Apple-Silicon.zip"
test -s "$output/Scripter-$version-macOS-Intel.zip"
git archive --format=zip --prefix="Scripter-$version-Quellcode/" --output="$output/Scripter-$version-Quellcode.zip" HEAD
cp STARTEN.txt "$output/"
(
  cd "$output"
  for archive in "Scripter-$version-"*.zip; do
    unzip -tq "$archive"
  done
  tar -tzf "Scripter-$version-Fedora-Nobara-x64.tar.gz" > /dev/null
  sha256sum "Scripter-$version-"*.zip "Scripter-$version-Fedora-Nobara-x64.tar.gz" "scripter-$version-1.x86_64.rpm" "scripter_${version}_amd64.deb" "Scripter-$version-Android.apk" STARTEN.txt > SHA256SUMS.txt
)
