# Touchpad Slider: volume, brightness and video control for Windows

Control volume, brightness and video playback by sliding a finger along the edge of your laptop touchpad (trackpad). A small, lightweight app for Windows 10 and 11.

### [⬇ Download TouchpadSlider.exe](https://github.com/eldhosekroy/touchpad-slider/raw/main/TouchpadSlider.exe)

<img src="Promo_Video/Cover_Image.png" alt="Touchpad Slider: give your touchpad 3 sliders" width="300">

| Edge | Slide | What it does |
|---|---|---|
| **Right** | Up or down | Volume |
| **Left** | Up or down | Screen brightness |
| **Bottom** | Left or right | Back or forward in the playing video or audio |

- Volume and brightness follow your finger in 1% steps.
- The pointer stays where it was while you slide.
- Two-finger scrolling and other touchpad gestures keep working.
- Video skipping works while the player is in the background.
- Under 40 KB, with no installer. It doesn't go online or record anything.

## Download and use

1. Download [`TouchpadSlider.exe`](https://github.com/eldhosekroy/touchpad-slider/raw/main/TouchpadSlider.exe).
2. Move it to a folder where you will keep it, then double-click it. An "i" icon appears near the clock.

Prefer a zip? Get `TouchpadSlider.zip` from [Releases](../../releases/latest).

Windows may warn that the app is from an unknown publisher, because it isn't signed. You can read all the code in [`TouchpadSlider.cs`](TouchpadSlider.cs) and build it yourself.

**Start with Windows:** press Windows + R, type `shell:startup`, press Enter, and put a shortcut to `TouchpadSlider.exe` in the folder that opens.

**Remove:** right-click the "i" icon, choose **Exit**, and delete the file.

## What you need

- 64-bit Windows 11, or Windows 10 version 1809 or later
- A Precision touchpad (see **Settings > Bluetooth & devices > Touchpad**)

## How to control volume with your touchpad on Windows 11

Start Touchpad Slider, put one finger on the far right edge of the touchpad and slide up or down. The normal Windows volume pop-up shows the level.

## Known limits

- This is an early version, tested on one laptop so far (Dell Pro 14, Windows 11). Reports from other laptops are welcome in [Issues](../../issues).
- Brightness works on the built-in screen only, not on external monitors.
- Skipping works in players that let Windows change their position. Some, such as live streams, don't.
- The Windows volume and brightness pop-ups are opened in a way Microsoft doesn't document, so an update could change that. The app then shows its own.

## Build it yourself

No extra tools are needed, because Windows includes the compiler. The commands are at the top of [`TouchpadSlider.cs`](TouchpadSlider.cs). Run `TouchpadSlider.exe --check` to test it. The check changes your brightness by 1% for a moment, then puts it back.
