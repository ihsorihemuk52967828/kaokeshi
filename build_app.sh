#!/bin/bash
# かお消し.app（単体で動く形）を作ります。katabami（macOS）で実行します。
# 必要なもの: deface 入りの仮想環境（既定 ~/venvs/deface）、Xcode Command Line Tools
# 形: Swiftの窓（app/main.swift）が、Pythonの本体（core/kaokeshi-core）を
#     裏で起動し、画面をアプリケーションの窓に表示します。
set -euo pipefail
cd "$(dirname "$0")"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
PY="${KAOKESHI_PYTHON:-$HOME/venvs/deface/bin/python}"
VERSION="$(grep -m1 '^VERSION' face_blur_app.py | sed 's/.*"\([0-9.]*\)".*/\1/')"
echo "かお消し v$VERSION を作ります"

rm -rf build dist
"$PY" -m PyInstaller --noconfirm --onedir --name "kaokeshi-core" \
  --collect-data deface \
  --collect-binaries imageio_ffmpeg \
  --hidden-import face_review \
  --hidden-import rotate_deface_v2 \
  face_blur_app.py

APP="dist/かお消し.app"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources/ja.lproj"
cp -a dist/kaokeshi-core "$APP/Contents/Resources/core"
cp ja.lproj/InfoPlist.strings ja.lproj/Localizable.strings \
  "$APP/Contents/Resources/ja.lproj/"
cp icon/AppIcon.icns "$APP/Contents/Resources/AppIcon.icns"
swiftc -O -o "$APP/Contents/MacOS/かお消し" app/main.swift -framework Cocoa -framework WebKit
swiftc -O -o "$APP/Contents/MacOS/choose-path" choose_path.swift -framework Cocoa

cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>CFBundleName</key><string>かお消し</string>
	<key>CFBundleDisplayName</key><string>かお消し</string>
	<key>CFBundleExecutable</key><string>かお消し</string>
	<key>CFBundleIdentifier</key><string>net.kumecchi.face-blur-review</string>
	<key>CFBundleShortVersionString</key><string>$VERSION</string>
	<key>CFBundleVersion</key><string>$VERSION</string>
	<key>CFBundlePackageType</key><string>APPL</string>
	<key>CFBundleIconFile</key><string>AppIcon</string>
	<key>CFBundleDevelopmentRegion</key><string>ja</string>
	<key>CFBundleLocalizations</key><array><string>ja</string></array>
	<key>LSMinimumSystemVersion</key><string>11.0</string>
	<key>NSHighResolutionCapable</key><true/>
</dict>
</plist>
PLIST

codesign --force --deep --sign - "$APP"
codesign --verify --deep --strict "$APP"
echo "完成しました: $PWD/$APP"
du -sh "$APP"
