// Touchpad Slider for Mac: slide one finger along a trackpad edge.
// Right edge = volume, left edge = brightness, bottom edge = position in the playing video or audio.
//
// Build on a Mac with Xcode's command line tools:  sh Mac/build.sh
// Check what works on this Mac (changes nothing):   TouchpadSlider.app/Contents/MacOS/TouchpadSlider --check
//
// Apple has no public way to read the whole trackpad, set the screen brightness or move another app's playback,
// so those parts use private macOS frameworks. They are looked up while running, so a missing one can't stop the rest.
import AppKit
import CoreAudio
import ServiceManagement

enum Settings {
    static let edgeWidth = 0.08       // left and right strips, as a fraction of trackpad width
    static let bottomHeight = 0.10    // bottom strip, as a fraction of trackpad height
    static let startMove = 0.018      // side travel needed before a slide takes over
    static let bottomStart = 0.03     // the same for the bottom, where pointer moves often start
    static let slack = 0.004          // ignores finger wobble, including the roll as it lifts
    static let levelRange = 110.0     // volume or brightness percent for a full-height slide
    static let seekRange = 200.0      // video or audio seconds for a full-width slide at normal speed
    static let slowGain = 0.5         // slow bottom slides move less, for fine control
    static let fastGain = 1.5         // quick bottom slides move more
}

struct Failed: Error {
    let reason: String
    init(_ reason: String) { self.reason = reason }
}

// MARK: - Gestures

enum Edge { case right, left, bottom }

struct Finger { var id: Int32; var x, y: Double }

/// Decides what the fingers are doing. Positions are fractions 0...1, with y = 0 at the top.
final class Gesture {
    private enum State { case idle, pending, active, ignored }
    private var state = State.idle
    private var edge = Edge.right
    private var id: Int32 = 0
    private var startX = 0.0, startY = 0.0, last = 0.0, lastMs = 0.0, speed = 0.0
    private let aspect: Double                  // trackpad width divided by height

    var touch: () -> Void = {}                  // a finger landed on an edge and might start a slide
    var begin: (Edge) -> Void = { _ in }
    var move: (Edge, Double) -> Void = { _, _ in }   // fraction of the pad; positive = up or right
    var end: () -> Void = {}

    init(aspect: Double) { self.aspect = aspect }

    var isActive: Bool { return state == .active }

    func reset() {
        if state == .active { end() }
        state = .idle
    }

    private func ignore() { reset(); state = .ignored }   // stay out of it until every finger lifts

    /// One trackpad report: every finger now on the pad, and whether the pad is clicked down.
    func frame(_ fingers: [Finger], clicked: Bool, ms: Double) {
        if fingers.isEmpty { reset(); return }
        if clicked { ignore(); return }
        if state == .active {
            // Follow the sliding finger even if another one brushes the pad.
            if let mine = fingers.first(where: { $0.id == id }) { follow(mine, ms) } else { ignore() }
            return
        }
        if fingers.count > 1 { ignore(); return }         // scrolling or pinching
        track(fingers[0], ms)
    }

    private var onSide: Bool { return startX <= Settings.edgeWidth || startX >= 1 - Settings.edgeWidth }
    private var onBottom: Bool { return startY >= 1 - Settings.bottomHeight }

    private func track(_ f: Finger, _ ms: Double) {
        if state == .pending && f.id != id { reset() }
        if state == .idle {
            id = f.id; startX = f.x; startY = f.y
            state = onSide || onBottom ? .pending : .ignored
            if state == .pending { touch() }
        } else if state == .pending {
            let dx = abs(f.x - startX) * aspect, dy = abs(f.y - startY)
            if onSide && dy >= Settings.startMove && dy > dx {
                start(startX <= Settings.edgeWidth ? .left : .right, startY - f.y, Settings.startMove, f, ms)
            } else if onBottom && dx >= Settings.bottomStart && dx > 2 * dy {
                start(.bottom, f.x - startX, Settings.bottomStart / aspect, f, ms)
            } else if max(dx, dy) >= Settings.bottomStart {
                state = .ignored
            }
        }
    }

    private func start(_ e: Edge, _ direction: Double, _ used: Double, _ f: Finger, _ ms: Double) {
        edge = e; state = .active
        last = (e == .bottom ? startX : 1 - startY) + (direction > 0 ? used : -used)
        lastMs = ms; speed = 0.5
        begin(e)
        follow(f, ms)       // count whatever the finger moved past the starting distance
    }

