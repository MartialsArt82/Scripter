#!/usr/bin/env bash
set -euo pipefail

root=$(cd "$(dirname "$0")/.." && pwd)
cd "$root"
scratch=$(mktemp -d)
port=5580
serial="emulator-$port"
avd=scripter-phase3
apk="$scratch/scripter.apk"
sdk="${ANDROID_HOME:-${ANDROID_SDK_ROOT:?Android SDK is required}}"
export ANDROID_HOME="$sdk"
export ANDROID_AVD_HOME="$scratch/avd"
export PATH="$sdk/cmdline-tools/latest/bin:$sdk/platform-tools:$PATH"
system_image='system-images;android-35;google_apis;x86_64'
emu_pid=
cleanup() {
  local result=$?
  if ((result)) && [[ -f "$scratch/screen.xml" ]]; then tail -c 8500 "$scratch/screen.xml" >&2; fi
  if [[ -n "$emu_pid" ]]; then
    adb -s "$serial" emu kill >/dev/null 2>&1 || kill "$emu_pid" 2>/dev/null || true
    wait "$emu_pid" 2>/dev/null || true
  fi
  rm -rf -- "$scratch"
}
trap cleanup EXIT
mkdir -p "$ANDROID_AVD_HOME"

if ! command -v sdkmanager >/dev/null; then
  manager=$(find "$sdk/cmdline-tools" -type f -name sdkmanager -print | sort -V | tail -1)
  test -x "$manager"
  export PATH="$(dirname "$manager"):$PATH"
fi
sdkmanager 'platform-tools' 'emulator' 'platforms;android-35' 'build-tools;35.0.0' "$system_image"
bash tools/android-build.sh "$apk"
keytool -genkeypair -noprompt -keystore "$scratch/test.p12" -storetype PKCS12   -storepass fixture-only -keypass fixture-only -alias android-test -keyalg RSA -keysize 2048   -validity 2 -dname 'CN=Scripter emulator fixture'
"$sdk/build-tools/35.0.0/apksigner" sign --ks "$scratch/test.p12" --ks-pass pass:fixture-only "$apk"

[[ -c /dev/kvm ]]
if [[ ! -w /dev/kvm ]]; then sudo chgrp "$(id -gn)" /dev/kvm && sudo chmod g+rw /dev/kvm; fi
printf 'no\n' | avdmanager create avd -n "$avd" -k "$system_image" -d pixel_6
"$sdk/emulator/emulator" -avd "$avd" -port "$port" -no-window -no-snapshot   -no-audio -no-boot-anim -gpu swiftshader_indirect > "$scratch/boot.log" 2>&1 &
emu_pid=$!
if ! timeout 240 bash -c '
  until [[ $(adb -s "$1" shell getprop sys.boot_completed 2>/dev/null | tr -d "\r") == 1 ]]; do sleep 2; done
' wait "$serial"; then
  tail -80 "$scratch/boot.log"
  exit 1
fi

adb -s "$serial" shell input keyevent 82
adb -s "$serial" shell wm size 420x860
adb -s "$serial" shell wm density 160
for scale in window_animation_scale transition_animation_scale animator_duration_scale; do
  adb -s "$serial" shell settings put global "$scale" 0
done
adb -s "$serial" install "$apk"
adb -s "$serial" shell am start -W -n de.scripter.mobile/.MainActivity
adb -s "$serial" shell am force-stop com.google.android.apps.nexuslauncher

find_widget() {
  local text=$1 position label x y
  for attempt in $(seq 1 12); do
    adb -s "$serial" shell uiautomator dump /sdcard/scripter-test.xml >/dev/null 2>&1 || continue
    adb -s "$serial" exec-out cat /sdcard/scripter-test.xml > "$scratch/screen.xml"
    if position=$(python3 - "$scratch/screen.xml" "$text" <<'PY'
import re
import sys
import xml.etree.ElementTree as ET

try:
    elements = list(ET.parse(sys.argv[1]).iter("node"))
except ET.ParseError:
    raise SystemExit(1)
target = sys.argv[2]
if any(item.get("text") == "Pixel Launcher isn't responding" for item in elements):
    for item in elements:
        if item.get("resource-id") == "android:id/aerr_close":
            x1, y1, x2, y2 = map(int, re.findall(r"\d+", item.get("bounds", "")))
            print("launcher", (x1 + x2) // 2, (y1 + y2) // 2)
            raise SystemExit(0)
for item in elements:
    if any(target in (item.get(attr) or "") for attr in ("text", "content-desc")):
        x1, y1, x2, y2 = map(int, re.findall(r"\d+", item.get("bounds", "")))
        if x1 < x2 and y1 < y2:
            print((x1 + x2) // 2, (y1 + y2) // 2)
            break
else:
    raise SystemExit(1)
PY
    ); then
      if [[ $position != launcher\ * ]]; then
        printf '%s\n' "$position"
        return 0
      fi
      read -r label x y <<< "$position"
      adb -s "$serial" shell input tap "$x" "$y"
    fi
    sleep 1
  done
  echo "Android widget unavailable: $text" >&2
  return 1
}

tap_widget() {
  local position
  position=$(find_widget "$1")
  read -r x y <<< "$position"
  adb -s "$serial" shell input tap "$x" "$y"
}

tap_widget 'Navigation öffnen'
tap_widget 'Mein Roman'
tap_widget 'Online-Projekte'
find_widget 'Anmelden' >/dev/null
tap_widget 'Zur lokalen Schreibwerkstatt'
find_widget 'Navigation öffnen' >/dev/null
link='scripter://invite?server=https%3A%2F%2Fworkshop.example#invite=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx'
adb -s "$serial" shell am force-stop de.scripter.mobile
adb -s "$serial" shell "am start -W -a android.intent.action.VIEW -c android.intent.category.BROWSABLE -d '$link' -p de.scripter.mobile"
if ! find_widget 'Server bestätigen und Einladung öffnen' >/dev/null; then
  adb -s "$serial" logcat -d -s chromium AndroidRuntime | tail -65 >&2
  exit 1
fi
tap_widget 'Zur lokalen Schreibwerkstatt'
echo 'Android opened the invitation and required confirmation before changing the server.'
tap_widget 'Drucken'
timeout 35 bash -c '
  until adb -s "$1" shell dumpsys activity activities |
      grep -Eq "ResumedActivity:.*com[.]android[.]printspooler"; do
    sleep 1
  done
' wait "$serial"
adb -s "$serial" shell input keyevent 4
echo 'Android opened the system print dialog from the toolbar.'
echo 'Android emulator opened the online account screen through the native bridge and returned to the local project.'
