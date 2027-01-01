import Foundation
import AppKit
import CoreGraphics
import CoreMedia
import CoreVideo
import VideoToolbox
import ApplicationServices
import ImageIO
import UniformTypeIdentifiers
import ScreenCaptureKit

// Alfred's hands on macOS: sees every screen and works the mouse and keyboard.
//
// Started by core/alfredo/hands.py for as long as Alfred is using the computer, and spoken to in
// JSON lines (one request, one answer, plus async events: taken, closed, missing).
// Performance design:
// - Persistent SCStream per display (macOS 14+) keeps the latest GPU-scaled CVPixelBuffer hot in
//   memory for ~10-20ms screenshots and <1ms zero-JPEG luma change detection in `quiet`.
// - Cached SCContentFilter avoids repeated WindowServer SCShareableContent enumeration.
// - Instant human-comes-first takeback (<10ms): tagged synthetic events (ALFRED_TAG) + 25ms echo
//   guard + 10ms interruptible micro-sleeps + skip wasted screenshot when `taken`.

private let MAX_WIDTH: Double = 1024.0      // crisp UI readability at ~3x smaller JPEG payload than 1280 q=0.82
private let JPEG_QUALITY: Double = 0.68
private let OURS: Double = 0.025            // 25ms echo window for post-warp mouseMoved (synthetic events carry ALFRED_TAG)
private let ALFRED_TAG: Int64 = 0x414C4652  // "ALFR" — marks our own synthetic CGEvents

private let TERMINAL_RE = try! NSRegularExpression(
    pattern: "ptyxis|terminal|iterm|console|konsole|kitty|alacritty|wezterm|foot|xterm|tilix|terminator|guake|ghostty|warp|tmux|hyper|tabby|rio",
    options: [.caseInsensitive]
)
private let ALFRED_RE = try! NSRegularExpression(
    pattern: "alfred",
    options: [.caseInsensitive]
)

// MARK: - Monotonic clock & JSON stdout

private func monoNow() -> Double {
    ProcessInfo.processInfo.systemUptime
}

private let outLock = NSLock()

private func put(_ obj: [String: Any]) {
    outLock.lock()
    defer { outLock.unlock() }
    guard let data = try? JSONSerialization.data(withJSONObject: obj, options: []),
          let line = String(data: data, encoding: .utf8) else { return }
    FileHandle.standardOutput.write(Data((line + "\n").utf8))
}

// MARK: - Errors

private enum HandsErr: Error, LocalizedError {
    case taken
    case message(String)

    var errorDescription: String? {
        switch self {
        case .taken: return "taken"
        case .message(let s): return s
        }
    }
}

// MARK: - Key mapping (macOS ANSI virtual keycodes)

private enum KeyMap {
    static let modifiers: [String: (CGKeyCode, CGEventFlags)] = [
        "cmd": (55, .maskCommand),
        "command": (55, .maskCommand),
        "super": (55, .maskCommand),
        "win": (55, .maskCommand),
        "meta": (55, .maskCommand),
        "ctrl": (59, .maskControl),
        "control": (59, .maskControl),
        "alt": (58, .maskAlternate),
        "option": (58, .maskAlternate),
        "opt": (58, .maskAlternate),
        "shift": (56, .maskShift),
    ]

    static let named: [String: CGKeyCode] = [
        "enter": 36, "return": 36,
        "tab": 48,
        "space": 49,
        "backspace": 51,
        "esc": 53, "escape": 53,
        "delete": 117, "del": 117, "forwarddelete": 117,
        "home": 115, "end": 119,
        "pageup": 116, "pagedown": 121,
        "left": 123, "right": 124, "down": 125, "up": 126,
        "insert": 114, "help": 114,
        "f1": 122, "f2": 120, "f3": 99, "f4": 118,
        "f5": 96, "f6": 97, "f7": 98, "f8": 100,
        "f9": 101, "f10": 109, "f11": 103, "f12": 111,
        "plus": 24, "minus": 27,
    ]

    static let chars: [Character: (CGKeyCode, Bool)] = [
        "a": (0, false), "s": (1, false), "d": (2, false), "f": (3, false),
        "h": (4, false), "g": (5, false), "z": (6, false), "x": (7, false),
        "c": (8, false), "v": (9, false), "b": (11, false), "q": (12, false),
        "w": (13, false), "e": (14, false), "r": (15, false), "y": (16, false),
        "t": (17, false), "1": (18, false), "2": (19, false), "3": (20, false),
        "4": (21, false), "6": (22, false), "5": (23, false), "=": (24, false),
        "9": (25, false), "7": (26, false), "-": (27, false), "8": (28, false),
        "0": (29, false), "]": (30, false), "o": (31, false), "u": (32, false),
        "[": (33, false), "i": (34, false), "p": (35, false), "l": (37, false),
        "j": (38, false), "'": (39, false), "k": (40, false), ";": (41, false),
        "\\": (42, false), ",": (43, false), "/": (44, false), "n": (45, false),
        "m": (46, false), ".": (47, false), "`": (50, false), " ": (49, false),
        "!": (18, true), "@": (19, true), "#": (20, true), "$": (21, true),
        "%": (23, true), "^": (22, true), "&": (26, true), "*": (28, true),
        "(": (25, true), ")": (29, true), "_": (27, true), "+": (24, true),
        "{": (33, true), "}": (30, true), "|": (42, true), ":": (41, true),
        "\"": (39, true), "<": (43, true), ">": (47, true), "?": (44, true),
        "~": (50, true),
    ]

    static func resolve(_ part: String) -> (code: CGKeyCode, flag: CGEventFlags, isMod: Bool)? {
        let low = part.trimmingCharacters(in: .whitespaces).lowercased()
        if let m = modifiers[low] {
            return (m.0, m.1, true)
        }
        if let code = named[low] {
            return (code, [], false)
        }
        if part.count == 1, let ch = part.first {
            if let mapped = chars[Character(low)] {
                let extraShift: CGEventFlags = (mapped.1 || ch.isUppercase) ? .maskShift : []
                return (mapped.0, extraShift, false)
            }
            if let mapped = chars[ch] {
                return (mapped.0, mapped.1 ? .maskShift : [], false)
            }
        }
        return nil
    }
}

// MARK: - Display model & image utilities

private final class DisplayInfo {
    let displayID: CGDirectDisplayID
    let index: Int          // 1-based display index
    var bounds: CGRect      // global CoreGraphics coordinates (points)
    var shownWidth: Int = 0
    var shownHeight: Int = 0
    var lastFrameAt: Double = 0.0
    var markLuma: [UInt8]? = nil

    init(displayID: CGDirectDisplayID, index: Int, bounds: CGRect) {
        self.displayID = displayID
        self.index = index
        self.bounds = bounds
    }
}

private func targetSize(for bounds: CGRect, fallbackW: Double, fallbackH: Double, maxWidth: Double = MAX_WIDTH) -> (Int, Int) {
    let bw = max(1.0, bounds.width > 0 ? bounds.width : fallbackW)
    let bh = max(1.0, bounds.height > 0 ? bounds.height : fallbackH)
    if bw > maxWidth {
        let w = Int(maxWidth) & ~1
        let h = max(2, Int((bh * Double(w) / bw).rounded()) & ~1)
        return (w, h)
    }
    return (max(2, Int(bw.rounded()) & ~1), max(2, Int(bh.rounded()) & ~1))
}