    private func follow(_ f: Finger, _ ms: Double) {
        // The slide trails the finger by a hair, so tiny wobbles do nothing.
        let now = edge == .bottom ? f.x : 1 - f.y
        var moved = 0.0
        if now > last + Settings.slack { moved = now - Settings.slack - last }
        else if now < last - Settings.slack { moved = now + Settings.slack - last }
        last += moved
        let dt = max(1, ms - lastMs)
        lastMs = ms
        speed = 0.7 * speed + 0.3 * abs(moved) / dt * 1000      // pad lengths per second
        if moved == 0 { return }
        // Volume and brightness match the finger exactly. Only skipping speeds up, since videos can be long.
        if edge == .bottom {
            moved *= Settings.slowGain + max(0, min(1, (speed - 0.25) / 1.25)) * (Settings.fastGain - Settings.slowGain)
        }
        move(edge, moved)
    }
}

// MARK: - Private frameworks

/// A private framework whose functions are looked up while running.
final class Framework {
    private let handle: UnsafeMutableRawPointer?

    init(_ name: String) {
        handle = dlopen("/System/Library/PrivateFrameworks/\(name).framework/\(name)", RTLD_LAZY)
    }

    func function<T>(_ name: String, _ type: T.Type) -> T? {
        guard let handle = handle, let symbol = dlsym(handle, name) else { return nil }
        return unsafeBitCast(symbol, to: type)
    }
}

// MARK: - Trackpad

/// One finger as macOS reports it: 96 bytes. Only the start is needed.
enum RawTouch {
    static let size = 96, id = 16, state = 20, x = 32, y = 36

    /// The fingers that are really touching; hovering and lifting ones are left out.
    static func read(_ data: UnsafeRawPointer?, count: Int) -> [Finger] {
        guard let data = data, count > 0 else { return [] }
        return (0..<count).compactMap { i in
            let p = data + i * size
            let state = p.load(fromByteOffset: RawTouch.state, as: Int32.self)
            guard state == 4 || state == 5 else { return nil }
            return Finger(id: p.load(fromByteOffset: id, as: Int32.self),
                          x: Double(p.load(fromByteOffset: x, as: Float.self)),
                          y: 1 - Double(p.load(fromByteOffset: y, as: Float.self)))   // macOS counts from the bottom
        }
    }
}

typealias Device = UnsafeMutableRawPointer
typealias ContactCallback = @convention(c) (Device?, UnsafeMutableRawPointer?, Int32, Double, Int32) -> Int32

final class Trackpads {
    private static let lib = Framework("MultitouchSupport")
    private static let createList = lib.function("MTDeviceCreateList", (@convention(c) () -> Unmanaged<CFArray>?).self)
    private static let register = lib.function("MTRegisterContactFrameCallback", (@convention(c) (Device, ContactCallback) -> Void).self)
    private static let unregister = lib.function("MTUnregisterContactFrameCallback", (@convention(c) (Device, ContactCallback) -> Void).self)
    private static let startDevice = lib.function("MTDeviceStart", (@convention(c) (Device, Int32) -> Int32).self)
    private static let stopDevice = lib.function("MTDeviceStop", (@convention(c) (Device) -> Int32).self)
    private static let deviceID = lib.function("MTDeviceGetDeviceID", (@convention(c) (Device, UnsafeMutablePointer<UInt64>) -> Int32).self)
    private static let surface = lib.function("MTDeviceGetSensorSurfaceDimensions",
        (@convention(c) (Device, UnsafeMutablePointer<Int32>, UnsafeMutablePointer<Int32>) -> Int32).self)

    struct Pad { let device: Device; let id: UInt64; let width, height: Int32 }

    // macOS calls back on its own thread and passes only the device, so the gestures are found through here.
    private static let lock = NSLock()
    private static var gestures: [Device: Gesture] = [:]
    private static var reports = 0

    private var list: CFArray?          // keeps the devices alive
    private var pads: [Pad] = []
    private let configure: (Gesture) -> Void

    init(configure: @escaping (Gesture) -> Void) { self.configure = configure }

    static var reportCount: Int { lock.lock(); defer { lock.unlock() }; return reports }

