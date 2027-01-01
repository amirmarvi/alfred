// Alfred for macOS: a native window around the shared UI (ui/), served by the local core.
// The page runs in desktop mode, exactly as in a browser. Voice in is native: the page's
// SpeechRecognition is replaced by one backed by Apple's speech recognizer.
// Build: macos/install.sh (swiftc, no Xcode project).
import AppKit
import AVFoundation
import Carbon.HIToolbox
import IOKit.pwr_mgt
import Speech
import WebKit

let port = ProcessInfo.processInfo.environment["ALFREDO_PORT"] ?? "47900"
let base = "http://127.0.0.1:\(port)"
let tokenFile = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".config/alfredo/desktop.token")
let gateFile = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".config/alfredo/gate.json")
let vpnFile = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".config/alfredo/vpn.json")
let saverFile = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".config/alfredo/screensaver.json")

/// The screensaver, as on Linux: after `after_min` idle minutes Alfred's desk mode fills every screen
/// (#saver=1: silent, nothing to click); any key, click or mouse move closes it. After `lock_after_min`
/// it locks the Mac (macOS keeps its own password screen; apps can't draw on it). Settings come from
/// ~/.config/alfredo/screensaver.json (menu: Screensaver), read every few seconds. Runs while Alfred.app
/// is open, even with its window closed.
final class Saver {
    var windows: [NSWindow] = []
    var lockedThisTime = false
    var shownAt = Date.distantPast
    let blocked: () -> Bool

    init(blocked: @escaping () -> Bool) {
        self.blocked = blocked
        Timer.scheduledTimer(withTimeInterval: 3, repeats: true) { [weak self] _ in self?.tick() }
    }

    func settings() -> (enabled: Bool, after: Double, lock: Double) {
        guard let data = try? Data(contentsOf: saverFile),
              let s = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return (true, 300, 600) }
        let num = { (k: String, d: Double) -> Double in (s[k] as? NSNumber)?.doubleValue ?? d }
        return ((s["enabled"] as? Bool) ?? true, num("after_min", 5) * 60, num("lock_after_min", 10) * 60)
    }

    /// Seconds since the last key, click or mouse move anywhere.
    func idle() -> Double {
        CGEventSource.secondsSinceLastEventType(.combinedSessionState, eventType: CGEventType(rawValue: ~0)!)
    }

    func tick() {
        let (enabled, after, lockAfter) = settings()
        let quiet = idle()
        if !windows.isEmpty {
            // any touch closes it (give the windows a moment to appear before listening)
            if quiet < 2.5 && Date().timeIntervalSince(shownAt) > 2 { hide() }
        } else if enabled && after > 0 && quiet >= after && !blocked() {
            show()
        }
        if quiet < 5 { lockedThisTime = false }
        if lockAfter > 0 && quiet >= lockAfter && !lockedThisTime {
            lockedThisTime = true
            lockScreen()
        }
    }

    func show() {
        guard let token = (try? String(contentsOf: tokenFile, encoding: .utf8))?.trimmingCharacters(in: .whitespacesAndNewlines),
              !token.isEmpty else { return }
        let bg = NSColor(red: 0x0D / 255, green: 0x17 / 255, blue: 0x26 / 255, alpha: 1)
        for (i, screen) in NSScreen.screens.enumerated() {
            let w = NSWindow(contentRect: screen.frame, styleMask: [.borderless], backing: .buffered, defer: false, screen: screen)
            w.level = .screenSaver
            w.backgroundColor = bg
            w.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary]
            w.isReleasedWhenClosed = false
            if i == 0 {  // desk mode on the main screen; the others just go dark
                let conf = WKWebViewConfiguration()
                conf.websiteDataStore = .default()
                let web = WKWebView(frame: screen.frame, configuration: conf)
                web.setValue(false, forKey: "drawsBackground")
                web.load(URLRequest(url: URL(string: "\(base)/#t=\(token)&saver=1")!))
                w.contentView = web
            }
            w.setFrame(screen.frame, display: true)
            w.orderFrontRegardless()
            windows.append(w)
        }
        shownAt = Date()
        NSCursor.setHiddenUntilMouseMoves(true)
    }

    func hide() {
        for w in windows {
            (w.contentView as? WKWebView)?.loadHTMLString("", baseURL: nil)
            w.orderOut(nil)
            w.close()
        }
        windows.removeAll()
    }

    /// Lock the Mac now: the login framework's SACLockScreenImmediate (what the menu-bar lock uses),
    /// or, failing that, put the display to sleep (locks when a password is required after sleep).
    func lockScreen() {
        if let h = dlopen("/System/Library/PrivateFrameworks/login.framework/Versions/Current/login", RTLD_NOW),
           let f = dlsym(h, "SACLockScreenImmediate") {
            typealias Lock = @convention(c) () -> Int32
            _ = unsafeBitCast(f, to: Lock.self)()
            return
        }
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/pmset")
        p.arguments = ["displaysleepnow"]
        try? p.run()
    }
}

