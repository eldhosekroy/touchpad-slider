"""Tests for touchpad-slider.py. They need no touchpad and change nothing:  python3 test_touchpad_slider.py

The touchpad is simulated by the rules in the kernel's drivers/input/input.c: unchanged values are not passed on,
the slot is named only when it changes, and a grab hides events from every other reader.
"""
import importlib.util
import json
import os
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("slider", os.path.join(HERE, "touchpad-slider.py"))
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)

SLOTS, WIDTH, HEIGHT = 5, 3528, 2025
SYN = (app.EV_SYN, app.SYN_REPORT, 0)


class Kernel:
    def __init__(self):
        self.slots = [{app.MT_ID: -1, app.MT_X: 0, app.MT_Y: 0, app.MT_TOOL: 0} for _ in range(SLOTS)]
        self.staged = self.named = 0
        self.keys, self.readers, self.grab = {}, [], None

    def event(self, kind, code, value, sender=None):
        if sender is not None and self.grab not in (None, sender):
            return
        if kind == app.EV_ABS:
            if code == app.MT_SLOT:
                self.staged = value
                return
            slot = self.slots[self.staged]
            if slot[code] == value:
                return
            slot[code] = value
            if self.staged != self.named:
                self.named = self.staged
                self.deliver(app.EV_ABS, app.MT_SLOT, self.staged)
        elif kind == app.EV_KEY:
            if self.keys.get(code, 0) == value:
                return
            self.keys[code] = value
        self.deliver(kind, code, value)

    def deliver(self, *event):
        for reader in [self.grab] if self.grab else self.readers:
            reader.queue.append(event)


class Desktop:
    """What the desktop believes, with libevdev's rule that a repeated finger-down is thrown away."""

    def __init__(self, kernel):
        self.queue, self.slot, self.ids, self.keys = [], 0, [-1] * SLOTS, {}
        self.xy = [[0, 0] for _ in range(SLOTS)]
        self.moves = self.errors = 0
        kernel.readers.append(self)

    def catch_up(self):
        for kind, code, value in self.queue:
            if kind == app.EV_KEY:
                self.keys[code] = value
            elif code == app.MT_SLOT and kind == app.EV_ABS:
                self.slot = value
            elif kind == app.EV_ABS and code == app.MT_ID:
                if (value == -1) == (self.ids[self.slot] == -1):
                    self.errors += 1
                else:
                    self.ids[self.slot] = value
            elif kind == app.EV_ABS and code in (app.MT_X, app.MT_Y):
                self.xy[self.slot][code == app.MT_Y] = value
                self.moves += 1
        self.queue = []

    def nothing_down(self):
        return self.ids == [-1] * SLOTS and not any(self.keys.values())