    static func find() -> (CFArray?, [Pad]) {
        guard let list = createList?()?.takeRetainedValue() else { return (nil, []) }
        var pads: [Pad] = []
        for i in 0..<CFArrayGetCount(list) {
            guard let raw = CFArrayGetValueAtIndex(list, i) else { continue }
            let device = Device(mutating: raw)
            var id: UInt64 = 0, w: Int32 = 0, h: Int32 = 0
            _ = deviceID?(device, &id)
            _ = surface?(device, &w, &h)
            if w > h && h > 0 { pads.append(Pad(device: device, id: id, width: w, height: h)) }   // a Magic Mouse is taller than wide
        }
        return (list, pads)
    }

    private static let callback: ContactCallback = { device, data, count, time, _ in
        guard let device = device else { return 0 }
        Trackpads.lock.lock()
        let gesture = Trackpads.gestures[device]
        Trackpads.reports += 1
        Trackpads.lock.unlock()
        let clicked = CGEventSource.buttonState(.combinedSessionState, button: .left)
            || CGEventSource.buttonState(.combinedSessionState, button: .right)
        gesture?.frame(RawTouch.read(data, count: Int(count)), clicked: clicked, ms: time * 1000)
        return 0
    }

    /// Starts listening. Does nothing if the same trackpads are already in use, unless forced (after sleep).
    func refresh(force: Bool = false) {
        let (newList, found) = Trackpads.find()
        if !force && found.map({ $0.id }) == pads.map({ $0.id }) { return }
        stop()
        list = newList
        pads = found
        for pad in pads {
            let gesture = Gesture(aspect: Double(pad.width) / Double(pad.height))
            configure(gesture)
            Trackpads.lock.lock()
            Trackpads.gestures[pad.device] = gesture
            Trackpads.lock.unlock()
            Trackpads.register?(pad.device, Trackpads.callback)
            _ = Trackpads.startDevice?(pad.device, 0)
        }
    }

    func stop() {
        for pad in pads {
            Trackpads.unregister?(pad.device, Trackpads.callback)
            _ = Trackpads.stopDevice?(pad.device)
        }
        Trackpads.lock.lock()
        Trackpads.gestures = [:]
        Trackpads.lock.unlock()
        pads = []
        list = nil
    }
}

/// Keeps the pointer where it was when the finger landed. Needs no special permission.
final class PointerHold {
    private var place: CGPoint?

    func remember() { place = CGEvent(source: nil)?.location }
    func hold() { if let place = place { CGWarpMouseCursorPosition(place) } }
    func release() {
        hold()
        CGAssociateMouseAndMouseCursorPosition(1)     // otherwise macOS ignores the pointer for a moment after a hold
    }
}

// MARK: - Sliders

/// Adds up movement and handles it on its own queue, so a slow device never delays the trackpad.
class Worker {
    let queue = DispatchQueue(label: "slider", qos: .userInteractive)
    private let lock = NSLock()
    private var pending = 0.0, fresh = false, waiting = false

    func begin() { post(0, true) }          // call at the start of each slide, then change() as it moves
    func change(_ amount: Double) { post(amount, false) }

    private func post(_ amount: Double, _ begin: Bool) {
        lock.lock()
        defer { lock.unlock() }
        pending += amount
        fresh = fresh || begin
        if waiting { return }
        waiting = true
        queue.async { self.work() }
    }

    private func work() {
        lock.lock()
        let (amount, begin) = (pending, fresh)
        pending = 0; fresh = false; waiting = false
        lock.unlock()
        step(amount, begin)
    }

    func step(_ amount: Double, _ begin: Bool) {}
}

/// A percentage that follows the finger.
class Level: Worker {
    let lowest: Double
    var show: (Int) -> Void = { _ in }
    var problem: (String) -> Void = { _ in }
    private var level = 0, exact = 0.0, known = false

    init(lowest: Double) { self.lowest = lowest }

    func get() throws -> Int { throw Failed("not available") }
    func set(_ percent: Int, up: Bool) throws {}

    override func step(_ amount: Double, _ begin: Bool) {
        do {
            if begin || !known {            // something else may have changed it
                level = try get()
                exact = Double(level)
                known = true
            }
            exact = max(lowest, min(100, exact + amount))
            let target = Int(exact.rounded())
            let changed = target != level
            if changed { try set(target, up: target > level) }
            level = target
            if begin || changed { show(target) }
        } catch {
            known = false                   // e.g. an HDMI screen as the speaker, or the lid closed
            if begin { problem((error as? Failed)?.reason ?? "Not available") }
        }
    }
}

