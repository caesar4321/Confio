#!/usr/bin/env bash
# Integration check for android/app/didit-guard.gradle: the release build's
# preReleaseBuild step (dependency resolution and the guard; nothing is
# assembled) must accept this app's Didit dependencies and refuse the full
# variant (NFC), and run in assembleRelease and bundleRelease. Runs Gradle four
# times (a couple of minutes); `yarn test` skips it unless
# DIDIT_GRADLE_GUARD=1 (diditServiceLaunch.test.ts).
#   bash scripts/check-didit-guard.sh
set -u
cd "$(dirname "$0")/../android" || exit 2
logs="$(mktemp -d)" || exit 2
trap 'rm -rf "$logs"' EXIT

# Without the .cxx cleanup preBuild hooks in, so this check never forces a
# native rebuild. Don't run it alongside a build: configuring Gradle rewrites
# .generated/appcheck-gradle-context (every build writes its own at the start).
if ! ./gradlew :app:preReleaseBuild -x :app:cleanVisionCameraCxx -q >"$logs/ok.log" 2>&1; then
  echo "FAIL: the release guard refused this app's own Didit dependencies:"; tail -20 "$logs/ok.log"; exit 1
fi

# The guarded task is part of what release builds actually run.
for task in assembleRelease bundleRelease; do
  if ! ./gradlew ":app:$task" --dry-run >"$logs/$task.log" 2>&1 || ! grep -q '^:app:preReleaseBuild ' "$logs/$task.log"; then
    echo "FAIL: :app:$task does not run :app:preReleaseBuild (the Didit guard)"; tail -20 "$logs/$task.log"; exit 1
  fi
done

if ./gradlew :app:preReleaseBuild -x :app:cleanVisionCameraCxx -PdiditSdkAndroidVariant=all -q >"$logs/bad.log" 2>&1; then
  echo "FAIL: the release guard let the full Didit variant through"; exit 1
fi
# The list must name the NFC module, or the variant never resolved and nothing was proved.
if ! grep -q "Didit: expected didit-sdk-core and didit-signals at one version, got \[.*didit-sdk-nfc:" "$logs/bad.log"; then
  echo "FAIL: the build failed, but not on the guard seeing the full Didit variant:"; tail -20 "$logs/bad.log"; exit 1
fi

echo "OK: the Didit release guard accepts core, runs in assembleRelease and bundleRelease, and refuses the full variant"