private func jpegData(from image: CGImage, maxWidth: Double = MAX_WIDTH, quality: Double = JPEG_QUALITY) -> (Int, Int, Data)? {
    let srcW = Double(image.width)
    let srcH = Double(image.height)
    guard srcW > 0, srcH > 0 else { return nil }

    let outImage: CGImage
    let outW: Int
    let outH: Int
    if srcW > maxWidth + 2.0 {
        outW = Int(maxWidth)
        outH = max(1, Int((srcH * maxWidth / srcW).rounded()))
        guard let cs = CGColorSpace(name: CGColorSpace.sRGB),
              let ctx = CGContext(
                data: nil,
                width: outW,
                height: outH,
                bitsPerComponent: 8,
                bytesPerRow: 0,
                space: cs,
                bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue
              ) else { return nil }
        ctx.interpolationQuality = .medium
        ctx.draw(image, in: CGRect(x: 0, y: 0, width: outW, height: outH))
        guard let scaled = ctx.makeImage() else { return nil }
        outImage = scaled
    } else {
        outW = image.width
        outH = image.height
        outImage = image
    }

    let data = NSMutableData()
    guard let dest = CGImageDestinationCreateWithData(data as CFMutableData, UTType.jpeg.identifier as CFString, 1, nil) else {
        return nil
    }
    let opts: [CFString: Any] = [kCGImageDestinationLossyCompressionQuality: quality]
    CGImageDestinationAddImage(dest, outImage, opts as CFDictionary)
    guard CGImageDestinationFinalize(dest) else { return nil }
    return (outW, outH, data as Data)
}

/// Ultra-fast 64x36 luma sampling directly from a BGRA CVPixelBuffer (<0.2ms, zero allocations beyond 2304 bytes).
private func luma64x36(from pixelBuffer: CVPixelBuffer) -> [UInt8]? {
    guard CVPixelBufferLockBaseAddress(pixelBuffer, .readOnly) == kCVReturnSuccess else { return nil }
    defer { CVPixelBufferUnlockBaseAddress(pixelBuffer, .readOnly) }
    guard let base = CVPixelBufferGetBaseAddress(pixelBuffer) else { return nil }
    let srcW = CVPixelBufferGetWidth(pixelBuffer)
    let srcH = CVPixelBufferGetHeight(pixelBuffer)
    let stride = CVPixelBufferGetBytesPerRow(pixelBuffer)
    guard srcW > 0, srcH > 0, stride >= srcW * 4 else { return nil }

    let w = 64, h = 36
    var out = [UInt8](repeating: 0, count: w * h)
    let ptr = base.assumingMemoryBound(to: UInt8.self)
    for y in 0..<h {
        let sy = (y * srcH) / h
        let row = ptr.advanced(by: sy * stride)
        let outRow = y * w
        for x in 0..<w {
            let sx = ((x * srcW) / w) * 4
            // BGRA8888: B=0, G=1, R=2
            let b = Int(row[sx])
            let g = Int(row[sx + 1])
            let r = Int(row[sx + 2])
            out[outRow + x] = UInt8((r * 77 + g * 150 + b * 29) >> 8)
        }
    }
    return out
}

private func luma64x36(from image: CGImage) -> [UInt8] {
    let w = 64
    let h = 36
    var pixels = [UInt8](repeating: 0, count: w * h)
    let cs = CGColorSpaceCreateDeviceGray()
    pixels.withUnsafeMutableBytes { buf in
        if let ctx = CGContext(
            data: buf.baseAddress,
            width: w,
            height: h,
            bitsPerComponent: 8,
            bytesPerRow: w,
            space: cs,
            bitmapInfo: CGImageAlphaInfo.none.rawValue
        ) {
            ctx.interpolationQuality = .low
            ctx.draw(image, in: CGRect(x: 0, y: 0, width: w, height: h))
        }
    }
    return pixels
}

private func cgImage(from pixelBuffer: CVPixelBuffer) -> CGImage? {
    var cgImg: CGImage?
    let status = VTCreateCGImageFromCVPixelBuffer(pixelBuffer, options: nil, imageOut: &cgImg)
    if status == noErr, let img = cgImg {
        return img
    }
    return nil
}

private func diffRatio(_ a: [UInt8], _ b: [UInt8]) -> Double {
    let n = min(a.count, b.count)
    guard n > 0 else { return 0.0 }
    var diff = 0
    for i in 0..<n {
        let d = Int(a[i]) - Int(b[i])
        if d > 20 || d < -20 { diff += 1 }
    }
    return Double(diff) / Double(n)
}

// MARK: - High-speed ScreenCaptureKit cache + persistent SCStream (macOS 14+)

@available(macOS 14.0, *)
private final class DisplayStreamRunner: NSObject, SCStreamOutput, SCStreamDelegate {
    private let lock = NSLock()
    private var latestBuffer: CVPixelBuffer?
    private var latestAt: Double = 0.0
    private var stream: SCStream?
    private let queue = DispatchQueue(label: "com.alfredo.hands.sck.frame", qos: .userInteractive)

    func start(filter: SCContentFilter, width: Int, height: Int) {
        let cfg = SCStreamConfiguration()
        cfg.width = width
        cfg.height = height
        cfg.showsCursor = true
        cfg.capturesAudio = false
        cfg.scalesToFit = true
        cfg.pixelFormat = kCVPixelFormatType_32BGRA
        cfg.queueDepth = 2
        cfg.minimumFrameInterval = CMTime(value: 1, timescale: 12)  // up to 12 FPS only when display updates

        let s = SCStream(filter: filter, configuration: cfg, delegate: self)
        do {
            try s.addStreamOutput(self, type: .screen, sampleHandlerQueue: queue)
            lock.lock()
            self.stream = s
            lock.unlock()
            Task {
                try? await s.startCapture()
            }
        } catch {
            // Fall back to cached SCScreenshotManager cleanly.
        }
    }

    func stop() {
        lock.lock()
        let s = stream
        stream = nil
        latestBuffer = nil
        latestAt = 0.0
        lock.unlock()
        if let s {
            Task { try? await s.stopCapture() }
        }
    }

    func stream(_ stream: SCStream, didOutputSampleBuffer sampleBuffer: CMSampleBuffer, of type: SCStreamOutputType) {
        guard type == .screen, CMSampleBufferIsValid(sampleBuffer),
              let pb = CMSampleBufferGetImageBuffer(sampleBuffer) else { return }
        let now = monoNow()
        lock.lock()
        latestBuffer = pb
        latestAt = now
        lock.unlock()
    }

    func stream(_ stream: SCStream, didStopWithError error: Error) {
        lock.lock()
        self.stream = nil
        lock.unlock()
    }

    func latest() -> (CVPixelBuffer, Double)? {
        lock.lock()
        defer { lock.unlock() }
        guard let pb = latestBuffer else { return nil }
        return (pb, latestAt)
    }
}

