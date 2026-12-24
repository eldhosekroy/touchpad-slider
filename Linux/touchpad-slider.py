#!/usr/bin/env python3
"""Touchpad Slider for Linux: slide one finger along a touchpad edge.

Right edge = volume, left edge = brightness, bottom edge = position in the playing video or audio.

    python3 touchpad-slider.py --install     install for this user, start it now and at every login
    touchpad-slider --check                  show what was found on this computer; changes nothing
    touchpad-slider --stop                   stop it until the next login
    touchpad-slider --uninstall              remove everything --install added

Needs Python 3.8+ and systemd. No other packages, no network access, nothing recorded.
"""
import glob
import json
import os
import re
import select
import shutil
import signal
import struct
import subprocess
import sys
import threading
import time

EDGE_WIDTH = 0.08      # left and right strips, as a fraction of touchpad width
BOTTOM_HEIGHT = 0.10   # bottom strip, as a fraction of touchpad height
START_MOVE = 0.018     # side travel needed before a slide takes over
BOTTOM_START = 0.03    # the same for the bottom, where pointer moves often start
SLACK = 0.004          # ignores finger wobble, including the roll as it lifts
LEVEL_RANGE = 110      # volume or brightness percent for a full-height slide
SEEK_RANGE = 200       # video or audio seconds for a full-width slide at normal speed
SLOW_GAIN = 0.5        # slow bottom slides move less, for fine control
FAST_GAIN = 1.5        # quick bottom slides move more

RIGHT, LEFT, BOTTOM = "right", "left", "bottom"


# ---------------------------------------------------------------- gestures

class Gesture:
    """Decides what the fingers are doing. Positions are fractions 0..1, with y = 0 at the top."""

    def __init__(self, begin, move, aspect=1.7):
        self.begin, self.move = begin, move   # begin(edge); move(edge, distance), positive = up or right
        self.aspect = aspect                  # touchpad width divided by height
        self.state = "idle"

    def frame(self, fingers, clicked, ms):
        """One touchpad report: every finger now on the pad as (id, x, y), palms left out."""
        if not fingers:
            self.state = "idle"
        elif clicked:
            self.state = "ignored"            # stay out of it until every finger lifts
        elif self.state == "active":
            # Follow the sliding finger even if another one brushes the pad.
            mine = [f for f in fingers if f[0] == self.id]
            if mine:
                self.follow(mine[0], ms)
            else:
                self.state = "ignored"
        elif len(fingers) > 1:
            self.state = "ignored"            # scrolling or pinching
        else:
            self.touch(fingers[0], ms)

    def touch(self, finger, ms):
        fid, x, y = finger
        if self.state == "pending" and fid != self.id:
            self.state = "idle"
        if self.state == "idle":
            self.id, self.x0, self.y0 = fid, x, y
            self.on_side = x <= EDGE_WIDTH or x >= 1 - EDGE_WIDTH
            self.on_bottom = y >= 1 - BOTTOM_HEIGHT
            self.state = "pending" if self.on_side or self.on_bottom else "ignored"
        elif self.state == "pending":
            dx, dy = abs(x - self.x0) * self.aspect, abs(y - self.y0)
            if self.on_side and dy >= START_MOVE and dy > dx:
                self.start(LEFT if self.x0 <= EDGE_WIDTH else RIGHT, self.y0 - y, START_MOVE, finger, ms)
            elif self.on_bottom and dx >= BOTTOM_START and dx > 2 * dy:
                self.start(BOTTOM, x - self.x0, BOTTOM_START / self.aspect, finger, ms)
            elif max(dx, dy) >= BOTTOM_START:
                self.state = "ignored"

    def start(self, edge, direction, used, finger, ms):
        self.edge, self.state = edge, "active"
        self.last = (self.x0 if edge == BOTTOM else 1 - self.y0) + (used if direction > 0 else -used)
        self.last_ms, self.speed = ms, 0.5
        self.begin(edge)
        self.follow(finger, ms)   # count whatever the finger moved past the starting distance

    def follow(self, finger, ms):
        # The slide trails the finger by a hair, so tiny wobbles do nothing.
        now = finger[1] if self.edge == BOTTOM else 1 - finger[2]
        moved = 0
        if now > self.last + SLACK:
            moved = now - SLACK - self.last
        elif now < self.last - SLACK:
            moved = now + SLACK - self.last
        self.last += moved
        dt = max(1, ms - self.last_ms)
        self.last_ms = ms
        self.speed = 0.7 * self.speed + 0.3 * abs(moved) / dt * 1000   # pad lengths per second
        if not moved:
            return
        # Volume and brightness match the finger exactly. Only skipping speeds up, since videos can be long.
        if self.edge == BOTTOM:
            moved *= SLOW_GAIN + max(0, min(1, (self.speed - 0.25) / 1.25)) * (FAST_GAIN - SLOW_GAIN)
        self.move(self.edge, moved)


