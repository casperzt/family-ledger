#!/usr/bin/env swift
// 生成 Mac 应用图标源图（1024×1024 PNG，透明圆角外缘）
import AppKit

let canvas = 1024.0
let rep = NSBitmapImageRep(
    bitmapDataPlanes: nil,
    pixelsWide: 1024,
    pixelsHigh: 1024,
    bitsPerSample: 8,
    samplesPerPixel: 4,
    hasAlpha: true,
    isPlanar: false,
    colorSpaceName: .deviceRGB,
    bytesPerRow: 0,
    bitsPerPixel: 0
)!
NSGraphicsContext.saveGraphicsState()
NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
let ctx = NSGraphicsContext.current!.cgContext
ctx.clear(CGRect(x: 0, y: 0, width: canvas, height: canvas))
ctx.setAllowsAntialiasing(true)
ctx.setShouldAntialias(true)

let content = CGRect(x: 100, y: 100, width: 824, height: 824)
let radius: CGFloat = 185
let shape = NSBezierPath(roundedRect: content, xRadius: radius, yRadius: radius)

// 底部轻微投影
ctx.saveGState()
ctx.setShadow(offset: CGSize(width: 0, height: -14), blur: 28,
              color: NSColor.black.withAlphaComponent(0.28).cgColor)
NSColor.black.setFill()
shape.fill()
ctx.restoreGState()

// 账本蓝渐变
let gradient = NSGradient(colors: [
    NSColor(calibratedRed: 0.075, green: 0.145, blue: 0.29, alpha: 1),
    NSColor(calibratedRed: 0.105, green: 0.255, blue: 0.49, alpha: 1),
    NSColor(calibratedRed: 0.196, green: 0.412, blue: 0.698, alpha: 1),
])!
gradient.draw(in: shape, angle: -52)

// 内高光
NSColor.white.withAlphaComponent(0.14).setStroke()
let highlight = NSBezierPath(roundedRect: content.insetBy(dx: 3, dy: 3),
                             xRadius: radius - 3, yRadius: radius - 3)
highlight.lineWidth = 2.5
highlight.stroke()

// 白色账本页
let pageRect = CGRect(x: 300, y: 242, width: 424, height: 540)
let page = NSBezierPath(roundedRect: pageRect, xRadius: 46, yRadius: 46)
ctx.saveGState()
ctx.setShadow(offset: CGSize(width: 0, height: -12), blur: 22,
              color: NSColor.black.withAlphaComponent(0.28).cgColor)
NSColor(calibratedWhite: 1.0, alpha: 0.98).setFill()
page.fill()
ctx.restoreGState()

// 账本书脊
let spine = NSBezierPath(roundedRect: CGRect(x: pageRect.minX, y: pageRect.minY, width: 62, height: pageRect.height),
                         xRadius: 40, yRadius: 40)
NSColor(calibratedRed: 0.13, green: 0.29, blue: 0.52, alpha: 1).setFill()
spine.fill()
// 书脊右侧补平
NSColor(calibratedRed: 0.13, green: 0.29, blue: 0.52, alpha: 1).setFill()
NSBezierPath(rect: CGRect(x: pageRect.minX + 32, y: pageRect.minY, width: 30, height: pageRect.height)).fill()

// 大号 ¥
let yenAttributes: [NSAttributedString.Key: Any] = [
    .font: NSFont.systemFont(ofSize: 300, weight: .bold),
    .foregroundColor: NSColor(calibratedRed: 0.09, green: 0.20, blue: 0.38, alpha: 1),
]
let yen = "¥" as NSString
let yenSize = yen.size(withAttributes: yenAttributes)
yen.draw(at: CGPoint(x: pageRect.midX - yenSize.width / 2 + 34,
                     y: pageRect.midY - yenSize.height / 2 + 24),
         withAttributes: yenAttributes)

NSGraphicsContext.restoreGraphicsState()
let png = rep.representation(using: .png, properties: [:])!
let out = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : "AppIcon-1024.png"
try! png.write(to: URL(fileURLWithPath: out))
print(out)
