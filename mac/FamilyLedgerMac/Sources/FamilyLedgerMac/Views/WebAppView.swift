import AppKit
import SwiftUI
import UniformTypeIdentifiers
import WebKit

/// Mac 客户端 2.0：原生登录 + 内嵌完整网页界面。
/// 网页界面覆盖多行复式记一笔、改/删凭证、流水、账户、报表、科目余额表、科目、结账、设置、导出 Excel 和备份恢复。
struct WebAppView: View {
    @EnvironmentObject private var appState: AppState
    @StateObject private var model = WebViewModel()
    @State private var showSettings = false

    var body: some View {
        ZStack {
            WebAppContainer(model: model)

            if model.isLoading {
                ProgressView("正在打开账本…")
                    .padding(18)
                    .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 14))
            }

            if let errorMessage = model.errorMessage {
                VStack(spacing: 14) {
                    Image(systemName: "wifi.exclamationmark")
                        .font(.system(size: 36))
                        .foregroundStyle(.orange)
                    Text(errorMessage)
                        .multilineTextAlignment(.center)
                        .foregroundStyle(.secondary)
                    HStack(spacing: 10) {
                        Button("重试") {
                            model.reload(server: appState.serverAddress, token: appState.authToken)
                        }
                        .buttonStyle(.borderedProminent)
                        Button("设置服务器") { showSettings = true }
                    }
                }
                .padding(24)
                .frame(width: 380)
                .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 18))
                .overlay(RoundedRectangle(cornerRadius: 18).strokeBorder(.primary.opacity(0.08)))
            }
        }
        .frame(minWidth: 980, minHeight: 660)
        .navigationTitle("")
        .toolbar {
            ToolbarItemGroup(placement: .navigation) {
                Button {
                    model.reload(server: appState.serverAddress, token: appState.authToken)
                } label: {
                    Label("刷新", systemImage: "arrow.clockwise")
                }
                .help("刷新页面（⌘R）")

            }

            ToolbarItemGroup(placement: .primaryAction) {
                Button {
                    if let url = URL(string: appState.serverAddress) {
                        NSWorkspace.shared.open(url)
                    }
                } label: {
                    Label("在浏览器打开", systemImage: "safari")
                }
                .help("在默认浏览器打开")

                Button {
                    Task {
                        await model.clearWebData()
                        await appState.logout()
                    }
                } label: {
                    Label("退出", systemImage: "rectangle.portrait.and.arrow.right")
                }
                .help("退出登录")
            }
        }
        .sheet(isPresented: $showSettings) {
            SettingsView()
                .environmentObject(appState)
        }
        .onReceive(NotificationCenter.default.publisher(for: .familyLedgerReload)) { _ in
            model.reload(server: appState.serverAddress, token: appState.authToken)
        }
        .onReceive(NotificationCenter.default.publisher(for: .familyLedgerOpenSettings)) { _ in
            model.openSettingsPage { ok in
                if !ok { showSettings = true }
            }
        }
        .onReceive(NotificationCenter.default.publisher(for: .familyLedgerPrintPreview)) { _ in
            model.openPrintPreview()
        }
        .onReceive(NotificationCenter.default.publisher(for: .familyLedgerPrint)) { _ in
            model.printCurrentPage()
        }
        .onAppear {
            model.appState = appState
            model.start(server: appState.serverAddress, token: appState.authToken)
        }
    }
}

// MARK: - WKWebView 容器

private struct WebAppContainer: NSViewRepresentable {
    let model: WebViewModel

    func makeNSView(context: Context) -> WKWebView {
        model.webView
    }

    func updateNSView(_ nsView: WKWebView, context: Context) {}
}

// MARK: - WebView 控制器

@MainActor
final class WebViewModel: NSObject, ObservableObject {
    @Published private(set) var isLoading = false
    @Published private(set) var errorMessage: String?
    @Published private(set) var canGoBack = false

    let webView: WKWebView
    weak var appState: AppState?
    private var serverHost = ""
    private var didStart = false

    override init() {
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = .default()
        configuration.defaultWebpagePreferences.allowsContentJavaScript = true
        webView = WKWebView(frame: .zero, configuration: configuration)
        super.init()
        webView.navigationDelegate = self
        webView.uiDelegate = self
        webView.allowsBackForwardNavigationGestures = true
        webView.configuration.userContentController.add(ScriptMessageProxy(self), name: "familyLedger")
    }

