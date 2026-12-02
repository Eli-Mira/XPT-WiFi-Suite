#!/usr/bin/env bash
# Buildozer APK build for XPT Wi-Fi Suite (runs inside WSL Debian)
set -u
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# python-for-android rejects storage dirs with spaces; build from a
# space-free mirror that is refreshed from this repo on every run.
BUILD_DIR="$HOME/xpt"
mkdir -p "$BUILD_DIR"
cp "$REPO_ROOT/main.py" "$REPO_ROOT/xpt_wifi_suite.py" \
   "$REPO_ROOT/buildozer.spec" "$BUILD_DIR"/
rm -rf "$BUILD_DIR/android_src"
if [ -d "$REPO_ROOT/android_src" ]; then
  cp -r "$REPO_ROOT/android_src" "$BUILD_DIR/"
fi
cd "$BUILD_DIR"
source ~/.xptbuildenv/bin/activate

# Workaround upstream p4a + Python 3.14 multi-arch venv overwrite bug (pip 25.3 vs 26.3)
P4A_BUILD_PY="$BUILD_DIR/.buildozer/android/platform/python-for-android/pythonforandroid/build.py"
if [ -f "$P4A_BUILD_PY" ]; then
  sed -i "s/shprint(host_python, '-m', 'venv', 'venv')/shprint(host_python, '-m', 'venv', '--clear', 'venv')/" "$P4A_BUILD_PY"
fi

( yes | buildozer -v android debug > build.log 2>&1 ) &
BPID=$!

for i in $(seq 1 60); do
  sleep 30
  if ! kill -0 "$BPID" 2>/dev/null; then
    echo "=== buildozer exited at minute $((i/2))"
    break
  fi
  RSS=$(ps -o rss= -p "$BPID" 2>/dev/null || echo 0)
  LAST=$(tail -1 build.log | sed $'s/\x1b\[[0-9;]*m//g' | cut -c1-90)
  echo "t+$((i*30))s rss=${RSS}KB last: ${LAST}"
done

wait "$BPID"
BUILD_RC=$?
echo "buildozer exit code: $BUILD_RC"
mkdir -p "$REPO_ROOT/bin"
if ls "$BUILD_DIR"/bin/*.apk >/dev/null 2>&1; then
  cp -f "$BUILD_DIR"/bin/*.apk "$REPO_ROOT/bin/"
fi
ls -la "$REPO_ROOT/bin/" 2>/dev/null
exit "$BUILD_RC"