@available(macOS 14.0, *)
private final class SCKCaptureManager {
    private let lock = NSLock()
    private var filters: [CGDirectDisplayID: (display: SCDisplay, filter: SCContentFilter)] = [:]
    private var streams: [CGDirectDisplayID: DisplayStreamRunner] = [:]

    func warm(displays: [DisplayInfo], startStreams: Bool) {
        let sem = DispatchSemaphore(value: 0)
        Task {
            defer { sem.signal() }
            guard let content = try? await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true) else {
                return
            }
            var next: [CGDirectDisplayID: (SCDisplay, SCContentFilter)] = [:]
            for d in content.displays {
                let f = SCContentFilter(display: d, excludingWindows: [])
                next[d.displayID] = (d, f)
            }
            self.lock.withLock {
                self.filters = next
            }

            if startStreams {
                for di in displays.prefix(4) {
                    guard let entry = next[di.displayID] else { continue }
                    let (w, h) = targetSize(for: di.bounds, fallbackW: Double(entry.0.width), fallbackH: Double(entry.0.height))
                    let runner = DisplayStreamRunner()
                    runner.start(filter: entry.1, width: w, height: h)
                    let prev: DisplayStreamRunner? = self.lock.withLock {
                        let old = self.streams[di.displayID]
                        self.streams[di.displayID] = runner
                        return old
                    }
                    prev?.stop()
                }
            }
        }
        _ = sem.wait(timeout: .now() + 4.0)
    }

    func stopAll() {
        lock.lock()
        let active = Array(streams.values)
        streams.removeAll()
        filters.removeAll()
        lock.unlock()
        for r in active { r.stop() }
    }

    private func filterFor(displayID: CGDirectDisplayID) throws -> (SCDisplay, SCContentFilter) {
        lock.lock()
        let cached = filters[displayID]
        lock.unlock()
        if let cached { return cached }

        let sem = DispatchSemaphore(value: 0)
        var found: (SCDisplay, SCContentFilter)?
        var errOut: Error?
        Task {
            defer { sem.signal() }
            do {
                let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
                var next: [CGDirectDisplayID: (SCDisplay, SCContentFilter)] = [:]
                for d in content.displays {
                    next[d.displayID] = (d, SCContentFilter(display: d, excludingWindows: []))
                }
                self.lock.withLock {
                    self.filters = next
                }
                found = next[displayID] ?? next.values.first
            } catch {
                errOut = error
            }
        }
        if sem.wait(timeout: .now() + 5.0) == .timedOut {
            throw HandsErr.message("Screen capture timed out.")
        }
        if let errOut { throw errOut }
        guard let found else { throw HandsErr.message("No active display found.") }
        return found
    }

    /// Return a hot pixel buffer from SCStream if fresh enough, optionally waiting briefly for a post-action update.
    func streamBuffer(displayID: CGDirectDisplayID, minTimestamp: Double = 0.0, waitMs: Int = 0) -> CVPixelBuffer? {
        lock.lock()
        let runner = streams[displayID]
        lock.unlock()
        guard let runner else { return nil }
        if waitMs > 0 && minTimestamp > 0 {
            let deadline = monoNow() + Double(waitMs) / 1000.0
            while monoNow() < deadline {
                if let (pb, ts) = runner.latest(), ts >= minTimestamp {
                    return pb
                }
                Thread.sleep(forTimeInterval: 0.008)
            }
        }
        if let (pb, ts) = runner.latest() {
            // If display hasn't changed, macOS SCStream stops emitting duplicate frames, so an existing buffer is still current!
            if minTimestamp <= 0 || ts >= minTimestamp - 2.0 {
                return pb
            }
        }
        return nil
    }

    func captureImage(displayID: CGDirectDisplayID, bounds: CGRect, maxWidth: Double = MAX_WIDTH) throws -> CGImage {
        let (scDisplay, filter) = try filterFor(displayID: displayID)
        let (targetW, targetH) = targetSize(for: bounds, fallbackW: Double(scDisplay.width), fallbackH: Double(scDisplay.height), maxWidth: maxWidth)

        let cfg = SCStreamConfiguration()
        cfg.width = targetW
        cfg.height = targetH
        cfg.showsCursor = true
        cfg.capturesAudio = false
        cfg.scalesToFit = true

        let sem = DispatchSemaphore(value: 0)
        var resultImage: CGImage?
        var resultError: Error?
        Task {
            defer { sem.signal() }
            do {
                resultImage = try await SCScreenshotManager.captureImage(contentFilter: filter, configuration: cfg)
            } catch {
                resultError = error
            }
        }
        if sem.wait(timeout: .now() + 8.0) == .timedOut {
            throw HandsErr.message("Screen capture timed out.")
        }
        if let err = resultError {
            // Invalidate cached filter once in case displays changed.
            _ = lock.withLock {
                filters.removeValue(forKey: displayID)
            }
            throw err
        }
        guard let img = resultImage else {
            throw HandsErr.message("Screen capture returned no image.")
        }
        return img
    }
}

private func captureWithScreencaptureCLI(displayIndex: Int) throws -> CGImage {
    let tmp = FileManager.default.temporaryDirectory
        .appendingPathComponent("alfred-hands-\(ProcessInfo.processInfo.processIdentifier)-\(UUID().uuidString).jpg")
    defer { try? FileManager.default.removeItem(at: tmp) }

    let p = Process()
    p.executableURL = URL(fileURLWithPath: "/usr/sbin/screencapture")
    var args = ["-x", "-C", "-t", "jpg"]
    if displayIndex >= 1 {
        args += ["-D", String(displayIndex)]
    }
    args.append(tmp.path)
    p.arguments = args
    p.standardOutput = FileHandle.nullDevice
    let errPipe = Pipe()
    p.standardError = errPipe
    try p.run()
    p.waitUntilExit()
    guard p.terminationStatus == 0,
          let data = try? Data(contentsOf: tmp),
          let src = CGImageSourceCreateWithData(data as CFData, nil),
          let img = CGImageSourceCreateImageAtIndex(src, 0, nil) else {
        let errText = String(data: errPipe.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8)?
            .trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        throw HandsErr.message(errText.isEmpty ? "Screen capture failed (check Screen Recording permission)." : errText)
    }
    return img
}

// MARK: - Zero-blocking frontmost app tracker

private final class FrontAppTracker {
    private let lock = NSLock()
    private var cached: String = ""
    private var observer: NSObjectProtocol?

    func start() {
        let setup = {
            self.update(from: NSWorkspace.shared.frontmostApplication)
            self.observer = NSWorkspace.shared.notificationCenter.addObserver(
                forName: NSWorkspace.didActivateApplicationNotification,
                object: nil,
                queue: .main
            ) { [weak self] note in
                let app = note.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication
                    ?? NSWorkspace.shared.frontmostApplication
                self?.update(from: app)
            }
        }
        if Thread.isMainThread { setup() } else { DispatchQueue.main.async(execute: setup) }
    }

    private func update(from app: NSRunningApplication?) {
        let label = [app?.localizedName, app?.bundleIdentifier].compactMap { $0 }.joined(separator: " ")
        lock.lock()
        cached = label
        lock.unlock()
    }