    func start(server: String, token: String?) {
        guard !didStart else { return }
        didStart = true
        reload(server: server, token: token)
    }

    func reload(server: String, token: String?) {
        guard let base = APIClient.normalizeServer(server), let host = base.host else {
            errorMessage = "服务器地址格式不正确，例如 http://192.168.1.100:8000"
            return
        }
        guard let token, !token.isEmpty else {
            errorMessage = "登录已过期，请退出后重新登录"
            return
        }

        serverHost = host
        errorMessage = nil
        isLoading = true

        // WKWebView 对纯 IP 域名的 HTTPCookieStore 写入不稳定，改为在文档开始时用
        // document.cookie 注入：ledger_session 让网页复用 macOS 登录会话，
        // ledger_csrf 提供网页写操作需要的 CSRF 令牌。
        let csrf = UUID().uuidString
        let script = """
        document.cookie = 'ledger_session=\(token); path=/; SameSite=Lax';
        document.cookie = 'ledger_csrf=\(csrf); path=/; SameSite=Lax';
        """
        let controller = webView.configuration.userContentController
        controller.removeAllUserScripts()
        controller.addUserScript(WKUserScript(source: script, injectionTime: .atDocumentStart, forMainFrameOnly: false))
        controller.addUserScript(WKUserScript(source: Self.clientSettingsScript, injectionTime: .atDocumentEnd, forMainFrameOnly: true))

        var request = URLRequest(url: base)
        request.timeoutInterval = 30
        webView.load(request)
    }

    func reloadCurrentPage() {
        webView.reload()
    }

    func goBack() {
        webView.goBack()
    }

    func clearWebData() async {
        let store = webView.configuration.websiteDataStore
        let types = WKWebsiteDataStore.allWebsiteDataTypes()
        await withCheckedContinuation { continuation in
            store.removeData(ofTypes: types, modifiedSince: .distantPast) {
                continuation.resume()
            }
        }
    }

    private func updateBackState() {
        canGoBack = webView.canGoBack
    }

    // MARK: - 网页「设置」页中的客户端设置

