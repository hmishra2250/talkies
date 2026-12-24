#!/bin/bash
# Draws the Mac window's own sidebar to PNG files, light and dark, at two sizes of text.
#
#   scripts/window-shots.sh OUT_FOLDER
#
# No window is made and nothing shows on the screen. The page beside it is drawn in a browser.
set -euo pipefail
cd "$(dirname "$0")/.."
out=${1:?where to put the pictures}
mkdir -p "$out"
out=$(cd "$out" && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
sed 's/^@main$//' src/talkies/native/window.swift > "$work/window.swift"
cat > "$work/draw.swift" <<'SWIFT'
import AppKit
import CoreText
import SwiftUI

@main
struct Draw {
    @MainActor static func main() throws {
        let (out, fonts) = (CommandLine.arguments[1], CommandLine.arguments[2])
        let face = URL(fileURLWithPath: fonts).appendingPathComponent("AtkinsonHyperlegibleNext.ttf")
        CTFontManagerRegisterFontsForURL(face as CFURL, .process, nil)
        for dark in [false, true] {
            for size in [1.0, 1.5] {
                let bridge = Bridge()
                bridge.page = "history"
                bridge.counts = ["history": "1"]
                bridge.status = dark
                    ? Status(state: "recording", title: "Recording", detail: "Weekly planning, 12:40")
                    : Status(state: "ready", title: "Ready")
                let view = Sidebar()
                    .environmentObject(bridge)
                    .environment(\.textSize, size)
                    .frame(width: TextSize.sidebar(size), height: 720)
                    .background(dynamic(0xE5EFEC, 0x1A2B2B))
                    .environment(\.colorScheme, dark ? .dark : .light)
                NSAppearance(named: dark ? .darkAqua : .aqua)!.performAsCurrentDrawingAppearance {
                    let renderer = ImageRenderer(content: view)
                    renderer.scale = 2
                    guard let image = renderer.cgImage else { return print("Nothing was drawn") }
                    let name = "\(out)/sidebar-\(dark ? "dark" : "light")-\(size).png"
                    let png = NSBitmapImageRep(cgImage: image).representation(using: .png, properties: [:])
                    try? png?.write(to: URL(fileURLWithPath: name))
                    print(name)
                }
            }
        }
    }
}
SWIFT
xcrun swiftc -parse-as-library -o "$work/draw" "$work/window.swift" "$work/draw.swift"
"$work/draw" "$out" src/talkies/web/fonts