    func label() -> String {
        lock.lock()
        let v = cached
        lock.unlock()
        if !v.isEmpty { return v }
        if Thread.isMainThread {
            update(from: NSWorkspace.shared.frontmostApplication)
            lock.lock(); defer { lock.unlock() }; return cached
        }
        return ""
    }
}

private func matches(_ re: NSRegularExpression, _ s: String) -> Bool {
    let range = NSRange(s.startIndex..<s.endIndex, in: s)
    return re.firstMatch(in: s, options: [], range: range) != nil
}

// MARK: - Main Controller

private final class MacHands {
    private let mockMode: Bool
    private let stateLock = NSLock()
    private let frontTracker = FrontAppTracker()

    private var sckStorage: AnyObject?  // SCKCaptureManager on macOS 14+
    @available(macOS 14.0, *)
    private var sck: SCKCaptureManager {
        if let s = sckStorage as? SCKCaptureManager { return s }
        let s = SCKCaptureManager()
        sckStorage = s
        return s
    }

    private var displays: [DisplayInfo] = []
    private var live: Bool = false
    private var taken: Bool = false
    private var ours: Double = 0.0
    private var lastHumanAt: Double = 0.0
    private var lastMousePt: CGPoint = .zero
    private var hasLastMousePt: Bool = false

    private var heldKeys: [CGKeyCode] = []
    private var activeFlags: CGEventFlags = []
    private let eventSource: CGEventSource?

    private var eventTap: CFMachPort?
    private var tapSource: CFRunLoopSource?
    private var tapActive: Bool = false

    // Mock mode state (for deterministic automated tests without touching user mouse/screen)
    private var mockLooks: Int = 0
    private var mockTookAt: Double = 0.0

    init(mockMode: Bool) {
        self.mockMode = mockMode
        self.eventSource = mockMode ? nil : CGEventSource(stateID: .hidSystemState)
        if !mockMode {
            frontTracker.start()
        }
    }

    // MARK: Permissions & displays

    private func enumerateDisplays() -> [DisplayInfo] {
        if mockMode {
            return [
                DisplayInfo(displayID: 1, index: 1, bounds: CGRect(x: 0, y: 0, width: 1440, height: 900)),
                DisplayInfo(displayID: 2, index: 2, bounds: CGRect(x: 1440, y: 0, width: 1920, height: 1080)),
            ]
        }
        var count: UInt32 = 0
        CGGetOnlineDisplayList(0, nil, &count)
        guard count > 0 else {
            let main = CGMainDisplayID()
            return [DisplayInfo(displayID: main, index: 1, bounds: CGDisplayBounds(main))]
        }
        var ids = [CGDirectDisplayID](repeating: 0, count: Int(count))
        CGGetOnlineDisplayList(count, &ids, &count)
        let active = ids.prefix(Int(count)).filter { CGDisplayIsActive($0) != 0 }
        let mainID = CGMainDisplayID()
        let ordered = (active.isEmpty ? [mainID] : active).sorted { a, b in
            if a == mainID { return true }
            if b == mainID { return false }
            let ba = CGDisplayBounds(a), bb = CGDisplayBounds(b)
            if ba.origin.x != bb.origin.x { return ba.origin.x < bb.origin.x }
            return ba.origin.y < bb.origin.y
        }
        return ordered.enumerated().map { idx, did in
            DisplayInfo(displayID: did, index: idx + 1, bounds: CGDisplayBounds(did))
        }
    }

    private func checkPermissions(viewOnly: Bool) throws {
        if mockMode { return }

        if !CGPreflightScreenCaptureAccess() {
            _ = CGRequestScreenCaptureAccess()
            throw HandsErr.message(
                "Alfred needs Screen Recording permission on this Mac. Open System Settings -> Privacy & Security -> Screen & System Audio Recording, enable Alfred (or Python), then try again."
            )
        }
        if !viewOnly {
            let opts = [kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: true] as CFDictionary
            if !AXIsProcessTrustedWithOptions(opts) {
                throw HandsErr.message(
                    "Alfred needs Accessibility permission to use the mouse and keyboard on this Mac. Open System Settings -> Privacy & Security -> Accessibility, enable Alfred (or Python), then try again."
                )
            }
        }
    }

    // MARK: Event tap for instant (<5ms) human-comes-first detection

    private func installEventTap() {
        if mockMode { return }
        let mask: CGEventMask =
            (1 << CGEventType.mouseMoved.rawValue) |
            (1 << CGEventType.leftMouseDown.rawValue) |
            (1 << CGEventType.rightMouseDown.rawValue) |
            (1 << CGEventType.otherMouseDown.rawValue) |
            (1 << CGEventType.leftMouseDragged.rawValue) |
            (1 << CGEventType.rightMouseDragged.rawValue) |
            (1 << CGEventType.scrollWheel.rawValue) |
            (1 << CGEventType.keyDown.rawValue)

        let selfPtr = Unmanaged.passUnretained(self).toOpaque()
        let callback: CGEventTapCallBack = { _, type, event, refcon in
            guard let refcon else { return Unmanaged.passUnretained(event) }
            let hands = Unmanaged<MacHands>.fromOpaque(refcon).takeUnretainedValue()
            hands.handleTapEvent(type: type, event: event)
            return Unmanaged.passUnretained(event)
        }

        let installBlock = {
            if let tap = CGEvent.tapCreate(
                tap: .cgSessionEventTap,
                place: .headInsertEventTap,
                options: .listenOnly,
                eventsOfInterest: mask,
                callback: callback,
                userInfo: selfPtr
            ) {
                let src = CFMachPortCreateRunLoopSource(kCFAllocatorDefault, tap, 0)
                CFRunLoopAddSource(CFRunLoopGetMain(), src, .commonModes)
                CGEvent.tapEnable(tap: tap, enable: true)
                self.stateLock.lock()
                self.eventTap = tap
                self.tapSource = src
                self.tapActive = true
                self.stateLock.unlock()
            }
        }
        if Thread.isMainThread {
            installBlock()
        } else {
            let sem = DispatchSemaphore(value: 0)
            DispatchQueue.main.async {
                installBlock()
                sem.signal()
            }
            _ = sem.wait(timeout: .now() + 2.0)
        }
    }

    private func removeEventTap() {
        let removeBlock = {
            self.stateLock.lock()
            let tap = self.eventTap
            let src = self.tapSource
            self.eventTap = nil
            self.tapSource = nil
            self.tapActive = false
            self.stateLock.unlock()

            if let tap { CGEvent.tapEnable(tap: tap, enable: false) }
            if let src { CFRunLoopRemoveSource(CFRunLoopGetMain(), src, .commonModes) }
        }
        if Thread.isMainThread { removeBlock() } else { DispatchQueue.main.async(execute: removeBlock) }
    }