/// Alfred on the lock screen: the slides, live, above the macOS lock screen while the Mac is locked.
/// macOS keeps the lock screen at space level 300; a SkyLight space at level 400 is drawn above it. The
/// window takes no clicks or keys, so the password box underneath works as always. SkyLight is private:
/// if a symbol is missing (a future macOS), the panel simply never shows. Off with "lock_screen": false.
final class LockPanel {
    typealias MainConn = @convention(c) () -> Int32
    typealias SpaceCreate = @convention(c) (Int32, Int32, Int32) -> UInt64
    typealias SpaceLevel = @convention(c) (Int32, UInt64, Int32) -> Int32
    typealias ShowSpaces = @convention(c) (Int32, CFArray) -> Int32
    typealias AddWindows = @convention(c) (Int32, UInt64, CFArray, Int32) -> Int32
    typealias DestroySpace = @convention(c) (Int32, UInt64) -> Int32

    var windows: [NSWindow] = []
    var space: UInt64 = 0
    var awake: IOPMAssertionID = 0
    var awakeEnd: DispatchWorkItem?

    /// macOS blanks the display about a minute after locking, whatever Energy settings say.
    /// Hold it awake for `lock_awake_min` minutes (default 60) so Alfred's lock screen stays visible.
    func holdAwake() {
        letGo()
        var mins = 60
        if let data = try? Data(contentsOf: saverFile),
           let s = try? JSONSerialization.jsonObject(with: data) as? [String: Any], let m = s["lock_awake_min"] as? Int { mins = m }
        guard mins > 0, IOPMAssertionCreateWithName(kIOPMAssertionTypePreventUserIdleDisplaySleep as CFString,
                                                    IOPMAssertionLevel(kIOPMAssertionLevelOn),
                                                    "Alfred lock screen" as CFString, &awake) == kIOReturnSuccess else { return }
        let end = DispatchWorkItem { [weak self] in self?.letGo() }
        awakeEnd = end
        DispatchQueue.main.asyncAfter(deadline: .now() + .seconds(mins * 60), execute: end)
    }

    func letGo() {
        awakeEnd?.cancel(); awakeEnd = nil
        if awake != 0 { IOPMAssertionRelease(awake); awake = 0 }
    }
    let onLock: () -> Void
    var sls: (conn: MainConn, create: SpaceCreate, level: SpaceLevel, show: ShowSpaces, add: AddWindows, destroy: DestroySpace?)?

    init(onLock: @escaping () -> Void) {
        self.onLock = onLock
        if let h = dlopen("/System/Library/PrivateFrameworks/SkyLight.framework/Versions/A/SkyLight", RTLD_NOW),
           let a = dlsym(h, "SLSMainConnectionID"), let b = dlsym(h, "SLSSpaceCreate"),
           let c = dlsym(h, "SLSSpaceSetAbsoluteLevel"), let d = dlsym(h, "SLSShowSpaces"),
           let e = dlsym(h, "SLSSpaceAddWindowsAndRemoveFromSpaces") {
            sls = (unsafeBitCast(a, to: MainConn.self), unsafeBitCast(b, to: SpaceCreate.self),
                   unsafeBitCast(c, to: SpaceLevel.self), unsafeBitCast(d, to: ShowSpaces.self),
                   unsafeBitCast(e, to: AddWindows.self), dlsym(h, "SLSSpaceDestroy").map { unsafeBitCast($0, to: DestroySpace.self) })
        } else {
            NSLog("Alfred: SkyLight not available, no lock screen panel")
        }
        let dnc = DistributedNotificationCenter.default()
        dnc.addObserver(forName: .init("com.apple.screenIsLocked"), object: nil, queue: .main) { [weak self] _ in
            self?.onLock(); self?.show()
        }
        dnc.addObserver(forName: .init("com.apple.screenIsUnlocked"), object: nil, queue: .main) { [weak self] _ in self?.hide() }
        if Self.isLocked() { DispatchQueue.main.asyncAfter(deadline: .now() + 2) { [weak self] in self?.show() } }
    }

