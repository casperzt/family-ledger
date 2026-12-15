import SwiftUI

struct NewVoucherView: View {
    let preselectedAccountID: Int?

    @EnvironmentObject private var appState: AppState
    @Environment(\.dismiss) private var dismiss

    @State private var kind: VoucherKind = .expense
    @State private var amountText = ""
    @State private var accountID: Int?
    @State private var categoryID: Int?
    @State private var toAccountID: Int?
    @State private var date = Date()
    @State private var memo = ""

    @State private var bootstrap: Bootstrap?
    @State private var isLoading = false
    @State private var isSaving = false
    @State private var errorMessage: String?
    @State private var successMessage: String?
    @State private var pendingKey: (fingerprint: String, key: String)?
    @FocusState private var amountFocused: Bool

    private static let fixedAccountGroups: Set<String> = ["1001", "1002", "1003", "2001", "2002"]

    var body: some View {
        VStack(spacing: 0) {
            header
            Divider()

            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    if isLoading && bootstrap == nil {
                        HStack(spacing: 10) {
                            ProgressView()
                                .controlSize(.small)
                            Text("正在加载账户和分类…")
                                .foregroundStyle(.secondary)
                        }
                        .frame(maxWidth: .infinity, minHeight: 260)
                    } else if bootstrap == nil {
                        VStack(spacing: 14) {
                            if let errorMessage {
                                InlineErrorBanner(message: errorMessage)
                            }
                            Button("重新加载") {
                                Task { await loadOptions() }
                            }
                        }
                        .frame(maxWidth: .infinity, minHeight: 260)
                    } else {
                        form
                    }
                }
                .padding(24)
            }

