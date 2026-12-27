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
    private var localizing = false
    private let expectedTitles = ["家庭账本", "文件", "编辑", "显示", "窗口", "帮助"]

    func applicationWillFinishLaunching(_ notification: Notification) {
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
        for item in menu.items {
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
        let alert = NSAlert()
        alert.messageText = "家庭账本使用说明"
        alert.informativeText = """
        登录后可在内嵌页面使用：记一笔、流水、账册、报表、科目余额表、科目、设置。
        ⌘R 刷新页面；⌘, 打开服务器与账号设置；⌘Q 退出。
        """
        alert.addButton(withTitle: "好")
        alert.runModal()
    }
}