final class Volume: Level {
    private var device = AudioObjectID(0)

    init() { super.init(lowest: 0) }

    private func address(_ selector: AudioObjectPropertySelector, _ scope: AudioObjectPropertyScope = kAudioDevicePropertyScopeOutput)
        -> AudioObjectPropertyAddress {
        return AudioObjectPropertyAddress(mSelector: selector, mScope: scope, mElement: 0)
    }
    private var levelAddress: AudioObjectPropertyAddress { return address(0x766D7663) }    // 'vmvc', the volume the menu bar slider uses
    private var muteAddress: AudioObjectPropertyAddress { return address(kAudioDevicePropertyMute) }

    override func get() throws -> Int {
        var where_ = address(kAudioHardwarePropertyDefaultOutputDevice, kAudioObjectPropertyScopeGlobal)
        var size = UInt32(MemoryLayout<AudioObjectID>.size)
        device = 0
        guard AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &where_, 0, nil, &size, &device) == noErr, device != 0 else {
            throw Failed("No speakers found")
        }
        var value = Float32(0), at = levelAddress
        size = UInt32(MemoryLayout<Float32>.size)
        guard AudioObjectHasProperty(device, &at), AudioObjectGetPropertyData(device, &at, 0, nil, &size, &value) == noErr else {
            throw Failed("This sound output has no volume control")
        }
        return max(0, min(100, Int((value * 100).rounded())))
    }

    override func set(_ percent: Int, up: Bool) throws {
        var value = Float32(percent) / 100, at = levelAddress
        guard AudioObjectSetPropertyData(device, &at, 0, nil, UInt32(MemoryLayout<Float32>.size), &value) == noErr else {
            throw Failed("Can't change the volume")
        }
        var off = UInt32(0), m = muteAddress
        if up && AudioObjectHasProperty(device, &m) {           // turning it up unmutes, like the volume keys
            _ = AudioObjectSetPropertyData(device, &m, 0, nil, UInt32(MemoryLayout<UInt32>.size), &off)
        }
    }
}

/// The built-in screen's brightness.
final class Brightness: Level {
    private static let lib = Framework("DisplayServices")
    private static let read = lib.function("DisplayServicesGetBrightness", (@convention(c) (CGDirectDisplayID, UnsafeMutablePointer<Float>) -> Int32).self)
    private static let write = lib.function("DisplayServicesSetBrightness", (@convention(c) (CGDirectDisplayID, Float) -> Int32).self)
    private var screen = CGDirectDisplayID(0)

    init() { super.init(lowest: 1) }        // 0 turns the screen's light off completely

    override func get() throws -> Int {
        var ids = [CGDirectDisplayID](repeating: 0, count: 16), count: UInt32 = 0
        CGGetOnlineDisplayList(16, &ids, &count)
        guard let builtIn = ids.prefix(Int(count)).first(where: { CGDisplayIsBuiltin($0) != 0 }) else {
            throw Failed("Only the built-in screen can be changed")
        }
        screen = builtIn
        var value = Float(0)
        guard let read = Brightness.read, read(screen, &value) == 0 else { throw Failed("Can't read the brightness") }
        return max(0, min(100, Int((value * 100).rounded())))
    }

    override func set(_ percent: Int, up: Bool) throws {
        guard let write = Brightness.write, write(screen, Float(percent) / 100) == 0 else { throw Failed("Can't change the brightness") }
    }
}

// MARK: - Skipping

struct NowPlaying: Decodable, Equatable { var length, position, rate: Double }

/// Reads and moves the system's "Now Playing" position. Since macOS 15.4 only Apple's own programs may read it,
/// so this asks osascript, the script runner that comes with macOS.
final class MediaRemote {
    private static let lib = Framework("MediaRemote")
    private static let setElapsed = lib.function("MRMediaRemoteSetElapsedTime", (@convention(c) (Double) -> Void).self)

