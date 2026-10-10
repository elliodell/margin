# Margin for iPhone

The SwiftUI library and UIKit reader use AVQueuePlayer narration, native
background downloads, continuous text, and durable offline highlights. The
website and native app share the same Margin service.

## Build and run

Run these commands from the repository root on macOS with Xcode installed:

```sh
swift scripts/create_app_icon.swift \
  ios/Margin/Assets.xcassets/AppIcon.appiconset/AppIcon.png
open ios/Margin.xcodeproj
```

The icon is generated from the included geometric drawing source. The PNG is
ignored and is not part of the repository. If you need to recreate the Xcode
project, `python3 ios/generate_project.py` writes it deterministically; it also
rewrites `Info.plist`, so preserve intentional local project changes first.

Choose the `Margin` scheme and an iOS 17+ simulator. For a new, separate physical
device development installation, select your own signing team and a suitable
bundle identifier in Signing & Capabilities. When updating an existing
installation, preserve its bundle identifier and signing team, back up its data,
and install over it without deleting the app. The checked-in development team is
blank. No certificate, account identity, device identifier, or provisioning
profile is included.

The default server is `http://127.0.0.1:19483`, useful for the simulator. For a
physical phone, enter your own private HTTPS address in Settings, or set
`MARGIN_SERVER_URL` in the scheme's Run environment. Configure Tailscale on the
server and phone for private access. Stream, import, download, and sync while
connected; fully downloaded books can play offline.

## Behavior and data

Returning to the library preserves playback. Double-tap text to listen from a
passage; hold to select text. The skip controls move 15 seconds within the active
section. The speed button opens a dial from 0.5× to 3× in 0.1× steps. In highlight mode, remote Pause captures surrounding text; use the app's
Pause control to pause, or disable highlight mode for ordinary remote controls.

The reader uses normalized text, SMIL-derived timing, and compressed audio from
completed EPUB 3 publications. Pending highlights and listening positions survive
restarts and sync through durable operation IDs. Keep pending captures before
removing the app or changing the server address: each server URL has its own
local storage namespace under the app's Application Support directory.

## Validate

```sh
swift test --package-path ios
xcodebuild -project ios/Margin.xcodeproj -scheme Margin \
  -configuration Debug -destination 'generic/platform=iOS Simulator' \
  -derivedDataPath /tmp/margin-simulator-build CODE_SIGNING_ALLOWED=NO build
```

Generate the icon before the full build. Core tests cover Unicode text offsets,
highlight ranges, import limits, remaining time and durable operation IDs. Full
builds and physical playback/signing checks are separate validation steps.
Isolated preview fixtures use port 19484; never run mutating checks against a
library containing important data.
