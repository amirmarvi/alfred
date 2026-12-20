// Alfred for macOS: a native window around the shared UI (ui/), served by the local core.
// The page runs in desktop mode, exactly as in a browser. Voice in is native: the page's
// SpeechRecognition is replaced by one backed by Apple's speech recognizer.
// Build: macos/install.sh (swiftc, no Xcode project).
import AppKit
import AVFoundation
import Speech
import WebKit

let port = ProcessInfo.processInfo.environment["ALFREDO_PORT"] ?? "47900"
let base = "http://127.0.0.1:\(port)"
let tokenFile = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".config/alfredo/desktop.token")
let vpnFile = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".config/alfredo/vpn.json")

/// Same rule as core/alfredo/gate.py: fresh and "up", or Alfred stays shut. nil means open.
func vpnBlocked() -> String? {
    guard let data = try? Data(contentsOf: vpnFile),
          let s = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
        return "The VPN guard isn't running.\nRun macos/install.sh again."
    }
    let host = s["host"] as? String ?? "the live server"
    guard let checked = s["checked"] as? Double, Date().timeIntervalSince1970 - checked <= 20 else {
        return "The VPN guard has stopped reporting."
    }
    return (s["up"] as? Bool) == true ? nil : "OpenVPN isn't connected to \(host).\nAlfred opens again as soon as it is."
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

final class App: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler, WKDownloadDelegate {
    var window: NSWindow!
    var web: WKWebView!
    let listener = Listener()
    var shield: NSView!
    var shieldText: NSTextField!
    var blocked: String? = "starting"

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
        window.backgroundColor = NSColor(red: 0x03 / 255, green: 0x07 / 255, blue: 0x0C / 255, alpha: 1)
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
    }

    // The VPN gate: without the tunnel to the live server, Alfred's page is unloaded and covered.
    func buildShield(in root: NSView) {
        shield = NSView(frame: root.bounds)
        shield.autoresizingMask = [.width, .height]
        shield.wantsLayer = true
        shield.layer?.backgroundColor = NSColor(red: 0x03 / 255, green: 0x07 / 255, blue: 0x0C / 255, alpha: 1).cgColor
        let title = NSTextField(labelWithString: "ALFRED IS CLOSED")
        title.font = .systemFont(ofSize: 22, weight: .semibold)
        title.textColor = NSColor(red: 0xF4 / 255, green: 0xC4 / 255, blue: 0x30 / 255, alpha: 1)
        shieldText = NSTextField(wrappingLabelWithString: "")
        shieldText.alignment = .center
        shieldText.font = .systemFont(ofSize: 15)
        shieldText.textColor = NSColor(red: 0xE3 / 255, green: 0xF5 / 255, blue: 0xFF / 255, alpha: 1)
        let button = NSButton(title: "Open OpenVPN Connect", target: self, action: #selector(openVPN))
        button.bezelStyle = .rounded
        let stack = NSStackView(views: [title, shieldText, button])
        stack.orientation = .vertical
        stack.spacing = 16
        stack.translatesAutoresizingMaskIntoConstraints = false
        shield.addSubview(stack)
        NSLayoutConstraint.activate([
            stack.centerXAnchor.constraint(equalTo: shield.centerXAnchor),
            stack.centerYAnchor.constraint(equalTo: shield.centerYAnchor),
            stack.widthAnchor.constraint(lessThanOrEqualToConstant: 420),
        ])
        root.addSubview(shield)
    }

    func gate() {
        let why = vpnBlocked()
        if why == blocked { return }
        let wasBlocked = blocked != nil
        blocked = why
        if let why {
            shieldText.stringValue = why
            shield.isHidden = false
            listener.handle(["cmd": "abort"])
            web.loadHTMLString("", baseURL: nil)  // nothing of Alfred stays alive behind the cover
        } else {
            shield.isHidden = true
            if wasBlocked { load() }
        }
    }

    @objc func openVPN() {
        NSWorkspace.shared.open(URL(fileURLWithPath: "/Applications/OpenVPN Connect/OpenVPN Connect.app"))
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
