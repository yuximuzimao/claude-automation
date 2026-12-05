import ScreenCaptureKit
import AppKit
import CoreGraphics
import Foundation
import ImageIO

struct CaptureStepArguments {
    let mode: String
    let groupKey: String
    let expectedTitle: String
    let batchID: String
    let pageIndex: Int
    let outputPath: String
    let saveRecoveryEvidence: Bool
    let previousRawPath: String?
    let geometry: WindowTargetGeometry
    let scrollPixels: Int
    let oneLine: Bool

    static func parse(_ args: [String]) throws -> CaptureStepArguments {
        var values: [String: String] = [:]
        var index = 1
        while index < args.count {
            let key = args[index]
            guard key.hasPrefix("--"), index + 1 < args.count else {
                throw CaptureStepCLIError.invalidArguments
            }
            values[key] = args[index + 1]
            index += 2
        }

        guard
            let mode = values["--mode"], ["current", "scroll", "rewind"].contains(mode),
            let groupKey = values["--group-key"], !groupKey.isEmpty,
            let expectedTitle = values["--expected-title"], !expectedTitle.isEmpty,
            let batchID = values["--batch-id"], !batchID.isEmpty,
            let pageIndex = values["--page-index"].flatMap(Int.init), pageIndex >= 0,
            let outputPath = values["--output"], !outputPath.isEmpty,
            let x = values["--window-x"].flatMap(Double.init),
            let y = values["--window-y"].flatMap(Double.init),
            let width = values["--window-width"].flatMap(Double.init), width > 100,
            let height = values["--window-height"].flatMap(Double.init), height > 100
        else {
            throw CaptureStepCLIError.invalidArguments
        }

        let previousRawPath = values["--previous-raw"]
        if ["scroll", "rewind"].contains(mode) && previousRawPath == nil {
            throw CaptureStepCLIError.previousRawRequired
        }
        let scrollPixels = values["--scroll-pixels"].flatMap(Int.init) ?? 630
        guard scrollPixels > 0 else {
            throw CaptureStepCLIError.invalidArguments
        }

        return CaptureStepArguments(
            mode: mode,
            groupKey: groupKey,
            expectedTitle: expectedTitle,
            batchID: batchID,
            pageIndex: pageIndex,
            outputPath: outputPath,
            saveRecoveryEvidence: values["--save-recovery-evidence"] == "true",
            previousRawPath: previousRawPath,
            geometry: WindowTargetGeometry(x: x, y: y, width: width, height: height),
            scrollPixels: scrollPixels,
            oneLine: values["--one-line"] == "true"
        )
    }
}

enum CaptureStepCLIError: Error, CustomStringConvertible {
    case invalidArguments
    case previousRawRequired
    case previousRawMismatch(String)
    case scrollNoChange(Double)
    case scrollPossibleEnd
    case scrollUncertain(Double, Double?)

    var description: String {
        switch self {
        case .invalidArguments:
            return "Invalid capture-step arguments."
        case .previousRawRequired:
            return "--previous-raw is required for scroll/rewind mode."
        case let .previousRawMismatch(reason):
            return "Previous raw page is not the expected predecessor for this capture mode: \(reason)"
        case let .scrollNoChange(mad):
            return "Scroll produced no confirmed change (max baseline MAD=\(String(format: "%.4f", mad)))."
        case .scrollPossibleEnd:
            return "Local animation only; no confirmed scroll progress."
        case let .scrollUncertain(baseline, adjacent):
            return "Scroll stability uncertain (baseline=\(String(format: "%.4f", baseline)), adjacent=\(adjacent.map { String(format: "%.4f", $0) } ?? "n/a"))."
        }
    }
}

func loadPreviousPage(_ args: CaptureStepArguments) throws -> RawCapturePage {
    guard let path = args.previousRawPath else {
        throw CaptureStepCLIError.previousRawRequired
    }
    let data = try Data(contentsOf: URL(fileURLWithPath: path))
    let page = try JSONDecoder().decode(RawCapturePage.self, from: data)
    guard page.schemaVersion == "2" else {
        throw CaptureStepCLIError.previousRawMismatch("schema_version")
    }
    guard page.batchID == args.batchID else {
        throw CaptureStepCLIError.previousRawMismatch("batch_id")
    }
    guard page.groupKey == args.groupKey else {
        throw CaptureStepCLIError.previousRawMismatch("group_key")
    }
    let expectedPreviousIndex = args.mode == "rewind"
        ? args.pageIndex + 1
        : args.pageIndex - 1
    guard page.pageIndex == expectedPreviousIndex else {
        throw CaptureStepCLIError.previousRawMismatch("page_index")
    }
    return page
}