            Divider()
            footer
        }
        .frame(minWidth: 560, minHeight: 540)
        .task {
            await loadOptions()
        }
    }

    // MARK: - 布局

    private var header: some View {
        HStack(spacing: 10) {
            Image(systemName: "square.and.pencil")
                .font(.title2)
                .foregroundStyle(.tint)
            Text("记一笔")
                .font(.title2.bold())
            Spacer()
            Button("关闭") {
                dismiss()
            }
        }
        .padding(.horizontal, 24)
        .padding(.vertical, 16)
    }

    private var form: some View {
        VStack(alignment: .leading, spacing: 16) {
            Picker("类型", selection: $kind) {
                ForEach(VoucherKind.allCases) { item in
                    Text(item.label).tag(item)
                }
            }
            .pickerStyle(.segmented)
            .labelsHidden()
            .onChange(of: kind) { _, newKind in
                errorMessage = nil
                if newKind == .transfer {
                    categoryID = nil
                    if toAccountID == nil || toAccountID == accountID {
                        toAccountID = accountOptions.first(where: { $0.id != accountID })?.id
                    }
                } else {
                    toAccountID = nil
                    let options = categoryOptions(for: newKind)
                    if categoryID == nil || !options.contains(where: { $0.id == categoryID }) {
                        categoryID = options.first?.id
                    }
                }
            }

            row("金额") {
                VStack(alignment: .leading, spacing: 6) {
                    TextField("例如 128.50 或 100+28.5", text: $amountText)
                        .textFieldStyle(.roundedBorder)
                        .font(.system(size: 18, weight: .medium, design: .rounded))
                        .monospacedDigit()
                        .focused($amountFocused)
                        .onSubmit { Task { await save() } }

                    if let parsedAmountFen {
                        Text("= \(Money.string(fen: parsedAmountFen))")
                            .font(.callout)
                            .monospacedDigit()
                            .foregroundStyle(.secondary)
                    } else {
                        Text("支持 + - * / 与括号，计算结果四舍五入到分")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                }
            }

            row(kind == .transfer ? "转出账户" : "账户") {
                Picker("", selection: $accountID) {
                    Text("请选择账户").tag(Int?.none)
                    ForEach(accountOptions) { account in
                        Text("\(account.code) \(account.name)").tag(Int?.some(account.id))
                    }
                }
                .labelsHidden()
                .pickerStyle(.menu)
                .frame(maxWidth: 360, alignment: .leading)
                .onChange(of: accountID) { _, newValue in
                    if kind == .transfer, toAccountID == newValue {
                        toAccountID = accountOptions.first(where: { $0.id != newValue })?.id
                    }
                }
            }

            if kind == .expense || kind == .income {
                row("分类") {
                    if categoryOptions.isEmpty {
                        Text("没有可用的分类，请先在服务端创建分类")
                            .font(.callout)
                            .foregroundStyle(.orange)
                    } else {
                        Picker("", selection: $categoryID) {
                            Text("请选择分类").tag(Int?.none)
                            ForEach(categoryOptions) { category in
                                Text("\(category.code) \(category.name)").tag(Int?.some(category.id))
                            }
                        }
                        .labelsHidden()
                        .pickerStyle(.menu)
                        .frame(maxWidth: 360, alignment: .leading)
                    }
                }
            }

            if kind == .transfer {
                row("转入账户") {
                    Picker("", selection: $toAccountID) {
                        Text("请选择转入账户").tag(Int?.none)
                        ForEach(accountOptions.filter { $0.id != accountID }) { account in
                            Text("\(account.code) \(account.name)").tag(Int?.some(account.id))
                        }
                    }
                    .labelsHidden()
                    .pickerStyle(.menu)
                    .frame(maxWidth: 360, alignment: .leading)
                }
            }

            row("日期") {
                DatePicker("", selection: $date, displayedComponents: .date)
                    .labelsHidden()
                    .fixedSize()
            }

            row("摘要") {
                TextField("可选，例如 超市采购", text: $memo)
                    .textFieldStyle(.roundedBorder)
            }

            if let errorMessage {
                InlineErrorBanner(message: errorMessage)
            }
        }
    }

    private var footer: some View {
        HStack(spacing: 12) {
            if isSaving {
                ProgressView()
                    .controlSize(.small)
            }
            if let successMessage {
                Label(successMessage, systemImage: "checkmark.circle.fill")
                    .font(.callout)
                    .foregroundStyle(.green)
            }
            Spacer()
            Button("取消") {
                dismiss()
            }
            .keyboardShortcut(.cancelAction)

            Button {
                Task { await save() }
            } label: {
                Text("保存")
                    .frame(minWidth: 64)
            }
            .buttonStyle(.borderedProminent)
            .keyboardShortcut(.return, modifiers: .command)
            .disabled(isSaving || bootstrap == nil)
        }
        .padding(.horizontal, 24)
        .padding(.vertical, 14)
    }

    private func row<Content: View>(_ title: String,
                                    @ViewBuilder content: () -> Content) -> some View {
        HStack(alignment: .top, spacing: 12) {
            Text(title)
                .foregroundStyle(.secondary)
                .frame(width: 70, alignment: .leading)
                .padding(.top, 5)
            content()
                .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    // MARK: - 选项

    private var accountOptions: [LedgerAccount] {
        guard let bootstrap else { return [] }
        let parentIDs = Set(bootstrap.accounts.compactMap(\.parentId))
        return bootstrap.accounts
            .filter { account in
                (account.kind == "asset" || account.kind == "liability")
                    && account.active
                    && account.deletedAt == nil
                    && (!parentIDs.contains(account.id) || Self.fixedAccountGroups.contains(account.code))
            }
            .sorted { $0.code < $1.code }
    }

    private var categoryOptions: [LedgerCategory] {
        categoryOptions(for: kind)
    }

    private func categoryOptions(for kind: VoucherKind) -> [LedgerCategory] {
        guard let bootstrap else { return [] }
        let targetKind = kind == .income ? "income" : "expense"
        let parentIDs = Set(bootstrap.categories.compactMap(\.parentId))
        return bootstrap.categories
            .filter { category in
                category.kind == targetKind
                    && category.active
                    && category.deletedAt == nil
                    && !category.isSystem
                    && category.code.count > 2
                    && !parentIDs.contains(category.id)
            }
            .sorted { $0.code < $1.code }
    }

    private var parsedAmountFen: Int? {
        guard !amountText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return nil }
        return try? AmountExpression.fen(from: amountText)
    }

    // MARK: - 数据

    private func loadOptions() async {
        if bootstrap != nil {
            syncSelections()
            return
        }
        isLoading = true
        errorMessage = nil
        defer { isLoading = false }

        do {
            let loaded = try await appState.loadBootstrap()
            bootstrap = loaded
            syncSelections()
            amountFocused = true
        } catch is CancellationError {
            return
        } catch {
            errorMessage = error.localizedDescription
        }
    }

    private func syncSelections() {
        let accounts = accountOptions
        if let preselectedAccountID,
           accounts.contains(where: { $0.id == preselectedAccountID }) {
            accountID = preselectedAccountID
        } else if accountID == nil || !accounts.contains(where: { $0.id == accountID }) {
            accountID = accounts.first?.id
        }

        if kind == .expense || kind == .income {
            let categories = categoryOptions
            if categoryID == nil || !categories.contains(where: { $0.id == categoryID }) {
                categoryID = categories.first?.id
            }
        } else {
            categoryID = nil
        }

        if kind == .transfer {
            if toAccountID == nil
                || toAccountID == accountID
                || !accounts.contains(where: { $0.id == toAccountID }) {
                toAccountID = accounts.first(where: { $0.id != accountID })?.id
            }
        } else {
            toAccountID = nil
        }
    }

    private func save() async {
        guard !isSaving, bootstrap != nil else { return }
        errorMessage = nil
        successMessage = nil

        let fen: Int
        do {
            fen = try AmountExpression.fen(from: amountText)
        } catch {
            errorMessage = error.localizedDescription
            return
        }

        guard fen != 0 else {
            errorMessage = "金额不能为 0"
            return
        }

        guard let accountID else {
            errorMessage = "请选择账户"
            return
        }

        var categoryIDValue: Int?
        var toAccountIDValue: Int?

        switch kind {
        case .expense, .income:
            guard let categoryID else {
                errorMessage = "请选择分类"
                return
            }
            categoryIDValue = categoryID
        case .transfer:
            guard fen > 0 else {
                errorMessage = "转账金额必须为正数"
                return
            }
            guard let toAccountID, toAccountID != accountID else {
                errorMessage = "请选择不同的转入账户"
                return
            }
            toAccountIDValue = toAccountID
        }

        let trimmedMemo = memo.trimmingCharacters(in: .whitespacesAndNewlines)
        let request = VoucherCreateRequest(
            txnDate: DateText.dayString(date),
            periodMonth: DateText.monthString(date),
            kind: kind.rawValue,
            amountFen: fen,
            accountId: accountID,
            categoryId: categoryIDValue,
            toAccountId: toAccountIDValue,
            memo: trimmedMemo.isEmpty ? nil : trimmedMemo
        )

        let fingerprint = makeFingerprint(fen: fen, memo: trimmedMemo)
        let key: String
        if let pendingKey, pendingKey.fingerprint == fingerprint {
            key = pendingKey.key
        } else {
            key = UUID().uuidString
        }

        isSaving = true
        defer { isSaving = false }

        do {
            let response = try await appState.createVoucher(request, idempotencyKey: key)
            pendingKey = nil
            amountText = ""
            memo = ""
            successMessage = response.message.isEmpty ? "已入账" : response.message
            amountFocused = true
        } catch is CancellationError {
            return
        } catch {
            pendingKey = (fingerprint, key)
            errorMessage = error.localizedDescription
        }
    }

    private func makeFingerprint(fen: Int, memo: String) -> String {
        [
            kind.rawValue,
            String(fen),
            String(accountID ?? 0),
            String(categoryID ?? 0),
            String(toAccountID ?? 0),
            DateText.dayString(date),
            memo
        ].joined(separator: "|")
    }
}

private enum VoucherKind: String, CaseIterable, Identifiable {
    case expense
    case income
    case transfer

    var id: String { rawValue }

    var label: String {
        switch self {
        case .expense: return "支出"
        case .income: return "收入"
        case .transfer: return "转账"
        }
    }
}