    func wanted() -> Bool {
        guard let data = try? Data(contentsOf: saverFile),
              let s = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return true }
        return (s["lock_screen"] as? Bool) ?? true
    }

    /// Locked right now? (Alfred may start, or restart, while the Mac is already locked.)
    static func isLocked() -> Bool {
        guard let d = CGSessionCopyCurrentDictionary() as? [String: Any] else { return false }
        return (d["CGSSessionScreenIsLocked"] as? Bool) ?? ((d["CGSSessionScreenIsLocked"] as? NSNumber)?.boolValue ?? false)
    }

    func show() {
        guard let sls, windows.isEmpty, wanted(),
              let token = (try? String(contentsOf: tokenFile, encoding: .utf8))?.trimmingCharacters(in: .whitespacesAndNewlines),
              !token.isEmpty else { return }
        let cid = sls.conn()
        if space == 0 {
            space = sls.create(cid, 1, 0)
            _ = sls.level(cid, space, 400)
            _ = sls.show(cid, [NSNumber(value: space)] as CFArray)
        }
        // every display: macOS shows its lock screen on all of them. The first screen is the one with the
        // menu bar, where macOS draws the avatar and password box; lock.html leaves a clear hole there.
        for (i, screen) in NSScreen.screens.enumerated() {
            let w = NSWindow(contentRect: screen.frame, styleMask: [.borderless], backing: .buffered, defer: false, screen: screen)
            w.isOpaque = false
            w.backgroundColor = .clear
            w.hasShadow = false
            w.ignoresMouseEvents = true
            w.canBecomeVisibleWithoutLogin = true
            w.isReleasedWhenClosed = false
            w.level = .screenSaver
            let conf = WKWebViewConfiguration()
            conf.websiteDataStore = .default()
            let web = WKWebView(frame: NSRect(origin: .zero, size: screen.frame.size), configuration: conf)
            web.setValue(false, forKey: "drawsBackground")
            web.load(URLRequest(url: URL(string: "\(base)/lock.html#t=\(token)\(i == 0 ? "&main=1" : "")")!))
            w.contentView = web
            w.setFrame(screen.frame, display: true)
            _ = sls.add(cid, space, [NSNumber(value: w.windowNumber)] as CFArray, 7)
            w.orderFrontRegardless()
            windows.append(w)
        }
        holdAwake()
        NSLog("Alfred: lock screen panel up on %d display(s), space %llu", windows.count, space)
    }

    func hide() {
        letGo()
        for w in windows {
            (w.contentView as? WKWebView)?.loadHTMLString("", baseURL: nil)
            w.orderOut(nil)
            w.close()
        }
        windows.removeAll()
    }
}

