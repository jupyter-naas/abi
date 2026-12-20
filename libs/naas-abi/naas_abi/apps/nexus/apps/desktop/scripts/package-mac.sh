#!/bin/bash
set -euo pipefail

if [[ "$(uname -s)" != Darwin || "$(uname -m)" != arm64 ]]; then
  echo "Build this disk image on an Apple Silicon Mac." >&2
  exit 1
fi

desktop="$(cd "$(dirname "$0")/.." && pwd)"
target="${1:?Pass the absolute output path for the .dmg}"
if [[ "$target" != /* || "$target" != *.dmg || -e "$target" ]]; then
  echo "Use a new absolute path ending in .dmg." >&2
  exit 1
fi

electron="$desktop/node_modules/electron/dist/Electron.app"
stage="$(mktemp -d)"
trap 'rm -rf "$stage"' EXIT
contents="$stage/ABI Desktop.app/Contents"
ditto "$electron" "$stage/ABI Desktop.app"
mkdir -p "$contents/Resources/app"
ditto "$desktop/src" "$contents/Resources/app/src"
cp "$desktop/package.json" "$contents/Resources/app/package.json"
cp "$(git -C "$desktop" rev-parse --show-toplevel)/LICENSE" "$contents/Resources/app/LICENSE"
node - "$contents/Resources/app/package.json" <<'JS'
const fs = require('node:fs');
const filename = process.argv[2];
const manifest = JSON.parse(fs.readFileSync(filename, 'utf8'));
if (process.env.ABI_DESKTOP_NEXUS_URL) {
  manifest.defaultNexusUrl = new URL(process.env.ABI_DESKTOP_NEXUS_URL).href;
}
fs.writeFileSync(filename, JSON.stringify(manifest, null, 2));
JS
plist="$contents/Info.plist"
version="$(node -p 'require(process.argv[1]).version' "$desktop/package.json")"
/usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString $version" "$plist"
/usr/libexec/PlistBuddy -c "Set :CFBundleVersion $version" "$plist"
/usr/libexec/PlistBuddy -c 'Set :CFBundleIdentifier ai.naas.abi-desktop' "$plist"
/usr/libexec/PlistBuddy -c 'Set :CFBundleName ABI Desktop' "$plist"
/usr/libexec/PlistBuddy -c 'Set :CFBundleDisplayName ABI Desktop' "$plist"
icon_source="$desktop/../api/public/logos/abi-logo-rounded.png"
iconset="$stage/ABI.iconset"
mkdir "$iconset"
for size in 16 32 128 256 512; do
  retina="$((size * 2))"
  sips -z "$size" "$size" "$icon_source" --out "$iconset/icon_${size}x${size}.png" >/dev/null
  sips -z "$retina" "$retina" "$icon_source" --out "$iconset/icon_${size}x${size}@2x.png" >/dev/null
done
iconutil -c icns "$iconset" -o "$contents/Resources/ABI.icns"
/usr/libexec/PlistBuddy -c 'Set :CFBundleIconFile ABI.icns' "$plist"
rm -r "$iconset"
ln -s /Applications "$stage/Applications"
codesign --force --deep --sign - "$stage/ABI Desktop.app"
codesign --verify --deep --strict "$stage/ABI Desktop.app"
hdiutil create -quiet -volname 'ABI Desktop' -srcfolder "$stage" -format UDZO "$target"
hdiutil verify "$target"