    static let script = """
    ObjC.import('Foundation');
    $.NSBundle.bundleWithPath('/System/Library/PrivateFrameworks/MediaRemote.framework').load;
    var input = $.NSFileHandle.fileHandleWithStandardInput, output = $.NSFileHandle.fileHandleWithStandardOutput;
    function number(info, key) {
        var v = info.objectForKey('kMRMediaRemoteNowPlayingInfo' + key);
        return v.isNil() ? null : Number(ObjC.unwrap(v));
    }
    function read() {
        var item = $.NSClassFromString('MRNowPlayingRequest').localNowPlayingItem;
        if (item.isNil()) return 'null';
        var info = item.nowPlayingInfo;
        if (info.isNil()) return 'null';
        var length = number(info, 'Duration'), at = number(info, 'ElapsedTime'), rate = number(info, 'PlaybackRate') || 0;
        if (!(length > 0) || at === null) return JSON.stringify({length: 0, position: 0, rate: 0});
        var stamp = info.objectForKey('kMRMediaRemoteNowPlayingInfoTimestamp');
        if (rate && !stamp.isNil()) at += Math.max(0, -Number(stamp.timeIntervalSinceNow)) * rate;
        return JSON.stringify({length: length, position: Math.min(length, at), rate: rate});
    }
    function answer(line) {
        try {
            if (line === 'get') return read();
            ObjC.bindFunction('MRMediaRemoteSetElapsedTime', ['void', ['double']]);
            $.MRMediaRemoteSetElapsedTime(Number(line));
            return 'ok';
        } catch (e) { return 'failed'; }
    }
    while (true) {
        var data = input.availableData;
        if (Number(data.length) === 0) break;
        var lines = ObjC.unwrap($.NSString.alloc.initWithDataEncoding(data, 4)).split('\\n');
        for (var i = 0; i < lines.length; i++)
            if (lines[i]) output.writeData($(answer(lines[i]) + '\\n').dataUsingEncoding(4));
    }
    """

    private var helper: Process?, toHelper: FileHandle?, fromHelper: FileHandle?

    func read() throws -> NowPlaying {
        guard let line = ask("get"), line != "failed" else { throw Failed("macOS didn't share what is playing") }
        guard let now = try? JSONDecoder().decode(NowPlaying?.self, from: Data(line.utf8)) else { throw Failed("Nothing is playing") }
        guard now.length > 0 else { throw Failed("Can't skip in this player") }
        return now
    }

    func move(to seconds: Double) throws {
        if ask(String(format: "%.3f", seconds)) == "ok" { return }
        guard let set = MediaRemote.setElapsed else { throw Failed("Can't skip in this player") }
        set(seconds)
    }

    func close() {
        try? toHelper?.close()
        helper?.terminate()
        helper = nil
    }

    private func start() -> Bool {
        if let helper = helper, helper.isRunning { return true }
        let p = Process(), input = Pipe(), output = Pipe()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/osascript")
        p.arguments = ["-l", "JavaScript", "-e", MediaRemote.script]
        p.standardInput = input
        p.standardOutput = output
        p.standardError = FileHandle.nullDevice
        guard (try? p.run()) != nil else { return false }
        (helper, toHelper, fromHelper) = (p, input.fileHandleForWriting, output.fileHandleForReading)
        return true
    }

    /// Sends one line to the helper and waits up to 3 seconds for its one-line answer.
    private func ask(_ line: String) -> String? {
        guard start(), let to = toHelper, let from = fromHelper else { return nil }
        let bytes = Array((line + "\n").utf8)
        var answer: [UInt8] = []
        if write(to.fileDescriptor, bytes, bytes.count) == bytes.count {
            let limit = Date().addingTimeInterval(3)
            var buffer = [UInt8](repeating: 0, count: 1024)
            while limit.timeIntervalSinceNow > 0 {
                var wait = pollfd(fd: from.fileDescriptor, events: Int16(POLLIN), revents: 0)
                guard poll(&wait, 1, Int32(limit.timeIntervalSinceNow * 1000)) > 0 else { break }
                let n = Darwin.read(from.fileDescriptor, &buffer, buffer.count)
                if n <= 0 { break }
                answer += buffer[0..<n]
                if answer.last == 10 { return String(decoding: answer.dropLast(), as: UTF8.self) }
            }
        }
        close()                             // stuck or gone: start again next time
        return nil
    }
}