    private static let clientSettingsScript = #"""
    (function(){
      window.print=function(){
        try{window.webkit.messageHandlers.familyLedger.postMessage({action:'print'});}catch(e){}
      };
      if(document.getElementById('macClientSettingsCard')) return;
      var grid=document.querySelector('#page-settings .settings-grid');
      if(!grid) return;
      var card=document.createElement('div');
      card.className='card settings-card';
      card.id='macClientSettingsCard';
      card.innerHTML='<div class="section-title"><h3>客户端设置</h3></div>'
        + '<div class="formrow single" style="margin:0 0 10px"><div><label>服务器地址</label><input id="macServerAddress" type="text" autocomplete="off" spellcheck="false"></div></div>'
        + '<div class="row" style="gap:8px;margin-bottom:8px">'
        + '<button class="btn" onclick="macSaveServer()">保存服务器</button>'
        + '<button class="btn light" onclick="macResetServer()">恢复默认</button>'
        + '<button class="btn danger" onclick="macLogout()">退出登录</button>'
        + '</div>'
        + '<div class="muted settings-desc" id="macClientUser"></div>'
        + '<div class="muted settings-desc">修改服务器地址后需要重新登录。</div>'
        + '<div class="settings-desc" id="macClientMsg"></div>';
      if(grid.children.length>1){grid.insertBefore(card, grid.children[1]);}else{grid.appendChild(card);}
      window.macSaveServer=function(){
        var inp=document.getElementById('macServerAddress');
        var msg=document.getElementById('macClientMsg');
        var v=(inp&&inp.value||'').trim();
        if(!v){msg.textContent='请输入服务器地址';msg.style.color='#D94B4B';return;}
        msg.textContent='正在保存…';msg.style.color='';
        window.webkit.messageHandlers.familyLedger.postMessage({action:'saveServer',server:v});
      };
      window.macResetServer=function(){
        var inp=document.getElementById('macServerAddress');
        if(inp) inp.value=window.__macDefaultServer||'';
      };
      window.macLogout=function(){
        window.webkit.messageHandlers.familyLedger.postMessage({action:'logout'});
      };
      window.macSetClientSettings=function(server,user,defaultServer,err,ok){
        window.__macDefaultServer=defaultServer||window.__macDefaultServer||'';
        var inp=document.getElementById('macServerAddress');
        if(inp) inp.value=server||'';
        var u=document.getElementById('macClientUser');
        if(u) u.textContent='当前用户：'+(user||'');
        var msg=document.getElementById('macClientMsg');
        if(msg){
          if(err){msg.textContent=err;msg.style.color='#D94B4B'}
          else if(ok){msg.textContent=ok;msg.style.color='#26966A'}
        }
      };
    })();
    """#

    func syncClientSettingsToPage(error: String? = nil, ok: String? = nil) {
        guard let appState else { return }
        let args = [appState.serverAddress, appState.displayName ?? "", AppState.defaultServer, error ?? "", ok ?? ""]
            .map { jsString($0) }
            .joined(separator: ",")
        let js = "if(window.macSetClientSettings){window.macSetClientSettings(\(args));}"
        webView.evaluateJavaScript(js, completionHandler: nil)
    }

    func openSettingsPage(completion: @escaping (Bool) -> Void) {
        let js = #"(function(){var b=document.querySelector('.nav button[data-page="settings"]');if(b&&typeof page==='function'){page('settings',b);window.scrollTo(0,0);return true}return false})()"#
        webView.evaluateJavaScript(js) { result, error in
            let ok = error == nil && ((result as? Bool) ?? false)
            DispatchQueue.main.async { completion(ok) }
        }
    }

    private func jsString(_ value: String) -> String {
        guard let data = try? JSONSerialization.data(withJSONObject: [value]),
              let text = String(data: data, encoding: .utf8) else { return "\"\"" }
        return String(text.dropFirst().dropLast())
    }

    private func handleScriptMessage(name: String, body: [String: Any]?) {
        guard name == "familyLedger", let body, let action = body["action"] as? String else { return }
        guard let appState else { return }
        if action == "saveServer" {
            let server = (body["server"] as? String) ?? ""
            Task { @MainActor [weak self] in
                guard let self else { return }
                if let error = await appState.saveServerAddress(server) {
                    self.syncClientSettingsToPage(error: error)
                } else if appState.phase == .loggedIn {
                    self.syncClientSettingsToPage(ok: "已保存")
                }
            }
        } else if action == "logout" {
            Task { @MainActor [weak self] in
                guard let self else { return }
                await self.clearWebData()
                await appState.logout()
            }
        } else if action == "print" {
            printWebView()
        }
    }

    func openPrintPreview() {
        webView.evaluateJavaScript("if(typeof openPrintPreview==='function'){openPrintPreview();}") { _, _ in }
    }

    func printCurrentPage() {
        webView.evaluateJavaScript("if(typeof printCurrentPage==='function'){printCurrentPage();}") { _, _ in }
    }

    func printWebView() {
        let info = (NSPrintInfo.shared.copy() as? NSPrintInfo) ?? NSPrintInfo.shared
        info.horizontalPagination = .fit
        info.verticalPagination = .automatic
        info.topMargin = 24
        info.bottomMargin = 24
        info.leftMargin = 24
        info.rightMargin = 24
        info.isHorizontallyCentered = true
        info.isVerticallyCentered = false
        let op = webView.printOperation(with: info)
        op.showsPrintPanel = true
        op.showsProgressPanel = true
        if let window = webView.window {
            op.runModal(for: window, delegate: nil, didRun: nil, contextInfo: nil)
        } else {
            op.run()
        }
    }

    private func shouldDownload(_ url: URL) -> Bool {
        let path = url.path
        return path.hasPrefix("/api/export/") || path == "/api/backups/export"
    }

    private func presentError(_ message: String) {
        errorMessage = message
        isLoading = false
    }
}

// MARK: - 导航 / 下载 / 弹窗代理

extension WebViewModel: WKNavigationDelegate {
    func webView(_ webView: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
        isLoading = true
        errorMessage = nil
        updateBackState()
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        isLoading = false
        errorMessage = nil
        updateBackState()
        syncClientSettingsToPage()
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        if (error as NSError).code == NSURLErrorCancelled { return }
        presentError("页面加载失败：\(error.localizedDescription)")
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        if (error as NSError).code == NSURLErrorCancelled { return }
        presentError("无法连接服务器：\(error.localizedDescription)")
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = navigationAction.request.url else {
            decisionHandler(.allow)
            return
        }
        let scheme = url.scheme?.lowercased() ?? ""
        if scheme.isEmpty || scheme == "about" || scheme == "data" || scheme == "blob" || scheme == "file" {
            decisionHandler(.allow)
            return
        }
        if scheme != "http", scheme != "https" {
            NSWorkspace.shared.open(url)
            decisionHandler(.cancel)
            return
        }
        if let host = url.host, !serverHost.isEmpty, host != serverHost {
            NSWorkspace.shared.open(url)
            decisionHandler(.cancel)
            return
        }
        if shouldDownload(url) {
            decisionHandler(.download)
            return
        }
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationResponse: WKNavigationResponse, decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        if let url = navigationResponse.response.url, shouldDownload(url) {
            decisionHandler(.download)
            return
        }
        if let http = navigationResponse.response as? HTTPURLResponse,
           let disposition = http.value(forHTTPHeaderField: "Content-Disposition"),
           disposition.lowercased().contains("attachment") {
            decisionHandler(.download)
            return
        }
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        download.delegate = self
    }

    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
        download.delegate = self
    }
}

extension WebViewModel: WKUIDelegate {
    func webView(_ webView: WKWebView,
                 runJavaScriptAlertPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping () -> Void) {
        let alert = NSAlert()
        alert.messageText = "家庭账本"
        alert.informativeText = message
        alert.addButton(withTitle: "好")
        alert.runModal()
        completionHandler()
    }

    func webView(_ webView: WKWebView,
                 runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping (Bool) -> Void) {
        let alert = NSAlert()
        alert.messageText = "家庭账本"
        alert.informativeText = message
        alert.addButton(withTitle: "确定")
        alert.addButton(withTitle: "取消")
        completionHandler(alert.runModal() == .alertFirstButtonReturn)
    }

    func webView(_ webView: WKWebView,
                 runJavaScriptTextInputPanelWithPrompt prompt: String,
                 defaultText: String?,
                 initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping (String?) -> Void) {
        let alert = NSAlert()
        alert.messageText = "家庭账本"
        alert.informativeText = prompt
        let field = NSTextField(frame: NSRect(x: 0, y: 0, width: 320, height: 24))
        field.stringValue = defaultText ?? ""
        alert.accessoryView = field
        alert.addButton(withTitle: "确定")
        alert.addButton(withTitle: "取消")
        let response = alert.runModal()
        completionHandler(response == .alertFirstButtonReturn ? field.stringValue : nil)
    }

    func webView(_ webView: WKWebView,
                 runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping ([URL]?) -> Void) {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.canChooseDirectories = false
        panel.canChooseFiles = true
        panel.allowedContentTypes = [.json, .plainText, .commaSeparatedText]
        panel.begin { response in
            completionHandler(response == .OK ? panel.urls : nil)
        }
    }

    func webView(_ webView: WKWebView,
                 createWebViewWith configuration: WKWebViewConfiguration,
                 for navigationAction: WKNavigationAction,
                 windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = navigationAction.request.url,
           let scheme = url.scheme?.lowercased(),
           scheme == "http" || scheme == "https" {
            NSWorkspace.shared.open(url)
        }
        return nil
    }
}

extension WebViewModel: WKDownloadDelegate {
    func download(_ download: WKDownload,
                  decideDestinationUsing response: URLResponse,
                  suggestedFilename: String,
                  completionHandler: @escaping (URL?) -> Void) {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = suggestedFilename
        panel.canCreateDirectories = true
        panel.begin { result in
            completionHandler(result == .OK ? panel.url : nil)
        }
    }

    func downloadDidFinish(_ download: WKDownload) {
    }

    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        presentError("下载失败：\(error.localizedDescription)")
    }
}


private final class ScriptMessageProxy: NSObject, WKScriptMessageHandler {
    weak var target: WKScriptMessageHandler?

    init(_ target: WKScriptMessageHandler) {
        self.target = target
    }

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        target?.userContentController(userContentController, didReceive: message)
    }
}

extension WebViewModel: WKScriptMessageHandler {
    nonisolated func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        let name = message.name
        let body = message.body as? [String: Any]
        Task { @MainActor [weak self] in
            self?.handleScriptMessage(name: name, body: body)
        }
    }
}