extension SavedFrame {
    @MainActor
    static func capture(_ args: CaptureStepArguments, target: SCWindow, mayPlace: Bool) async throws {
        var sentWheel = false
        do {
            let first = try await QQHistoryCapture.captureImage(target)
            let region: CaptureBBox
            let image: CGImage
            if args.mode == "current" {
                region = try calibrateRegion(first)
                image = first
            } else {
                guard let previous = args.previousRawPath else { throw CaptureStepCLIError.previousRawRequired }
                let previousURL = URL(fileURLWithPath: previous)
                let fingerprint: String
                let frame: CaptureScreenFrame
                if previousURL.pathExtension == "frame" {
                    let saved = try read(previousURL)
                    guard saved.batchID == args.batchID, saved.groupKey == args.groupKey,
                          saved.pageIndex == args.pageIndex - 1, saved.window.title == args.expectedTitle
                    else { throw SavedFrameError.invalidFrame("wrong predecessor") }
                    (region, fingerprint, frame) = (saved.region, saved.fingerprint, saved.window.framePoints)
                } else {
                    let raw = try loadPreviousPage(args)
                    guard raw.window.title == args.expectedTitle else { throw SavedFrameError.invalidFrame("wrong window") }
                    (region, fingerprint, frame) = (raw.contentRegion, raw.visualFingerprint, raw.window.framePoints)
                }
                guard abs(frame.width-target.frame.width) <= 3, abs(frame.height-target.frame.height) <= 3,
                      region.contains(midX: 0.31, midY: 0.45),
                      try VisualFingerprint.sameViewport(fingerprint, VisualFingerprint.make(first)) else {
                    throw SavedFrameError.invalidFrame("previous viewport or pane changed")
                }
                let anchor = CGPoint(x: target.frame.minX + 0.31 * target.frame.width,
                                     y: target.frame.minY + 0.55 * target.frame.height)
                func pointerAtAnchor() -> Bool {
                    guard let cursor = CGEvent(source: nil)?.location else { return false }
                    return hypot(cursor.x-anchor.x, cursor.y-anchor.y) <= 2
                }
                var baseline = first
                if !pointerAtAnchor() {
                    guard mayPlace else { throw QQHistoryCaptureError.unsafeScrollPoint("pointer moved") }
                    try QQWindowInputGuard.requireWheelTarget(target, at: anchor, requireScrollArea: true)
                    QQHistoryCapture.postMouseMove(anchor)
                    try await Task.sleep(nanoseconds: 300_000_000)
                    baseline = try await QQHistoryCapture.captureImage(target)
                    guard try VisualFingerprint.sameViewport(fingerprint, VisualFingerprint.make(baseline)) else {
                        throw SavedFrameError.invalidFrame("viewport changed during pointer placement")
                    }
                }
                try QQWindowInputGuard.requireWheelTarget(target, at: anchor, requireScrollArea: true)
                guard pointerAtAnchor() else { throw QQHistoryCaptureError.unsafeScrollPoint("pointer moved") }
                let limit = args.oneLine ? Int(target.frame.height) - 1 : Int(target.frame.height * 0.75)
                let delta = min(args.scrollPixels, max(1, limit))
                try QQHistoryCapture.postScroll(pixels: delta, direction: .towardHistory, at: anchor)
                sentWheel = true
                func liveSample() async throws -> CGImage {
                    let live = try await QQHistoryCapture.validatedHistoryWindow(expectedTitle: args.expectedTitle)
                    guard live.windowID == target.windowID,
                          abs(live.frame.minX - target.frame.minX) <= 1,
                          abs(live.frame.minY - target.frame.minY) <= 1,
                          abs(live.frame.width - target.frame.width) <= 3,
                          abs(live.frame.height - target.frame.height) <= 3 else {
                        throw QQHistoryCaptureError.historyWindowChanged
                    }
                    return try await QQHistoryCapture.captureImage(live)
                }
                let stability = try await ScrollChangeDetector.waitForStableChange(
                    baseline: baseline, region: region, hasTextAnchor: false, imageOnly: true,
                    oneLine: args.oneLine && previousURL.pathExtension == "frame", capture: liveSample)
                switch stability {
                case let .changedAndStable(final, _, _): image = final
                case let .noChange(mad): throw CaptureStepCLIError.scrollNoChange(mad)
                case let .uncertain(final, previousSample, mad, adjacent):
                    var endpointConfirmed = false
                    var possibleEnd = false
                    var expandedImage: CGImage?
                    defer {
                        if !endpointConfirmed {
                            do {
                                let path = try ScrollFailureComparison.save(
                                    before: baseline, previousSample: previousSample, after: final, region: region, baselineMAD: mad,
                                    adjacentMAD: adjacent, pageOutput: URL(fileURLWithPath: args.outputPath))
                                print("\(possibleEnd ? "END_CHECK_EVIDENCE" : "SCROLL_FAILURE_EVIDENCE") \(path.path)")
                            } catch {
                                print("SCROLL_FAILURE_EVIDENCE_WRITE_FAILED \(error)")
                            }
                        }
                    }
                    do {
                        try await Task.sleep(nanoseconds: 180_000_000)
                        let confirmed = try await liveSample()
                        // Raw-only resumed batches have no private predecessor PNG; their
                        // verified pre-wheel baseline cannot establish a pre-existing animation.
                        let saved = previousURL.pathExtension == "frame" ? try read(previousURL).image(at: previousURL) : baseline
                        func logScrollRange(_ sample: CGImage) {
                            if let before = HistoryScrollThumb.locate(in: baseline, region: region),
                               let after = HistoryScrollThumb.locate(in: sample, region: region) {
                                print("HISTORY_SCROLL_RANGE before=\(before.rows) after=\(after.rows)")
                            }
                        }
                        switch try ScrollChangeDetector.stationaryEndpoint(saved: saved, baseline: baseline, final: final,
                                                                          confirmed: confirmed, region: region,
                                                                          allowPinnedEnd: args.oneLine) {
                        case .extendedRange where previousURL.pathExtension == "frame":
                            logScrollRange(confirmed)
                            endpointConfirmed = true
                            if args.oneLine {
                                print("HISTORY_EXTENSION_CAPTURED")
                                expandedImage = confirmed
                            } else {
                                throw SavedFrameError.historyRangeExtended
                            }
                        case .extendedRange: break
                        case .sameEnd:
                            if args.oneLine, try ScrollChangeDetector.localAnimationOnly(
                                baseline: baseline, previous: previousSample, current: confirmed, region: region
                            ) {
                                possibleEnd = true
                                throw CaptureStepCLIError.scrollPossibleEnd
                            }
                            endpointConfirmed = true
                            throw CaptureStepCLIError.scrollNoChange(mad)
                        case nil: break
                        }
                        if args.oneLine, expandedImage == nil {
                            let beforeThumb = HistoryScrollThumb.detect(in: baseline, region: region)
                            let afterThumb = HistoryScrollThumb.detect(in: confirmed, region: region)
                            let canBeAtEnd: Bool
                            switch beforeThumb {
                            case .present(let thumb): canBeAtEnd = thumb.rows.upperBound >= baseline.height - 10
                            case .absent: canBeAtEnd = true
                            case .ambiguous: canBeAtEnd = false
                            }
                            if canBeAtEnd, beforeThumb == afterThumb,
                               beforeThumb == HistoryScrollThumb.detect(in: final, region: region),
                               try ScrollChangeDetector.localAnimationOnly(
                                   baseline: baseline, previous: final, current: confirmed, region: region
                               ) {
                                possibleEnd = true
                                throw CaptureStepCLIError.scrollPossibleEnd
                            }
                        }
                    }
                    guard let expandedImage else { throw CaptureStepCLIError.scrollUncertain(mad, adjacent) }
                    image = expandedImage
                }
            }
            let window = QQHistoryCapture.windowInfo(target, image: image, expectedTitle: args.expectedTitle)
            try save(image, to: URL(fileURLWithPath: args.outputPath), batch: args.batchID, group: args.groupKey,
                     index: args.pageIndex, capturedAt: ISO8601DateFormatter().string(from: Date()),
                     window: window, region: region)
        } catch {
            if args.mode == "scroll" && !sentWheel { throw QQHistoryCaptureError.unsafeScrollPoint(String(describing: error)) }
            throw error
        }
    }
}

