import SwiftUI

struct MonthNavigator: View {
    @Binding var month: String

    var body: some View {
        HStack(spacing: 6) {
            Button {
                month = DateText.addingMonths(-1, to: month)
            } label: {
                Image(systemName: "chevron.left")
            }
            .buttonStyle(.borderless)
            .help("上个月")

            Text(DateText.monthDisplay(month))
                .font(.headline)
                .monospacedDigit()
                .frame(minWidth: 96)

            Button {
                month = DateText.addingMonths(1, to: month)
            } label: {
                Image(systemName: "chevron.right")
            }
            .buttonStyle(.borderless)
            .help("下个月")

            if month != DateText.currentMonth() {
                Button("本月") {
                    month = DateText.currentMonth()
                }
                .buttonStyle(.link)
                .padding(.leading, 4)
            }
        }
    }
}
