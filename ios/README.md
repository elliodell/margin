# Margin for iPhone

A native reader and player for the same Margin library: background playback,
lock-screen controls, offline downloads, and highlights that sync when you are
back online.

## Build and run

1. Open `ios/Margin.xcodeproj` in Xcode and choose the `Margin` scheme.
2. To try it, run it on an iOS 17+ simulator. It connects to Margin running on
   the same Mac.
3. To use it on your phone, pick your own team under Signing & Capabilities,
   run it on the phone, and enter your Margin address in the app's Settings.
   That is the `https://…ts.net` address from `configure_phone.py`; see
   [Use it on your phone](../README.md#use-it-on-your-phone).

## Good to know

- Double-tap text to listen from that passage; hold to select text.
- In highlight mode, the headphone Pause button saves a highlight. Use the
  app's own Pause control to pause.
- Highlights waiting to sync are stored per server address. Let them sync
  before you change the address or delete the app.

## Test

```sh
swift test --package-path ios
```

This covers the app's core logic. Playback, AirPods and lock-screen behaviour
need a real device.
