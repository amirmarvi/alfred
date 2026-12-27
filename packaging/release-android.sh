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
(cd "$ROOT/android" && ./gradlew --offline -q assembleStandardDebug assembleSamsungDebug)
mkdir -p "$ROOT/dist"
OUT="$ROOT/android/app/build/outputs/apk"
# The standard app (app.alfredo) and the Samsung Now Bar build (com.locnall.KimGiSa), each on its own track.
APK="$ROOT/dist/alfred_$ALFRED_VERSION.apk"
cp "$OUT/standard/debug/app-standard-debug.apk" "$APK"
"$ROOT/packaging/publish-hub.sh" android "$APK" "$ALFRED_VERSION"
SAPK="$ROOT/dist/alfred_${ALFRED_VERSION}_samsung.apk"
cp "$OUT/samsung/debug/app-samsung-debug.apk" "$SAPK"
"$ROOT/packaging/publish-hub.sh" android-samsung "$SAPK" "$ALFRED_VERSION"
