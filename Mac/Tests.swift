// Tests the logic without a trackpad. Changes nothing on this Mac. Run by build.sh.
// Usage: tests [folder]   (saves pictures of the pop-up in the folder)
import AppKit

var failures = 0
func expect(_ ok: Bool, _ what: String, line: Int = #line) {
    if !ok { failures += 1; print("FAILED line \(line): \(what)") }
}
func near(_ a: Double, _ b: Double, _ slack: Double = 0.0001) -> Bool { return abs(a - b) <= slack }

/// Plays finger paths and notes what the gesture reports.
final class Player {
    let gesture = Gesture(aspect: 1.6)
    var edges: [Edge] = [], moved = 0.0, touches = 0, ends = 0, ms = 0.0

    init() {
        gesture.touch = { self.touches += 1 }
        gesture.begin = { self.edges.append($0) }
        gesture.move = { self.moved += $1 }
        gesture.end = { self.ends += 1 }
    }
    func frame(_ fingers: [(Int32, Double, Double)], clicked: Bool = false) {
        ms += 8
        gesture.frame(fingers.map { Finger(id: $0.0, x: $0.1, y: $0.2) }, clicked: clicked, ms: ms)
    }
    func slide(from a: (Double, Double), to b: (Double, Double), steps: Int = 50, lift: Bool = true) {
        for i in 0...steps {
            let t = Double(i) / Double(steps)
            frame([(1, a.0 + (b.0 - a.0) * t, a.1 + (b.1 - a.1) * t)])
        }
        if lift { frame([]) }
    }
}

func testGestures() {
    var p = Player()
    p.slide(from: (0.97, 0.8), to: (0.97, 0.3))
    expect(p.edges == [.right] && p.touches == 1 && p.ends == 1, "right edge starts and ends once")
    expect(near(p.moved, 0.5 - Settings.startMove - Settings.slack), "up is positive and exact, got \(p.moved)")

    p = Player()
    p.slide(from: (0.03, 0.3), to: (0.03, 0.8))
    expect(p.edges == [.left] && near(p.moved, -(0.5 - Settings.startMove - Settings.slack)), "left edge down")

    p = Player()
    p.slide(from: (0.3, 0.96), to: (0.7, 0.96))
    expect(p.edges == [.bottom] && p.moved > 0.1, "bottom edge right")
    let quick = p.moved
    p = Player()
    p.slide(from: (0.3, 0.96), to: (0.7, 0.96), steps: 600)
    expect(p.moved < quick, "slow skips are finer")

    p = Player()
    p.slide(from: (0.5, 0.5), to: (0.97, 0.2))
    expect(p.edges.isEmpty && p.touches == 0, "a slide from the middle is a normal pointer move")
    p.slide(from: (0.97, 0.5), to: (0.5, 0.5))
    expect(p.edges.isEmpty, "moving inwards from the edge is a normal pointer move")

    p = Player()
    p.frame([(1, 0.97, 0.5), (2, 0.6, 0.5)])
    p.slide(from: (0.97, 0.5), to: (0.97, 0.2))
    expect(p.edges.isEmpty, "two fingers scroll")

    p = Player()
    p.frame([(1, 0.97, 0.5)], clicked: true)
    p.slide(from: (0.97, 0.5), to: (0.97, 0.2))
    expect(p.edges.isEmpty, "clicking is left alone")

    p = Player()
    p.slide(from: (0.97, 0.8), to: (0.97, 0.6), lift: false)
    let before = p.moved
    p.frame([(1, 0.97, 0.5), (2, 0.4, 0.4)])
    expect(p.gesture.isActive && p.moved > before, "another finger doesn't stop a slide")
    p.frame([(2, 0.4, 0.4)])
    expect(!p.gesture.isActive && p.ends == 1, "the slide ends with its own finger")

    p = Player()
    p.slide(from: (0.97, 0.8), to: (0.97, 0.6), lift: false)
    let still = p.moved
    for i in 0..<100 { p.frame([(1, 0.97, 0.6 + (i % 2 == 0 ? 0.003 : -0.003))]) }
    expect(abs(p.moved - still) < 0.004, "wobble does nothing")
}