    private func handleTapEvent(type: CGEventType, event: CGEvent) {
        if type == .tapDisabledByTimeout || type == .tapDisabledByUserInput {
            stateLock.lock()
            let tap = eventTap
            stateLock.unlock()
            if let tap { CGEvent.tapEnable(tap: tap, enable: true) }
            return
        }

        // Ignore our own synthetic events (tagged explicitly with ALFRED_TAG).
        if event.getIntegerValueField(.eventSourceUserData) == ALFRED_TAG {
            return
        }

        let now = monoNow()

        if type == .mouseMoved {
            let pt = event.location
            stateLock.lock()
            let prev = lastMousePt
            let hadPrev = hasLastMousePt
            let oursTime = ours
            stateLock.unlock()

            let dist = hadPrev ? (abs(pt.x - prev.x) + abs(pt.y - prev.y)) : 999.0
            // Ignore tiny sensor jitter (<4px) or tiny post-warp echo inside the 25ms window.
            if dist < 4.0 { return }
            if now <= oursTime + OURS && dist < 14.0 { return }

            stateLock.lock()
            lastMousePt = pt
            hasLastMousePt = true
            stateLock.unlock()
        } else if type == .leftMouseDragged || type == .rightMouseDragged {
            stateLock.lock()
            let oursTime = ours
            stateLock.unlock()
            if now <= oursTime + OURS { return }
        }

        var emitTaken = false
        stateLock.lock()
        lastHumanAt = now
        if live && !taken {
            taken = true
            emitTaken = true
        }
        stateLock.unlock()

        if emitTaken {
            put(["event": "taken"])
        }
    }

    private func hidIdleSeconds() -> Double {
        if mockMode {
            if mockTookAt > 0 { return max(0.0, monoNow() - mockTookAt) }
            return 99.0
        }
        let anyInput = CGEventType(rawValue: UInt32.max)!
        let sec = CGEventSource.secondsSinceLastEventType(.hidSystemState, eventType: anyInput)
        return sec.isFinite && sec >= 0 ? sec : 0.0
    }

    private func currentIdle() -> Double {
        if mockMode {
            if mockTookAt > 0 { return max(0.0, monoNow() - mockTookAt) }
            return [99.0, 0.0, 0.0, 99.0][min(mockLooks, 3)]
        }
        stateLock.lock()
        let active = tapActive
        let humanAt = lastHumanAt
        stateLock.unlock()
        if active {
            return max(0.0, monoNow() - humanAt)
        }
        return hidIdleSeconds()
    }

    private func checkTaken() -> Bool {
        stateLock.lock()
        if taken {
            stateLock.unlock()
            return true
        }
        let active = tapActive
        let isLive = live
        let before = ours
        stateLock.unlock()

        if !active && isLive && !mockMode {
            let last = monoNow() - hidIdleSeconds()
            if last > before + max(OURS, 0.12) {
                stateLock.lock()
                let emit = !taken
                taken = true
                lastHumanAt = last
                stateLock.unlock()
                if emit { put(["event": "taken"]) }
                return true
            }
        }
        return false
    }

    func watchLoop() {
        while true {
            Thread.sleep(forTimeInterval: 0.03)
            stateLock.lock()
            let active = tapActive
            let isLive = live
            stateLock.unlock()
            if isLive && !active {
                _ = checkTaken()
            }
        }
    }

    private func setOurs(_ t: Double? = nil) {
        stateLock.lock()
        ours = t ?? monoNow()
        stateLock.unlock()
    }

    private func mine(_ work: () throws -> Void) throws {
        if checkTaken() { throw HandsErr.taken }
        setOurs()
        try work()
        setOurs()
    }

    /// Sleep in 10ms slices, throwing `.taken` immediately if the user touches mouse/keyboard.
    private func interruptibleSleep(_ sec: Double) throws {
        if mockMode {
            Thread.sleep(forTimeInterval: min(sec, 0.002))
            if checkTaken() { throw HandsErr.taken }
            return
        }
        let end = monoNow() + sec
        while true {
            if checkTaken() { throw HandsErr.taken }
            let rem = end - monoNow()
            if rem <= 0 { break }
            Thread.sleep(forTimeInterval: min(0.01, rem))
        }
    }

    // MARK: Screen capture & fast luma

    private func displayFor(_ req: [String: Any]) throws -> DisplayInfo {
        let n = (req["screen"] as? Int) ?? (req["screen"] as? Double).map(Int.init) ?? 1
        guard n >= 1 && n <= displays.count else {
            throw HandsErr.message("There are \(displays.count) screens.")
        }
        return displays[n - 1]
    }

