import Cocoa
import WebKit

// かお消し: Pythonの本体を裏で起動し、画面をアプリケーションの窓に表示する

final class ChooseBridge: NSObject, WKScriptMessageHandler {
    weak var webView: WKWebView?

    func userContentController(_ userContentController: WKUserContentController,
                               didReceive message: WKScriptMessage) {
        guard let body = message.body as? [String: Any],
              let token = body["token"] as? String,
              let kind = body["kind"] as? String else { return }
        let panel = NSOpenPanel()
        panel.message = body["prompt"] as? String ?? ""
        panel.prompt = "選ぶ"
        panel.canChooseFiles = kind != "folder"
        panel.canChooseDirectories = kind == "folder"
        panel.allowsMultipleSelection = false
        panel.begin { [weak self] response in
            var pathJSON = "null"
            if response == .OK, let url = panel.url,
               let data = try? JSONSerialization.data(withJSONObject: [url.path]),
               let text = String(data: data, encoding: .utf8) {
                pathJSON = String(text.dropFirst().dropLast())
            }
            let js = "window.__chooseDone && window.__chooseDone('\(token)', \(pathJSON))"
            self?.webView?.evaluateJavaScript(js, completionHandler: nil)
        }
    }
}

enum UpdateChecker {
    static let releasesAPI = URL(string:
        "https://api.github.com/repos/ihsorihemuk52967828/kaokeshi/releases/latest")!
    static let releasesPage = URL(string:
        "https://github.com/ihsorihemuk52967828/kaokeshi/releases")!

    static var currentVersion: String {
        Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "0.0.0"
    }

    static func parts(_ version: String) -> [Int] {
        version.trimmingCharacters(in: CharacterSet(charactersIn: "vV "))
            .split(separator: ".")
            .map { Int($0.prefix(while: { $0.isNumber })) ?? 0 }
    }

    static func isNewer(_ candidate: String, than current: String) -> Bool {
        let a = parts(candidate), b = parts(current)
        for i in 0..<max(a.count, b.count) {
            let x = i < a.count ? a[i] : 0
            let y = i < b.count ? b[i] : 0
            if x != y { return x > y }
        }
        return false
    }

    static func check(manual: Bool) {
        var request = URLRequest(url: releasesAPI)
        request.timeoutInterval = 10
        request.setValue("application/vnd.github+json", forHTTPHeaderField: "Accept")
        request.setValue("kaokeshi/\(currentVersion)", forHTTPHeaderField: "User-Agent")
        URLSession.shared.dataTask(with: request) { data, response, _ in
            var version: String? = nil
            var page = releasesPage
            if let data = data,
               (response as? HTTPURLResponse)?.statusCode == 200,
               let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
               let tag = object["tag_name"] as? String {
                version = tag.trimmingCharacters(in: CharacterSet(charactersIn: "vV"))
                if let url = (object["html_url"] as? String).flatMap(URL.init(string:)) {
                    page = url
                }
            }
            DispatchQueue.main.async {
                if let version = version, isNewer(version, than: currentVersion) {
                    let alert = NSAlert()
                    alert.messageText = "新しい版 \(version) があります"
                    alert.informativeText = "配布ページを開きますか。自動では置き換えません。"
                    alert.addButton(withTitle: "配布ページを開く")
                    alert.addButton(withTitle: "あとで")
                    if alert.runModal() == .alertFirstButtonReturn {
                        NSWorkspace.shared.open(page)
                    }
                } else if manual {
                    let alert = NSAlert()
                    alert.messageText = version == nil
                        ? "確認できませんでした" : "最新版です（\(currentVersion)）"
                    if version == nil {
                        alert.informativeText = "接続を確認してください。"
                    }
                    alert.addButton(withTitle: "OK")
                    alert.runModal()
                }
            }
        }.resume()
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate {
    var window: NSWindow!
    var webView: WKWebView!
    let bridge = ChooseBridge()
    var core: Process?
    var port: Int = 8767
    var logPath: String = ""

    func freePort() -> Int {
        let fd = Darwin.socket(AF_INET, SOCK_STREAM, 0)
        guard fd >= 0 else { return 8767 }
        defer { Darwin.close(fd) }
        var addr = sockaddr_in()
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = 0
        addr.sin_addr.s_addr = inet_addr("127.0.0.1")
        let bound = withUnsafePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                Darwin.bind(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }
        guard bound == 0 else { return 8767 }
        var actual = sockaddr_in()
        var length = socklen_t(MemoryLayout<sockaddr_in>.size)
        let got = withUnsafeMutablePointer(to: &actual) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                Darwin.getsockname(fd, $0, &length)
            }
        }
        guard got == 0 else { return 8767 }
        return Int(UInt16(bigEndian: actual.sin_port))
    }

    func startCore() -> Bool {
        guard let resources = Bundle.main.resourceURL else { return false }
        let exe = resources.appendingPathComponent("core/kaokeshi-core")
        guard FileManager.default.isExecutableFile(atPath: exe.path) else { return false }
        port = freePort()

        let support = FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Application Support/かお消し")
        try? FileManager.default.createDirectory(at: support,
                                                 withIntermediateDirectories: true)
        let logURL = support.appendingPathComponent("かお消し.log")
        logPath = logURL.path
        FileManager.default.createFile(atPath: logPath, contents: nil)
        let logHandle = try? FileHandle(forWritingTo: logURL)

        let process = Process()
        process.executableURL = exe
        process.arguments = ["--no-browser"]
        var env = ProcessInfo.processInfo.environment
        env["KAOKESHI_PORT"] = String(port)
        env["KAOKESHI_IN_APP"] = "1"
        process.environment = env
        process.standardOutput = logHandle
        process.standardError = logHandle
        do {
            try process.run()
        } catch {
            return false
        }
        core = process
        return true
    }