/// Reads the user's optional Network & Startup Guard (~/.config/alfredo/gate.json) + status (vpn.json).
/// OFF by default: if gate.json is missing or enabled != true, returns nil (Alfred opens freely).
func vpnBlocked() -> (why: String, app: String)? {
    guard let gdata = try? Data(contentsOf: gateFile),
          let g = try? JSONSerialization.jsonObject(with: gdata) as? [String: Any],
          (g["enabled"] as? Bool) == true,
          let kind = g["kind"] as? String, kind != "none" else {
        return nil
    }
    let configuredApp = (g["app"] as? String ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
    guard let data = try? Data(contentsOf: vpnFile),
          let s = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
        return ("Starting your network guard check…", configuredApp)
    }
    if (s["enabled"] as? Bool) == false { return nil }
    let app = ((s["app"] as? String) ?? configuredApp).trimmingCharacters(in: .whitespacesAndNewlines)
    guard let checked = s["checked"] as? Double, Date().timeIntervalSince1970 - checked <= 20 else {
        return ("Alfred's guard has stopped reporting.", app)
    }
    if (s["up"] as? Bool) == true { return nil }
    let why = (s["why"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines)
    let fallback = (s["host"] as? String).flatMap { $0.isEmpty ? nil : "Required connection (\($0)) isn't ready." }
        ?? "Your required network or app check isn't ready."
    return ((why?.isEmpty == false ? why! : fallback) + "\nAlfred opens again as soon as it is ready.", app)
}

// The page's SpeechRecognition, answered by Listener below.
let speechShim = """
(() => {
  class AlfredSR {
    constructor() { this.lang = "en-US"; this.interimResults = true; this.continuous = false; }
    start() { window.__alfredSR = this; webkit.messageHandlers.speech.postMessage({ cmd: "start", lang: this.lang }); }
    stop() { webkit.messageHandlers.speech.postMessage({ cmd: "stop" }); }
    abort() { webkit.messageHandlers.speech.postMessage({ cmd: "abort" }); }
    _result(text, isFinal) { this.onresult?.({ results: [{ isFinal, 0: { transcript: text }, length: 1 }] }); }
    _error(code) { this.onerror?.({ error: code }); }
    _end() { this.onend?.(); }
  }
  window.SpeechRecognition = window.webkitSpeechRecognition = AlfredSR;
})();
"""

final class Listener: NSObject {
    weak var web: WKWebView?
    private let engine = AVAudioEngine()
    private var request: SFSpeechAudioBufferRecognitionRequest?
    private var task: SFSpeechRecognitionTask?
    private var silence: Timer?
    private var heard = ""
    private var running = false

    func handle(_ body: [String: Any]) {
        switch body["cmd"] as? String {
        case "start": start(lang: body["lang"] as? String ?? "en-US")
        case "stop": finish()
        default: finish(abort: true)
        }
    }

    private func js(_ s: String) { DispatchQueue.main.async { self.web?.evaluateJavaScript("window.__alfredSR?.\(s)") } }
    private func quote(_ s: String) -> String {
        let data = try! JSONSerialization.data(withJSONObject: [s])
        return String(String(data: data, encoding: .utf8)!.dropFirst().dropLast())
    }

    private func start(lang: String) {
        if running { finish(abort: true) }
        SFSpeechRecognizer.requestAuthorization { status in
            DispatchQueue.main.async {
                guard status == .authorized else { self.fail("not-allowed"); return }
                AVCaptureDevice.requestAccess(for: .audio) { ok in
                    DispatchQueue.main.async { ok ? self.begin(lang: lang) : self.fail("not-allowed") }
                }
            }
        }
    }

    private func begin(lang: String) {
        guard let rec = SFSpeechRecognizer(locale: Locale(identifier: lang)) ?? SFSpeechRecognizer(), rec.isAvailable else {
            fail("service-not-allowed"); return
        }
        let req = SFSpeechAudioBufferRecognitionRequest()
        req.shouldReportPartialResults = true
        request = req
        heard = ""
        let input = engine.inputNode
        input.removeTap(onBus: 0)
        input.installTap(onBus: 0, bufferSize: 1024, format: input.outputFormat(forBus: 0)) { buf, _ in req.append(buf) }
        do { engine.prepare(); try engine.start() } catch { fail("audio-capture"); return }
        running = true
        task = rec.recognitionTask(with: req) { [weak self] result, error in
            DispatchQueue.main.async {
                guard let self, self.running else { return }
                if let result {
                    self.heard = result.bestTranscription.formattedString
                    self.js("_result(\(self.quote(self.heard)), false)")
                    self.arm(after: 1.4)  // a short pause ends the sentence, like the browser does
                    if result.isFinal { self.finish() }
                } else if error != nil {
                    self.heard.isEmpty ? self.fail("no-speech") : self.finish()
                }
            }
        }
        arm(after: 8)  // nothing said at all
    }

    private func arm(after seconds: TimeInterval) {
        silence?.invalidate()
        silence = Timer.scheduledTimer(withTimeInterval: seconds, repeats: false) { [weak self] _ in
            guard let self else { return }
            self.heard.isEmpty ? self.fail("no-speech") : self.finish()
        }
    }

    private func teardown() {
        silence?.invalidate(); silence = nil
        if engine.isRunning { engine.stop() }
        engine.inputNode.removeTap(onBus: 0)
        request?.endAudio(); task?.cancel()
        request = nil; task = nil
        running = false
    }

    private func finish(abort: Bool = false) {
        let was = running
        teardown()
        guard was else { return }
        if !abort, !heard.isEmpty { js("_result(\(quote(heard)), true)") }
        js("_end()")
    }

    private func fail(_ code: String) {
        teardown()
        js("_error(\(quote(code)))")
        js("_end()")
    }
}

// Bridge exposed inside pill.html so Esc hides the floating panel and Expand opens the full window.
let pillBridge = """
(() => {
  window.AlfredPill = {
    hide: () => webkit.messageHandlers.pill.postMessage({ cmd: "hide" }),
    expand: () => webkit.messageHandlers.pill.postMessage({ cmd: "expand" }),
  };
})();
"""

/// Frameless NSPanel that still accepts keyboard focus cleanly when summoned via Option+Space.
final class KeyPanel: NSPanel {
    override var canBecomeKey: Bool { true }
    override var canBecomeMain: Bool { false }
}

/// Spotlight-style floating quick command pill summoned from anywhere with Option+Space.
final class QuickPanel: NSObject, NSWindowDelegate, WKScriptMessageHandler {
    private var panel: KeyPanel?
    private var web: WKWebView?
    private let listener = Listener()
    private let onExpand: () -> Void
    private let isBlocked: () -> Bool

    init(onExpand: @escaping () -> Void, isBlocked: @escaping () -> Bool) {
        self.onExpand = onExpand
        self.isBlocked = isBlocked
    }

    func toggle() {
        if let p = panel, p.isVisible {
            hide()
        } else {
            show()
        }
    }

    func show() {
        if isBlocked() { onExpand(); return }
        if panel == nil { build() }
        guard let p = panel else { return }
        let screen = NSScreen.main ?? NSScreen.screens.first
        if let f = screen?.visibleFrame {
            let w: CGFloat = 680, h: CGFloat = 440
            let x = f.origin.x + (f.size.width - w) / 2
            let y = f.origin.y + f.size.height * 0.62 - h / 2
            p.setFrame(NSRect(x: x, y: y, width: w, height: h), display: true)
        }
        p.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        web?.evaluateJavaScript("window.__pillFocus?.()")
    }

    func hide() {
        listener.handle(["cmd": "abort"])
        panel?.orderOut(nil)
    }

    func unload() {
        hide()
        web?.loadHTMLString("", baseURL: nil)
        panel = nil
        web = nil
    }

    private func build() {
        guard let token = (try? String(contentsOf: tokenFile, encoding: .utf8))?.trimmingCharacters(in: .whitespacesAndNewlines),
              !token.isEmpty else { return }
        let conf = WKWebViewConfiguration()
        conf.websiteDataStore = .default()
        conf.mediaTypesRequiringUserActionForPlayback = []
        conf.userContentController.addUserScript(WKUserScript(source: speechShim, injectionTime: .atDocumentStart, forMainFrameOnly: true))
        conf.userContentController.addUserScript(WKUserScript(source: pillBridge, injectionTime: .atDocumentStart, forMainFrameOnly: true))
        conf.userContentController.add(self, name: "speech")
        conf.userContentController.add(self, name: "pill")
        let wv = WKWebView(frame: NSRect(x: 0, y: 0, width: 680, height: 440), configuration: conf)
        wv.setValue(false, forKey: "drawsBackground")
        wv.autoresizingMask = [.width, .height]
        wv.load(URLRequest(url: URL(string: "\(base)/pill.html#t=\(token)")!))
        listener.web = wv

        let p = KeyPanel(contentRect: NSRect(x: 0, y: 0, width: 680, height: 440),
                         styleMask: [.borderless, .nonactivatingPanel],
                         backing: .buffered, defer: false)
        p.isOpaque = false
        p.backgroundColor = .clear
        p.hasShadow = true
        p.level = .floating
        p.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .transient]
        p.isMovableByWindowBackground = true
        p.delegate = self
        p.contentView = wv
        panel = p
        web = wv
    }

    func windowDidResignKey(_ notification: Notification) { hide() }

    func userContentController(_ c: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let body = message.body as? [String: Any] else { return }
        if message.name == "speech" { listener.handle(body); return }
        if message.name == "pill", let cmd = body["cmd"] as? String {
            if cmd == "hide" { hide() }
            else if cmd == "expand" { hide(); onExpand() }
        }
    }
}

