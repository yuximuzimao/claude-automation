import AppKit
import CoreGraphics
import Foundation
import ScreenCaptureKit

private let qqCaptureBundleID = "com.tencent.qq"

enum QQHistoryCaptureError: Error, CustomStringConvertible {
    case qqNotForeground
    case historyWindowNotFound(String)
    case ambiguousHistoryWindows(String)
    case historyWindowChanged
    case viewportMismatch(Int)
    case captureFailed
    case noOCRResults
    case unsafeScrollPoint(String)
    case invalidScrollPixels

    var description: String {
        switch self {
        case .qqNotForeground:
            return "QQ is no longer frontmost; capture stopped."
        case let .historyWindowNotFound(title):
            return "No visible QQ history window exactly matched title: \(title)"
        case let .ambiguousHistoryWindows(title):
            return "More than one visible QQ window exactly matched title: \(title)"
        case .historyWindowChanged:
            return "QQ history window changed during capture."
        case let .viewportMismatch(distance):
            return "Current QQ viewport no longer matches the last durable raw page (dHash distance=\(distance)); refusing to scroll."
        case .captureFailed:
            return "Failed to capture the QQ history window."
        case .noOCRResults:
            return "Apple Vision returned no OCR blocks."
        case let .unsafeScrollPoint(reason):
            return "Scroll input rejected before posting the wheel: \(reason)"
        case .invalidScrollPixels:
            return "scroll_pixels must be positive."
        }
    }
}

struct CapturedPage {
    let record: RawCapturePage
    let windowID: CGWindowID
    var image: CGImage? = nil
}

enum ScrollAdvanceResult {
    case changedAndStable(baselineMAD: Double, adjacentMAD: Double)
    case noChange(maxBaselineMAD: Double)
    case uncertain(lastBaselineMAD: Double, lastAdjacentMAD: Double?)
}

enum HistoryScrollDirection {
    case towardHistory
    case towardNewer
}

struct QQHistoryCapture {
    @MainActor
    static func capturePage(
        groupKey: String,
        expectedTitle: String,
        batchID: String,
        pageIndex: Int
    ) async throws -> CapturedPage {
        let target = try await validatedHistoryWindow(expectedTitle: expectedTitle)
        let image = try await captureImage(target)
        return try await makeCapturedPageWithToolbarRetry(
            initialImage: image,
            initialTarget: target,
            groupKey: groupKey,
            expectedTitle: expectedTitle,
            batchID: batchID,
            pageIndex: pageIndex
        )
    }