    private func captureFrame(_ d: DisplayInfo, preferFreshAfter: Double = 0.0) throws -> (Int, Int, Data) {
        if mockMode {
            d.shownWidth = 1280
            d.shownHeight = 800
            d.lastFrameAt = monoNow()
            return (1280, 800, Data("hi".utf8))
        }
        d.bounds = CGDisplayBounds(d.displayID)
        var rawImage: CGImage?

        if #available(macOS 14.0, *) {
            // Fast path: grab directly from the hot SCStream ring buffer (~10-20ms total with JPEG!).
            if let pb = sck.streamBuffer(displayID: d.displayID, minTimestamp: preferFreshAfter, waitMs: preferFreshAfter > 0 ? 70 : 0),
               let img = cgImage(from: pb) {
                rawImage = img
            } else {
                // Cached SCContentFilter screenshot (no SCShareableContent IPC!).
                rawImage = try? sck.captureImage(displayID: d.displayID, bounds: d.bounds, maxWidth: MAX_WIDTH)
            }
        }
        if rawImage == nil {
            rawImage = try captureWithScreencaptureCLI(displayIndex: d.index)
        }
        guard let img = rawImage,
              let encoded = jpegData(from: img, maxWidth: MAX_WIDTH, quality: JPEG_QUALITY) else {
            throw HandsErr.message("Could not encode screen picture.")
        }
        d.shownWidth = encoded.0
        d.shownHeight = encoded.1
        d.lastFrameAt = monoNow()
        return encoded
    }

    /// Zero-JPEG luma grab for `quiet()` change detection (<1ms via SCStream, ~10ms via tiny SCK shot).
    private func captureLumaOnly(_ d: DisplayInfo) -> [UInt8]? {
        if mockMode { return nil }
        if #available(macOS 14.0, *) {
            if let pb = sck.streamBuffer(displayID: d.displayID),
               let luma = luma64x36(from: pb) {
                return luma
            }
            if let tiny = try? sck.captureImage(displayID: d.displayID, bounds: d.bounds, maxWidth: 160.0) {
                return luma64x36(from: tiny)
            }
        }
        if let img = try? captureWithScreencaptureCLI(displayIndex: d.index) {
            return luma64x36(from: img)
        }
        return nil
    }

    // MARK: Low-level input helpers

    private func post(_ ev: CGEvent) {
        ev.setIntegerValueField(.eventSourceUserData, value: ALFRED_TAG)
        ev.post(tap: .cghidEventTap)
    }

    private func mapPoint(_ d: DisplayInfo, x: Double, y: Double) throws -> CGPoint {
        if d.shownWidth <= 0 || d.shownHeight <= 0 {
            _ = try captureFrame(d)
        }
        let w = Double(d.shownWidth)
        let h = Double(d.shownHeight)
        guard x >= 0 && x < w && y >= 0 && y < h else {
            let xs = x == x.rounded() ? String(Int(x)) : String(x)
            let ys = y == y.rounded() ? String(Int(y)) : String(y)
            throw HandsErr.message("(\(xs), \(ys)) is outside the \(d.shownWidth)x\(d.shownHeight) picture.")
        }
        let gx = d.bounds.origin.x + (x / w) * d.bounds.size.width
        let gy = d.bounds.origin.y + (y / h) * d.bounds.size.height
        return CGPoint(x: gx, y: gy)
    }

    private func moveCursor(_ pt: CGPoint) throws {
        try mine {
            stateLock.lock()
            lastMousePt = pt
            hasLastMousePt = true
            stateLock.unlock()
            if !mockMode, let ev = CGEvent(mouseEventSource: eventSource, mouseType: .mouseMoved, mouseCursorPosition: pt, mouseButton: .left) {
                post(ev)
            }
        }
    }

    private func clickAt(_ pt: CGPoint, kind: String) throws {
        let downType: CGEventType
        let upType: CGEventType
        let btn: CGMouseButton
        let clicks: Int64

        switch kind {
        case "right_click":
            downType = .rightMouseDown; upType = .rightMouseUp; btn = .right; clicks = 1
        case "middle_click":
            downType = .otherMouseDown; upType = .otherMouseUp; btn = .center; clicks = 1
        case "double_click":
            downType = .leftMouseDown; upType = .leftMouseUp; btn = .left; clicks = 2
        default:
            downType = .leftMouseDown; upType = .leftMouseUp; btn = .left; clicks = 1
        }

        for i in 1...clicks {
            do {
                try mine {
                    if !mockMode, let down = CGEvent(mouseEventSource: eventSource, mouseType: downType, mouseCursorPosition: pt, mouseButton: btn) {
                        down.setIntegerValueField(.mouseEventClickState, value: i)
                        post(down)
                    }
                }
                defer {
                    if !mockMode, let up = CGEvent(mouseEventSource: eventSource, mouseType: upType, mouseCursorPosition: pt, mouseButton: btn) {
                        up.setIntegerValueField(.mouseEventClickState, value: i)
                        post(up)
                    }
                    setOurs()
                }
                try interruptibleSleep(0.014)
            }
            if i < clicks {
                try interruptibleSleep(0.022)
            }
        }
    }

    private func mayType() throws {
        if mockMode { return }
        let app = frontTracker.label()
        if app.isEmpty { return }
        if matches(TERMINAL_RE, app) {
            throw HandsErr.message("A terminal has the keyboard. Commands go through your own shell tool, where they're checked; don't type them here.")
        }
        if matches(ALFRED_RE, app) {
            throw HandsErr.message("Alfred's own window has the keyboard. You don't work your own controls.")
        }
    }

    private func keyEvent(code: CGKeyCode, down: Bool, flags: CGEventFlags) throws {
        try mine {
            if !mockMode, let ev = CGEvent(keyboardEventSource: eventSource, virtualKey: code, keyDown: down) {
                ev.flags = flags
                post(ev)
            }
        }
        if down {
            heldKeys.append(code)
        } else if let idx = heldKeys.lastIndex(of: code) {
            heldKeys.remove(at: idx)
        }
    }

    private func releaseAllHeld() {
        for code in heldKeys.reversed() {
            if !mockMode, let ev = CGEvent(keyboardEventSource: eventSource, virtualKey: code, keyDown: false) {
                ev.flags = []
                post(ev)
            }
        }
        heldKeys.removeAll()
        activeFlags = []
        setOurs()
    }

    private func pressCombo(_ rawText: String) throws {
        let compact = rawText.replacingOccurrences(of: " ", with: "").lowercased()
        if compact == "alt+f2" || compact == "f2+alt" {
            throw HandsErr.message("Not the desktop's command box; use your own shell tool.")
        }
        let parts: [String]
        if rawText.count == 1 {
            parts = [rawText]
        } else if rawText.hasSuffix("++") {
            let prefix = String(rawText.dropLast(2))
            parts = prefix.split(separator: "+").map(String.init) + ["plus"]
        } else {
            parts = rawText.split(separator: "+").map(String.init)
        }
        guard !parts.isEmpty else {
            throw HandsErr.message("Empty key name.")
        }

        var modKeys: [(CGKeyCode, CGEventFlags)] = []
        var mainKeys: [(CGKeyCode, CGEventFlags)] = []
        var combinedFlags: CGEventFlags = []

        for part in parts {
            guard let resolved = KeyMap.resolve(part) else {
                throw HandsErr.message("I don't know the key '\(part)'.")
            }
            if resolved.isMod {
                modKeys.append((resolved.code, resolved.flag))
                combinedFlags.insert(resolved.flag)
            } else {
                mainKeys.append((resolved.code, resolved.flag))
                combinedFlags.formUnion(resolved.flag)
            }
        }

        var runningFlags: CGEventFlags = []
        for (code, flag) in modKeys {
            runningFlags.insert(flag)
            activeFlags = runningFlags
            try keyEvent(code: code, down: true, flags: runningFlags)
            if !mockMode { Thread.sleep(forTimeInterval: 0.003) }
        }

        for (code, extraFlag) in mainKeys {
            let flags = combinedFlags.union(extraFlag)
            try keyEvent(code: code, down: true, flags: flags)
            if !mockMode { Thread.sleep(forTimeInterval: 0.006) }
            try keyEvent(code: code, down: false, flags: flags)
        }

        if mainKeys.isEmpty && !modKeys.isEmpty && !mockMode {
            Thread.sleep(forTimeInterval: 0.015)
        }

        for (code, flag) in modKeys.reversed() {
            runningFlags.remove(flag)
            activeFlags = runningFlags
            try keyEvent(code: code, down: false, flags: runningFlags)
        }
    }

    private func typeUnicodeChar(_ ch: Character) throws {
        if ch == "\n" || ch == "\r" {
            try keyEvent(code: 36, down: true, flags: [])
            try keyEvent(code: 36, down: false, flags: [])
            return
        }
        if ch == "\t" {
            try keyEvent(code: 48, down: true, flags: [])
            try keyEvent(code: 48, down: false, flags: [])
            return
        }
        var utf16 = Array(String(ch).utf16)
        try mine {
            if !mockMode {
                if let down = CGEvent(keyboardEventSource: eventSource, virtualKey: 0, keyDown: true) {
                    down.keyboardSetUnicodeString(stringLength: utf16.count, unicodeString: &utf16)
                    post(down)
                }
                if let up = CGEvent(keyboardEventSource: eventSource, virtualKey: 0, keyDown: false) {
                    up.keyboardSetUnicodeString(stringLength: utf16.count, unicodeString: &utf16)
                    post(up)
                }
            }
        }
    }

    private func pasteText(_ text: String) throws {
        if mockMode {
            try pressCombo("cmd+v")
            return
        }
        var saved: [[NSPasteboard.PasteboardType: Data]] = []
        let sem1 = DispatchSemaphore(value: 0)
        DispatchQueue.main.async {
            let pb = NSPasteboard.general
            if let items = pb.pasteboardItems {
                for item in items {
                    var dict: [NSPasteboard.PasteboardType: Data] = [:]
                    for t in item.types {
                        if let d = item.data(forType: t) { dict[t] = d }
                    }
                    if !dict.isEmpty { saved.append(dict) }
                }
            }
            pb.clearContents()
            pb.setString(text, forType: .string)
            sem1.signal()
        }
        _ = sem1.wait(timeout: .now() + 1.0)

        setOurs()
        try pressCombo("cmd+v")
        try interruptibleSleep(0.09)

        if !saved.isEmpty {
            let sem2 = DispatchSemaphore(value: 0)
            DispatchQueue.main.async {
                let pb = NSPasteboard.general
                pb.clearContents()
                let restored: [NSPasteboardItem] = saved.map { dict in
                    let item = NSPasteboardItem()
                    for (t, d) in dict { item.setData(d, forType: t) }
                    return item
                }
                pb.writeObjects(restored)
                sem2.signal()
            }
            _ = sem2.wait(timeout: .now() + 1.0)
        }
    }

    private func num(_ dict: [String: Any], _ key: String) -> Double? {
        if let v = dict[key] as? Double { return v }
        if let v = dict[key] as? Int { return Double(v) }
        if let v = dict[key] as? NSNumber { return v.doubleValue }
        return nil
    }

    private func runOne(_ d: DisplayInfo, _ a: [String: Any]) throws {
        let doAct = (a["do"] as? String) ?? ""

        if mockMode && (a["text"] as? String) == "person" {
            stateLock.lock()
            taken = true
            mockTookAt = monoNow()
            stateLock.unlock()
            put(["event": "taken"])
            throw HandsErr.taken
        }

        switch doAct {
        case "click", "double_click", "right_click", "middle_click", "move":
            var targetPt = lastMousePt
            if let x = num(a, "x"), let y = num(a, "y") {
                targetPt = try mapPoint(d, x: x, y: y)
                try moveCursor(targetPt)
                if doAct != "move" {
                    try interruptibleSleep(0.012)
                }
            } else if !hasLastMousePt {
                targetPt = CGEvent(source: nil)?.location ?? CGPoint(x: d.bounds.midX, y: d.bounds.midY)
            }
            if doAct != "move" {
                try clickAt(targetPt, kind: doAct)
            }

        case "drag":
            guard let x = num(a, "x"), let y = num(a, "y"),
                  let toX = num(a, "to_x"), let toY = num(a, "to_y") else {
                throw HandsErr.message("drag needs x, y, to_x, and to_y.")
            }
            let startPt = try mapPoint(d, x: x, y: y)
            let endPt = try mapPoint(d, x: toX, y: toY)
            try moveCursor(startPt)
            try interruptibleSleep(0.012)

            var currentPt = startPt
            try mine {
                if !mockMode, let down = CGEvent(mouseEventSource: eventSource, mouseType: .leftMouseDown, mouseCursorPosition: startPt, mouseButton: .left) {
                    down.setIntegerValueField(.mouseEventClickState, value: 1)
                    post(down)
                }
            }
            defer {
                if !mockMode, let up = CGEvent(mouseEventSource: eventSource, mouseType: .leftMouseUp, mouseCursorPosition: currentPt, mouseButton: .left) {
                    up.setIntegerValueField(.mouseEventClickState, value: 1)
                    post(up)
                }
                setOurs()
            }
            for i in 1...8 {
                if checkTaken() { throw HandsErr.taken }
                let frac = Double(i) / 8.0
                currentPt = CGPoint(
                    x: startPt.x + (endPt.x - startPt.x) * frac,
                    y: startPt.y + (endPt.y - startPt.y) * frac
                )
                try mine {
                    stateLock.lock()
                    lastMousePt = currentPt
                    hasLastMousePt = true
                    stateLock.unlock()
                    if !mockMode, let drag = CGEvent(mouseEventSource: eventSource, mouseType: .leftMouseDragged, mouseCursorPosition: currentPt, mouseButton: .left) {
                        post(drag)
                    }
                }
                try interruptibleSleep(0.008)
            }

        case "scroll":
            if let x = num(a, "x"), let y = num(a, "y") {
                let pt = try mapPoint(d, x: x, y: y)
                try moveCursor(pt)
                try interruptibleSleep(0.01)
            }
            let rawAmount = (a["amount"] as? Int) ?? (a["amount"] as? Double).map(Int.init) ?? 3
            let n = max(-30, min(30, rawAmount))
            let sideways = (a["sideways"] as? Bool) ?? false
            let step: Int32 = n > 0 ? -3 : 3
            for _ in 0..<abs(n) {
                try mine {
                    if !mockMode, let ev = CGEvent(
                        scrollWheelEvent2Source: eventSource,
                        units: .line,
                        wheelCount: 2,
                        wheel1: sideways ? 0 : step,
                        wheel2: sideways ? step : 0,
                        wheel3: 0
                    ) {
                        post(ev)
                    }
                }
                try interruptibleSleep(0.005)
            }

        case "type":
            try mayType()
            let text = (a["text"] as? String) ?? ""
            let isPureASCII = text.utf8.allSatisfy { $0 < 128 }
            if text.count > 60 || !isPureASCII {
                try pasteText(text)
            } else {
                for ch in text {
                    if checkTaken() { throw HandsErr.taken }
                    try typeUnicodeChar(ch)
                    if !mockMode { Thread.sleep(forTimeInterval: 0.0015) }
                }
            }

        case "key":
            try mayType()
            let text = (a["text"] as? String) ?? ""
            let rawTimes = (a["times"] as? Int) ?? (a["times"] as? Double).map(Int.init) ?? 1
            let times = max(1, min(50, rawTimes))
            for _ in 0..<times {
                if checkTaken() { throw HandsErr.taken }
                try pressCombo(text)
                if times > 1 { try interruptibleSleep(0.006) }
            }

        case "wait":
            let rawSec = num(a, "seconds") ?? 1.0
            let sec = max(0.05, min(10.0, rawSec))
            try interruptibleSleep(mockMode ? min(sec, 0.05) : sec)

        default:
            throw HandsErr.message("I don't know how to '\(doAct)'.")
        }
    }

    // MARK: Request handlers

    func start(_ req: [String: Any]) throws -> [String: Any] {
        let viewOnly = (req["view"] as? Bool) ?? false
        try checkPermissions(viewOnly: viewOnly)
        displays = enumerateDisplays()
        guard !displays.isEmpty else {
            throw HandsErr.message("No displays are available.")
        }

        if !mockMode {
            if #available(macOS 14.0, *) {
                sck.warm(displays: displays, startStreams: !viewOnly)
            }
        }

        let first = try look(["screen": 1])
        if viewOnly {
            var res: [String: Any] = ["token": "", "screens": displays.count]
            for (k, v) in first { res[k] = v }
            return res
        }

        stateLock.lock()
        lastHumanAt = monoNow() - hidIdleSeconds()
        ours = monoNow() + 0.10
        taken = false
        live = true
        if !mockMode, let loc = CGEvent(source: nil)?.location {
            lastMousePt = loc
            hasLastMousePt = true
        }
        stateLock.unlock()

        installEventTap()

        var more: [[String: Any]] = []
        if displays.count > 1 {
            for idx in 2...min(displays.count, 4) {
                if let shot = try? look(["screen": idx]) {
                    more.append(shot)
                }
            }
        }

        var res: [String: Any] = [
            "token": "",
            "guarded": true,
            "screens": displays.count,
            "more": more,
        ]
        for (k, v) in first { res[k] = v }
        return res
    }

    func look(_ req: [String: Any], preferFreshAfter: Double = 0.0) throws -> [String: Any] {
        let d = try displayFor(req)
        let (w, h, jpg) = try captureFrame(d, preferFreshAfter: preferFreshAfter)
        return [
            "width": w,
            "height": h,
            "image": jpg.base64EncodedString(),
        ]
    }

    func quiet(_ req: [String: Any]) throws -> [String: Any] {
        let d = try displayFor(req)
        let mark = (req["mark"] as? Bool) ?? false
        if mockMode {
            mockLooks = mark ? 0 : (mockLooks + 1)
            return [
                "idle": currentIdle(),
                "still": 9.0,
                "changed": mockLooks >= 3 ? 0.5 : 0.0,
            ]
        }
        let idle = currentIdle()
        // If the human is actively moving the mouse right now, skip screen diff completely (<0.5ms!).
        if !mark && idle < 0.30 {
            return [
                "idle": idle,
                "still": max(0.0, monoNow() - d.lastFrameAt),
                "changed": 0.0,
            ]
        }
        var changed = 0.0
        if let nowLuma = captureLumaOnly(d) {
            if mark || d.markLuma == nil {
                d.markLuma = nowLuma
            }
            if let base = d.markLuma {
                changed = diffRatio(nowLuma, base)
            }
        }
        return [
            "idle": idle,
            "still": max(0.0, monoNow() - d.lastFrameAt),
            "changed": changed,
        ]
    }

    func act(_ req: [String: Any]) throws -> [String: Any] {
        let d = try displayFor(req)
        let actions = (req["actions"] as? [[String: Any]]) ?? []
        var done = 0
        var err = ""
        let t0 = monoNow()

        defer {
            releaseAllHeld()
        }

        do {
            for a in actions {
                stateLock.lock()
                let isLive = live
                stateLock.unlock()
                if !isLive || checkTaken() {
                    throw HandsErr.taken
                }
                try runOne(d, a)
                done += 1
            }
        } catch HandsErr.taken {
            err = "taken"
        } catch {
            err = error.localizedDescription
        }

        let afterActions = monoNow()

        // Action-aware settle delay (interruptible in 10ms slices if human touches mouse).
        if !actions.isEmpty && err.isEmpty && !mockMode {
            let lastDo = (actions.last?["do"] as? String) ?? ""
            let settle: Double
            switch lastDo {
            case "move", "wait": settle = 0.02
            case "scroll", "type": settle = 0.05
            default: settle = 0.10
            }
            do {
                try interruptibleSleep(settle)
            } catch HandsErr.taken {
                err = "taken"
            } catch {}
        }
        if checkTaken() && err.isEmpty {
            err = "taken"
        }

        var res: [String: Any] = [
            "done": done,
            "error": err,
            "ms": Int(((monoNow() - t0) * 1000.0).rounded()),
        ]
        // Never waste time capturing a screenshot if the human just took over: hands.py discards it immediately!
        if err != "taken", let shot = try? look(req, preferFreshAfter: afterActions) {
            for (k, v) in shot { res[k] = v }
        }
        return res
    }

    func resume(_ req: [String: Any]) -> [String: Any] {
        stateLock.lock()
        ours = monoNow()
        taken = false
        mockTookAt = 0.0
        stateLock.unlock()
        return [:]
    }

    func stop(_ req: [String: Any]? = nil) -> [String: Any] {
        stateLock.lock()
        live = false
        stateLock.unlock()
        releaseAllHeld()
        removeEventTap()
        if #available(macOS 14.0, *) {
            if let s = sckStorage as? SCKCaptureManager {
                s.stopAll()
            }
        }
        return [:]
    }
}

