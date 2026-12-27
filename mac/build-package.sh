#!/usr/bin/env bash
# 构建并打包 macOS 客户端：FamilyLedgerMac.app + .zip + .dmg
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
VERSION="2.0.0"
APP_NAME="FamilyLedgerMac"
APP="$ROOT/dist/$APP_NAME.app"
ARTIFACT_PREFIX="$ROOT/dist/${APP_NAME}-${VERSION}-macOS"

echo "==> 构建 release"
cd "$ROOT/FamilyLedgerMac"
swift build -c release
BIN_DIR="$(swift build -c release --show-bin-path)"
BIN="$BIN_DIR/$APP_NAME"
test -x "$BIN"

echo "==> 组装 $APP"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$BIN" "$APP/Contents/MacOS/$APP_NAME"
cp "$ROOT/packaging/Info.plist" "$APP/Contents/Info.plist"
cp "$ROOT/packaging/AppIcon.icns" "$APP/Contents/Resources/AppIcon.icns"
cp -R "$ROOT/packaging/zh-Hans.lproj" "$APP/Contents/Resources/"
chmod +x "$APP/Contents/MacOS/$APP_NAME"

echo "==> 清理扩展属性并 ad-hoc 签名"
xattr -cr "$APP"
codesign --force --deep --sign - "$APP"
xattr -cr "$APP"
codesign --verify --deep --strict --verbose=2 "$APP"

echo "==> 生成 zip"
rm -f "$ARTIFACT_PREFIX.zip"
xattr -cr "$APP"
ditto -c -k --norsrc --noextattr --noqtn --keepParent "$APP" "$ARTIFACT_PREFIX.zip"

echo "==> 生成 dmg"
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT
ditto --norsrc --noextattr --noqtn "$APP" "$STAGE/$APP_NAME.app"
xattr -cr "$STAGE/$APP_NAME.app"
ln -s /Applications "$STAGE/Applications"
rm -f "$ARTIFACT_PREFIX.dmg"
hdiutil create -volname "家庭账本" -srcfolder "$STAGE" -ov -format UDZO "$ARTIFACT_PREFIX.dmg" >/dev/null
xattr -cr "$APP"

echo "==> 完成"
ls -lh "$APP" "$ARTIFACT_PREFIX.zip" "$ARTIFACT_PREFIX.dmg"
shasum -a 256 "$ARTIFACT_PREFIX.zip" "$ARTIFACT_PREFIX.dmg" | tee "$ARTIFACT_PREFIX.sha256"