// One process owns the desktop phase. EOF releases its resources; OCR starts
// in a separate file-only process. No input is sent between parent requests.
@MainActor
private func runFrameSession() async {
    var windowID: CGWindowID?
    var placed = false
    while let line = readLine() {
        var code = 0, detail = ""
        do {
            let argv = try JSONDecoder().decode([String].self, from: Data(line.utf8))
            let args = try CaptureStepArguments.parse(["capture-step"] + argv)
            guard args.mode == "current" || args.mode == "scroll" else { throw CaptureStepCLIError.invalidArguments }
            var refocused = false
            let target: SCWindow
            do {
                if windowID == nil || !QQWindowPreparer.isQQForeground() {
                    refocused = try await QQWindowPreparer.prepare(expectedTitle: args.expectedTitle,
                                                                   geometry: args.geometry, reuseExisting: true)
                }
                target = try await QQHistoryCapture.validatedHistoryWindow(expectedTitle: args.expectedTitle)
                guard windowID == nil || windowID == target.windowID else { throw QQHistoryCaptureError.historyWindowChanged }
            } catch {
                if args.mode == "scroll" { throw QQHistoryCaptureError.unsafeScrollPoint(String(describing: error)) }
                throw error
            }
            windowID = target.windowID
            try await SavedFrame.capture(args, target: target, mayPlace: !placed || refocused)
            if args.mode == "scroll" { placed = true }
        } catch CaptureStepCLIError.scrollNoChange(let mad) {
            placed = true
            code = 10
            detail = "NO_CHANGE max_baseline_mad=\(mad)"
        } catch CaptureStepCLIError.scrollPossibleEnd {
            placed = true
            code = 14
            detail = "NO_PROGRESS_LOCAL_ANIMATION"
        } catch let CaptureStepCLIError.scrollUncertain(baseline, adjacent) {
            code = 13
            detail = CaptureStepCLIError.scrollUncertain(baseline, adjacent).description
        } catch SavedFrameError.historyRangeExtended {
            placed = true
            code = 12
            detail = "HISTORY_EXTENDED saved viewport confirmed; boundary streak reset"
        } catch QQHistoryCaptureError.unsafeScrollPoint(let reason) {
            code = 11
            detail = reason
        } catch {
            code = 1
            detail = String(describing: error)
        }
        let clean = detail.components(separatedBy: .newlines).joined(separator: " ")
        print("FRAME_RESULT \(code) \(clean)")
        fflush(stdout)
        if code != 0 && code != 10 && code != 12 && code != 14 { return }
    }
}