/// Global Option+Space hotkey via Carbon RegisterEventHotKey (no Accessibility permission needed).
final class GlobalHotkey {
    private var ref: EventHotKeyRef?
    private var handler: EventHandlerRef?
    private let onFire: () -> Void

    init(onFire: @escaping () -> Void) {
        self.onFire = onFire
        var spec = EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed))
        let selfPtr = Unmanaged.passUnretained(self).toOpaque()
        InstallEventHandler(GetApplicationEventTarget(), { _, _, userData in
            guard let userData else { return noErr }
            let me = Unmanaged<GlobalHotkey>.fromOpaque(userData).takeUnretainedValue()
            DispatchQueue.main.async { me.onFire() }
            return noErr
        }, 1, &spec, selfPtr, &handler)
        let id = EventHotKeyID(signature: OSType(0x414C4652), id: 1)  // 'ALFR'
        RegisterEventHotKey(UInt32(kVK_Space), UInt32(optionKey), id, GetApplicationEventTarget(), 0, &ref)
    }

    deinit {
        if let ref { UnregisterEventHotKey(ref) }
        if let handler { RemoveEventHandler(handler) }
    }
}

final class App: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler, WKDownloadDelegate {
    var window: NSWindow!
    var web: WKWebView!
    let listener = Listener()
    var shield: NSView!
    var shieldText: NSTextField!
    var shieldOpenBtn: NSButton!
    var shieldApp: String = ""
    var blocked: String? = "starting"
    var saver: Saver!
    var lockPanel: LockPanel!
    var quick: QuickPanel!
    var hotkey: GlobalHotkey?
    var statusItem: NSStatusItem?