    @MainActor
    static func capturePageAfterStableScroll(
        groupKey: String,
        expectedTitle: String,
        batchID: String,
        pageIndex: Int,
        previousPage: CapturedPage,
        scrollPixels: Int,
        direction: HistoryScrollDirection = .towardHistory,
        recoveryEvidenceOutput: URL? = nil
    ) async throws -> (CapturedPage?, ScrollAdvanceResult) {
        guard scrollPixels > 0 else {
            throw QQHistoryCaptureError.invalidScrollPixels
        }

        let maxFocusRecoveries = 1
        var focusRecoveries = 0

        while true {
            let target: SCWindow
            do {
                target = try await validatedHistoryWindow(expectedTitle: expectedTitle)
            } catch QQHistoryCaptureError.qqNotForeground {
                guard focusRecoveries < maxFocusRecoveries else {
                    throw QQHistoryCaptureError.qqNotForeground
                }
                try await QQWindowPreparer.focusHistoryWindow(expectedTitle: expectedTitle)
                focusRecoveries += 1
                print("FOCUS_RECOVERED stage=before-viewport-check")
                continue
            }

            guard target.windowID == previousPage.windowID else {
                throw QQHistoryCaptureError.historyWindowChanged
            }
            let currentImage = try await captureImage(target)
            let currentFingerprint = try VisualFingerprint.make(currentImage)
            let fingerprintDistance = try VisualFingerprint.distance(
                currentFingerprint,
                previousPage.record.visualFingerprint
            )
            guard fingerprintDistance <= VisualFingerprint.sameViewportMaximumDistance else {
                throw QQHistoryCaptureError.viewportMismatch(fingerprintDistance)
            }

            let region = previousPage.record.contentRegion
            let textPoint = textScrollPoint(
                blocks: previousPage.record.blocks,
                region: region
            )
            // An image can fill the pane. Its wheel target comes from the
            // toolbar-derived geometry and a live accessibility hit test.
            let point = textPoint ?? CGPoint(x: region.x + region.width / 3, y: region.y + region.height / 2)
            let anchor = CGPoint(x: target.frame.minX + point.x * target.frame.width,
                                 y: target.frame.minY + (1 - point.y) * target.frame.height)
            try QQWindowInputGuard.requireWheelTarget(target, at: anchor, requireScrollArea: textPoint == nil)
            postMouseMove(anchor)
            try await Task.sleep(nanoseconds: 300_000_000)

            if !QQWindowPreparer.isQQForeground() {
                guard focusRecoveries < maxFocusRecoveries else {
                    throw QQHistoryCaptureError.qqNotForeground
                }
                try await QQWindowPreparer.focusHistoryWindow(expectedTitle: expectedTitle)
                focusRecoveries += 1
                print("FOCUS_RECOVERED stage=before-scroll")
                continue
            }

            let baseline = try await captureImage(target)
            // captureImage is async, so perform one final synchronous foreground
            // check immediately before posting the wheel event.  This closes the
            // focus-steal window between viewport validation and the actual scroll.
            if !QQWindowPreparer.isQQForeground() {
                guard focusRecoveries < maxFocusRecoveries else {
                    throw QQHistoryCaptureError.qqNotForeground
                }
                try await QQWindowPreparer.focusHistoryWindow(expectedTitle: expectedTitle)
                focusRecoveries += 1
                print("FOCUS_RECOVERED stage=immediately-before-scroll")
                continue
            }

            let delta = min(scrollPixels, max(1, Int(target.frame.height * 0.75)))
            guard let cursor = CGEvent(source: nil)?.location,
                  hypot(cursor.x - anchor.x, cursor.y - anchor.y) <= 2 else {
                throw QQHistoryCaptureError.unsafeScrollPoint("pointer left the verified position")
            }
            try QQWindowInputGuard.requireWheelTarget(target, at: cursor, requireScrollArea: textPoint == nil)
            if textPoint == nil { print("SCROLL_ANCHOR verified-scroll-area") }
            try postScroll(pixels: delta, direction: direction, at: cursor)

            let stability = try await ScrollChangeDetector.waitForStableChange(
                baseline: baseline,
                region: region,
                direction: direction,
                hasTextAnchor: textPoint != nil
            ) {
                let current = try await validatedHistoryWindow(expectedTitle: expectedTitle)
                guard current.windowID == target.windowID else {
                    throw QQHistoryCaptureError.historyWindowChanged
                }
                return try await captureImage(current)
            }

            switch stability {
            case let .changedAndStable(image, baselineMAD, adjacentMAD):
                let current = try await validatedHistoryWindow(expectedTitle: expectedTitle)
                guard current.windowID == target.windowID else {
                    throw QQHistoryCaptureError.historyWindowChanged
                }
                let page = try await makeCapturedPageWithToolbarRetry(
                    initialImage: image,
                    initialTarget: current,
                    groupKey: groupKey,
                    expectedTitle: expectedTitle,
                    batchID: batchID,
                    pageIndex: pageIndex
                )
                return (
                    page,
                    .changedAndStable(
                        baselineMAD: baselineMAD,
                        adjacentMAD: adjacentMAD
                    )
                )
            case let .noChange(maxBaselineMAD):
                // A verified unchanged viewport is safe to retry if focus was
                // stolen: no durable position changed, and this must not count as
                // history-boundary evidence.
                if !QQWindowPreparer.isQQForeground() {
                    guard focusRecoveries < maxFocusRecoveries else {
                        throw QQHistoryCaptureError.qqNotForeground
                    }
                    try await QQWindowPreparer.focusHistoryWindow(expectedTitle: expectedTitle)
                    focusRecoveries += 1
                    print("FOCUS_RECOVERED stage=after-no-change")
                    continue
                }
                return (nil, .noChange(maxBaselineMAD: maxBaselineMAD))
            case let .uncertain(image, previousSample, lastBaselineMAD, lastAdjacentMAD):
                if lastBaselineMAD > ScrollChangeDetector.dynamicNoiseThreshold,
                   lastBaselineMAD < ScrollChangeDetector.changedThreshold,
                   let lastAdjacentMAD,
                   lastAdjacentMAD <= ScrollChangeDetector.quietThreshold {
                    let current = try await validatedHistoryWindow(expectedTitle: expectedTitle)
                    guard current.windowID == target.windowID else {
                        throw QQHistoryCaptureError.historyWindowChanged
                    }
                    let candidate = try await makeCapturedPageWithToolbarRetry(
                        initialImage: image,
                        initialTarget: current,
                        groupKey: groupKey,
                        expectedTitle: expectedTitle,
                        batchID: batchID,
                        pageIndex: pageIndex
                    )
                    if isClearlyDifferentByOCR(
                        previous: previousPage.record,
                        current: candidate.record
                    ) {
                        return (
                            candidate,
                            .changedAndStable(
                                baselineMAD: lastBaselineMAD,
                                adjacentMAD: lastAdjacentMAD
                            )
                        )
                    }
                }
                if let output = recoveryEvidenceOutput {
                    do {
                        let dir = try ScrollFailureComparison.save(before: baseline, previousSample: previousSample,
                            after: image, region: region, baselineMAD: lastBaselineMAD,
                            adjacentMAD: lastAdjacentMAD, pageOutput: output)
                        print("SCROLL_FAILURE_EVIDENCE \(dir.path)")
                    } catch { print("SCROLL_FAILURE_EVIDENCE_WRITE_FAILED \(error)") }
                }
                return (
                    nil,
                    .uncertain(
                        lastBaselineMAD: lastBaselineMAD,
                        lastAdjacentMAD: lastAdjacentMAD
                    )
                )
            }
        }
    }