# ---------------------------------------------------------------- touchpad

EVENT = struct.Struct("llHHi")   # struct input_event
EV_SYN, EV_KEY, EV_ABS = 0, 1, 3
SYN_REPORT, SYN_DROPPED = 0, 3
BTN_TOOL_PEN, BTN_TOOL_FINGER, BTN_TOUCH = 0x140, 0x145, 0x14A
BUTTONS = (0x110, 0x111, 0x112)  # left, right, middle
MT_SLOT, MT_X, MT_Y, MT_TOOL, MT_ID = 0x2F, 0x35, 0x36, 0x37, 0x39
MT_TOOL_PALM = 2
PROP_DIRECT = 1                  # touchscreens have this, touchpads don't
EVIOCGRAB = 0x40044590
QUICK = 0.25                     # seconds; a shorter touch could be taken for a tap


def eviocg(number, size):
    return 2 << 30 | size << 16 | ord("E") << 8 | number


def find_touchpads():
    """Paths of the touchpads, found without needing permission to open them."""
    def bits(path):
        with open(path) as f:
            value = 0
            for word in f.read().split():
                value = value << struct.calcsize("l") * 8 | int(word, 16)
            return value

    found = []
    for folder in sorted(glob.glob("/sys/class/input/event*/device")):
        try:
            axes, keys = bits(folder + "/capabilities/abs"), bits(folder + "/capabilities/key")
            props = bits(folder + "/properties")
        except (OSError, ValueError):
            continue
        if (axes >> MT_SLOT & 1 and axes >> MT_X & 1 and keys >> BTN_TOOL_FINGER & 1
                and not keys >> BTN_TOOL_PEN & 1 and not props >> PROP_DIRECT & 1):
            found.append("/dev/input/" + folder.split("/")[-2])
    return found


