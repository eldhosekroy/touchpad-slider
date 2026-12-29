#!/bin/sh
# Builds and tests the Mac app. Needs a Mac with Xcode's command line tools (xcode-select --install).
# Result: Mac/build/TouchpadSlider-Mac.zip, for both Apple and Intel processors.
set -eu
cd "$(dirname "$0")"
VERSION=${VERSION:-1.2.0}
rm -rf build
mkdir -p build/logo.iconset
APP=build/TouchpadSlider.app
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"

swiftc -swift-version 5 -parse-as-library -D TESTS TouchpadSlider.swift Tests.swift -o build/tests
build/tests build

for cpu in arm64 x86_64; do
    swiftc -swift-version 5 -parse-as-library -O -target $cpu-apple-macos13.0 TouchpadSlider.swift -o build/$cpu
done
lipo -create build/arm64 build/x86_64 -output "$APP/Contents/MacOS/TouchpadSlider"

for size in 16 32 128 256; do
    sips -z $size $size ../Logo/logo.png --out build/logo.iconset/icon_${size}x$size.png >/dev/null
    sips -z $((size * 2)) $((size * 2)) ../Logo/logo.png --out build/logo.iconset/icon_${size}x$size@2x.png >/dev/null
done
iconutil -c icns build/logo.iconset -o "$APP/Contents/Resources/logo.icns"

cat > "$APP/Contents/Info.plist" <<END
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleName</key><string>Touchpad Slider</string>
<key>CFBundleDisplayName</key><string>Touchpad Slider</string>
<key>CFBundleIdentifier</key><string>io.github.eldhosekroy.touchpad-slider</string>
<key>CFBundleExecutable</key><string>TouchpadSlider</string>
<key>CFBundleIconFile</key><string>logo</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleShortVersionString</key><string>$VERSION</string>
<key>CFBundleVersion</key><string>$VERSION</string>
<key>LSMinimumSystemVersion</key><string>13.0</string>
<key>LSUIElement</key><true/>
<key>NSHighResolutionCapable</key><true/>
</dict></plist>
END
plutil -lint "$APP/Contents/Info.plist"
codesign --force --sign - "$APP"        # "ad hoc": enough to run, but not an Apple-approved developer signature
codesign --verify --strict "$APP"
ditto -c -k --keepParent "$APP" build/TouchpadSlider-Mac.zip
echo "Built Mac/build/TouchpadSlider-Mac.zip"