    static func isClearlyDifferentByOCR(
        previous: RawCapturePage,
        current: RawCapturePage
    ) -> Bool {
        let previousTexts = normalizedContentTexts(previous)
        let currentTexts = normalizedContentTexts(current)
        guard previousTexts.count >= 8, currentTexts.count >= 8 else {
            return false
        }
        let union = previousTexts.union(currentTexts)
        guard !union.isEmpty else {
            return false
        }
        let common = previousTexts.intersection(currentTexts)
        let jaccard = Double(common.count) / Double(union.count)
        // Low-motion scrolls can advance only part of a viewport.  Preserving
        // that high-overlap page is safer than issuing another scroll and
        // risking skipped messages; adjacent-page dedup can remove duplicates.
        return jaccard <= 0.85
    }

    private static func normalizedContentTexts(_ page: RawCapturePage) -> Set<String> {
        var result = Set<String>()
        for block in page.blocks {
            let midX = block.bbox.x + block.bbox.width / 2.0
            let midY = block.bbox.y + block.bbox.height / 2.0
            guard page.contentRegion.contains(midX: midX, midY: midY) else {
                continue
            }
            let normalized = block.text.replacingOccurrences(
                of: "\\s+",
                with: "",
                options: .regularExpression
            )
            guard normalized.count >= 2 else {
                continue
            }
            result.insert(normalized)
        }
        return result
    }

    @MainActor
    static func validatedHistoryWindow(expectedTitle: String) async throws -> SCWindow {
        // SCK occasionally omits a still-visible QQ window for one listing.
        // Repeat only the read. Never reissue a wheel event here.
        for delay in [120, 240] {
            do {
                return try await readHistoryWindow(expectedTitle: expectedTitle)
            } catch QQHistoryCaptureError.historyWindowNotFound {
                try await Task.sleep(nanoseconds: UInt64(delay) * 1_000_000)
            }
        }
        return try await readHistoryWindow(expectedTitle: expectedTitle)
    }

