#!/bin/bash
# かお消し.app（単体で動く形）を作ります。katabami（macOS）で実行します。
# 必要なもの: deface 入りの仮想環境（既定 ~/venvs/deface）、Xcode Command Line Tools
set -euo pipefail
cd "$(dirname "$0")"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
PY="${KAOKESHI_PYTHON:-$HOME/venvs/deface/bin/python}"
VERSION="$(grep -m1 '^VERSION' face_blur_app.py | sed 's/.*"\([0-9.]*\)".*/\1/')"
echo "かお消し v$VERSION を作ります"

rm -rf build dist
"$PY" -m PyInstaller --noconfirm --windowed --name "かお消し" \
  --icon icon/AppIcon.icns \
  --osx-bundle-identifier net.kumecchi.face-blur-review \
  --collect-data deface \
  --collect-binaries imageio_ffmpeg \
  --hidden-import face_review \
  --hidden-import rotate_deface_v2 \
  face_blur_app.py

APP="dist/かお消し.app"
mkdir -p "$APP/Contents/Resources/ja.lproj"
cp ja.lproj/InfoPlist.strings ja.lproj/Localizable.strings \
  "$APP/Contents/Resources/ja.lproj/"
swiftc -O -o "$APP/Contents/MacOS/choose-path" choose_path.swift -framework Cocoa

PLIST="$APP/Contents/Info.plist"
/usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString $VERSION" "$PLIST" 2>/dev/null \
  || /usr/libexec/PlistBuddy -c "Add :CFBundleShortVersionString string $VERSION" "$PLIST"
/usr/libexec/PlistBuddy -c "Set :CFBundleVersion $VERSION" "$PLIST" 2>/dev/null \
  || /usr/libexec/PlistBuddy -c "Add :CFBundleVersion string $VERSION" "$PLIST"
/usr/libexec/PlistBuddy -c "Add :CFBundleDevelopmentRegion string ja" "$PLIST" 2>/dev/null || true
/usr/libexec/PlistBuddy -c "Add :CFBundleLocalizations array" "$PLIST" 2>/dev/null || true
/usr/libexec/PlistBuddy -c "Add :CFBundleLocalizations:0 string ja" "$PLIST" 2>/dev/null || true
/usr/libexec/PlistBuddy -c "Add :CFBundleDisplayName string かお消し" "$PLIST" 2>/dev/null || true

codesign --force --deep --sign - "$APP"
codesign --verify --deep --strict "$APP"
echo "完成しました: $PWD/$APP"
du -sh "$APP"
