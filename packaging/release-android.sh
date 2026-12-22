#!/usr/bin/env bash
# Builds the Android app with a release version (yyyy.mm.dd.hhmm) and publishes it to Alfred's hub,
# where installed phone apps find it (android/.../Updates.java).
#   packaging/release-android.sh
# Signed with this computer's ~/.android/debug.keystore, like every Alfred phone app so far: Android only
# installs an update signed with the same key, so keep that file (back it up). Losing it means
# everyone reinstalls the app by hand.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export ALFRED_VERSION="$(date +%Y.%m.%d.%H%M)"
export JAVA_HOME="${JAVA_HOME:-$(ls -d "$HOME"/.local/jdk/jdk-21* | head -1)}"
echo "Building the Android app $ALFRED_VERSION…"
(cd "$ROOT/android" && ./gradlew --offline -q assembleDebug)
mkdir -p "$ROOT/dist"
APK="$ROOT/dist/alfred_$ALFRED_VERSION.apk"
cp "$ROOT/android/app/build/outputs/apk/debug/app-debug.apk" "$APK"
"$ROOT/packaging/publish-hub.sh" android "$APK" "$ALFRED_VERSION"