    @MainActor
    private static func readHistoryWindow(expectedTitle: String) async throws -> SCWindow {
        guard let front = NSWorkspace.shared.frontmostApplication,
              front.bundleIdentifier == qqCaptureBundleID else {
            throw QQHistoryCaptureError.qqNotForeground
        }

        let content = try await SCShareableContent.excludingDesktopWindows(
            false,
            onScreenWindowsOnly: true
        )
        let matches = content.windows.filter { window in
            window.owningApplication?.bundleIdentifier == qqCaptureBundleID &&
                window.owningApplication?.processID == front.processIdentifier &&
                window.isOnScreen &&
                window.title == expectedTitle &&
                window.frame.width > 100 &&
                window.frame.height > 100
        }

        guard !matches.isEmpty else {
            throw QQHistoryCaptureError.historyWindowNotFound(expectedTitle)
        }
        guard matches.count == 1, let target = matches.first else {
            throw QQHistoryCaptureError.ambiguousHistoryWindows(expectedTitle)
        }
        return target
    }

    @MainActor
    static func captureImage(_ window: SCWindow) async throws -> CGImage {
        let filter = SCContentFilter(desktopIndependentWindow: window)
        let config = SCStreamConfiguration()
        config.width = max(1, Int(window.frame.width.rounded()))
        config.height = max(1, Int(window.frame.height.rounded()))
        config.showsCursor = false
        config.capturesAudio = false

        do {
            return try await SCScreenshotManager.captureImage(
                contentFilter: filter,
                configuration: config
            )
        } catch {
            throw QQHistoryCaptureError.captureFailed
        }
    }

    @MainActor
    private static func makeCapturedPageWithToolbarRetry(
        initialImage: CGImage,
        initialTarget: SCWindow,
        groupKey: String,
        expectedTitle: String,
        batchID: String,
        pageIndex: Int
    ) async throws -> CapturedPage {
        var image = initialImage
        var target = initialTarget
        let maximumAttempts = 3

        for attempt in 0..<maximumAttempts {
            do {
                return try makeCapturedPage(
                    image: image,
                    capturedAt: ISO8601DateFormatter().string(from: Date()),
                    target: target,
                    groupKey: groupKey,
                    expectedTitle: expectedTitle,
                    batchID: batchID,
                    pageIndex: pageIndex
                )
            } catch ContentRegionError.toolbarNotFound {
                guard attempt + 1 < maximumAttempts else {
                    throw ContentRegionError.toolbarNotFound
                }
                try await Task.sleep(nanoseconds: 180_000_000)
                let refreshed = try await validatedHistoryWindow(expectedTitle: expectedTitle)
                guard refreshed.windowID == initialTarget.windowID else {
                    throw QQHistoryCaptureError.historyWindowChanged
                }
                target = refreshed
                image = try await captureImage(refreshed)
            }
        }

        throw ContentRegionError.toolbarNotFound
    }

    private static func makeCapturedPage(
        image: CGImage,
        capturedAt: String,
        target: SCWindow,
        groupKey: String,
        expectedTitle: String,
        batchID: String,
        pageIndex: Int
    ) throws -> CapturedPage {
        let window = windowInfo(target, image: image, expectedTitle: expectedTitle)
        let record = try recognizePage(image, window: window, capturedAt: capturedAt, batchID: batchID,
                                       groupKey: groupKey, pageIndex: pageIndex,
                                       fingerprint: VisualFingerprint.make(image))
        return CapturedPage(record: record, windowID: target.windowID, image: image)
    }

    static func windowInfo(_ target: SCWindow, image: CGImage, expectedTitle: String) -> CaptureWindowInfo {
        CaptureWindowInfo(title: target.title ?? expectedTitle,
                          framePoints: CaptureScreenFrame(x: target.frame.minX, y: target.frame.minY,
                                                          width: target.frame.width, height: target.frame.height),
                          captureSizePixels: CapturePixelSize(width: image.width, height: image.height))
    }

