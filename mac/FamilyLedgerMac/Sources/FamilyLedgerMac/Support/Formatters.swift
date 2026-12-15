import Foundation
import SwiftUI

enum Money {
    private static let formatter: NumberFormatter = {
        let formatter = NumberFormatter()
        formatter.numberStyle = .decimal
        formatter.locale = Locale(identifier: "zh_CN")
        formatter.usesGroupingSeparator = true
        formatter.groupingSeparator = ","
        formatter.minimumFractionDigits = 2
        formatter.maximumFractionDigits = 2
        return formatter
    }()

    /// 整数分 -> ￥1,234.56（负数显示为 -￥1,234.56）
    static func string(fen: Int, showPlus: Bool = false) -> String {
        let isNegative = fen < 0
        let absolute = isNegative ? (fen == Int.min ? Int.max : -fen) : fen
        let decimal = Decimal(absolute) / 100
        let body = formatter.string(from: NSDecimalNumber(decimal: decimal))
            ?? String(format: "%.2f", Double(absolute) / 100)

        if isNegative {
            return "-¥" + body
        }
        if showPlus && fen > 0 {
            return "+¥" + body
        }
        return "¥" + body
    }
}

enum DateText {
    private static let isoDayFormatter: DateFormatter = {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.calendar = Calendar(identifier: .gregorian)
        formatter.timeZone = TimeZone.current
        formatter.dateFormat = "yyyy-MM-dd"
        return formatter
    }()

    private static let monthFormatter: DateFormatter = {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.calendar = Calendar(identifier: .gregorian)
        formatter.timeZone = TimeZone.current
        formatter.dateFormat = "yyyy-MM"
        return formatter
    }()

    private static let monthDisplayFormatter: DateFormatter = {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "zh_CN")
        formatter.calendar = Calendar(identifier: .gregorian)
        formatter.timeZone = TimeZone.current
        formatter.dateFormat = "yyyy年M月"
        return formatter
    }()

    private static let shortDayFormatter: DateFormatter = {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.calendar = Calendar(identifier: .gregorian)
        formatter.timeZone = TimeZone.current
        formatter.dateFormat = "MM-dd"
        return formatter
    }()

    static func dayString(_ date: Date) -> String {
        isoDayFormatter.string(from: date)
    }

    static func monthString(_ date: Date) -> String {
        monthFormatter.string(from: date)
    }

    static func currentMonth() -> String {
        monthFormatter.string(from: Date())
    }

    static func monthDisplay(_ month: String) -> String {
        guard let date = monthFormatter.date(from: month) else { return month }
        return monthDisplayFormatter.string(from: date)
    }

    static func shortDay(_ isoDay: String) -> String {
        guard let date = isoDayFormatter.date(from: isoDay) else { return isoDay }
        return shortDayFormatter.string(from: date)
    }

    static func addingMonths(_ value: Int, to month: String) -> String {
        guard let date = monthFormatter.date(from: month) else { return month }
        let calendar = Calendar(identifier: .gregorian)
        guard let shifted = calendar.date(byAdding: .month, value: value, to: date) else {
            return month
        }
        return monthFormatter.string(from: shifted)
    }
}

enum LedgerKind {
    static func label(_ value: String) -> String {
        switch value {
        case "expense": return "支出"
        case "income": return "收入"
        case "transfer": return "转账"
        case "opening": return "期初"
        default: return value
        }
    }

    static func tint(_ value: String) -> Color {
        switch value {
        case "expense": return .red
        case "income": return .green
        case "transfer": return .blue
        default: return .secondary
        }
    }
}
