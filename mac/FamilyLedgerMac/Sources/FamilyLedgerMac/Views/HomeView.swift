import AppKit
import SwiftUI

struct HomeView: View {
    @EnvironmentObject private var appState: AppState
    @State private var month = DateText.currentMonth()
    @State private var summary: HomeSummary?
    @State private var isLoading = false
    @State private var errorMessage: String?
    @State private var showNewVoucher = false
    @State private var showSettings = false
    @State private var loadGeneration = 0

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 18) {
                    header

                    if let errorMessage, summary != nil {
                        InlineErrorBanner(message: errorMessage)
                    }

                    if let summary {
                        summaryCards(summary)
                        incomeCard(summary)
                        accountsCard(summary)
                    } else if isLoading {
                        loadingState
                    } else if let errorMessage {
                        failureState(message: errorMessage)
                    } else {
                        Text("暂无数据")
                            .foregroundStyle(.secondary)
                            .frame(maxWidth: .infinity, minHeight: 220)
                    }
                }
                .padding(24)
                .frame(maxWidth: 1080)
                .frame(maxWidth: .infinity)
            }
            .navigationTitle("家庭账本")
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
                    .help("记一笔（⌘N）")
                    .keyboardShortcut("n", modifiers: .command)

                    Button {
                        showSettings = true
                    } label: {
                        Label("设置", systemImage: "gearshape")
                    }
                    .help("设置")
                }
            }
            .task(id: "\(month)#\(appState.dataRevision)") {
                await load()
            }
            .sheet(isPresented: $showNewVoucher) {
                NewVoucherView(preselectedAccountID: nil)
                    .environmentObject(appState)
            }
            .sheet(isPresented: $showSettings) {
                SettingsView()
                    .environmentObject(appState)
            }
        }
    }

    // MARK: - 内容

    private var header: some View {
        HStack(alignment: .center) {
            VStack(alignment: .leading, spacing: 3) {
                Text("账本总览")
                    .font(.title2.bold())
                if let name = appState.displayName, !name.isEmpty {
                    Text("你好，\(name)")
                        .font(.callout)
                        .foregroundStyle(.secondary)
                }
            }
            Spacer()
            MonthNavigator(month: $month)
            if isLoading {
                ProgressView()
                    .controlSize(.small)
                    .padding(.leading, 6)
            }
        }
    }

    private func summaryCards(_ summary: HomeSummary) -> some View {
        HStack(spacing: 14) {
            StatCard(
                title: "资产",
                fen: summary.assetsFen,
                systemImage: "banknote",
                tint: .blue
            )
            StatCard(
                title: "负债",
                fen: summary.liabilitiesFen,
                systemImage: "creditcard",
                tint: .orange
            )
            StatCard(
                title: "净资产",
                fen: summary.netAssetsFen,
                systemImage: "chart.line.uptrend.xyaxis",
                tint: summary.netAssetsFen >= 0 ? .green : .red
            )
        }
    }

    private func incomeCard(_ summary: HomeSummary) -> some View {
        HStack(spacing: 0) {
            metric("本月收入", fen: summary.incomeFen, tint: .green)
            Divider().frame(height: 38)
            metric("本月费用", fen: summary.expenseFen, tint: .red)
            Divider().frame(height: 38)
            metric("本月结余",
                   fen: summary.surplusFen,
                   tint: summary.surplusFen >= 0 ? .primary : .red)
        }
        .padding(.horizontal, 18)
        .padding(.vertical, 16)
        .background(Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 14))
        .overlay(
            RoundedRectangle(cornerRadius: 14)
                .strokeBorder(Color.primary.opacity(0.06))
        )
    }

    private func metric(_ title: String, fen: Int, tint: Color) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            Text(title)
                .font(.caption)
                .foregroundStyle(.secondary)
            Text(Money.string(fen: fen))
                .font(.system(size: 20, weight: .semibold, design: .rounded))
                .monospacedDigit()
                .foregroundStyle(tint)
                .lineLimit(1)
                .minimumScaleFactor(0.7)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, 12)
    }

    private func accountsCard(_ summary: HomeSummary) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack {
                Text("账户余额")
                    .font(.headline)
                Spacer()
                Text("\(summary.accounts.count) 个账户")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
            .padding(.bottom, 10)

            if summary.accounts.isEmpty {
                Text("没有可用账户")
                    .foregroundStyle(.secondary)
                    .padding(.vertical, 20)
                    .frame(maxWidth: .infinity)
            } else {
                ForEach(summary.accounts) { account in
                    if account.id != summary.accounts.first?.id {
                        Divider()
                    }
                    NavigationLink {
                        AccountTransactionsView(
                            account: account,
                            allAccounts: summary.accounts,
                            initialMonth: month
                        )
                    } label: {
                        AccountRow(account: account)
                    }
                    .buttonStyle(.plain)
                }
            }
        }
        .padding(18)
        .background(Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 14))
        .overlay(
            RoundedRectangle(cornerRadius: 14)
                .strokeBorder(Color.primary.opacity(0.06))
        )
    }

    // MARK: - 状态占位

    private var loadingState: some View {
        VStack(spacing: 12) {
            ProgressView()
            Text("正在加载账本…")
                .foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity, minHeight: 260)
    }

    private func failureState(message: String) -> some View {
        VStack(spacing: 14) {
            Image(systemName: "wifi.exclamationmark")
                .font(.system(size: 32))
                .foregroundStyle(.orange)
            Text(message)
                .multilineTextAlignment(.center)
                .foregroundStyle(.secondary)
            Button("重试") {
                Task { await load() }
            }
        }
        .frame(maxWidth: .infinity, minHeight: 260)
        .padding(24)
    }

    // MARK: - 数据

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
            let result = try await appState.loadHome(month: month)
            guard generation == loadGeneration else { return }
            summary = result
        } catch is CancellationError {
            return
        } catch {
            guard generation == loadGeneration else { return }
            errorMessage = error.localizedDescription
        }
    }
}