    // This path also runs after the desktop is released. It takes pixels and
    // frozen capture metadata only and never opens or activates a window.
    static func recognizePage(_ image: CGImage, window: CaptureWindowInfo, capturedAt: String,
                              batchID: String, groupKey: String, pageIndex: Int,
                              fingerprint: String) throws -> RawCapturePage {
        let uprightBlocks = try VisionTextRecognizer.recognizeBlocks(
            image,
            orientation: .up,
            usesLanguageCorrection: true
        )

        var blocks = uprightBlocks
        let region: CaptureBBox
        do {
            guard !uprightBlocks.isEmpty else {
                throw ContentRegionError.toolbarNotFound
            }
            region = try ContentRegionLocator.locate(from: uprightBlocks)
        } catch ContentRegionError.toolbarNotFound {
            var sawOCR = !uprightBlocks.isEmpty
            var bestFallback: (blocks: [CaptureOCRBlock], region: CaptureBBox, score: Int)?
            for orientation: CGImagePropertyOrientation in [.down, .right, .left] {
                let candidateBlocks = try VisionTextRecognizer.recognizeBlocks(
                    image,
                    orientation: orientation,
                    usesLanguageCorrection: true
                )
                guard !candidateBlocks.isEmpty else {
                    continue
                }
                sawOCR = true
                do {
                    let candidateRegion = try ContentRegionLocator.locate(from: candidateBlocks)
                    let candidateScore = ContentRegionLocator.toolbarEvidenceScore(from: candidateBlocks)
                    if bestFallback == nil || candidateScore > bestFallback!.score {
                        bestFallback = (candidateBlocks, candidateRegion, candidateScore)
                    }
                } catch is ContentRegionError {
                    continue
                }
            }

            guard let bestFallback else {
                if sawOCR {
                    throw ContentRegionError.toolbarNotFound
                }
                throw QQHistoryCaptureError.noOCRResults
            }
            blocks = bestFallback.blocks
            region = bestFallback.region
        }

        return RawCapturePage(schemaVersion: "2", visualFingerprint: fingerprint, batchID: batchID,
                              groupKey: groupKey, groupDisplay: window.title, pageIndex: pageIndex,
                              capturedAt: capturedAt, source: "qq_history_window_ocr", window: window,
                              contentRegion: region, blocks: blocks)
    }

    static func textScrollPoint(
        blocks: [CaptureOCRBlock],
        region: CaptureBBox
    ) -> CGPoint? {
        let candidates = blocks.filter { block in
            let midX = block.bbox.x + block.bbox.width / 2.0
            let midY = block.bbox.y + block.bbox.height / 2.0
            return block.confidence >= 0.5 &&
                region.contains(midX: midX, midY: midY) &&
                !ContentRegionLocator.isToolbarText(block.text) &&
                !ContentRegionLocator.isTimeOnly(block.text) &&
                !ContentRegionLocator.isDateSeparator(block.text)
        }
        guard let anchor = candidates.min(by: { left, right in
            let leftX = left.bbox.x + left.bbox.width / 2.0
            let leftY = left.bbox.y + left.bbox.height / 2.0
            let rightX = right.bbox.x + right.bbox.width / 2.0
            let rightY = right.bbox.y + right.bbox.height / 2.0
            let centerX = region.x + region.width / 2.0
            let centerY = region.y + region.height / 2.0
            let leftDistance = pow(leftX - centerX, 2) + pow(leftY - centerY, 2)
            let rightDistance = pow(rightX - centerX, 2) + pow(rightY - centerY, 2)
            return leftDistance < rightDistance
        }) else {
            return nil
        }
        return CGPoint(x: anchor.bbox.x + anchor.bbox.width / 2, y: anchor.bbox.y + anchor.bbox.height / 2)
    }

    static func postMouseMove(_ point: CGPoint) {
        CGEvent(
            mouseEventSource: CGEventSource(stateID: .hidSystemState),
            mouseType: .mouseMoved,
            mouseCursorPosition: point,
            mouseButton: .left
        )?.post(tap: .cghidEventTap)
    }

    static func postScroll(pixels: Int, direction: HistoryScrollDirection, at point: CGPoint) throws {
        let signedPixels: Int32 = direction == .towardHistory
            ? -Int32(pixels)
            : Int32(pixels)
        guard let event = CGEvent(
            scrollWheelEvent2Source: CGEventSource(stateID: .hidSystemState),
            units: .pixel,
            wheelCount: 1,
            wheel1: signedPixels,
            wheel2: 0,
            wheel3: 0
        ) else {
            throw QQHistoryCaptureError.unsafeScrollPoint("could not create wheel event")
        }
        event.location = point
        event.post(tap: .cghidEventTap)
    }
}
