import AppKit
import SwiftUI

extension Notification.Name {
    static let familyLedgerReload = Notification.Name("familyLedgerReloadRequested")
    static let familyLedgerOpenSettings = Notification.Name("familyLedgerOpenSettingsRequested")
    static let familyLedgerPrintPreview = Notification.Name("familyLedgerPrintPreviewRequested")
    static let familyLedgerPrint = Notification.Name("familyLedgerPrintRequested")
}

/// 自定义中文主菜单。SwiftUI 会在窗口激活后重设默认菜单，因此这里持续校验并在被覆盖时恢复。
final class AppDelegate: NSObject, NSApplicationDelegate, NSMenuDelegate {
    private var installedMenu: NSMenu?
    private var helpWindow: NSWindow?
    private var localizing = false
    private let expectedTitles = ["家庭账本", "文件", "编辑", "显示", "窗口", "帮助"]

    func applicationWillFinishLaunching(_ notification: Notification) {
        NSWindow.allowsAutomaticWindowTabbing = false
        installMainMenu()
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        installMainMenu()
        let center = NotificationCenter.default
        center.addObserver(self, selector: #selector(menuDidChange(_:)), name: NSMenu.didAddItemNotification, object: nil)
        center.addObserver(self, selector: #selector(menuDidChange(_:)), name: NSMenu.didChangeItemNotification, object: nil)
        center.addObserver(self, selector: #selector(menuDidChange(_:)), name: NSMenu.didBeginTrackingNotification, object: nil)
        for delay in [0.1, 0.3, 0.7, 1.2, 2.0] {
            DispatchQueue.main.asyncAfter(deadline: .now() + delay) { [weak self] in
                self?.ensureMainMenu()
            }
        }
    }

    func applicationDidBecomeActive(_ notification: Notification) {
        ensureMainMenu()
    }

    func applicationDidUpdate(_ notification: Notification) {
        ensureMainMenu()
    }

    private let titleMap: [String: String] = [
        "Quit and Keep Windows": "退出并保留窗口",
        "Undo": "撤销", "Redo": "重做",
        "Cut": "剪切", "Copy": "复制", "Paste": "粘贴", "Delete": "删除", "Select All": "全选",
        "Writing Tools": "写作工具", "Show Writing Tools": "显示写作工具",
        "Proofread": "校对", "Rewrite": "重写",
        "Make Friendly": "更友好", "Make Professional": "更专业", "Make Concise": "更简洁",
        "Summarize": "总结", "Create Key Points": "提取要点",
        "Make List": "转为列表", "Make Table": "转为表格", "Compose…": "撰写…",
        "AutoFill": "自动填充", "Contact…": "联系人…", "Passwords…": "密码…", "Credit Card…": "信用卡…",
        "Start Dictation…": "开始听写…", "Emoji & Symbols": "表情与符号"
    ]

    private func ensureMainMenu() {
        if menuNeedsInstall() { installMainMenu() }
        if let menu = NSApp.mainMenu { localizeMenuTree(menu) }
    }

    private func localizeMenuTree(_ menu: NSMenu) {
        if localizing { return }
        localizing = true
        defer { localizing = false }
        localizeTree(menu)
    }

    private func localizeTree(_ menu: NSMenu) {
        let removeTitles: Set<String> = ["显示标签页栏", "显示所有标签页", "Show Tab Bar", "Show All Tabs"]
        for item in Array(menu.items) {
            if removeTitles.contains(item.title) {
                menu.removeItem(item)
                continue
            }
            if let title = titleMap[item.title], item.title != title { item.title = title }
            if let submenu = item.submenu { localizeTree(submenu) }
        }
    }

    @objc private func menuDidChange(_ notification: Notification) {
        if let menu = notification.object as? NSMenu {
            localizeMenuTree(menu)
        }
        if let main = NSApp.mainMenu { localizeTree(main) }
    }

    func menuWillOpen(_ menu: NSMenu) {
        localizeMenuTree(menu)
        if let main = NSApp.mainMenu { localizeTree(main) }
    }

    private func menuNeedsInstall() -> Bool {
        guard let menu = NSApp.mainMenu, menu === installedMenu else { return true }
        return menu.items.map { $0.title } != expectedTitles
    }

    private func makeItem(_ title: String,
                          _ action: Selector?,
                          key: String = "",
                          mods: NSEvent.ModifierFlags = [.command],
                          target: AnyObject? = nil) -> NSMenuItem {
        let item = NSMenuItem(title: title, action: action, keyEquivalent: key)
        item.keyEquivalentModifierMask = key.isEmpty ? [] : mods
        item.target = target
        return item
    }

    private func installMainMenu() {
        let main = NSMenu()

        // 应用菜单
        let appItem = NSMenuItem(title: "家庭账本", action: nil, keyEquivalent: "")
        main.addItem(appItem)
        let appMenu = NSMenu(title: "家庭账本")
        appItem.submenu = appMenu
        appMenu.addItem(makeItem("关于家庭账本",
                                 #selector(NSApplication.orderFrontStandardAboutPanel(_:)),
                                 target: NSApp))
        appMenu.addItem(.separator())
        let servicesItem = NSMenuItem(title: "服务", action: nil, keyEquivalent: "")
        let servicesMenu = NSMenu(title: "服务")
        servicesItem.submenu = servicesMenu
        appMenu.addItem(servicesItem)
        NSApp.servicesMenu = servicesMenu
        appMenu.addItem(.separator())
        appMenu.addItem(makeItem("设置…", #selector(openSettings), key: ",", target: self))
        appMenu.addItem(.separator())
        appMenu.addItem(makeItem("隐藏家庭账本",
                                 #selector(NSApplication.hide(_:)),
                                 key: "h", target: NSApp))
        appMenu.addItem(makeItem("隐藏其他",
                                 #selector(NSApplication.hideOtherApplications(_:)),
                                 key: "h", mods: [.command, .option], target: NSApp))
        appMenu.addItem(makeItem("全部显示",
                                 #selector(NSApplication.unhideAllApplications(_:)),
                                 target: NSApp))
        appMenu.addItem(.separator())
        appMenu.addItem(makeItem("退出家庭账本",
                                 #selector(NSApplication.terminate(_:)),
                                 key: "q", target: NSApp))

        // 文件
        let fileItem = NSMenuItem(title: "文件", action: nil, keyEquivalent: "")
        let fileMenu = NSMenu(title: "文件")
        fileItem.submenu = fileMenu
        main.addItem(fileItem)
        fileMenu.addItem(makeItem("打印预览…", #selector(printPreview), key: "p", mods: [.command, .option], target: self))
        fileMenu.addItem(makeItem("打印…", #selector(printDocument), key: "p", target: self))
        fileMenu.addItem(.separator())
        fileMenu.addItem(makeItem("关闭窗口", Selector(("performClose:")), key: "w"))

        // 编辑
        let editItem = NSMenuItem(title: "编辑", action: nil, keyEquivalent: "")
        let editMenu = NSMenu(title: "编辑")
        editItem.submenu = editMenu
        main.addItem(editItem)
        editMenu.addItem(makeItem("撤销", Selector(("undo:")), key: "z"))
        editMenu.addItem(makeItem("重做", Selector(("redo:")), key: "z", mods: [.command, .shift]))
        editMenu.addItem(.separator())
        editMenu.addItem(makeItem("剪切", Selector(("cut:")), key: "x"))
        editMenu.addItem(makeItem("复制", Selector(("copy:")), key: "c"))
        editMenu.addItem(makeItem("粘贴", Selector(("paste:")), key: "v"))
        editMenu.addItem(makeItem("删除", Selector(("delete:"))))
        editMenu.addItem(makeItem("全选", Selector(("selectAll:")), key: "a"))

        // 显示
        let viewItem = NSMenuItem(title: "显示", action: nil, keyEquivalent: "")
        let viewMenu = NSMenu(title: "显示")
        viewItem.submenu = viewMenu
        main.addItem(viewItem)
        viewMenu.addItem(makeItem("刷新页面", #selector(reloadPage), key: "r", target: self))
        viewMenu.addItem(.separator())
        viewMenu.addItem(makeItem("切换全屏幕",
                                  Selector(("toggleFullScreen:")),
                                  key: "f", mods: [.command, .control]))

        // 窗口
        let windowItem = NSMenuItem(title: "窗口", action: nil, keyEquivalent: "")
        let windowMenu = NSMenu(title: "窗口")
        windowItem.submenu = windowMenu
        main.addItem(windowItem)
        windowMenu.addItem(makeItem("最小化", Selector(("performMiniaturize:")), key: "m"))
        windowMenu.addItem(makeItem("全部最小化", Selector(("miniaturizeAll:")), target: NSApp))
        windowMenu.addItem(makeItem("缩放", Selector(("performZoom:"))))
        windowMenu.addItem(makeItem("全部缩放", #selector(zoomAllWindows), target: self))
        windowMenu.addItem(makeItem("填充", #selector(fillWindow), key: "f", mods: [.control, .function], target: self))
        windowMenu.addItem(makeItem("居中", #selector(centerWindow), key: "c", mods: [.control, .function], target: self))
        windowMenu.addItem(.separator())

        let moveResizeItem = NSMenuItem(title: "移动与调整大小", action: nil, keyEquivalent: "")
        let moveResizeMenu = NSMenu(title: "移动与调整大小")
        moveResizeItem.submenu = moveResizeMenu
        windowMenu.addItem(moveResizeItem)
        moveResizeMenu.addItem(makeItem("左半", #selector(tileLeftHalf), target: self))
        moveResizeMenu.addItem(makeItem("右半", #selector(tileRightHalf), target: self))
        moveResizeMenu.addItem(makeItem("上半", #selector(tileTopHalf), target: self))
        moveResizeMenu.addItem(makeItem("下半", #selector(tileBottomHalf), target: self))
        moveResizeMenu.addItem(.separator())
        moveResizeMenu.addItem(makeItem("左上", #selector(tileTopLeft), target: self))
        moveResizeMenu.addItem(makeItem("右上", #selector(tileTopRight), target: self))
        moveResizeMenu.addItem(makeItem("左下", #selector(tileBottomLeft), target: self))
        moveResizeMenu.addItem(makeItem("右下", #selector(tileBottomRight), target: self))
        moveResizeMenu.addItem(.separator())
        moveResizeMenu.addItem(makeItem("返回之前大小", #selector(restorePreviousFrame), target: self))

        let fullScreenTileItem = NSMenuItem(title: "全屏幕平铺", action: nil, keyEquivalent: "")
        let fullScreenTileMenu = NSMenu(title: "全屏幕平铺")
        fullScreenTileItem.submenu = fullScreenTileMenu
        windowMenu.addItem(fullScreenTileItem)
        fullScreenTileMenu.addItem(makeItem("屏幕左侧", #selector(tileLeftHalf), target: self))
        fullScreenTileMenu.addItem(makeItem("屏幕右侧", #selector(tileRightHalf), target: self))

        let screens = NSScreen.screens
        if screens.count > 1 {
            let screensItem = NSMenuItem(title: "移到显示器", action: nil, keyEquivalent: "")
            let screensMenu = NSMenu(title: "移到显示器")
            screensItem.submenu = screensMenu
            windowMenu.addItem(screensItem)
            for screen in screens {
                let item = makeItem("移到 " + screen.localizedName, #selector(moveToScreen(_:)), target: self)
                item.representedObject = screen
                screensMenu.addItem(item)
            }
        }

        windowMenu.addItem(.separator())
        windowMenu.addItem(makeItem("关闭窗口", Selector(("performClose:")), key: "w"))
        windowMenu.addItem(.separator())
        windowMenu.addItem(makeItem("前置全部窗口", Selector(("arrangeInFront:")), target: NSApp))
        windowMenu.addItem(makeItem("排列到最前", Selector(("arrangeInFront:")), target: NSApp))
        windowMenu.addItem(makeItem("从组中移除窗口", Selector(("removeWindowFromSet:"))))
        windowMenu.addItem(.separator())
        let windowEntry = makeItem("家庭账本", #selector(focusMainWindow), target: self)
        windowEntry.state = .on
        windowMenu.addItem(windowEntry)

        // 帮助
        let helpItem = NSMenuItem(title: "帮助", action: nil, keyEquivalent: "")
        let helpMenu = NSMenu(title: "帮助")
        helpItem.submenu = helpMenu
        main.addItem(helpItem)
        helpMenu.addItem(makeItem("家庭账本使用说明", #selector(showHelp), target: self))

        for menu in [appMenu, fileMenu, editMenu, viewMenu, windowMenu, helpMenu] {
            menu.delegate = self
        }
        localizeMenuTree(main)
        installedMenu = main
        NSApp.windowsMenu = nil
        NSApp.helpMenu = nil
        NSApp.mainMenu = main
    }

    @objc private func reloadPage() {
        NotificationCenter.default.post(name: .familyLedgerReload, object: nil)
    }

    @objc private func openSettings() {
        NotificationCenter.default.post(name: .familyLedgerOpenSettings, object: nil)
    }

    @objc private func printPreview() {
        NotificationCenter.default.post(name: .familyLedgerPrintPreview, object: nil)
    }

    @objc private func printDocument() {
        NotificationCenter.default.post(name: .familyLedgerPrint, object: nil)
    }

    private var previousWindowFrame: NSRect?
    private var windowWasTiled = false

    private func keyWindow() -> NSWindow? {
        NSApp.keyWindow ?? NSApp.windows.first(where: { $0.isVisible })
    }

    private func screenOf(_ window: NSWindow) -> NSScreen? {
        window.screen ?? NSScreen.main ?? NSScreen.screens.first
    }

    @objc private func zoomAllWindows() {
        for window in NSApp.windows where window.isVisible { window.performZoom(nil) }
    }

    @objc private func centerWindow() {
        guard let window = keyWindow(), let screen = screenOf(window) else { return }
        let vf = screen.visibleFrame
        var frame = window.frame
        frame.origin.x = vf.midX - frame.width / 2
        frame.origin.y = vf.midY - frame.height / 2
        window.setFrame(frame, display: true)
    }

    @objc private func fillWindow() {
        applyTiledFrame { vf in vf }
    }

    @objc private func tileLeftHalf() { applyTiledFrame { vf in NSRect(x: vf.minX, y: vf.minY, width: vf.width / 2, height: vf.height) } }
    @objc private func tileRightHalf() { applyTiledFrame { vf in NSRect(x: vf.midX, y: vf.minY, width: vf.width / 2, height: vf.height) } }
    @objc private func tileTopHalf() { applyTiledFrame { vf in NSRect(x: vf.minX, y: vf.midY, width: vf.width, height: vf.height / 2) } }
    @objc private func tileBottomHalf() { applyTiledFrame { vf in NSRect(x: vf.minX, y: vf.minY, width: vf.width, height: vf.height / 2) } }
    @objc private func tileTopLeft() { applyTiledFrame { vf in NSRect(x: vf.minX, y: vf.midY, width: vf.width / 2, height: vf.height / 2) } }
    @objc private func tileTopRight() { applyTiledFrame { vf in NSRect(x: vf.midX, y: vf.midY, width: vf.width / 2, height: vf.height / 2) } }
    @objc private func tileBottomLeft() { applyTiledFrame { vf in NSRect(x: vf.minX, y: vf.minY, width: vf.width / 2, height: vf.height / 2) } }
    @objc private func tileBottomRight() { applyTiledFrame { vf in NSRect(x: vf.midX, y: vf.minY, width: vf.width / 2, height: vf.height / 2) } }

    private func applyTiledFrame(_ compute: (NSRect) -> NSRect) {
        guard let window = keyWindow(), let screen = screenOf(window) else { return }
        if !windowWasTiled { previousWindowFrame = window.frame; windowWasTiled = true }
        window.setFrame(compute(screen.visibleFrame), display: true)
    }

    @objc private func restorePreviousFrame() {
        guard let window = keyWindow(), let frame = previousWindowFrame else { return }
        window.setFrame(frame, display: true)
        windowWasTiled = false
    }

    @objc private func moveToScreen(_ sender: NSMenuItem) {
        guard let window = keyWindow(), let screen = sender.representedObject as? NSScreen else { return }
        let vf = screen.visibleFrame
        var frame = window.frame
        frame.origin.x = vf.minX + max(0, (vf.width - frame.width) / 2)
        frame.origin.y = vf.minY + max(0, (vf.height - frame.height) / 2)
        window.setFrame(frame, display: true)
        windowWasTiled = false
    }

    @objc private func focusMainWindow() {
        keyWindow()?.makeKeyAndOrderFront(nil)
    }

    @objc private func showHelp() {
        if let window = helpWindow {
            window.makeKeyAndOrderFront(nil)
            NSApp.activate(ignoringOtherApps: true)
            return
        }
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 720, height: 760),
                              styleMask: [.titled, .closable, .miniaturizable, .resizable],
                              backing: .buffered, defer: false)
        window.title = "家庭账本使用说明"
        window.isReleasedWhenClosed = false
        window.center()
        window.minSize = NSSize(width: 520, height: 420)

        let scroll = NSScrollView(frame: NSRect(x: 0, y: 0, width: 720, height: 760))
        scroll.hasVerticalScroller = true
        scroll.autohidesScrollers = true
        scroll.drawsBackground = true
        scroll.backgroundColor = .textBackgroundColor
        scroll.autoresizingMask = [.width, .height]

        let textView = NSTextView(frame: NSRect(x: 0, y: 0, width: 720, height: 760))
        textView.isEditable = false
        textView.isSelectable = true
        textView.drawsBackground = true
        textView.backgroundColor = .textBackgroundColor
        textView.textContainerInset = NSSize(width: 28, height: 24)
        textView.isVerticallyResizable = true
        textView.isHorizontallyResizable = false
        textView.autoresizingMask = [.width]
        textView.textContainer?.widthTracksTextView = true
        textView.textStorage?.setAttributedString(makeHelpText())
        scroll.documentView = textView
        window.contentView = scroll

        helpWindow = window
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    private func makeHelpText() -> NSAttributedString {
        let result = NSMutableAttributedString()
        func append(_ text: String, font: NSFont, color: NSColor = .labelColor,
                    before: CGFloat = 0, after: CGFloat = 4, headIndent: CGFloat = 0) {
            let style = NSMutableParagraphStyle()
            style.paragraphSpacingBefore = before
            style.paragraphSpacing = after
            style.lineSpacing = 4
            style.headIndent = headIndent
            style.firstLineHeadIndent = headIndent
            result.append(NSAttributedString(string: text + "\n", attributes: [
                .font: font, .foregroundColor: color, .paragraphStyle: style
            ]))
        }
        func title(_ text: String) {
            append(text, font: .systemFont(ofSize: 24, weight: .bold), after: 4)
        }
        func subtitle(_ text: String) {
            append(text, font: .systemFont(ofSize: 12.5, weight: .regular), color: .secondaryLabelColor, after: 12)
        }
        func heading(_ text: String) {
            append(text, font: .systemFont(ofSize: 15.5, weight: .bold), before: 16, after: 4)
        }
        func body(_ text: String) {
            append(text, font: .systemFont(ofSize: 13, weight: .regular), after: 5)
        }
        func bullet(_ text: String) {
            append("•  " + text, font: .systemFont(ofSize: 13, weight: .regular), after: 4, headIndent: 12)
        }

        title("家庭账本使用说明")
        subtitle("版本 1.0.0 · macOS 客户端 / 网页端通用")

        heading("一、登录与账号")
        bullet("首次启动时填写服务器地址（如 http://192.168.8.142:8000）、用户名和密码，登录成功后会记住本机会话。")
        bullet("修改服务器地址：进入「设置 → 客户端设置」，修改后保存，需要重新登录；旧服务器的数据不受影响。")
        bullet("退出登录只清除本机会话，不会删除服务器上的账本数据。")

        heading("二、顶部栏与页面导航")
        bullet("顶部「全局账期」选择当前月份，首页、流水、账册等页面默认跟随该月份。")
        bullet("「结账」用于月结/年结；搜索框可按摘要或金额查找凭证，支持上下键选择、回车打开。")
        bullet("导航页：首页、记一笔、流水、账册、报表、科目余额表、科目、设置、退出。")

        heading("三、记一笔")
        bullet("默认只有 1 行空白：选择科目、填写摘要，再填借方或贷方金额；借贷合计相等才能保存，借贷都为 0 的行会自动忽略。")
        bullet("科目下拉顶部显示「常用科目」（按历史使用次数取前 6 个，★ 标记），下方为「全部科目」树；已归档科目只在科目设置页保留，已删除科目不在下拉出现。")
        bullet("键盘流程：日期框回车先关闭日期选择框，再按回车跳到第一行科目；空科目按回车或 ↑/↓ 展开下拉；↑/↓ 移动、回车选中并跳到摘要；摘要回车 → 借方，借方回车 → 贷方，贷方回车 → 自动新增一行并聚焦科目；Esc 关闭下拉。")
        bullet("余额列：选科目后显示截至凭证日期的余额（收入/费用显示本月累计）；填写本行借方/贷方会实时预览变动后余额，悬停可看原余额与本行调整金额。")
        bullet("屏幕计算器支持 + - * / 括号、小数点与退格，点「=」计算；金额最多两位小数，支持中文输入法全角数字/句号自动转换。")
        bullet("「保存」生成凭证号；「清空」重置为一行空白；保存后可在流水或账册中双击凭证修改。")

        heading("四、流水")
        bullet("按日期范围查看全部账套的已入账凭证，可按日期或凭证编号排序。")
        bullet("双击一行可修改凭证；系统凭证（期初/月结/年结）不可修改；删除凭证会保留审计快照。")

        heading("五、账册")
        bullet("选择开始/结束日期和科目，查看该科目的期初余额、每笔发生额与余额；标题、筛选工具栏和表头滚动时会固定住。")
        bullet("双击流水行可修改凭证；「导出 Excel」导出当前科目账册；「← 返回科目余额表」会保留当前日期区间。")

        heading("六、科目余额表")
        bullet("默认开始日期为当月 1 日、结束日期为今天，点「查询」更新。")
        bullet("展示账户科目和收入/费用科目；收入/费用期初包含已结账月份的结转凭证，已结账月份期初为 0。")
        bullet("双击最底层科目行可跳转到「账册」查看该科目流水；汇总行不跳转；已删除科目仅当仍有非零数字时显示。")

        heading("七、报表")
        bullet("提供收支构成、净资产走势、资产负债等图表，可切换年份查看；报表嵌入主页并随外观切换深浅色。")
        bullet("可通过「文件 → 打印 / 打印预览」打印当前报表内容。")

        heading("八、科目管理")
        bullet("账户与分类树支持新增、重命名、归档、恢复和逻辑删除；编号 99 保留给「其他」类科目。")
        bullet("归档科目只保留在科目设置页，可在其他页面隐藏；有余额/发生额的科目需先清零或冲销才能归档。")
        bullet("逻辑删除要求余额为 0 且涉及年度已封存；已删除科目若仍有历史数字，在报表中保留显示。")

        heading("九、设置")
        bullet("账套：新增、编辑、删除账套；一个账套对应一个登录账号，数据互相隔离。")
        bullet("常用摘要：维护常用摘要，记一笔时可快速选择；按使用次数排序。")
        bullet("外观：跟随系统 / 浅色模式 / 深色模式，同时作用于网页、报表和科目余额表。")
        bullet("结账记录：按月结账/年结，支持反结账，需遵守顺序与权限限制。")
        bullet("凭证编号：整理凭证号（固定编号、删除留空号）或恢复自动前补号。")
        bullet("导出：导出全部凭证分录、凭证一览、账户科目余额为一个 Excel 文件。")
        bullet("备份与恢复：可立即备份下载 JSON、预览备份；恢复会覆盖当前账本，恢复前系统会自动生成安全备份。")
        bullet("客户端设置（Mac）：服务器地址、当前用户、保存服务器、恢复默认、退出登录。")

        heading("十、打印与打印预览")
        bullet("Mac 菜单「文件 → 打印…（⌘P）」打印当前页面；「文件 → 打印预览…（⌥⌘P）」先查看 A4 预览，再点「打印」。")
        bullet("支持打印首页、记一笔、流水、账册、科目余额表、报表、科目、设置；打印时会自动隐藏导航栏和操作按钮。")
        bullet("打印预览窗口按 Esc 可关闭。")

        heading("十一、Mac 客户端快捷键与窗口")
        bullet("⌘R 刷新页面；⌘, 打开设置页；⌘P 打印；⌥⌘P 打印预览；⌘W 关闭窗口；⌘Q 退出。")
        bullet("窗口菜单提供最小化、缩放、填充、居中、半屏/四角平铺、全屏幕平铺、移到显示器等窗口布局功能。")

        heading("十二、数据安全")
        bullet("服务器每日自动备份，也可在设置页手动备份；重要操作保留审计日志。")
        bullet("修改服务器地址或退出登录不会删除服务器数据；更换电脑请重新登录或恢复备份。")

        return result
    }
}
