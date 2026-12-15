import SwiftUI

struct AccountTransactionsView: View {
    let account: AccountBalance
    let allAccounts: [AccountBalance]

    @EnvironmentObject private var appState: AppState
    @State private var month: String
    @State private var transactions: [AccountTransaction] = []
    @State private var isLoading = false
    @State private var errorMessage: String?
    @State private var showNewVoucher = false
    @State private var loadGeneration = 0

    init(account: AccountBalance,
         allAccounts: [AccountBalance],
         initialMonth: String = DateText.currentMonth()) {
        self.account = account
        self.allAccounts = allAccounts
        _month = State(initialValue: initialMonth)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack(alignment: .top) {
                VStack(alignment: .leading, spacing: 4) {
                    Text(account.name)
                        .font(.title2.bold())
                    Text("\(account.code) · \(account.kind == "liability" ? "负债账户" : "资产账户")")
                        .font(.caption)
                        .monospacedDigit()
                        .foregroundStyle(.secondary)
                }

                Spacer()

                VStack(alignment: .trailing, spacing: 3) {
                    Text("本月末余额")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    Text(monthEndBalance.map { Money.string(fen: $0) } ?? "—")
                        .font(.system(size: 18, weight: .semibold, design: .rounded))
                        .monospacedDigit()
                }
            }

            HStack(spacing: 10) {
                MonthNavigator(month: $month)
                if isLoading {
                    ProgressView()
                        .controlSize(.small)
                }
                Spacer()
            }

            if let errorMessage, !transactions.isEmpty {
                InlineErrorBanner(message: errorMessage)
            }

            if transactions.isEmpty {
                if isLoading {
                    VStack(spacing: 10) {
                        ProgressView()
                        Text("正在加载流水…")
                            .foregroundStyle(.secondary)
                    }
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                } else if let errorMessage {
                    VStack(spacing: 14) {
                        InlineErrorBanner(message: errorMessage)
                        Button("重试") {
                            Task { await load() }
                        }
                    }
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                } else {
                    ContentUnavailableView {
                        Label("本月没有流水", systemImage: "tray")
                    } description: {
                        Text("点击右上角“记一笔”开始记录")
                    }
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                }
            } else {
                Table(rows) {
                    TableColumn("日期") { row in
                        Text(DateText.shortDay(row.date))
                            .monospacedDigit()
                    }
                    .width(min: 64, ideal: 76)

                    TableColumn("摘要") { row in
                        Text(row.memo.isEmpty ? "—" : row.memo)
                            .lineLimit(1)
                    }
                    .width(min: 150, ideal: 280)

                    TableColumn("分类") { row in
                        Text(row.category)
                            .foregroundStyle(LedgerKind.tint(row.kind))
                            .lineLimit(1)
                    }
                    .width(min: 90, ideal: 140)

                    TableColumn("金额") { row in
                        HStack(spacing: 0) {
                            Spacer(minLength: 0)
                            Text(Money.string(fen: row.amountFen, showPlus: true))
                                .monospacedDigit()
                                .foregroundStyle(LedgerKind.tint(row.kind))
                        }
                    }
                    .width(min: 100, ideal: 130)

                    TableColumn("余额") { row in
                        HStack(spacing: 0) {
                            Spacer(minLength: 0)
                            Text(Money.string(fen: row.balanceFen))
                                .monospacedDigit()
                        }
                    }
                    .width(min: 100, ideal: 130)
                }
                .tableStyle(.inset(alternatesRowBackgrounds: true))
                .frame(maxHeight: .infinity)
            }
        }
        .padding(20)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .navigationTitle(account.name)
        .toolbar {
            ToolbarItemGroup(placement: .primaryAction) {
                Button {
                    Task { await load() }
                } label: {
                    Label("刷新", systemImage: "arrow.clockwise")
                }
                .help("刷新")
                .disabled(isLoading)

                Button {
                    showNewVoucher = true
                } label: {
                    Label("记一笔", systemImage: "plus")
                }
                .help("记一笔")
            }
        }
        .task(id: "\(month)#\(appState.dataRevision)") {
            await load()
        }
        .sheet(isPresented: $showNewVoucher) {
            NewVoucherView(preselectedAccountID: account.id)
                .environmentObject(appState)
        }
    }

    private var monthEndBalance: Int? {
        transactions.last?.balanceAfterFen
    }

    private var rows: [TransactionRow] {
        let subtreeAccounts = allAccounts.filter { $0.code.hasPrefix(account.code) }
        var kindByAccountID = Dictionary(uniqueKeysWithValues: subtreeAccounts.map { ($0.id, $0.kind) })
        kindByAccountID[account.id] = account.kind
        let accountIDs = Set(kindByAccountID.keys)

        return transactions.map { item in
            let amount = item.lines.reduce(into: 0) { partial, line in
                guard let accountID = line.accountId, accountIDs.contains(accountID) else { return }
                let kind = kindByAccountID[accountID] ?? account.kind
                partial += (kind == "asset" ? line.amountFen : -line.amountFen)
            }
            let category = item.lines
                .compactMap(\.categoryNameSnapshot)
                .first(where: { !$0.isEmpty }) ?? LedgerKind.label(item.voucher.kind)
            let memo = item.voucher.memo?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""

            return TransactionRow(
                id: item.voucher.id,
                date: item.voucher.txnDate,
                memo: memo,
                category: category,
                amountFen: amount,
                balanceFen: item.balanceAfterFen,
                kind: item.voucher.kind
            )
        }
    }

    private func load() async {
        loadGeneration += 1
        let generation = loadGeneration
        isLoading = true
        errorMessage = nil
        defer {
            if generation == loadGeneration {
                isLoading = false
            }
        }

        do {
            let result = try await appState.loadAccountTransactions(accountID: account.id, month: month)
            guard generation == loadGeneration else { return }
            transactions = result
        } catch is CancellationError {
            return
        } catch {
            guard generation == loadGeneration else { return }
            errorMessage = error.localizedDescription
            transactions = []
        }
    }
}

private struct TransactionRow: Identifiable {
    let id: Int
    let date: String
    let memo: String
    let category: String
    let amountFen: Int
    let balanceFen: Int
    let kind: String
}