// MARK: - Entry point

private func isSessionLocked() -> Bool {
    guard let dict = CGSessionCopyCurrentDictionary() as? [String: Any] else { return false }
    if let locked = dict["CGSSessionScreenIsLocked"] as? Bool { return locked }
    if let num = dict["CGSSessionScreenIsLocked"] as? NSNumber { return num.boolValue }
    return false
}

private func lockMacImmediately() -> Int32 {
    if let h = dlopen("/System/Library/PrivateFrameworks/login.framework/Versions/Current/login", RTLD_LAZY),
       let sym = dlsym(h, "SACLockScreenImmediate") {
        typealias LockFn = @convention(c) () -> Int32
        return unsafeBitCast(sym, to: LockFn.self)()
    }
    let p = Process()
    p.executableURL = URL(fileURLWithPath: "/usr/bin/pmset")
    p.arguments = ["displaysleepnow"]
    try? p.run()
    p.waitUntilExit()
    return p.terminationStatus
}

if CommandLine.arguments.contains("--lock-state") {
    put(["locked": isSessionLocked()])
    exit(0)
}
if CommandLine.arguments.contains("--lock") {
    let rc = lockMacImmediately()
    put(["locked": rc == 0, "code": Int(rc)])
    exit(rc == 0 ? 0 : 1)
}