    func applicationDidFinishLaunching(_ note: Notification) {
        buildMenu()
        let conf = WKWebViewConfiguration()
        conf.websiteDataStore = .default()
        conf.mediaTypesRequiringUserActionForPlayback = []
        conf.userContentController.addUserScript(WKUserScript(source: speechShim, injectionTime: .atDocumentStart, forMainFrameOnly: true))
        conf.userContentController.add(self, name: "speech")
        web = WKWebView(frame: .zero, configuration: conf)
        web.navigationDelegate = self
        web.uiDelegate = self
        web.setValue(false, forKey: "drawsBackground")  // no white flash before the dark page paints
        listener.web = web

        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1280, height: 860),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        window.title = "Alfred"
        window.titlebarAppearsTransparent = true  // a slim dark bar of its own, so it never covers the page
        window.backgroundColor = NSColor(red: 0x0D / 255, green: 0x17 / 255, blue: 0x26 / 255, alpha: 1)
        window.appearance = NSAppearance(named: .darkAqua)
        window.minSize = NSSize(width: 420, height: 560)
        let root = NSView()
        web.frame = root.bounds; web.autoresizingMask = [.width, .height]
        root.addSubview(web)
        buildShield(in: root)
        window.contentView = root
        window.center()
        window.setFrameAutosaveName("AlfredMain")
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        gate()
        Timer.scheduledTimer(withTimeInterval: 2, repeats: true) { [weak self] _ in self?.gate() }
        saver = Saver(blocked: { [weak self] in self?.blocked != nil })
        lockPanel = LockPanel(onLock: { [weak self] in self?.saver.hide() })
        quick = QuickPanel(onExpand: { [weak self] in self?.showMain() }, isBlocked: { [weak self] in self?.blocked != nil })
        hotkey = GlobalHotkey { [weak self] in self?.quick.toggle() }
        buildStatusBar()
        Timer.scheduledTimer(withTimeInterval: 10, repeats: true) { [weak self] _ in self?.pollTrayStatus() }
    }

    func showMain() {
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    func buildStatusBar() {
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        item.button?.title = "A"
        item.button?.font = .systemFont(ofSize: 13, weight: .bold)
        let m = NSMenu()
        let qItem = NSMenuItem(title: "Quick Command (⌥Space)", action: #selector(toggleQuick), keyEquivalent: "")
        qItem.target = self; m.addItem(qItem)
        let oItem = NSMenuItem(title: "Open Alfred", action: #selector(openMainMenu), keyEquivalent: "")
        oItem.target = self; m.addItem(oItem)
        m.addItem(.separator())
        let fItem = NSMenuItem(title: "Focus mode (1 hour)", action: #selector(focusHour), keyEquivalent: "")
        fItem.target = self; m.addItem(fItem)
        let accItem = NSMenuItem(title: "Access", action: nil, keyEquivalent: "")
        let accMenu = NSMenu()
        for (lbl, mode) in [("Ask first", "ask"), ("Risky only", "risky"), ("Full", "full")] {
            let sub = NSMenuItem(title: lbl, action: #selector(setAccessMode(_:)), keyEquivalent: "")
            sub.representedObject = mode; sub.target = self; accMenu.addItem(sub)
        }
        accItem.submenu = accMenu; m.addItem(accItem)
        m.addItem(.separator())
        m.addItem(withTitle: "Quit Alfred", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        item.menu = m
        statusItem = item
    }

    @objc func toggleQuick() { quick.toggle() }
    @objc func openMainMenu() { showMain() }
    @objc func focusHour() { postCore("/api/calendar/focus", ["minutes": 60, "reason": "Focus mode"]) }
    @objc func setAccessMode(_ sender: NSMenuItem) {
        if let mode = sender.representedObject as? String { postCore("/api/access", ["access": mode], method: "PUT") }
    }

    private func postCore(_ path: String, _ payload: [String: Any], method: String = "POST") {
        guard let token = (try? String(contentsOf: tokenFile, encoding: .utf8))?.trimmingCharacters(in: .whitespacesAndNewlines),
              !token.isEmpty, let url = URL(string: base + path),
              let data = try? JSONSerialization.data(withJSONObject: payload) else { return }
        var req = URLRequest(url: url)
        req.httpMethod = method
        req.httpBody = data
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        URLSession.shared.dataTask(with: req).resume()
    }

    private func pollTrayStatus() {
        guard blocked == nil,
              let token = (try? String(contentsOf: tokenFile, encoding: .utf8))?.trimmingCharacters(in: .whitespacesAndNewlines),
              !token.isEmpty, let url = URL(string: base + "/api/events?wait=0") else {
            DispatchQueue.main.async { self.statusItem?.button?.title = "A" }
            return
        }
        var req = URLRequest(url: url)
        req.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        URLSession.shared.dataTask(with: req) { [weak self] data, _, _ in
            guard let data,
                  let j = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                  let pend = j["pending"] as? [Any] else { return }
            DispatchQueue.main.async {
                self?.statusItem?.button?.title = pend.isEmpty ? "A" : "A●"
            }
        }.resume()
    }

    // The optional Network & Startup Guard: when enabled and not ready, Alfred's page is paused and covered.
    func buildShield(in root: NSView) {
        shield = NSView(frame: root.bounds)
        shield.autoresizingMask = [.width, .height]
        shield.wantsLayer = true
        shield.layer?.backgroundColor = NSColor(red: 0x0D / 255, green: 0x17 / 255, blue: 0x26 / 255, alpha: 1).cgColor
        let title = NSTextField(labelWithString: "ALFRED IS PAUSED")
        title.font = .systemFont(ofSize: 22, weight: .semibold)
        title.textColor = NSColor(red: 0xF4 / 255, green: 0xC4 / 255, blue: 0x30 / 255, alpha: 1)
        shieldText = NSTextField(wrappingLabelWithString: "")
        shieldText.alignment = .center
        shieldText.font = .systemFont(ofSize: 15)
        shieldText.textColor = NSColor(red: 0xE3 / 255, green: 0xF5 / 255, blue: 0xFF / 255, alpha: 1)
        shieldOpenBtn = NSButton(title: "Open App", target: self, action: #selector(openGuardedApp))
        shieldOpenBtn.bezelStyle = .rounded
        shieldOpenBtn.isHidden = true
        let offBtn = NSButton(title: "Turn off guard", target: self, action: #selector(turnOffGuard))
        offBtn.bezelStyle = .rounded
        let actions = NSStackView(views: [shieldOpenBtn, offBtn])
        actions.orientation = .horizontal
        actions.spacing = 12
        let stack = NSStackView(views: [title, shieldText, actions])
        stack.orientation = .vertical
        stack.alignment = .centerX
        stack.spacing = 16
        stack.translatesAutoresizingMaskIntoConstraints = false
        shield.addSubview(stack)
        NSLayoutConstraint.activate([
            stack.centerXAnchor.constraint(equalTo: shield.centerXAnchor),
            stack.centerYAnchor.constraint(equalTo: shield.centerYAnchor),
            stack.widthAnchor.constraint(lessThanOrEqualToConstant: 440),
        ])
        root.addSubview(shield)
    }

    func gate() {
        let state = vpnBlocked()
        let why = state?.why
        let app = state?.app ?? ""
        if why == blocked && app == shieldApp { return }
        let wasBlocked = blocked != nil
        blocked = why
        shieldApp = app
        if let why {
            shieldText.stringValue = why
            if app.isEmpty {
                shieldOpenBtn.isHidden = true
            } else {
                shieldOpenBtn.title = "Open \(app)"
                shieldOpenBtn.isHidden = false
            }
            shield.isHidden = false
            listener.handle(["cmd": "abort"])
            quick?.unload()
            web.loadHTMLString("", baseURL: nil)  // nothing of Alfred stays alive behind the cover
        } else {
            shield.isHidden = true
            if wasBlocked { load() }
        }
    }

    @objc func openGuardedApp() {
        guard !shieldApp.isEmpty else { return }
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/open")
        p.arguments = ["-a", shieldApp]
        try? p.run()
    }

    @objc func turnOffGuard() {
        var cfg: [String: Any] = [:]
        if let data = try? Data(contentsOf: gateFile),
           let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
            cfg = obj
        }
        cfg["enabled"] = false
        if cfg["kind"] == nil { cfg["kind"] = "none" }
        try? FileManager.default.createDirectory(at: gateFile.deletingLastPathComponent(), withIntermediateDirectories: true)
        if let out = try? JSONSerialization.data(withJSONObject: cfg, options: [.prettyPrinted]) {
            try? out.write(to: gateFile, options: .atomic)
        }
        let openStatus: [String: Any] = ["enabled": false, "up": true, "kind": "none", "host": "", "why": "", "checked": Date().timeIntervalSince1970]
        if let sdata = try? JSONSerialization.data(withJSONObject: openStatus) {
            try? sdata.write(to: vpnFile, options: .atomic)
        }
        // Also notify core immediately so API/WebSocket unblock without waiting for the 5s refresh loop.
        if let token = (try? String(contentsOf: tokenFile, encoding: .utf8))?.trimmingCharacters(in: .whitespacesAndNewlines),
           !token.isEmpty,
           let url = URL(string: base + "/api/gate"),
           let body = try? JSONSerialization.data(withJSONObject: cfg) {
            var req = URLRequest(url: url)
            req.httpMethod = "PUT"
            req.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
            req.httpBody = body
            URLSession.shared.dataTask(with: req).resume()
        }
        gate()
    }

    func load() {
        guard blocked == nil else { return }
        DispatchQueue.global().async {
            for _ in 0..<30 {
                if let url = URL(string: base + "/api/health"), (try? Data(contentsOf: url)) != nil { break }
                Thread.sleep(forTimeInterval: 1)
            }
            let token = (try? String(contentsOf: tokenFile, encoding: .utf8))?.trimmingCharacters(in: .whitespacesAndNewlines)
            DispatchQueue.main.async {
                guard self.blocked == nil else { return }
                guard let token, !token.isEmpty else { self.coreDown(); return }
                self.web.load(URLRequest(url: URL(string: "\(base)/#t=\(token)")!))
            }
        }
    }

    func coreDown() {
        let a = NSAlert()
        a.messageText = "Alfred's core isn't running"
        a.informativeText = "Start it with:\nlaunchctl kickstart gui/\(getuid())/com.alfredo.core\n\nLogs: ~/Library/Logs/alfredo.log"
        a.addButton(withTitle: "Try again"); a.addButton(withTitle: "Quit")
        a.runModal() == .alertFirstButtonReturn ? load() : NSApp.terminate(nil)
    }

    func buildMenu() {
        let main = NSMenu()
        let appItem = NSMenuItem(); main.addItem(appItem)
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "About Alfred", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "Reload", action: #selector(reload), keyEquivalent: "r")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "Hide Alfred", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        appMenu.addItem(withTitle: "Quit Alfred", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = appMenu
        let editItem = NSMenuItem(); main.addItem(editItem)
        let edit = NSMenu(title: "Edit")
        edit.addItem(withTitle: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
        edit.addItem(withTitle: "Redo", action: Selector(("redo:")), keyEquivalent: "Z")
        edit.addItem(.separator())
        edit.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = edit
        let winItem = NSMenuItem(); main.addItem(winItem)
        let win = NSMenu(title: "Window")
        win.addItem(withTitle: "Minimize", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        win.addItem(withTitle: "Close", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        winItem.submenu = win
        NSApp.mainMenu = main
        NSApp.windowsMenu = win
    }

    @objc func reload() {
        // A real reload. (Loading "/#t=..." over "/" would only change the fragment and reload nothing.)
        if web.url?.host == "127.0.0.1" { web.reloadFromOrigin() } else { load() }
    }

    // Closing the window hides it; the Dock icon brings it back.
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows: Bool) -> Bool {
        window.makeKeyAndOrderFront(nil); return true
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }

    // Voice
    func userContentController(_ c: WKUserContentController, didReceive message: WKScriptMessage) {
        if message.name == "speech", let body = message.body as? [String: Any] { listener.handle(body) }
    }
    func webView(_ webView: WKWebView, requestMediaCapturePermissionFor origin: WKSecurityOrigin,
                 initiatedByFrame frame: WKFrameInfo, type: WKMediaCaptureType,
                 decisionHandler: @escaping (WKPermissionDecision) -> Void) {
        decisionHandler(origin.host == "127.0.0.1" ? .grant : .deny)
    }

    // Links out of Alfred open in the default browser; files download to ~/Downloads.
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if action.shouldPerformDownload { decisionHandler(.download); return }
        if let url = action.request.url, let host = url.host, host != "127.0.0.1", action.navigationType == .linkActivated || action.targetFrame == nil {
            NSWorkspace.shared.open(url); decisionHandler(.cancel); return
        }
        decisionHandler(.allow)
    }
    func webView(_ webView: WKWebView, decidePolicyFor response: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        decisionHandler(response.canShowMIMEType ? .allow : .download)
    }
    func webView(_ webView: WKWebView, createWebViewWith c: WKWebViewConfiguration, for action: WKNavigationAction,
                 windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = action.request.url { NSWorkspace.shared.open(url) }
        return nil
    }
    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) { download.delegate = self }
    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) { download.delegate = self }
    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse, suggestedFilename: String,
                  completionHandler: @escaping (URL?) -> Void) {
        let dir = FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask)[0]
        var dest = dir.appendingPathComponent(suggestedFilename)
        let stem = dest.deletingPathExtension().lastPathComponent, ext = dest.pathExtension
        var n = 1
        while FileManager.default.fileExists(atPath: dest.path) {
            n += 1
            dest = dir.appendingPathComponent(ext.isEmpty ? "\(stem) \(n)" : "\(stem) \(n).\(ext)")
        }
        completionHandler(dest)
        DispatchQueue.main.asyncAfter(deadline: .now() + 1) { NSWorkspace.shared.activateFileViewerSelecting([dest]) }
    }

    // Uploads and page dialogs
    func webView(_ webView: WKWebView, runOpenPanelWith p: WKOpenPanelParameters, initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping ([URL]?) -> Void) {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = p.allowsMultipleSelection
        panel.canChooseDirectories = false
        panel.beginSheetModal(for: window) { completionHandler($0 == .OK ? panel.urls : nil) }
    }
    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping () -> Void) {
        let a = NSAlert(); a.messageText = message
        a.beginSheetModal(for: window) { _ in completionHandler() }
    }
    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping (Bool) -> Void) {
        let a = NSAlert(); a.messageText = message
        a.addButton(withTitle: "OK"); a.addButton(withTitle: "Cancel")
        a.beginSheetModal(for: window) { completionHandler($0 == .alertFirstButtonReturn) }
    }
    func webView(_ webView: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String, defaultText: String?,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (String?) -> Void) {
        let a = NSAlert(); a.messageText = prompt
        let field = NSTextField(frame: NSRect(x: 0, y: 0, width: 260, height: 24)); field.stringValue = defaultText ?? ""
        a.accessoryView = field
        a.addButton(withTitle: "OK"); a.addButton(withTitle: "Cancel")
        a.beginSheetModal(for: window) { completionHandler($0 == .alertFirstButtonReturn ? field.stringValue : nil) }
    }

    // If the core restarts under us, come back when it does.
    func webView(_ webView: WKWebView, didFailProvisionalNavigation n: WKNavigation!, withError error: Error) {
        DispatchQueue.main.asyncAfter(deadline: .now() + 2) { self.load() }
    }
    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) { load() }
}

let app = NSApplication.shared
let delegate = App()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