class Touchpad:
    """Reads one touchpad. During a slide it takes the touchpad over, so the pointer stays still."""

    def __init__(self, path, begin, move):
        self.path, self.begin_slide = path, begin
        self.fd = self.open_device(path)
        try:
            _, self.min_x, self.max_x, _, _, res_x = self.axis(MT_X)
            _, self.min_y, self.max_y, _, _, res_y = self.axis(MT_Y)
            slot, _, last_slot, _, _, _ = self.axis(MT_SLOT)
            if self.max_x <= self.min_x or self.max_y <= self.min_y:
                raise OSError("no usable size reported")
        except OSError:
            os.close(self.fd)
            raise
        width, height = self.max_x - self.min_x, self.max_y - self.min_y
        aspect = width / res_x / (height / res_y) if res_x > 0 and res_y > 0 else 1.7
        self.gesture = Gesture(self.begin, move, aspect)
        self.slot = slot
        self.ids = [-1] * (last_slot + 1)   # which finger is in each slot; -1 = none
        self.xs, self.ys, self.tools = list(self.ids), list(self.ids), list(self.ids)
        self.pressed = set()
        self.dropped = False
        self.held = None                    # (slot, finger id) the desktop still believes is down
        self.landed = 0
        self.release_at = None
        self.resync()

    # The next few methods are the only ones that talk to the device.
    @staticmethod
    def open_device(path):
        return os.open(path, os.O_RDWR | os.O_NONBLOCK | os.O_CLOEXEC)

    def ioctl(self, request, argument):
        import fcntl
        return fcntl.ioctl(self.fd, request, argument)

    def read(self):
        return os.read(self.fd, EVENT.size * 64)

    def write(self, events):
        os.write(self.fd, b"".join(EVENT.pack(0, 0, *e) for e in events))

    def axis(self, code):
        """(value, minimum, maximum, fuzz, flat, resolution)"""
        return struct.unpack("6i", self.ioctl(eviocg(0x40 + code, 24), bytes(24)))

    def fileno(self):
        return self.fd

    def resync(self):
        """Asks the kernel for the current fingers and buttons, at the start or after missed events."""
        n = len(self.ids)
        for code, target in ((MT_ID, self.ids), (MT_X, self.xs), (MT_Y, self.ys), (MT_TOOL, self.tools)):
            data = bytearray(struct.pack("I%di" % n, code, *[0] * n))
            try:
                self.ioctl(eviocg(0x0A, len(data)), data)
            except OSError:
                if code != MT_TOOL:         # not every touchpad reports palms
                    raise
            target[:] = struct.unpack_from("%di" % n, data, 4)
        self.slot = self.axis(MT_SLOT)[0]
        keys = bytearray(96)
        self.ioctl(eviocg(0x18, len(keys)), keys)
        self.pressed = {b for b in BUTTONS if keys[b // 8] >> b % 8 & 1}

    def handle(self):
        """Reads what is waiting. Raises OSError if the touchpad is gone."""
        try:
            data = self.read()
        except BlockingIOError:
            return
        for sec, usec, kind, code, value in EVENT.iter_unpack(data):
            if kind == EV_SYN and code == SYN_DROPPED:
                self.dropped = True
            elif kind == EV_SYN and code == SYN_REPORT:
                if self.dropped:
                    self.dropped = False
                    self.resync()
                self.report(sec * 1000 + usec / 1000)
            elif self.dropped:
                continue
            elif kind == EV_KEY and code in BUTTONS:
                (self.pressed.add if value else self.pressed.discard)(code)
            elif kind == EV_ABS and code == MT_SLOT:
                self.slot = value
            elif kind == EV_ABS and 0 <= self.slot < len(self.ids):
                target = {MT_ID: self.ids, MT_X: self.xs, MT_Y: self.ys, MT_TOOL: self.tools}.get(code)
                if target is not None:
                    target[self.slot] = value

    def report(self, ms):
        touching = [s for s, fid in enumerate(self.ids) if fid >= 0]
        if touching and self.gesture.state == "idle" and not self.held:
            self.landed = time.monotonic()
        fingers = [(self.ids[s], (self.xs[s] - self.min_x) / (self.max_x - self.min_x),
                    (self.ys[s] - self.min_y) / (self.max_y - self.min_y))
                   for s in touching if self.tools[s] != MT_TOOL_PALM]
        self.gesture.frame(fingers, bool(self.pressed), ms)
        if self.held:
            # Hand the touchpad back only once nothing touches it, so the desktop never sees half a gesture.
            # After a very quick slide wait a moment, or the desktop could take it for a tap.
            self.release_at = None if touching or self.pressed else self.landed + QUICK
            self.tick()

    def begin(self, edge):
        if not self.held:
            slot = self.ids.index(self.gesture.id)
            try:
                self.ioctl(EVIOCGRAB, 1)
                self.held = (slot, self.gesture.id)
            except OSError:
                pass                        # something else holds it; the slide still works
        self.begin_slide(edge)

    def tick(self):
        if self.release_at is not None and time.monotonic() >= self.release_at:
            self.release()

    def release(self):
        """Gives the touchpad back and tells the desktop that the finger it last saw has lifted."""
        if not self.held:
            return
        slot, fid = self.held
        self.held = self.release_at = None
        other = 1 if slot == 0 else 0
        try:
            # The kernel passes on changes only. So while nobody else can see it, put the finger back down...
            down = [(EV_ABS, MT_SLOT, slot), (EV_ABS, MT_ID, fid), (EV_KEY, BTN_TOUCH, 1), (EV_KEY, BTN_TOOL_FINGER, 1)]
            if other < len(self.ids):       # ...and leave another slot selected, so the right one is named again
                down += [(EV_ABS, MT_SLOT, other), (EV_ABS, MT_ID, fid + 1 & 0xFFFF), (EV_ABS, MT_ID, -1)]
            self.write(down + [(EV_SYN, SYN_REPORT, 0)])
        finally:
            self.ioctl(EVIOCGRAB, 0)
        # ...then lift it where the desktop can see.
        self.write([(EV_ABS, MT_SLOT, slot), (EV_ABS, MT_ID, -1), (EV_KEY, BTN_TOUCH, 0),
                    (EV_KEY, BTN_TOOL_FINGER, 0), (EV_SYN, SYN_REPORT, 0)])

    def close(self):
        try:
            self.release()
        except OSError:
            pass                            # unplugged
        os.close(self.fd)


# ---------------------------------------------------------------- talking to the system

def run(*command):
    """Runs a system command and returns what it printed. Raises Failed if it can't."""
    try:
        done = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              timeout=3, env=dict(os.environ, LC_ALL="C"))
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Failed(str(e))
    if done.returncode:
        raise Failed(done.stderr.decode(errors="replace").strip() or command[0] + " failed")
    return done.stdout.decode(errors="replace")


class Failed(Exception):
    pass


def dbus(service, path, interface, method, *arguments, system=False):
    """Calls a D-Bus method. Arguments are a signature followed by the values, as busctl expects."""
    out = run("busctl", "--system" if system else "--user", "--json=short", "--timeout=2", "--", "call",
              service, path, interface, method, *map(str, arguments))
    return json.loads(out)["data"] if out.strip() else []


class Worker:
    """Adds up movement and handles it on its own thread, so a slow device never delays the touchpad."""

    def __init__(self):
        self.ready = threading.Condition()
        self.pending, self.fresh = 0, False
        self.thread = None

    def begin(self):
        self.post(0, True)     # call at the start of each slide, then change() as it moves

    def change(self, amount):
        self.post(amount, False)

    def post(self, amount, begin):
        with self.ready:
            self.pending += amount
            self.fresh |= begin
            if not self.thread:
                self.thread = threading.Thread(target=self.work, daemon=True)
                self.thread.start()
            self.ready.notify()

    def take(self, timeout=None):
        with self.ready:
            if not self.pending and not self.fresh:
                self.ready.wait(timeout)
            taken = self.pending, self.fresh
            self.pending, self.fresh = 0, False
            return taken

    def work(self):
        while True:
            self.step(*self.take())


class Level(Worker):
    """A percentage that follows the finger."""
    lowest = 0

    def __init__(self, show):
        super().__init__()
        self.show, self.known = show, False

    def step(self, delta, begin):
        try:
            if begin or not self.known:     # something else may have changed it
                self.level = self.exact = self.get()
                self.known = True
            self.exact = max(self.lowest, min(100, self.exact + delta))
            target = round(self.exact)
            changed = target != self.level
            if changed:
                self.set(target, target > self.level)
            self.level = target
            if begin or changed:
                self.show(target)
        except Failed as e:
            self.known = False              # e.g. no speakers, or only an external monitor
            if begin:
                print(e, file=sys.stderr)


class Volume(Level):
    SINK = "@DEFAULT_AUDIO_SINK@"

    def __init__(self, show):
        super().__init__(show)
        self.tool = None
        self.muted = False

    def get(self):
        """Uses the first sound tool that works: PipeWire, then PulseAudio, then plain ALSA."""
        problems = []
        for tool in [self.tool] if self.tool else ["wpctl", "pactl", "amixer"]:
            try:
                level, self.muted = getattr(self, "read_" + tool)()
                self.tool = tool
                return min(100, level)
            except Failed as e:
                problems.append(str(e))
        self.tool = None
        raise Failed("Can't read the volume: " + "; ".join(problems))

    def set(self, percent, up):
        if self.tool == "wpctl":
            run("wpctl", "set-volume", self.SINK, "%.2f" % (percent / 100))
            unmute = "wpctl", "set-mute", self.SINK, "0"
        elif self.tool == "pactl":
            run("pactl", "set-sink-volume", "@DEFAULT_SINK@", "%d%%" % percent)
            unmute = "pactl", "set-sink-mute", "@DEFAULT_SINK@", "0"
        else:
            run("amixer", "-q", "-M", "set", "Master", "%d%%" % percent)
            unmute = "amixer", "-q", "set", "Master", "unmute"
        if up and self.muted:               # turning it up unmutes, like the volume keys
            run(*unmute)
            self.muted = False

    def read_wpctl(self):
        text = run("wpctl", "get-volume", self.SINK)
        return round(float(self.find(r"Volume: ([\d.]+)", text)) * 100), "MUTED" in text

    def read_pactl(self):
        level = self.find(r"(\d+)%", run("pactl", "get-sink-volume", "@DEFAULT_SINK@"))
        return int(level), "yes" in run("pactl", "get-sink-mute", "@DEFAULT_SINK@")

    def read_amixer(self):
        text = run("amixer", "-M", "get", "Master")
        return int(self.find(r"\[(\d+)%\]", text)), "[off]" in text

    @staticmethod
    def find(pattern, text):
        found = re.search(pattern, text)
        if not found:
            raise Failed("unexpected answer: " + text.strip()[:80])
        return found.group(1)


class Brightness(Level):
    """The built-in screen's brightness, set through systemd-logind so no admin rights are needed."""
    FOLDER = "/sys/class/backlight"
    lowest = 1                              # on some laptops 0 turns the screen off completely

    def get(self):
        def word(name, file):
            try:
                with open(os.path.join(self.FOLDER, name, file)) as f:
                    return f.read().strip()
            except OSError:
                return ""

        kinds = ["firmware", "platform", "raw"]   # best first, as the kernel documentation advises
        try:
            names = [n for n in sorted(os.listdir(self.FOLDER)) if word(n, "max_brightness").isdigit()]
        except OSError:
            names = []
        if not names:
            raise Failed("No adjustable screen was found.")
        self.name = min(names, key=lambda n: (word(n, "device/enabled") == "disabled",
                                              kinds.index(word(n, "type")) if word(n, "type") in kinds else 3))
        self.top = max(1, int(word(self.name, "max_brightness")))
        return round(int(word(self.name, "brightness") or 0) * 100 / self.top)

    def set(self, percent, up):
        dbus("org.freedesktop.login1", "/org/freedesktop/login1/session/auto", "org.freedesktop.login1.Session",
             "SetBrightness", "ssu", "backlight", self.name, max(1, round(percent * self.top / 100)), system=True)


class Playback(Worker):
    """Moves the position of whatever is playing, through the standard Linux media controls (MPRIS)."""
    PATH, PLAYER = "/org/mpris/MediaPlayer2", "org.mpris.MediaPlayer2.Player"

    def __init__(self, show):
        super().__init__()
        self.show = show                    # show(problem, back, position, length), in seconds
        self.player, self.unsent, self.sent = None, False, -100

    def work(self):
        while True:
            wait = max(0, self.sent + 0.1 - time.monotonic()) if self.unsent else None
            self.step(*self.take(wait))

    def step(self, seconds, begin):
        try:
            # Right after a skip the player may still report its old position, so keep our own.
            if begin and (not self.player or time.monotonic() - self.sent > 1.5):
                self.find()
            if not self.player:
                return
            if seconds:
                self.catch_up()
                self.position = max(0, min(max(0, self.length - 1), self.position + seconds))   # stop just short of the end
                self.unsent = True
            if begin or seconds:
                self.show(None, seconds < 0, self.position, self.length)
            if self.unsent and time.monotonic() - self.sent >= 0.1:   # do not flood the player
                self.unsent, self.sent = False, time.monotonic()
                self.send()
        except Failed as e:
            self.player, self.unsent = None, False
            self.show(str(e) if str(e) == "Nothing is playing" else "Can't skip in this player", False, 0, 0)

    def find(self):
        """Prefers something that is playing; otherwise uses one that is paused."""
        self.player = None
        best = None
        names = dbus("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "ListNames")[0]
        for name in sorted(names):
            if not name.startswith("org.mpris.MediaPlayer2.") or name.endswith(".playerctld"):
                continue
            try:
                p = self.properties(name)
            except Failed:
                continue
            rank = ["Playing", "Paused"].index(p.get("PlaybackStatus")) if p.get("PlaybackStatus") in ("Playing", "Paused") else 2
            if rank < 2 and (best is None or (rank, not p.get("CanSeek")) < best[0]):
                best = (rank, not p.get("CanSeek")), name, p
        if not best:
            raise Failed("Nothing is playing")
        _, name, p = best
        info = p.get("Metadata") or {}
        self.length = info.get("mpris:length", 0) / 1e6
        if not p.get("CanSeek") or self.length <= 0 or "Position" not in p:
            raise Failed("no skipping")
        self.track = info.get("mpris:trackid", "")
        self.position, self.at = p["Position"] / 1e6, time.monotonic()
        self.rate = p.get("Rate", 1) if p["PlaybackStatus"] == "Playing" else 0
        self.player = name

    def properties(self, name):
        def plain(value):                   # busctl wraps every value as {"type": ..., "data": ...}
            return {k: plain(v["data"]) for k, v in value.items()} if isinstance(value, dict) else value
        return plain(dbus(name, self.PATH, "org.freedesktop.DBus.Properties", "GetAll", "s", self.PLAYER)[0])

    def catch_up(self):
        now = time.monotonic()
        self.position = max(0, min(self.length, self.position + (now - self.at) * self.rate))
        self.at = now

    def send(self):
        self.catch_up()
        target = int(self.position * 1e6)
        if re.fullmatch(r"(/\w+)+", self.track, re.ASCII) and not self.track.endswith("/NoTrack"):
            dbus(self.player, self.PATH, self.PLAYER, "SetPosition", "ox", self.track, target)
        else:                               # no track name to refer to: skip by a distance instead
            dbus(self.player, self.PATH, self.PLAYER, "Seek", "x", target - self.properties(self.player)["Position"])


# ---------------------------------------------------------------- pop-ups

def clock(seconds):
    s = int(max(0, seconds))
    return "%d:%02d:%02d" % (s // 3600, s // 60 % 60, s % 60) if s >= 3600 else "%d:%02d" % (s // 60, s % 60)


class Popup:
    """Shows the desktop's own pop-up on KDE and Cinnamon, and a notification that updates in place elsewhere.
    (GNOME only lets its own programs open the system pop-up.)"""

    def __init__(self):
        self.ready = threading.Condition()
        self.waiting = None
        self.notification = 0
        desktop = os.environ.get("XDG_CURRENT_DESKTOP", "").lower()
        self.native = self.kde if "kde" in desktop else self.cinnamon if "cinnamon" in desktop else None
        threading.Thread(target=self.work, daemon=True).start()

    def volume(self, percent):
        icon = "muted" if percent == 0 else "low" if percent < 34 else "medium" if percent < 67 else "high"
        self.post("volume", "audio-volume-" + icon, "Volume %d%%" % percent, percent)

    def brightness(self, percent):
        self.post("brightness", "display-brightness", "Brightness %d%%" % percent, percent)

    def seek(self, problem, back, position, length):
        if problem:
            self.post("seek", "dialog-information", problem, None)
        else:
            self.post("seek", "media-seek-backward" if back else "media-seek-forward",
                      clock(position) + " / " + clock(length), round(100 * position / length))

    def post(self, *what):
        with self.ready:
            self.waiting = what             # only the newest one matters
            self.ready.notify()

    def work(self):
        while True:
            with self.ready:
                while not self.waiting:
                    self.ready.wait()
                what, self.waiting = self.waiting, None
            try:
                if self.native:
                    try:
                        self.native(*what)
                        continue
                    except Failed:
                        self.native = None  # not available here after all
                self.notify(*what)
            except (Failed, ValueError):
                pass                        # the slide itself still works

    def kde(self, kind, icon, text, percent):
        method = {"volume": ("volumeChanged", "i", percent), "brightness": ("brightnessChanged", "i", percent)}
        dbus("org.kde.plasmashell", "/org/kde/osdService", "org.kde.osdService",
             *method.get(kind, ("showText", "ss", icon, text)))

    def cinnamon(self, kind, icon, text, percent):
        values = ["icon", "s", icon + "-symbolic"]
        if kind == "seek":
            values += ["label", "s", text]
        if percent is not None:
            values += ["level", "i", percent]
        dbus("org.Cinnamon", "/org/Cinnamon", "org.Cinnamon", "ShowOSD", "a{sv}", len(values) // 3, *values)

    def notify(self, kind, icon, text, percent):
        hints = ["transient", "b", "true", "x-canonical-private-synchronous", "s", "touchpad-slider"]
        if percent is not None:
            hints += ["value", "i", percent]
        answer = dbus("org.freedesktop.Notifications", "/org/freedesktop/Notifications", "org.freedesktop.Notifications",
                      "Notify", "susssasa{sv}i", "Touchpad Slider", self.notification, icon + "-symbolic", text, "",
                      0, len(hints) // 3, *hints, 1500)
        self.notification = answer[0]


# ---------------------------------------------------------------- program

NAME = "touchpad-slider"
RULE_FILE = "/etc/udev/rules.d/70-touchpad-slider.rules"
# Lets the person using the computer read the touchpad, and only the touchpad: not the keyboard.
RULE = ('ACTION!="remove", SUBSYSTEM=="input", KERNEL=="event*", ENV{ID_INPUT_TOUCHPAD}=="1", TAG+="uaccess"')
RELOAD = "udevadm control --reload && udevadm trigger --action=change --subsystem-match=input && udevadm settle"


def lock_path():
    return os.path.join(os.environ.get("XDG_RUNTIME_DIR") or "/tmp", "%s-%d.pid" % (NAME, os.getuid()))


def lock():
    """An open file that marks this as the one running copy, or None if another copy is running."""
    import fcntl
    file = os.fdopen(os.open(lock_path(), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600), "r+")
    try:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return file
    except BlockingIOError:
        file.close()
        return None


def main_loop():
    running = lock()
    if not running:
        print("Touchpad Slider is already running.")
        return 0
    running.truncate(0)
    running.write(str(os.getpid()))
    running.flush()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))

    popup = Popup()
    sliders = {RIGHT: (Volume(popup.volume), LEVEL_RANGE), LEFT: (Brightness(popup.brightness), LEVEL_RANGE),
               BOTTOM: (Playback(popup.seek), SEEK_RANGE)}

    def begin(edge):
        sliders[edge][0].begin()

    def move(edge, distance):
        sliders[edge][0].change(distance * sliders[edge][1])

    pads, told = [], False
    try:
        while True:
            if not pads:
                for path in find_touchpads():
                    try:
                        pads.append(Touchpad(path, begin, move))
                    except OSError as e:
                        if not told:
                            print("Can't use %s: %s" % (path, e.strerror or e), file=sys.stderr)
                if not pads:                # not ready yet, or unplugged: keep looking
                    if not told:
                        print("Waiting for a touchpad. Run --check for details.", file=sys.stderr)
                    told = True
                    time.sleep(3)
                    continue
            due = [p.release_at for p in pads if p.release_at is not None]
            waiting = select.select(pads, [], [], max(0, min(due) - time.monotonic()) if due else None)[0]
            for pad in list(pads):
                try:
                    if pad in waiting:
                        pad.handle()
                    pad.tick()
                except OSError:             # unplugged
                    pads.remove(pad)
                    pad.close()
    except KeyboardInterrupt:
        return 0
    finally:
        for pad in pads:
            pad.close()


def stop():
    """Stops the running copy, if there is one."""
    for attempt in range(30):
        mine = lock()
        if mine:
            mine.close()
            return attempt > 0
        with open(lock_path()) as f:
            pid = f.read()
        if attempt % 10 == 0 and pid:
            os.kill(int(pid), signal.SIGTERM)
        time.sleep(0.1)
    raise Failed("Touchpad Slider did not stop.")


def check():
    """Reports what was found. Changes nothing."""
    ok = True

    def line(good, text):
        nonlocal ok
        ok &= good
        print(("ok       " if good else "PROBLEM  ") + text)

    pads = find_touchpads()
    if not pads:
        line(False, "No multi-touch touchpad was found.")
    for path in pads:
        if not os.access(path, os.R_OK | os.W_OK):
            line(False, "Touchpad %s: no permission. Run --install, then log out and in if this stays." % path)
            continue
        try:
            pad = Touchpad(path, None, None)
            line(True, "Touchpad %s: %d fingers, x %d..%d, y %d..%d" % (
                path, len(pad.ids), pad.min_x, pad.max_x, pad.min_y, pad.max_y))
            pad.close()
        except OSError as e:
            line(False, "Touchpad %s: %s" % (path, e))
    volume, brightness, playback = Volume(None), Brightness(None), Playback(None)
    for name, level in ("Volume", volume), ("Brightness", brightness):
        try:
            now = level.get()
            line(True, "%s: %d%% (%s)" % (name, now, level.tool if level is volume else level.name))
        except Failed as e:
            line(False, "%s: %s" % (name, e))
    try:
        dbus("org.freedesktop.login1", "/org/freedesktop/login1", "org.freedesktop.DBus.Peer", "Ping", system=True)
        line(True, "Brightness control service")
    except (Failed, ValueError) as e:
        line(False, "Brightness control service: %s" % e)
    try:
        playback.find()
        line(True, "Player: %s at %s / %s" % (playback.player.split(".", 3)[-1], clock(playback.position), clock(playback.length)))
    except Failed as e:
        print("info     Player: %s (play a video and run this again to test it)" % e)
    print("Everything needed was found." if ok else "Something is missing; see PROBLEM above.")
    return 0 if ok else 1


# The same picture as Logo/logo.svg, kept here so the app stays a single file.
LOGO = """\
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256">
<title>Touchpad Slider</title>
<clipPath id="pad"><rect x="8" y="8" width="240" height="240" rx="56"/></clipPath>
<g clip-path="url(#pad)">
<path d="M8 8h240v240H8z" fill="#25232D"/>
<path d="M8 8h56v174H8z" fill="#FFC62E"/>
<path d="M192 8h56v174h-56z" fill="#FF5A36"/>
<path d="M8 192h240v56H8z" fill="#4A6CFF"/>
</g>
<g fill="#FFF5E6">
<circle cx="36" cy="128" r="19"/>
<circle cx="220" cy="84" r="19"/>
<circle cx="148" cy="220" r="19"/>
</g>
</svg>
"""


def user_files():
    home = os.path.expanduser("~")
    config = os.environ.get("XDG_CONFIG_HOME") or home + "/.config"
    data = os.environ.get("XDG_DATA_HOME") or home + "/.local/share"
    return (home + "/.local/bin/" + NAME, data + "/icons/hicolor/scalable/apps/" + NAME + ".svg",
            config + "/autostart/" + NAME + ".desktop", data + "/applications/" + NAME + ".desktop")


def as_admin(script, *arguments):
    for tool in "sudo", "pkexec":
        if shutil.which(tool):
            return subprocess.call([tool, "sh", "-c", script, "sh", *arguments]) == 0
    print("Neither sudo nor pkexec was found.", file=sys.stderr)
    return False


def install():
    program, logo, *entries = user_files()
    if not shutil.which("busctl"):
        raise Failed("This needs systemd (the busctl command was not found).")
    if not find_touchpads():
        raise Failed("No multi-touch touchpad was found, so nothing was installed.")
    print("Linux needs your permission to let this app read the touchpad (only the touchpad, not the keyboard).")
    if not as_admin('printf "%s\\n" "$1" > "$2" && chmod 644 "$2" && ' + RELOAD, RULE, RULE_FILE):
        raise Failed("Permission was not given, so nothing was installed.")
    stop()
    if os.path.abspath(__file__) != program:
        os.makedirs(os.path.dirname(program), exist_ok=True)
        shutil.copyfile(__file__, program)
    os.chmod(program, 0o755)
    os.makedirs(os.path.dirname(logo), exist_ok=True)
    with open(logo, "w") as f:
        f.write(LOGO)
    for path in entries:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write("[Desktop Entry]\nType=Application\nName=Touchpad Slider\n"
                    "Comment=Volume, brightness and video control from the touchpad edges\n"
                    'Exec="%s"\nIcon=%s\nTerminal=false\nCategories=Utility;\n' % (program, logo))
    for _ in range(20):
        if any(os.access(p, os.R_OK | os.W_OK) for p in find_touchpads()):
            subprocess.Popen([sys.executable, program], start_new_session=True, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            print("Installed and running. Slide along the right, left or bottom edge of your touchpad.")
            break
        time.sleep(0.1)
    else:
        print("Installed. Log out and back in to start it.")
    print("To remove it later:  %s --uninstall" % program)
    return 0


def uninstall():
    stop()
    for path in user_files():
        if os.path.exists(path):
            os.remove(path)
            print("Removed " + path)
    if os.path.exists(RULE_FILE):
        if not as_admin('rm -f "$1" && ' + RELOAD, RULE_FILE):
            raise Failed("The app is removed, but %s is still there." % RULE_FILE)
        print("Removed %s (the touchpad permission ends when you restart)" % RULE_FILE)
    print("Touchpad Slider is removed.")
    return 0


def main(arguments):
    commands = {"--install": install, "--uninstall": uninstall, "--check": check,
                "--stop": lambda: print("Stopped." if stop() else "It was not running.") or 0}
    if not sys.platform.startswith("linux"):
        print("This version is for Linux. On Windows, use TouchpadSlider.exe.")
        return 1
    if len(arguments) > 1 or (arguments and arguments[0] not in commands):
        print(__doc__)
        return 0 if arguments[0] in ("-h", "--help") else 2
    if os.getuid() == 0:
        print("Run this as your normal user, without sudo. It asks for permission when it needs it.")
        return 1
    try:
        return commands[arguments[0]]() if arguments else main_loop()
    except Failed as e:
        print(e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