private let mockFlag = ProcessInfo.processInfo.environment["ALFREDO_HANDS_MOCK"] == "1"
if !mockFlag {
    // Headless accessory policy: no Dock icon or focus steal, while keeping NSWorkspace live.
    NSApplication.shared.setActivationPolicy(.prohibited)
}
private let hands = MacHands(mockMode: mockFlag)

private let workerQueue = DispatchQueue(label: "com.alfredo.hands.worker", qos: .userInteractive)

// Background stdin reader -> serial worker queue; main thread runs CFRunLoop for CGEventTap + AppKit workspace.
Thread.detachNewThread {
    while let line = readLine(strippingNewline: true) {
        if line.isEmpty { continue }
        workerQueue.sync {
            var reqId: Any = NSNull()
            do {
                guard let data = line.data(using: .utf8),
                      let req = try JSONSerialization.jsonObject(with: data) as? [String: Any],
                      let cmd = req["cmd"] as? String else {
                    throw HandsErr.message("Invalid request.")
                }
                if let id = req["id"] { reqId = id }
                let result: [String: Any]
                switch cmd {
                case "start": result = try hands.start(req)
                case "look": result = try hands.look(req)
                case "act": result = try hands.act(req)
                case "quiet": result = try hands.quiet(req)
                case "resume": result = hands.resume(req)
                case "stop": result = hands.stop(req)
                default: throw HandsErr.message("Unknown command '\(cmd)'.")
                }
                var out: [String: Any] = ["id": reqId, "ok": true]
                for (k, v) in result { out[k] = v }
                put(out)
            } catch {
                put(["id": reqId, "ok": false, "error": error.localizedDescription])
            }
        }
    }
    _ = hands.stop()
    CFRunLoopStop(CFRunLoopGetMain())
}

Thread.detachNewThread {
    hands.watchLoop()
}

CFRunLoopRun()