class FakePad(app.Touchpad):
    def __init__(self, kernel, begin, move):
        self.kernel, self.queue, self.now = kernel, [], 0
        kernel.readers.append(self)
        super().__init__("test", begin, move)

    @staticmethod
    def open_device(path):
        return os.open(os.devnull, os.O_RDWR)

    def ioctl(self, request, argument):
        number, k = request & 0xFF, self.kernel
        if request == app.EVIOCGRAB:
            k.grab = self if argument else None
        elif number == 0x40 + app.MT_SLOT:
            return app.struct.pack("6i", k.named, 0, SLOTS - 1, 0, 0, 0)
        elif number in (0x40 + app.MT_X, 0x40 + app.MT_Y):
            return app.struct.pack("6i", 0, 0, WIDTH if number == 0x40 + app.MT_X else HEIGHT, 0, 0, 31)
        elif number == 0x0A:
            code, = app.struct.unpack_from("I", argument)
            app.struct.pack_into("%di" % SLOTS, argument, 4, *[s[code] for s in k.slots])
        elif number == 0x18:
            for b, on in k.keys.items():
                argument[b // 8] |= on << b % 8
        return 0

    def write(self, events):
        for e in events:
            self.kernel.event(*e, sender=self)

    def read(self):
        data = b"".join(app.EVENT.pack(int(self.now // 1000), int(self.now % 1000 * 1000), *e) for e in self.queue)
        self.queue = []
        return data


class PadTest(unittest.TestCase):
    def setUp(self):
        self.time = 100.0
        patch = mock.patch.object(app.time, "monotonic", lambda: self.time)
        patch.start()
        self.addCleanup(patch.stop)
        self.kernel = Kernel()
        self.desktop = Desktop(self.kernel)
        self.begun, self.moved = [], 0
        self.pad = FakePad(self.kernel, self.begun.append, self.add)
        self.addCleanup(self.pad.close)
        self.next_id = 7

    def add(self, edge, distance):
        self.assertEqual(edge, self.begun[-1])
        self.moved += distance

    def frame(self, *events, ms=5):
        self.time += ms / 1000
        self.pad.now += ms
        for e in events:
            self.kernel.event(*e)
        self.kernel.event(*SYN)
        self.pad.handle()
        self.pad.tick()
        self.desktop.catch_up()

    def at(self, slot, x, y):
        return [(app.EV_ABS, app.MT_SLOT, slot), (app.EV_ABS, app.MT_X, round(x * WIDTH)), (app.EV_ABS, app.MT_Y, round(y * HEIGHT))]

    def down(self, slot, x, y, *more):
        self.next_id += 1
        first = [(app.EV_ABS, app.MT_SLOT, slot), (app.EV_ABS, app.MT_ID, self.next_id)]
        self.frame(*first, *self.at(slot, x, y), (app.EV_KEY, app.BTN_TOUCH, 1), (app.EV_KEY, app.BTN_TOOL_FINGER, 1), *more)

    def up(self, *slots, last=True):
        events = [e for s in slots for e in ((app.EV_ABS, app.MT_SLOT, s), (app.EV_ABS, app.MT_ID, -1))]
        self.frame(*events, *([(app.EV_KEY, app.BTN_TOUCH, 0), (app.EV_KEY, app.BTN_TOOL_FINGER, 0)] if last else []))

    def drag(self, slot, x0, y0, x1, y1, ms=500, steps=100):
        for i in range(1, steps + 1):
            self.frame(*self.at(slot, x0 + (x1 - x0) * i / steps, y0 + (y1 - y0) * i / steps), ms=ms / steps)

    def slide(self, x0, y0, x1, y1, ms=500, more=()):
        self.begun.clear()
        self.moved = 0
        self.down(0, x0, y0, *more)
        self.drag(0, x0, y0, x1, y1, ms)
        self.up(0)
        self.frame(ms=300)
        return self.moved

    # ---- the same movements as the Windows version's --check

    def test_directions(self):
        for name, path, edge, sign in [
                ("right edge up", (.97, .8, .97, .3), "right", 1), ("right edge down", (.97, .3, .97, .8), "right", -1),
                ("left edge up", (.03, .8, .03, .3), "left", 1), ("left edge down", (.03, .3, .03, .8), "left", -1),
                ("bottom to the right", (.2, .96, .8, .96), "bottom", 1), ("bottom to the left", (.8, .96, .2, .96), "bottom", -1),
                ("bottom right corner, up", (.97, .96, .97, .4), "right", 1),
                ("bottom right corner, left", (.97, .96, .4, .96), "bottom", -1)]:
            with self.subTest(name):
                moved = self.slide(*path)
                self.assertEqual(self.begun, [edge])
                self.assertGreater(moved * sign, 0.3)
                self.assertTrue(self.desktop.nothing_down())

    def test_ignored_movements(self):
        for name, path in [
                ("bottom, going up", (.5, .96, .5, .4)), ("bottom, going diagonal", (.3, .96, .7, .4)),
                ("middle of the pad", (.5, .8, .5, .3)), ("middle to right edge", (.5, .5, .97, .4)),
                ("middle to left edge", (.5, .5, .03, .4)), ("right edge going inwards", (.97, .5, .5, .45)),
                ("left edge going inwards", (.03, .5, .5, .45)), ("a resting finger", (.97, .5, .97, .497))]:
            with self.subTest(name):
                self.slide(*path)
                self.assertEqual(self.begun, [])
                self.assertIsNone(self.kernel.grab)

    def test_click_and_drag_is_left_alone(self):
        self.slide(.2, .96, .8, .96, more=[(app.EV_KEY, 0x110, 1)])
        self.assertEqual(self.begun, [])

    def test_accuracy(self):
        slow, fast = self.slide(.97, .8, .97, .3, 3000), self.slide(.97, .8, .97, .3, 250)
        self.assertAlmostEqual(slow, fast, places=3)
        self.assertAlmostEqual(slow, .5 - app.START_MOVE - app.SLACK, places=3)
        self.assertGreaterEqual(self.slide(.2, .96, .8, .96, 250), 2 * self.slide(.2, .96, .8, .96, 3000))
        self.begun.clear()
        self.moved = 0
        self.down(0, .97, .7)
        self.drag(0, .97, .7, .97, .3)
        self.drag(0, .97, .3, .97, .7)
        self.up(0)
        self.assertLess(abs(self.moved) * app.LEVEL_RANGE, 3)

    # ---- more fingers

    def test_two_fingers_scroll_normally(self):
        self.down(0, .97, .8)
        self.down(1, .6, .8)
        self.drag(0, .97, .8, .97, .3)
        self.assertEqual(self.begun, [])
        self.assertIsNone(self.kernel.grab)
        self.up(0, 1)
        self.assertTrue(self.desktop.nothing_down())

    def test_second_finger_during_a_slide(self):
        self.down(0, .97, .8)
        self.drag(0, .97, .8, .97, .6)
        before = self.moved
        self.down(1, .5, .5)
        self.drag(0, .97, .6, .97, .3)
        self.assertGreater(self.moved, before + .25)
        self.up(0, last=False)                       # the sliding finger lifts, the other stays
        self.assertIs(self.kernel.grab, self.pad)
        self.up(1)
        self.assertIsNone(self.kernel.grab)
        self.assertTrue(self.desktop.nothing_down())
        self.assertEqual(self.desktop.errors, 0)
        self.down(0, .5, .5)                         # the next touch must reach the right slot
        self.assertEqual(self.desktop.ids, self.pad.ids)
        self.up(0)
        self.assertTrue(self.desktop.nothing_down())

    def test_palm_is_left_out(self):
        self.down(1, .5, .9, (app.EV_ABS, app.MT_TOOL, app.MT_TOOL_PALM))
        self.down(0, .97, .8)
        self.drag(0, .97, .8, .97, .3)
        self.assertEqual(self.begun, ["right"])
        self.up(0, 1)

    # ---- handing the touchpad over and back

    def test_pointer_stays_still_and_touchpad_comes_back(self):
        self.down(2, .97, .8)
        self.drag(2, .97, .8, .97, .75, steps=20)
        self.assertIs(self.kernel.grab, self.pad)
        moves = self.desktop.moves
        self.drag(2, .97, .75, .97, .2)
        self.assertEqual(self.desktop.moves, moves)  # the desktop sees nothing during the slide
        self.assertEqual(self.desktop.ids[2], self.next_id)
        self.up(2)
        self.assertIsNone(self.kernel.grab)
        self.assertTrue(self.desktop.nothing_down())
        self.assertEqual(self.desktop.errors, 0)
        self.down(2, .4, .4)
        self.drag(2, .4, .4, .6, .6)
        self.assertGreater(self.desktop.moves, moves + 100)
        self.up(2)
        self.assertTrue(self.desktop.nothing_down())
        self.assertEqual(self.desktop.errors, 0)

    def test_quick_slide_is_not_a_tap(self):
        self.down(0, .97, .8)
        self.drag(0, .97, .8, .97, .5, ms=60, steps=10)
        self.up(0)
        self.assertIs(self.kernel.grab, self.pad)
        self.assertFalse(self.desktop.nothing_down())
        self.frame(ms=250)
        self.assertIsNone(self.kernel.grab)
        self.assertTrue(self.desktop.nothing_down())

    def test_touch_right_after_a_quick_slide(self):
        self.down(0, .97, .8)
        self.drag(0, .97, .8, .97, .5, ms=60, steps=10)
        self.up(0)
        self.down(1, .5, .5)                         # before the touchpad was handed back
        self.frame(ms=400)
        self.assertIs(self.kernel.grab, self.pad)
        self.up(1)
        self.assertIsNone(self.kernel.grab)
        self.assertTrue(self.desktop.nothing_down())
        self.assertEqual(self.desktop.errors, 0)

    def test_quitting_during_a_slide(self):
        self.down(0, .97, .8)
        self.drag(0, .97, .8, .97, .5)
        self.pad.release()
        self.desktop.catch_up()
        self.assertIsNone(self.kernel.grab)
        self.assertTrue(self.desktop.nothing_down())

    def test_missed_events(self):
        self.down(0, .97, .8)
        self.drag(0, .97, .8, .97, .5)
        self.kernel.event(app.EV_ABS, app.MT_SLOT, 0)
        self.kernel.event(app.EV_ABS, app.MT_ID, -1)
        self.kernel.event(app.EV_KEY, app.BTN_TOUCH, 0)
        self.kernel.event(app.EV_KEY, app.BTN_TOOL_FINGER, 0)
        self.pad.queue = [(app.EV_SYN, app.SYN_DROPPED, 0)]
        self.frame()
        self.assertEqual(self.pad.gesture.state, "idle")
        self.assertIsNone(self.kernel.grab)
        self.assertTrue(self.desktop.nothing_down())


class Tools:
    """Stands in for the system commands, with answers in the form their source code prints."""

    def __init__(self, **have):
        self.have, self.calls = have, []

    def __call__(self, *c):
        self.calls.append(c)
        if c[0] not in self.have:
            raise app.Failed(c[0] + " not found")
        return self.have[c[0]](c)


class LevelTest(unittest.TestCase):
    def play(self, level, *steps):
        for delta, begin in steps:
            level.step(delta, begin)

    def test_volume_pipewire(self):
        shown = []
        tools = Tools(wpctl=lambda c: "Volume: 0.42 [MUTED]\n" if c[1] == "get-volume" else "")
        with mock.patch.object(app, "run", tools):
            v = app.Volume(shown.append)
            self.play(v, (0, True), (-2.4, False), (5, False), (200, False))
        self.assertEqual(shown, [42, 40, 45, 100])
        sets = [c[-1] for c in tools.calls if c[1] == "set-volume"]
        self.assertEqual(sets, ["0.40", "0.45", "1.00"])
        self.assertEqual(sum(c[1] == "set-mute" for c in tools.calls), 1)   # only when turned up

    def test_volume_falls_back(self):
        pulse = lambda c: {"get-sink-volume": "Volume: front-left: 27526 /  42% / -22.61 dB,   front-right: 27526 /  42%\n",
                           "get-sink-mute": "Mute: no\n"}.get(c[1], "")
        alsa = lambda c: "Simple mixer control 'Master',0\n  Front Left: Playback 55 [42%] [on]\n" if "get" in c else ""
        for name, answer in ("pactl", pulse), ("amixer", alsa):
            shown = []
            with mock.patch.object(app, "run", Tools(**{name: answer})) as tools:
                v = app.Volume(shown.append)
                self.play(v, (0, True), (3, False))
            self.assertEqual((v.tool, shown), (name, [42, 45]))
            self.assertIn("45%", tools.calls[-1])

    def test_no_sound(self):
        with mock.patch.object(app, "run", Tools()), mock.patch("sys.stderr"):
            v = app.Volume(self.fail)
            self.play(v, (0, True), (3, False))

    def test_brightness(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            for name, kind, now in ("acpi_video0", "firmware", 3), ("intel_backlight", "raw", 48000):
                os.mkdir(os.path.join(folder, name))
                for file, text in ("type", kind), ("brightness", now), ("max_brightness", 10 if kind == "firmware" else 96000):
                    with open(os.path.join(folder, name, file), "w") as f:
                        f.write("%s\n" % text)
            shown, tools = [], Tools(busctl=lambda c: "")
            with mock.patch.object(app, "run", tools):
                b = app.Brightness(shown.append)
                b.FOLDER = folder
                self.play(b, (0, True), (20, False))
                self.assertEqual((b.name, tools.calls[-1][-4:]), ("acpi_video0", ("ssu", "backlight", "acpi_video0", "5")))
                os.rename(os.path.join(folder, "acpi_video0"), os.path.join(folder, "other"))
                os.remove(os.path.join(folder, "other", "max_brightness"))
                shown.clear()
                self.play(b, (0, True), (-500, False))
        self.assertEqual(shown, [50, 1])             # never completely dark
        self.assertEqual(tools.calls[-1][-2:], ("intel_backlight", "960"))
        self.assertIn("--system", tools.calls[-1])


def wrap(value):
    kind = {str: "s", bool: "b", int: "x", float: "d", dict: "a{sv}"}[type(value)]
    return {"type": kind, "data": {k: wrap(v) for k, v in value.items()} if kind == "a{sv}" else value}


class PlaybackTest(unittest.TestCase):
    def play(self, players, *steps):
        self.time, shown = 100.0, []

        def busctl(c):
            service, method = c[6], c[9]
            if method == "ListNames":
                return json.dumps({"type": "as", "data": [["org.freedesktop.DBus", ":1.5"] + list(players)]})
            if method == "GetAll":
                return json.dumps({"type": "a{sv}", "data": [wrap(players[service])["data"]]})
            return ""

        tools = Tools(busctl=busctl)
        with mock.patch.object(app, "run", tools), mock.patch.object(app.time, "monotonic", lambda: self.time):
            p = app.Playback(lambda *s: shown.append(s))
            for seconds, begin in steps:
                self.time += 0.2
                p.step(seconds, begin)
        return shown, [c[6:] for c in tools.calls if c[9] in ("SetPosition", "Seek")]

    def player(self, status="Playing", at=60, track="/org/chromium/track1", **more):
        return dict({"PlaybackStatus": status, "CanSeek": True, "Position": int(at * 1e6), "Rate": 1.0,
                     "Metadata": {"mpris:length": 600000000, "mpris:trackid": track}}, **more)

    def test_skip(self):
        names = {"org.mpris.MediaPlayer2.a": self.player("Paused"), "org.mpris.MediaPlayer2.b": self.player()}
        shown, sent = self.play(names, (0, True), (30, False), (-10, False), (9999, False))
        self.assertEqual([s[0] for s in shown], [None] * 4)
        self.assertEqual({c[0] for c in sent}, {"org.mpris.MediaPlayer2.b"})
        self.assertEqual(sent[0][3:6], ("SetPosition", "ox", "/org/chromium/track1"))
        for call, wanted in zip(sent, (90.2, 80.4, 599)):
            self.assertAlmostEqual(int(call[6]) / 1e6, wanted, places=2)
        self.assertTrue(shown[2][1])

    def test_player_without_track_name(self):
        _, sent = self.play({"org.mpris.MediaPlayer2.a": self.player("Paused", track="")}, (0, True), (-30, False))
        self.assertEqual(sent[0][3:], ("Seek", "x", "-30000000"))

    def test_problems(self):
        shown, _ = self.play({}, (0, True), (5, False))
        self.assertEqual([s[0] for s in shown], ["Nothing is playing"])
        shown, sent = self.play({"org.mpris.MediaPlayer2.live": self.player(CanSeek=False)}, (0, True), (5, False))
        self.assertEqual(([s[0] for s in shown], sent), (["Can't skip in this player"], []))


class PopupTest(unittest.TestCase):
    def shown(self, desktop, works, *what):
        def busctl(c):
            if c[6] not in works:
                raise app.Failed("unknown service")
            return '{"type":"u","data":[12]}' if c[9] == "Notify" else ""

        tools = Tools(busctl=busctl)
        with mock.patch.object(app, "run", tools), mock.patch.dict(os.environ, XDG_CURRENT_DESKTOP=desktop):
            p = app.Popup()
            getattr(p, what[0])(*what[1:])
            end = time.time() + 2
            while time.time() < end and not any(c[6] in works for c in tools.calls):
                time.sleep(0.005)
            time.sleep(0.02)
        call = tools.calls[-1]
        self.check_signature(call[10], list(call[11:]))
        return call, p

    def check_signature(self, signature, values):
        """Every value the signature asks for is there, and nothing is left over."""
        def eat(s):
            while s:
                if s.startswith("a{sv}"):
                    for _ in range(int(values.pop(0))):
                        values.pop(0)
                        eat(values.pop(0))
                    s = s[5:]
                elif s.startswith("as"):
                    del values[:int(values.pop(0))]
                    s = s[2:]
                else:
                    v = values.pop(0)
                    if s[0] in "iux":
                        int(v)
                    s = s[1:]
        eat(signature)
        self.assertEqual(values, [])

    def test_popups(self):
        kde, cinnamon, other = "org.kde.plasmashell", "org.Cinnamon", "org.freedesktop.Notifications"
        self.assertEqual(self.shown("KDE", [kde], "volume", 42)[0][9:], ("volumeChanged", "i", "42"))
        self.assertEqual(self.shown("KDE", [kde], "brightness", 42)[0][9:], ("brightnessChanged", "i", "42"))
        self.assertIn("1:05 / 10:00", self.shown("KDE", [kde], "seek", None, False, 65, 600)[0])
        self.assertEqual(self.shown("X-Cinnamon", [cinnamon], "volume", 42)[0][9], "ShowOSD")
        call, popup = self.shown("ubuntu:GNOME", [other], "seek", None, True, 3700, 7200)
        self.assertIn("1:01:40 / 2:00:00", call)
        self.assertEqual(popup.notification, 12)     # the next one replaces this one
        self.assertEqual(self.shown("KDE", [other], "volume", 5)[0][9], "Notify")   # KDE's own is missing


class InstallTest(unittest.TestCase):
    def test_logo_and_entries_come_and_go(self):
        with open(os.path.join(HERE, "..", "Logo", "logo.svg")) as f:
            self.assertEqual(app.LOGO, f.read())
        with tempfile.TemporaryDirectory() as home, \
                mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": home + "/config", "XDG_DATA_HOME": home + "/data"}), \
                mock.patch.object(app.os.path, "expanduser", lambda p: home), \
                mock.patch.object(app.os, "access", lambda *a: True), \
                mock.patch.object(app.shutil, "which", lambda name: name), \
                mock.patch.object(app.subprocess, "Popen"), mock.patch("builtins.print"), \
                mock.patch.multiple(app, find_touchpads=lambda: ["pad"], as_admin=lambda *a: True, stop=lambda: False):
            self.assertEqual(app.install(), 0)
            program, logo, *entries = app.user_files()
            with open(logo) as f:
                self.assertEqual(f.read(), app.LOGO)
            self.assertEqual(len(entries), 2)
            for path in entries:
                with open(path) as f:
                    text = f.read()
                self.assertIn("\nIcon=%s\n" % logo, text)
                self.assertIn('\nExec="%s"\n' % program, text)
            self.assertEqual(app.uninstall(), 0)
            self.assertEqual([f for _, _, files in os.walk(home) for f in files], [])


if __name__ == "__main__":
    unittest.main()