    func waitForCore(completion: @escaping (Bool) -> Void) {
        let url = URL(string: "http://127.0.0.1:\(port)/api/settings")!
        var attempts = 0
        func poll() {
            attempts += 1
            var request = URLRequest(url: url)
            request.timeoutInterval = 2
            URLSession.shared.dataTask(with: request) { _, response, _ in
                let ok = (response as? HTTPURLResponse)?.statusCode == 200
                DispatchQueue.main.async {
                    if ok {
                        completion(true)
                    } else if attempts >= 60 || self.core?.isRunning == false {
                        completion(false)
                    } else {
                        DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { poll() }
                    }
                }
            }.resume()
        }
        poll()
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        buildMenu()

        let config = WKWebViewConfiguration()
        config.userContentController.add(bridge, name: "choosePath")
        webView = WKWebView(frame: NSRect(x: 0, y: 0, width: 1180, height: 840),
                            configuration: config)
        bridge.webView = webView

        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1180, height: 840),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        window.title = "かお消し"
        window.contentView = webView
        window.delegate = self
        window.center()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)

        webView.loadHTMLString(
            "<html lang=\"ja\"><body style=\"font-family:sans-serif;margin:24px\">" +
            "<h2>かお消し</h2><p>準備しています。少しお待ちください。</p></body></html>",
            baseURL: nil)

        guard startCore() else {
            showFailure()
            return
        }
        waitForCore { [weak self] ok in
            guard let self = self else { return }
            if ok {
                self.webView.load(URLRequest(
                    url: URL(string: "http://127.0.0.1:\(self.port)/")!))
                DispatchQueue.main.asyncAfter(deadline: .now() + 1.0) {
                    UpdateChecker.check(manual: false)
                }
            } else {
                self.showFailure()
            }
        }
    }

    func showFailure() {
        let alert = NSAlert()
        alert.messageText = "かお消しを起動できませんでした"
        alert.informativeText = "記録は \(logPath) にあります。"
        alert.addButton(withTitle: "OK")
        alert.runModal()
        NSApp.terminate(nil)
    }

    func buildMenu() {
        let mainMenu = NSMenu()

        let appItem = NSMenuItem()
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "かお消しについて",
                        action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)),
                        keyEquivalent: "")
        appMenu.addItem(NSMenuItem.separator())
        let updateItem = NSMenuItem(title: "新しい版を確認…",
                                    action: #selector(checkUpdate), keyEquivalent: "")
        updateItem.target = self
        appMenu.addItem(updateItem)
        appMenu.addItem(NSMenuItem.separator())
        appMenu.addItem(withTitle: "かお消しを終了",
                        action: #selector(NSApplication.terminate(_:)),
                        keyEquivalent: "q")
        appItem.submenu = appMenu
        mainMenu.addItem(appItem)

        let editItem = NSMenuItem()
        let editMenu = NSMenu(title: "編集")
        editMenu.addItem(withTitle: "取り消す", action: Selector(("undo:")), keyEquivalent: "z")
        editMenu.addItem(withTitle: "やり直す", action: Selector(("redo:")), keyEquivalent: "Z")
        editMenu.addItem(NSMenuItem.separator())
        editMenu.addItem(withTitle: "カット", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        editMenu.addItem(withTitle: "コピー", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: "ペースト", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        editMenu.addItem(withTitle: "すべてを選択",
                         action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = editMenu
        mainMenu.addItem(editItem)

        NSApp.mainMenu = mainMenu
    }

    @objc func checkUpdate() {
        UpdateChecker.check(manual: true)
    }

    func jobRunning() -> Bool {
        let url = URL(string: "http://127.0.0.1:\(port)/api/render/status")!
        var request = URLRequest(url: url)
        request.timeoutInterval = 2
        let semaphore = DispatchSemaphore(value: 0)
        var running = false
        URLSession.shared.dataTask(with: request) { data, _, _ in
            if let data = data,
               let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
                running = object["running"] as? Bool ?? false
            }
            semaphore.signal()
        }.resume()
        _ = semaphore.wait(timeout: .now() + 3)
        return running
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        if core?.isRunning == true, jobRunning() {
            let alert = NSAlert()
            alert.messageText = "検出または書き出しが実行中です"
            alert.informativeText = "終了すると中止されます。決定は保存されています。"
            alert.addButton(withTitle: "終了する")
            alert.addButton(withTitle: "続ける")
            if alert.runModal() != .alertFirstButtonReturn {
                return .terminateCancel
            }
        }
        return .terminateNow
    }

    func applicationWillTerminate(_ notification: Notification) {
        if let core = core, core.isRunning {
            core.terminate()
        }
    }

    func windowWillClose(_ notification: Notification) {
        NSApp.terminate(nil)
    }
}

let delegate = AppDelegate()
NSApplication.shared.delegate = delegate
NSApplication.shared.setActivationPolicy(.regular)
NSApplication.shared.run()
