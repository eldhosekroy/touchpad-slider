<img src="Logo/logo.png" alt="Touchpad Slider logo" width="120">

# Touchpad Slider: volume, brightness and video control for Windows, Mac and Linux

[![Total downloads](https://img.shields.io/github/downloads/eldhosekroy/touchpad-slider/total?label=downloads&color=FF5A36)](https://github.com/eldhosekroy/touchpad-slider/releases/latest)

Control volume, brightness and video playback by sliding a finger along the edge of your laptop touchpad (trackpad). Small, free and open source.

| System | Get it | Auto-start |
|---|---|---|
| **Windows 10 and 11** | [**⬇ Download TouchpadSlider.exe**](https://github.com/eldhosekroy/touchpad-slider/releases/latest/download/TouchpadSlider.exe) | [Turn on with two clicks](#start-automatically-with-windows) |
| **Mac**, macOS 13 or later | [**⬇ Download TouchpadSlider-Mac.zip**](https://github.com/eldhosekroy/touchpad-slider/releases/latest/download/TouchpadSlider-Mac.zip) | [Turn on with two clicks](#start-automatically-with-mac) |
| **Linux** | [Install with two commands](#linux) | Set up for you by the installer |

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
- **Starts by itself** when you turn on your laptop, once auto-start is set up.
- **Private:** it doesn't go online or record anything.

## Windows

### Install

1. Download [`TouchpadSlider.exe`](https://github.com/eldhosekroy/touchpad-slider/releases/latest/download/TouchpadSlider.exe) (under 100 KB, no installer).
2. Move it to a folder where you will keep it, then double-click it. Its icon, a small touchpad with yellow, orange and blue edges, appears near the clock.
3. Put one finger on the far right edge of the touchpad and slide up or down. The normal Windows volume pop-up shows the level.

Windows may warn that the app is from an unknown publisher, because it isn't signed. You can read all the code in [`TouchpadSlider.cs`](TouchpadSlider.cs) and build it yourself.

### Start automatically with Windows

Right-click the app's icon near the clock and choose **Start with Windows**. Now the app starts every time you sign in.

- To turn it off, choose **Start with Windows** again.
- If you move `TouchpadSlider.exe` to another folder, open it there and turn this on again.
- If you made a startup shortcut for an older version, delete it: press **Windows + R**, type `shell:startup` and press **Enter** to find it.

### Remove

Right-click the app's icon near the clock. If **Start with Windows** is ticked, choose it to turn it off. Then right-click again, choose **Exit**, and delete `TouchpadSlider.exe`.

### What you need

- 64-bit Windows 11, or Windows 10 version 1809 or later
- A Precision touchpad (see **Settings > Bluetooth & devices > Touchpad**)

### Known limits

- The Windows volume and brightness pop-ups are opened in a way Microsoft doesn't document, so an update could change that. The app then shows its own.

## Mac

### Install

1. Download [`TouchpadSlider-Mac.zip`](https://github.com/eldhosekroy/touchpad-slider/releases/latest/download/TouchpadSlider-Mac.zip) (for both Apple and Intel Macs) and open it.
2. Move **TouchpadSlider** to **Applications**, then open it. Its icon appears in the menu bar.
3. Put one finger on the far right edge of the trackpad and slide up or down.

macOS may block the app the first time, because it isn't registered with Apple. If you trust it, go to **System Settings > Privacy & Security** and choose **Open Anyway**. You can read all the code in [`TouchpadSlider.swift`](Mac/TouchpadSlider.swift) and build it yourself.

### Start automatically with Mac

Click the app's icon in the menu bar and choose **Start at Login**. Choose it again to turn it off.

### Remove

Click the app's icon in the menu bar. If **Start at Login** is ticked, choose it to turn it off. Then click the icon again, choose **Quit Touchpad Slider**, and move the app from **Applications** to the Bin.

### What you need

- macOS 13 or later
- A MacBook, or a Magic Trackpad for volume and video control

### Known limits

- Apple has no official way to read the whole trackpad, set the brightness or move another app's playback. The app uses features Apple doesn't document, so a macOS update could break some of them.
- The app shows its own pop-up instead of the Mac's.

## Linux

### Install

Run these as your normal user, without `sudo`:

```sh
curl -LO https://github.com/eldhosekroy/touchpad-slider/releases/latest/download/touchpad-slider.py
python3 touchpad-slider.py --install
```

It asks for your password once, to add a rule that lets your user read the touchpad (not the keyboard). You can read all the code in [`touchpad-slider.py`](Linux/touchpad-slider.py) first.

### Start automatically with Linux

**Nothing to do.** The installer starts the app right away and sets it to start at every login. To turn auto-start off but keep the app, run:

```sh
rm ~/.config/autostart/touchpad-slider.desktop
```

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

## Limits on all systems

- Brightness works on the built-in screen only, not on external monitors.
- Skipping works in players that let the system change their position. Some, such as live streams, don't.

## Something not working?

Open an [issue](../../issues) with your laptop model, your system version, and which edge doesn't work. On Linux, add what `--check` printed. On a Mac, run this in Terminal and add what it prints:

```sh
/Applications/TouchpadSlider.app/Contents/MacOS/TouchpadSlider --check
```

## For developers

**Windows:** no extra tools are needed, because Windows includes the compiler. The build commands are at the top of [`TouchpadSlider.cs`](TouchpadSlider.cs). Run `TouchpadSlider.exe --check` to test it. The check changes your brightness by 1% for a moment, then puts it back.

**Mac:** run `sh Mac/build.sh` on a Mac with Xcode's command line tools. It also runs the tests. GitHub does the same after each change, and adds the app to each release.

**Linux:** there is nothing to build. Run `python3 Linux/test_touchpad_slider.py` to test the logic. It needs no touchpad and changes nothing.

## License

[MIT](LICENSE)
