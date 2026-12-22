# Touchpad Slider: volume, brightness and video control for Windows and Linux

Control volume, brightness and video playback by sliding a finger along the edge of your laptop touchpad (trackpad). Small, free and open source.

| System | Get it | Status |
|---|---|---|
| **Windows 10 and 11** | [**⬇ Download TouchpadSlider.exe**](https://github.com/eldhosekroy/touchpad-slider/raw/main/TouchpadSlider.exe) | Working, tested on one laptop |
| **Linux** | [Install with two commands](#linux) | Early test version, not yet tried on a real laptop |

<img src="Promo_Video/Cover_Image.png" alt="Touchpad Slider: give your touchpad 3 sliders" width="300">

## What it does

| Edge | Slide | What it controls |
|---|---|---|
| **Right** | Up or down | Volume |
| **Left** | Up or down | Screen brightness |
| **Bottom** | Left or right | Back or forward in the playing video or audio |

- Volume and brightness follow your finger in 1% steps.
- The pointer stays where it was while you slide.
- Two-finger scrolling and other touchpad gestures keep working.
- Video skipping works while the player is in the background.
- It doesn't go online or record anything.

## Windows

### Install

1. Download [`TouchpadSlider.exe`](https://github.com/eldhosekroy/touchpad-slider/raw/main/TouchpadSlider.exe) (under 40 KB, no installer).
2. Move it to a folder where you will keep it, then double-click it. An "i" icon appears near the clock.
3. Put one finger on the far right edge of the touchpad and slide up or down. The normal Windows volume pop-up shows the level.

Prefer a zip? Get `TouchpadSlider.zip` from [Releases](../../releases/latest).

Windows may warn that the app is from an unknown publisher, because it isn't signed. You can read all the code in [`TouchpadSlider.cs`](TouchpadSlider.cs) and build it yourself.

**Start with Windows:** press Windows + R, type `shell:startup`, press Enter, and put a shortcut to `TouchpadSlider.exe` in the folder that opens.

**Remove:** right-click the "i" icon, choose **Exit**, and delete the file and any startup shortcut you made.

### What you need

- 64-bit Windows 11, or Windows 10 version 1809 or later
- A Precision touchpad (see **Settings > Bluetooth & devices > Touchpad**)

### Known limits

- Tested on one laptop so far (Dell Pro 14, Windows 11).
- The Windows volume and brightness pop-ups are opened in a way Microsoft doesn't document, so an update could change that. The app then shows its own.

## Linux

> **Early test version.** It has passed tests with a simulated touchpad, but nobody has confirmed it on a real Linux laptop yet. If you try it, please [say how it went](../../issues).

### Install

Run these as your normal user, without `sudo`:

```sh
curl -LO https://github.com/eldhosekroy/touchpad-slider/raw/main/Linux/touchpad-slider.py
python3 touchpad-slider.py --install
```

It asks for your password once, to add a rule that lets your user read the touchpad (not the keyboard). It then starts, and starts again at every login. You can read all the code in [`touchpad-slider.py`](Linux/touchpad-slider.py) first.

### Commands

| Command | What it does |
|---|---|
| `~/.local/bin/touchpad-slider --check` | Shows what was found on your laptop, and changes nothing |
| `~/.local/bin/touchpad-slider --stop` | Stops it until the next login |
| `~/.local/bin/touchpad-slider --uninstall` | Removes it |

### What you need

- A multi-touch touchpad
- Python 3.8 or later, and systemd
- PipeWire, PulseAudio or ALSA for sound

Most desktop Linux systems already have the software. The app is written for both Wayland and X11.

### Known limits

- KDE Plasma and Cinnamon show their own volume and brightness pop-ups. GNOME doesn't let other apps open its pop-up, so there, and on other desktops, you get a small notification.
- There is no tray icon. Use the commands above.

## Limits on both systems

- Brightness works on the built-in screen only, not on external monitors.
- Skipping works in players that let the system change their position. Some, such as live streams, don't.

## Something not working?

Open an [issue](../../issues) with your laptop model, your system version, and which edge doesn't work. On Linux, add what `--check` printed.

## For developers

**Windows:** no extra tools are needed, because Windows includes the compiler. The build commands are at the top of [`TouchpadSlider.cs`](TouchpadSlider.cs). Run `TouchpadSlider.exe --check` to test it. The check changes your brightness by 1% for a moment, then puts it back.

**Linux:** there is nothing to build. Run `python3 Linux/test_touchpad_slider.py` to test the logic. It needs no touchpad and changes nothing.

## License

[MIT](LICENSE)
