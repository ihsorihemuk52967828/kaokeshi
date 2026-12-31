#!/bin/bash
# 配布用 dmg を作ります。先に build_app.sh で dist/かお消し.app を作ってください。
set -euo pipefail
cd "$(dirname "$0")"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
VERSION="$(grep -m1 '^VERSION' face_blur_app.py | sed 's/.*"\([0-9.]*\)".*/\1/')"
DMG="kaokeshi-$VERSION.dmg"
rm -f "$DMG"
create-dmg --volname "かお消し" --window-pos 200 120 --window-size 600 400 \
  --icon-size 100 --icon "かお消し.app" 150 190 \
  --hide-extension "かお消し.app" --app-drop-link 450 190 \
  "$DMG" "dist/かお消し.app"
ls -l "$DMG"
shasum -a 256 "$DMG"