@main
struct CaptureStepMain {
    static func main() async {
        do {
            if CommandLine.arguments.dropFirst().first == "--confirm-history-extension" {
                let paths = CommandLine.arguments.dropFirst(2).map { URL(fileURLWithPath: $0) }
                guard paths.count == 4 else { throw CaptureStepCLIError.invalidArguments }
                let saved = try SavedFrame.read(paths[0])
                let samples = try paths.dropFirst().map { path in
                    guard let png = CGImageSourceCreateWithURL(path as CFURL, nil),
                          let image = CGImageSourceCreateImageAtIndex(png, 0, nil) else {
                        throw SavedFrameError.invalidFrame("history extension evidence cannot be read")
                    }
                    return image
                }
                if try ScrollChangeDetector.stationaryEndpoint(
                    saved: saved.image(at: paths[0]), baseline: samples[0], final: samples[1],
                    confirmed: samples[2], region: saved.region, allowSparseMediaWitness: true, allowPinnedEnd: true
                ) == .extendedRange {
                    print("HISTORY_EXTENDED")
                }
                return
            }
            if CommandLine.arguments.dropFirst().first == "--ocr-frames" {
                let dirs = try JSONDecoder().decode([String].self, from: FileHandle.standardInput.readDataToEndOfFile())
                for path in dirs {
                    try autoreleasepool {
                        let dir = URL(fileURLWithPath: path)
                        let page = try SavedFrame.read(dir).recognize(at: dir)
                        try writeRawPageAtomically(page, to: dir.deletingPathExtension().appendingPathExtension("json").path)
                    }
                }
                return
            }
            if CommandLine.arguments.dropFirst().first == "--frame-session" {
                await runFrameSession()
                return
            }
            let args = try CaptureStepArguments.parse(CommandLine.arguments)
            if args.mode == "scroll" || args.mode == "rewind" {
                do {
                    try await QQWindowPreparer.prepare(
                        expectedTitle: args.expectedTitle,
                        geometry: args.geometry,
                        reuseExisting: true
                    )
                } catch let error as WindowPreparationError {
                    fputs("PRE_SCROLL_REJECTED \(error)\n", stderr)
                    exit(11)
                }
            } else {
                try await QQWindowPreparer.prepare(
                    expectedTitle: args.expectedTitle,
                    geometry: args.geometry
                )
            }

            let page: CapturedPage
            if args.mode == "current" {
                page = try await QQHistoryCapture.capturePage(
                    groupKey: args.groupKey,
                    expectedTitle: args.expectedTitle,
                    batchID: args.batchID,
                    pageIndex: args.pageIndex
                )
            } else {
                let previousRecord = try loadPreviousPage(args)
                let targetID: CGWindowID
                do {
                    targetID = try await QQHistoryCapture.validatedHistoryWindow(expectedTitle: args.expectedTitle).windowID
                } catch {
                    fputs("PRE_SCROLL_REJECTED \(error)\n", stderr)
                    exit(11)
                }
                let previous = CapturedPage(
                    record: previousRecord,
                    windowID: targetID
                )
                let direction: HistoryScrollDirection = args.mode == "rewind"
                    ? .towardNewer
                    : .towardHistory
                let (next, result) = try await QQHistoryCapture.capturePageAfterStableScroll(
                    groupKey: args.groupKey,
                    expectedTitle: args.expectedTitle,
                    batchID: args.batchID,
                    pageIndex: args.pageIndex,
                    previousPage: previous,
                    scrollPixels: args.scrollPixels,
                    direction: direction,
                    recoveryEvidenceOutput: args.saveRecoveryEvidence ? URL(fileURLWithPath: args.outputPath) : nil
                )
                switch result {
                case .changedAndStable:
                    guard let next else {
                        throw QQHistoryCaptureError.captureFailed
                    }
                    page = next
                case let .noChange(maxBaselineMAD):
                    throw CaptureStepCLIError.scrollNoChange(maxBaselineMAD)
                case let .uncertain(lastBaselineMAD, lastAdjacentMAD):
                    throw CaptureStepCLIError.scrollUncertain(
                        lastBaselineMAD,
                        lastAdjacentMAD
                    )
                }
            }

            if args.saveRecoveryEvidence, let image = page.image {
                let png = URL(fileURLWithPath: args.outputPath).deletingPathExtension().appendingPathExtension("png")
                do { try SavedFrame.writePNG(image, to: png) }
                catch { print("RECOVERY_PROBE_IMAGE_WRITE_FAILED \(error)") }
            }
            try writeRawPageAtomically(page.record, to: args.outputPath)
            print(
                "CAPTURED page=\(page.record.pageIndex) fingerprint=\(page.record.visualFingerprint) blocks=\(page.record.blocks.count)"
            )
        } catch let error as CaptureStepCLIError {
            switch error {
            case let .scrollNoChange(maxBaselineMAD):
                print("NO_CHANGE max_baseline_mad=\(String(format: "%.4f", maxBaselineMAD))")
                exit(10)
            case .scrollUncertain where CommandLine.arguments.contains("--save-recovery-evidence"):
                fputs("RECOVERY_SCROLL_UNCERTAIN \(error)\n", stderr)
                exit(13)
            default:
                fputs("ERROR \(error)\n", stderr)
                exit(1)
            }
        } catch let error as QQWindowInputError {
            // This guard is consulted only before posting a wheel event.
            fputs("PRE_SCROLL_REJECTED \(error)\n", stderr)
            exit(11)
        } catch let error as QQHistoryCaptureError {
            switch error {
            case .viewportMismatch, .unsafeScrollPoint:
                fputs("PRE_SCROLL_REJECTED \(error)\n", stderr)
                exit(11)
            default:
                fputs("ERROR \(error)\n", stderr)
                exit(1)
            }
        } catch {
            fputs("ERROR \(error)\n", stderr)
            exit(1)
        }
    }
}