final class Playback: Worker {
    var show: (_ back: Bool, _ position: Double, _ length: Double) -> Void = { _, _, _ in }
    var problem: (String) -> Void = { _ in }
    let remote = MediaRemote()
    private var now: NowPlaying?, at = 0.0, sent = -100.0, unsent = false, scheduled = false

    private var clock: Double { return ProcessInfo.processInfo.systemUptime }

    override func step(_ seconds: Double, _ begin: Bool) {
        do {
            // Right after a skip the player may still report its old position, so keep our own.
            if begin && (now == nil || clock - sent > 1.5) {
                now = nil
                now = try remote.read()
                at = clock
            }
            guard now != nil else { return }
            if seconds != 0 {
                catchUp()
                now!.position = max(0, min(max(0, now!.length - 1), now!.position + seconds))   // stop just short of the end
                unsent = true
            }
            if begin || seconds != 0 { show(seconds < 0, now!.position, now!.length) }
            try send()
        } catch { fail(error) }
    }

    private func catchUp() {
        now!.position = max(0, min(now!.length, now!.position + (clock - at) * now!.rate))
        at = clock
    }

    private func send() throws {
        guard unsent, now != nil else { return }
        let wait = sent + 0.1 - clock       // do not flood the player
        if wait > 0 {
            if scheduled { return }
            scheduled = true
            queue.asyncAfter(deadline: .now() + wait) {
                self.scheduled = false
                do { try self.send() } catch { self.fail(error) }
            }
            return
        }
        catchUp()
        unsent = false
        sent = clock
        try remote.move(to: now!.position)
    }

    private func fail(_ error: Error) {
        now = nil
        unsent = false
        problem((error as? Failed)?.reason ?? "Can't skip in this player")
    }
}

// MARK: - Pop-up

func clockText(_ seconds: Double) -> String {
    let s = Int(max(0, seconds))
    return s >= 3600 ? String(format: "%d:%02d:%02d", s / 3600, s / 60 % 60, s % 60) : String(format: "%d:%02d", s / 60, s % 60)
}

struct Message {
    var symbol: String
    var fraction: Double?                   // nil = no bar, only text
    var text: String

    static func volume(_ p: Int) -> Message {
        let s = p == 0 ? "speaker.slash.fill" : p < 34 ? "speaker.wave.1.fill" : p < 67 ? "speaker.wave.2.fill" : "speaker.wave.3.fill"
        return Message(symbol: s, fraction: Double(p) / 100, text: "\(p)")
    }
    static func brightness(_ p: Int) -> Message {
        return Message(symbol: p < 50 ? "sun.min.fill" : "sun.max.fill", fraction: Double(p) / 100, text: "\(p)")
    }
    static func seek(_ back: Bool, _ position: Double, _ length: Double) -> Message {
        return Message(symbol: back ? "backward.fill" : "forward.fill", fraction: length > 0 ? position / length : 0,
                       text: clockText(position) + " / " + clockText(length))
    }
    static func problem(_ text: String) -> Message { return Message(symbol: "exclamationmark.triangle.fill", fraction: nil, text: text) }
}

@MainActor final class PopupView: NSView {
    static let size = NSSize(width: 300, height: 52)
    var message = Message.volume(0) { didSet { needsDisplay = true } }

    override func draw(_ dirtyRect: NSRect) {
        let config = NSImage.SymbolConfiguration(pointSize: 18, weight: .medium)
            .applying(NSImage.SymbolConfiguration(paletteColors: [.labelColor]))
        if let image = NSImage(systemSymbolName: message.symbol, accessibilityDescription: nil)?.withSymbolConfiguration(config) {
            image.draw(in: NSRect(x: 31 - image.size.width / 2, y: bounds.midY - image.size.height / 2,
                                  width: image.size.width, height: image.size.height))
        }
        let text = NSAttributedString(string: message.text, attributes: [
            .font: NSFont.monospacedDigitSystemFont(ofSize: 13, weight: .medium), .foregroundColor: NSColor.labelColor])
        let size = text.size()
        guard let fraction = message.fraction else {
            text.draw(at: NSPoint(x: 54, y: bounds.midY - size.height / 2))
            return
        }
        text.draw(at: NSPoint(x: bounds.maxX - 18 - size.width, y: bounds.midY - size.height / 2))
        // Room for "100" at least, so the bar doesn't change length as the number does.
        let track = NSRect(x: 54, y: bounds.midY - 3, width: bounds.width - 54 - 30 - max(26, size.width), height: 6)
        NSColor.labelColor.withAlphaComponent(0.2).setFill()
        NSBezierPath(roundedRect: track, xRadius: 3, yRadius: 3).fill()
        var filled = track
        filled.size.width = track.width * max(0, min(1, fraction))
        NSColor.labelColor.setFill()
        if filled.width > 0 { NSBezierPath(roundedRect: filled, xRadius: min(3, filled.width / 2), yRadius: 3).fill() }
    }
}