func testRawTouch() {
    let data = UnsafeMutableRawPointer.allocate(byteCount: 3 * RawTouch.size, alignment: 8)
    defer { data.deallocate() }
    data.initializeMemory(as: UInt8.self, repeating: 0, count: 3 * RawTouch.size)
    for (i, state) in [Int32(5), 3, 4].enumerated() {
        let p = data + i * RawTouch.size
        p.storeBytes(of: Int32(i + 7), toByteOffset: RawTouch.id, as: Int32.self)
        p.storeBytes(of: state, toByteOffset: RawTouch.state, as: Int32.self)
        p.storeBytes(of: Float(0.25), toByteOffset: RawTouch.x, as: Float.self)
        p.storeBytes(of: Float(0.75), toByteOffset: RawTouch.y, as: Float.self)
    }
    let f = RawTouch.read(data, count: 3)
    expect(f.map { $0.id } == [7, 9], "hovering fingers are left out")
    expect(f.first.map { near($0.x, 0.25) && near($0.y, 0.25) } ?? false, "y counts from the top")
    expect(RawTouch.read(nil, count: 0).isEmpty, "no fingers")
}

final class FakeLevel: Level {
    var value = 50, sets: [Int] = [], broken = false
    override func get() throws -> Int { if broken { throw Failed("gone") }; return value }
    override func set(_ percent: Int, up: Bool) throws { value = percent; sets.append(percent) }
}

func testLevel() {
    let level = FakeLevel(lowest: 1)
    var shown: [Int] = [], problems: [String] = []
    level.show = { shown.append($0) }
    level.problem = { problems.append($0) }
    func settle() { level.queue.sync {} }
    level.begin(); settle()
    expect(shown == [50] && level.sets.isEmpty, "a touch shows the level without changing it")
    for _ in 0..<10 { level.change(0.25); settle() }
    expect(level.value == 53 || level.value == 52, "small moves add up, got \(level.value)")
    level.change(-500); settle()
    expect(level.value == 1, "stops at the lowest")
    level.change(500); settle()
    expect(level.value == 100, "stops at 100")
    level.value = 30
    level.begin(); level.change(5); settle()
    expect(level.value == 35, "a new slide starts from the real level")
    level.broken = true
    level.begin(); settle()
    expect(problems == ["gone"], "says what is wrong")
}

func testMediaHelper() {
    // On a Mac with nothing playing this must answer cleanly, not hang or crash.
    let remote = MediaRemote()
    defer { remote.close() }
    for _ in 0..<2 {
        do { print("media helper: playing \(try remote.read())") }
        catch let e as Failed { print("media helper: \(e.reason)"); expect(e.reason == "Nothing is playing" || e.reason == "Can't skip in this player", "helper answers") }
        catch { expect(false, "\(error)") }
    }
}

@MainActor func savePictures(_ folder: String) {
    let messages: [(String, Message)] = [("volume", .volume(42)), ("mute", .volume(0)), ("brightness", .brightness(100)),
                                         ("seek", .seek(false, 65, 600)), ("long", .seek(true, 3700, 36000)), ("problem", .problem("Nothing is playing"))]
    let size = PopupView.size, gap: CGFloat = 12
    let sheet = NSImage(size: NSSize(width: size.width + 2 * gap, height: (size.height + gap) * CGFloat(messages.count) + gap + 40))
    sheet.lockFocus()
    NSColor.white.setFill()
    NSRect(origin: .zero, size: sheet.size).fill()
    for (i, entry) in messages.enumerated() {
        let view = PopupView(frame: NSRect(origin: .zero, size: size))
        view.message = entry.1
        guard let picture = view.bitmapImageRepForCachingDisplay(in: view.bounds) else { continue }
        view.cacheDisplay(in: view.bounds, to: picture)
        let place = NSRect(x: gap, y: gap + (size.height + gap) * CGFloat(i), width: size.width, height: size.height)
        NSColor(white: 0.88, alpha: 1).setFill()
        NSBezierPath(roundedRect: place, xRadius: 26, yRadius: 26).fill()
        picture.draw(in: place)
    }
    menuBarLogo().draw(in: NSRect(x: gap, y: sheet.size.height - 40, width: 32, height: 32))
    sheet.unlockFocus()
    if let tiff = sheet.tiffRepresentation, let png = NSBitmapImageRep(data: tiff)?.representation(using: .png, properties: [:]) {
        try? png.write(to: URL(fileURLWithPath: folder + "/popups.png"))
    }
    for entry in messages {
        expect(NSImage(systemSymbolName: entry.1.symbol, accessibilityDescription: nil) != nil, "symbol \(entry.1.symbol) exists")
    }
}

@main struct Tests {
    @MainActor static func main() {
        signal(SIGPIPE, SIG_IGN)
        testGestures()
        testRawTouch()
        testLevel()
        testMediaHelper()
        expect(clockText(65) == "1:05" && clockText(3700) == "1:01:40", "clock")
        _ = NSApplication.shared
        if CommandLine.arguments.count > 1 { savePictures(CommandLine.arguments[1]) }
        _ = Popup()                         // can be created
        print(failures == 0 ? "All tests passed." : "\(failures) checks failed.")
        exit(failures == 0 ? 0 : 1)
    }
}