// MARK: - 子视图

private struct StatCard: View {
    let title: String
    let fen: Int
    let systemImage: String
    let tint: Color

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Label(title, systemImage: systemImage)
                .font(.subheadline)
                .foregroundStyle(.secondary)
            Text(Money.string(fen: fen))
                .font(.system(size: 27, weight: .semibold, design: .rounded))
                .monospacedDigit()
                .foregroundStyle(tint)
                .lineLimit(1)
                .minimumScaleFactor(0.65)
        }
        .padding(18)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 14))
        .overlay(
            RoundedRectangle(cornerRadius: 14)
                .strokeBorder(tint.opacity(0.18))
        )
    }
}

private struct AccountRow: View {
    let account: AccountBalance

    var body: some View {
        HStack(spacing: 12) {
            Image(systemName: account.kind == "liability" ? "creditcard.fill" : "banknote.fill")
                .font(.system(size: 14))
                .foregroundStyle(account.kind == "liability" ? Color.orange : Color.blue)
                .frame(width: 24)

            VStack(alignment: .leading, spacing: 2) {
                Text(account.name)
                Text(account.code)
                    .font(.caption)
                    .monospacedDigit()
                    .foregroundStyle(.secondary)
            }

            Spacer()

            Text(Money.string(fen: account.balanceFen))
                .font(.system(size: 15, weight: .medium, design: .rounded))
                .monospacedDigit()
                .foregroundStyle(account.balanceFen < 0 ? Color.red : Color.primary)

            Image(systemName: "chevron.right")
                .font(.caption2)
                .foregroundStyle(.tertiary)
        }
        .padding(.vertical, 9)
        .contentShape(Rectangle())
    }
}

struct InlineErrorBanner: View {
    let message: String

    var body: some View {
        Label(message, systemImage: "exclamationmark.triangle.fill")
            .font(.callout)
            .foregroundStyle(.red)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(10)
            .background(Color.red.opacity(0.08), in: RoundedRectangle(cornerRadius: 9))
    }
}