@MainActor final class Popup: NSObject {
    private let panel: NSPanel
    private let view = PopupView(frame: NSRect(origin: .zero, size: PopupView.size))
    private var timer: Timer?

    override init() {
        panel = NSPanel(contentRect: NSRect(origin: .zero, size: PopupView.size), styleMask: [.borderless, .nonactivatingPanel],
                        backing: .buffered, defer: false)
        super.init()
        panel.level = .screenSaver
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = true
        panel.ignoresMouseEvents = true
        panel.hidesOnDeactivate = false
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary, .ignoresCycle]
        let glass = NSVisualEffectView(frame: view.frame)
        glass.material = .hudWindow
        glass.state = .active
        glass.wantsLayer = true
        glass.layer?.cornerRadius = PopupView.size.height / 2
        glass.layer?.masksToBounds = true
        glass.addSubview(view)
        panel.contentView = glass
    }

    func show(_ message: Message) {
        view.message = message
        let mouse = NSEvent.mouseLocation
        if let screen = NSScreen.screens.first(where: { $0.frame.contains(mouse) }) ?? NSScreen.main {
            panel.setFrameOrigin(NSPoint(x: screen.frame.midX - PopupView.size.width / 2, y: screen.frame.minY + 120))
        }
        panel.alphaValue = 1
        panel.orderFrontRegardless()
        timer?.invalidate()
        timer = Timer.scheduledTimer(timeInterval: 1.3, target: self, selector: #selector(hide), userInfo: nil, repeats: false)
    }

    @objc private func hide() { panel.orderOut(nil) }
}

// MARK: - App

/// The logo for the menu bar: a small trackpad with its three coloured edges.
func menuBarLogo() -> NSImage {
    return NSImage(size: NSSize(width: 16, height: 16), flipped: true) { _ in
        func fill(_ rgb: UInt32, _ x: CGFloat, _ y: CGFloat, _ w: CGFloat, _ h: CGFloat) {
            NSColor(srgbRed: CGFloat(rgb >> 16) / 255, green: CGFloat(rgb >> 8 & 255) / 255, blue: CGFloat(rgb & 255) / 255, alpha: 1).setFill()
            NSRect(x: x, y: y, width: w, height: h).fill()
        }
        NSBezierPath(roundedRect: NSRect(x: 0, y: 0, width: 16, height: 16), xRadius: 3.5, yRadius: 3.5).addClip()
        fill(0x25232D, 0, 0, 16, 16)
        fill(0xFFC62E, 0, 0, 4, 11)
        fill(0xFF5A36, 12, 0, 4, 11)
        fill(0x4A6CFF, 0, 12, 16, 4)
        return true
    }
}

