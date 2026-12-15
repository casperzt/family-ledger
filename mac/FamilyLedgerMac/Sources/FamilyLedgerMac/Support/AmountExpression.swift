import Foundation

enum AmountExpressionError: LocalizedError {
    case message(String)

    var errorDescription: String? {
        switch self {
        case let .message(message):
            return message
        }
    }
}

/// 支持 + - * / 与括号的简单金额表达式，使用 NSDecimalNumber 计算，最终四舍五入到分。
enum AmountExpression {
    private static let mathBehavior = NSDecimalNumberHandler(
        roundingMode: .plain,
        scale: 38,
        raiseOnExactness: false,
        raiseOnOverflow: false,
        raiseOnUnderflow: false,
        raiseOnDivideByZero: false
    )

    private static let fenBehavior = NSDecimalNumberHandler(
        roundingMode: .plain,
        scale: 0,
        raiseOnExactness: false,
        raiseOnOverflow: false,
        raiseOnUnderflow: false,
        raiseOnDivideByZero: false
    )

    static func fen(from raw: String) throws -> Int {
        let text = raw
            .replacingOccurrences(of: "，", with: ",")
            .replacingOccurrences(of: ",", with: "")
            .replacingOccurrences(of: "×", with: "*")
            .replacingOccurrences(of: "÷", with: "/")
            .trimmingCharacters(in: .whitespacesAndNewlines)

        guard !text.isEmpty else {
            throw AmountExpressionError.message("请输入金额")
        }
        guard text.count <= 100 else {
            throw AmountExpressionError.message("金额表达式过长")
        }

        var parser = Parser(text)
        let amount = try parser.parse()
        let fenValue = amount.multiplying(by: NSDecimalNumber(value: 100), withBehavior: mathBehavior)
        let rounded = fenValue.rounding(accordingToBehavior: fenBehavior)
        let value = rounded.doubleValue

        guard value.isFinite, abs(value) < 9_000_000_000_000_000 else {
            throw AmountExpressionError.message("金额超出可用范围")
        }
        return rounded.intValue
    }

    private struct Parser {
        private let characters: [Character]
        private var index = 0

        init(_ text: String) {
            characters = Array(text)
        }

        mutating func parse() throws -> NSDecimalNumber {
            let value = try parseExpression()
            skipSpaces()
            if index < characters.count {
                throw AmountExpressionError.message("无法识别的内容：\(String(characters[index...]))")
            }
            return value
        }

        private mutating func parseExpression() throws -> NSDecimalNumber {
            var value = try parseTerm()
            while true {
                skipSpaces()
                guard let symbol = peek(), symbol == "+" || symbol == "-" else { break }
                index += 1
                let right = try parseTerm()
                value = symbol == "+"
                    ? value.adding(right, withBehavior: AmountExpression.mathBehavior)
                    : value.subtracting(right, withBehavior: AmountExpression.mathBehavior)
            }
            return value
        }

        private mutating func parseTerm() throws -> NSDecimalNumber {
            var value = try parseFactor()
            while true {
                skipSpaces()
                guard let symbol = peek(), symbol == "*" || symbol == "/" else { break }
                index += 1
                let right = try parseFactor()
                if symbol == "*" {
                    value = value.multiplying(by: right, withBehavior: AmountExpression.mathBehavior)
                } else {
                    let zero = NSDecimalNumber(value: 0)
                    if right.compare(zero) == .orderedSame {
                        throw AmountExpressionError.message("除数不能为 0")
                    }
                    value = value.dividing(by: right, withBehavior: AmountExpression.mathBehavior)
                }
            }
            return value
        }

        private mutating func parseFactor() throws -> NSDecimalNumber {
            skipSpaces()
            guard let symbol = peek() else {
                throw AmountExpressionError.message("表达式不完整")
            }
            if symbol == "+" {
                index += 1
                return try parseFactor()
            }
            if symbol == "-" {
                index += 1
                let value = try parseFactor()
                return value.multiplying(by: NSDecimalNumber(value: -1), withBehavior: AmountExpression.mathBehavior)
            }
            if symbol == "(" {
                index += 1
                let value = try parseExpression()
                skipSpaces()
                guard peek() == ")" else {
                    throw AmountExpressionError.message("缺少右括号")
                }
                index += 1
                return value
            }
            return try parseNumber()
        }

        private mutating func parseNumber() throws -> NSDecimalNumber {
            skipSpaces()
            let start = index
            var hasDigit = false
            var hasDot = false

            while let symbol = peek() {
                if symbol.isNumber {
                    hasDigit = true
                    index += 1
                } else if symbol == "." {
                    if hasDot {
                        throw AmountExpressionError.message("数字格式不正确")
                    }
                    hasDot = true
                    index += 1
                } else {
                    break
                }
            }

            guard hasDigit else {
                if start < characters.count {
                    throw AmountExpressionError.message("无法识别的字符：\(characters[start])")
                }
                throw AmountExpressionError.message("表达式不完整")
            }
            guard index - start <= 24 else {
                throw AmountExpressionError.message("金额数字过长")
            }

            let numberText = String(characters[start..<index])
            let number = NSDecimalNumber(string: numberText,
                                         locale: Locale(identifier: "en_US_POSIX"))
            guard !number.doubleValue.isNaN else {
                throw AmountExpressionError.message("数字格式不正确")
            }
            return number
        }

        private func peek() -> Character? {
            index < characters.count ? characters[index] : nil
        }

        private mutating func skipSpaces() {
            while let symbol = peek(), symbol == " " || symbol == "\t" || symbol == "\n" || symbol == "\u{3000}" {
                index += 1
            }
        }
    }
}
