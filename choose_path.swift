// かお消しのフォルダ・ファイル選択ダイアログ。
// osascript の choose folder は英語表示になるため、
// 日本語ローカライズのある「かお消し.app」の中から開く。
// 使い方: choose-path folder|file "案内の文"
import Cocoa

let args = CommandLine.arguments
let kind = args.count > 1 ? args[1] : "folder"
let prompt = args.count > 2 ? args[2] : ""

let app = NSApplication.shared
app.setActivationPolicy(.regular)
app.activate(ignoringOtherApps: true)

let panel = NSOpenPanel()
panel.message = prompt
panel.prompt = "選ぶ"
panel.canChooseFiles = kind != "folder"
panel.canChooseDirectories = kind == "folder"
panel.allowsMultipleSelection = false
panel.canCreateDirectories = kind == "folder"

if panel.runModal() == .OK, let url = panel.url {
    print(url.path)
    exit(0)
}
exit(1)