@MainActor final class AppController: NSObject, NSApplicationDelegate, NSMenuDelegate {
    private let popup = Popup()
    private let volume = Volume(), brightness = Brightness(), playback = Playback()
    private var trackpads: Trackpads!
    private var item: NSStatusItem!
    private let login = NSMenuItem(title: "Start at Login", action: #selector(toggleLogin), keyEquivalent: "")

    func applicationDidFinishLaunching(_ notification: Notification) {
        signal(SIGPIPE, SIG_IGN)            // a helper that quits must not take the app with it
        let menu = NSMenu()
        menu.delegate = self
        login.target = self
        menu.addItem(login)
        menu.addItem(.separator())
        menu.addItem(NSMenuItem(title: "Quit Touchpad Slider", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q"))
        item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        item.button?.image = menuBarLogo()
        item.button?.toolTip = "Touchpad Slider: right volume, left brightness, bottom skip"
        item.menu = menu

        let popup = self.popup
        func display(_ message: Message) { DispatchQueue.main.async { popup.show(message) } }
        volume.show = { display(.volume($0)) }
        brightness.show = { display(.brightness($0)) }
        playback.show = { display(.seek($0, $1, $2)) }
        for level in [volume, brightness] as [Level] { level.problem = { display(.problem($0)) } }
        playback.problem = { display(.problem($0)) }

        let volume = self.volume, brightness = self.brightness, playback = self.playback
        trackpads = Trackpads { gesture in
            let pointer = PointerHold()
            func slider(_ edge: Edge) -> Worker { return edge == .right ? volume : edge == .left ? brightness : playback }
            gesture.touch = { pointer.remember() }
            gesture.begin = { pointer.hold(); slider($0).begin() }
            gesture.move = { edge, distance in
                pointer.hold()
                slider(edge).change(distance * (edge == .bottom ? Settings.seekRange : Settings.levelRange))
            }
            gesture.end = { pointer.release() }
        }
        trackpads.refresh()
        if Trackpads.find().1.isEmpty { popup.show(.problem("No trackpad found yet")) }
        // Notices a trackpad that is connected later, and starts again after sleep.
        Timer.scheduledTimer(timeInterval: 10, target: self, selector: #selector(look), userInfo: nil, repeats: true)
        NSWorkspace.shared.notificationCenter.addObserver(self, selector: #selector(woke), name: NSWorkspace.didWakeNotification, object: nil)
    }

    func applicationWillTerminate(_ notification: Notification) {
        trackpads.stop()
        CGAssociateMouseAndMouseCursorPosition(1)
        playback.remote.close()
    }

    @objc private func look() { trackpads.refresh() }
    @objc private func woke() { perform(#selector(restart), with: nil, afterDelay: 1) }
    @objc private func restart() { trackpads.refresh(force: true) }

    // Read again each time, because it can also be changed in System Settings.
    func menuNeedsUpdate(_ menu: NSMenu) { login.state = SMAppService.mainApp.status == .enabled ? .on : .off }

    @objc private func toggleLogin() {
        do {
            if SMAppService.mainApp.status == .enabled { try SMAppService.mainApp.unregister() } else { try SMAppService.mainApp.register() }
            if SMAppService.mainApp.status == .requiresApproval { SMAppService.openSystemSettingsLoginItems() }
        } catch {
            let alert = NSAlert()
            alert.messageText = "macOS didn't allow this change."
            alert.informativeText = error.localizedDescription
            alert.runModal()
        }
    }
}

/// Reports what works on this Mac. Changes nothing.
func check() -> Int32 {
    var ok = true
    func line(_ name: String, _ test: () throws -> String) {
        do { print("ok       \(name): \(try test())") }
        catch { ok = false; print("PROBLEM  \(name): \((error as? Failed)?.reason ?? "\(error)")") }
    }
    print("macOS \(ProcessInfo.processInfo.operatingSystemVersionString)")
    let trackpads = Trackpads { _ in }
    line("Trackpad") {
        let pads = Trackpads.find().1
        if pads.isEmpty { throw Failed("none found") }
        return pads.map { "\($0.width / 100) x \($0.height / 100) mm" }.joined(separator: ", ")
    }
    line("Volume") { "\(try Volume().get())%" }
    line("Brightness") { "\(try Brightness().get())%" }
    print("Slide a finger around the trackpad now (5 seconds)...")
    trackpads.refresh()
    Thread.sleep(forTimeInterval: 5)
    trackpads.stop()
    line("Touches") {
        if Trackpads.reportCount == 0 { throw Failed("nothing was received") }
        return "\(Trackpads.reportCount) reports"
    }
    let remote = MediaRemote()              // not counted as a problem: often nothing is playing
    do {
        let now = try remote.read()
        print("ok       Playing: \(clockText(now.position)) / \(clockText(now.length))")
    } catch { print("note     Playing: \((error as? Failed)?.reason ?? "\(error)")") }
    remote.close()
    return ok ? 0 : 1
}

#if !TESTS
@main struct Main {
    @MainActor static func main() {
        signal(SIGPIPE, SIG_IGN)
        if CommandLine.arguments.contains("--check") { exit(check()) }
        let app = NSApplication.shared, controller = AppController()
        app.delegate = controller
        app.setActivationPolicy(.accessory)     // menu bar only, no Dock icon
        withExtendedLifetime(controller) { app.run() }
    }
}
#endif
