import Foundation

private enum TestFailure: Error, CustomStringConvertible {
    case failed(String)
    var description: String { switch self { case let .failed(message): return message } }
}

private func expect(_ condition: @autoclosure () -> Bool, _ message: String) throws {
    if !condition() { throw TestFailure.failed(message) }
}

@main
struct HistoryDateSelectorPureTestsMain {
    static func main() {
        do {
            guard let octoberFirst = HistoryDateSelector.parseTargetDate("2026-10-01") else {
                throw TestFailure.failed("valid date should parse")
            }
            let octoberCell = HistoryDateSelector.calendarCell(octoberFirst)
            try expect(octoberCell.row == 0 && octoberCell.column == 4, "2026-10-01 should be Thursday in row 0")

            guard let september27 = HistoryDateSelector.parseTargetDate("2026-09-27") else {
                throw TestFailure.failed("valid September date should parse")
            }
            let septemberCell = HistoryDateSelector.calendarCell(september27)
            try expect(septemberCell.row == 4 && septemberCell.column == 0, "2026-09-27 should be Sunday in row 4")

            try expect(HistoryDateSelector.parseTargetDate("2026-02-30") == nil, "impossible dates must be rejected")
            func dateLabel(_ text: String, x: Double = 0.012, y: Double = 0.842) -> CaptureOCRBlock {
                CaptureOCRBlock(blockIndex: 0, text: text,
                                bbox: CaptureBBox(x: x, y: y, width: 0.07, height: 0.012),
                                confidence: 0.95)
            }
            try expect(HistoryDateSelector.chatAreaContainsDate([dateLabel("2026/11/01.")], "2026/11/01"),
                       "a trailing OCR period in the date strip does not alter the target date")
            try expect(!HistoryDateSelector.chatAreaContainsDate([dateLabel("2026/11/02.")], "2026/11/01")
                       && !HistoryDateSelector.chatAreaContainsDate([dateLabel("2026/11/01.", y: 0.40)], "2026/11/01")
                       && !HistoryDateSelector.chatAreaContainsDate([dateLabel("2026/11/01..")], "2026/11/01"),
                       "neighboring dates, body text and arbitrary suffixes must still fail")
            try expect(
                HistoryDateSelector.monthsBetween(
                    .init(year: 2026, month: 9),
                    .init(year: 2026, month: 10)
                ) == 1,
                "September to October should be one month"
            )
            try expect(
                HistoryDateSelector.monthsBetween(
                    .init(year: 2026, month: 1),
                    .init(year: 2025, month: 12)
                ) == -1,
                "cross-year previous month should be negative one"
            )
            print("HistoryDateSelectorPureTests OK")
        } catch {
            fputs("HistoryDateSelectorPureTests FAILED: \(error)\n", stderr)
            exit(1)
        }
    }
}
