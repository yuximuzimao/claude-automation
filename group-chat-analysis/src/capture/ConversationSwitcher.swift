import AppKit
import ApplicationServices
import Foundation
import ScreenCaptureKit

struct QQConversationTarget {
    let groupKey: String
    let conversationPrefix: String
    let headerContains: String
    let expectedHistoryTitle: String
}

enum ConversationSwitchError: Error, CustomStringConvertible {
    case qqNotRunning
    case accessibilityNotTrusted
    case mainAXWindowNotFound
    case mainSCKWindowNotFound
    case conversationCandidateCount(Int)
    case unsafeConversationCandidate
    case targetVerificationFailed
    case historyTooltipNotVerified([String])
    case historyWindowCloseFailed(String)
    case historyWindowNotReady(String)

    var description: String {
        switch self {
        case .qqNotRunning:
            return "QQ is not running."
        case .accessibilityNotTrusted:
            return "macOS Accessibility permission is not available."
        case .mainAXWindowNotFound:
            return "Could not identify the unique main QQ AXWindow."
        case .mainSCKWindowNotFound:
            return "Could not identify the unique visible main QQ SCK window."
        case let .conversationCandidateCount(count):
            return "Target conversation was not uniquely visible in the left QQ conversation list (count=\(count))."
        case .unsafeConversationCandidate:
            return "Target conversation OCR candidate was outside the verified left-list safety region."
        case .targetVerificationFailed:
            return "QQ main view did not verify the selected target group after switching."
        case let .historyTooltipNotVerified(texts):
            return "Chat-history tooltip verification failed: \(texts)"
        case let .historyWindowCloseFailed(title):
            return "Existing QQ history window could not be closed cleanly before refresh: \(title)"
        case let .historyWindowNotReady(title):
            return "QQ history window did not become uniquely available with exact title: \(title)"
        }
    }
}

struct QQConversationSwitcher {
    private static let qqBundleID = "com.tencent.qq"
    private static let mainWindowTitle = "QQ"
    private static let historyIconX = 0.818
    private static let historyIconY = 0.19

    private static func historyPoint(in frame: CGRect) -> CGPoint {
        CGPoint(x: frame.minX + historyIconX * frame.width,
                y: frame.minY + (1 - historyIconY) * frame.height)
    }
    private static let historyTooltipROI = CGRect(x: 0.76, y: 0.18, width: 0.12, height: 0.14)

    @MainActor
    static func diagnoseMain(_ target: QQConversationTarget) async throws {
        _ = NSApplication.shared
        let window = try await exactMainSCKWindow()
        let blocks = try recognizeText(try await capture(window))
        print("MAIN_FRAME \(window.frame) target_verified=\(verifiesTarget(blocks, target: target))")
        let point = historyPoint(in: window.frame)
        do {
            try QQWindowInputGuard.requireExposed(window, at: point)
            print("HISTORY_CONTROL exposed=true window=\(window.windowID) point=\(point)")
        } catch {
            print("HISTORY_CONTROL exposed=false window=\(window.windowID) point=\(point) reason=\(error)")
        }
        for block in blocks where block.bbox.y + block.bbox.height / 2 > 0.80 || compact(block.text).contains(compact(target.conversationPrefix)) {
            print("MAIN_OCR text=\(block.text) bbox=\(block.bbox)")
        }
    }

    @MainActor
    static func openHistory(_ target: QQConversationTarget) async throws {
        guard let qq = NSRunningApplication.runningApplications(
            withBundleIdentifier: qqBundleID
        ).first else {
            throw ConversationSwitchError.qqNotRunning
        }
        guard AXIsProcessTrusted() else {
            throw ConversationSwitchError.accessibilityNotTrusted
        }

        try await closeExistingHistoryWindow(
            pid: qq.processIdentifier,
            exactTitle: target.expectedHistoryTitle
        )
        let axWindow = try exactMainAXWindow(pid: qq.processIdentifier)
        _ = AXUIElementPerformAction(axWindow, kAXRaiseAction as CFString)
        qq.activate(options: [])
        try await Task.sleep(nanoseconds: 500_000_000)

        let mainWindow = try await exactMainSCKWindow()
        let before = try await capture(mainWindow)
        let blocks = try recognizeText(before)
        // Reuse a user-selected target group when QQ is already showing it.
        // We still require the same stable header verification before touching
        // the history control; this avoids an unnecessary left-list click.
        if !verifiesTarget(blocks, target: target) {
            let candidate = try conversationCandidate(
                from: blocks,
                prefix: target.conversationPrefix
            )
            let candidatePoint = screenPoint(for: candidate.bbox, in: mainWindow.frame)
            try postClick(candidatePoint, in: mainWindow)
            try await Task.sleep(nanoseconds: 500_000_000)
        }

        // QQ can finish switching its header after the list click has returned.
        // Re-read the same main window without posting another click.
        var selectedWindow = try await exactMainSCKWindow()
        var selectedBlocks = try recognizeText(try await capture(selectedWindow))
        for delay in [250, 500, 750] where !verifiesTarget(selectedBlocks, target: target) {
            try await Task.sleep(nanoseconds: UInt64(delay) * 1_000_000)
            selectedWindow = try await exactMainSCKWindow()
            guard selectedWindow.windowID == mainWindow.windowID else {
                throw ConversationSwitchError.targetVerificationFailed
            }
            selectedBlocks = try recognizeText(try await capture(selectedWindow))
        }
        guard selectedWindow.windowID == mainWindow.windowID, verifiesTarget(selectedBlocks, target: target) else {
            throw ConversationSwitchError.targetVerificationFailed
        }

        let historyPoint = Self.historyPoint(in: selectedWindow.frame)
        try QQWindowInputGuard.requireExposed(selectedWindow, at: historyPoint)
        postMouseMove(historyPoint)
        try await Task.sleep(nanoseconds: 1_000_000_000)
        let tooltipTexts = try recognizeTooltip(try await capture(selectedWindow))
        guard isVerifiedHistoryTooltip(tooltipTexts) else {
            throw ConversationSwitchError.historyTooltipNotVerified(tooltipTexts)
        }
        try postClick(historyPoint, in: selectedWindow)

        try await waitForHistoryWindow(exactTitle: target.expectedHistoryTitle)
    }

    static func conversationCandidate(
        from blocks: [CaptureOCRBlock],
        prefix: String
    ) throws -> CaptureOCRBlock {
        var safeMatches: [CaptureOCRBlock] = []
        var textMatches = 0
        for block in blocks {
            guard compact(block.text).contains(compact(prefix)) else { continue }
            textMatches += 1
            let centerX = block.bbox.x + block.bbox.width / 2.0
            let centerY = block.bbox.y + block.bbox.height / 2.0
            if centerX >= 0.05,
               centerX <= 0.30,
               centerY >= 0.05,
               centerY <= 0.90,
               block.bbox.width >= 0.04,
               block.bbox.height >= 0.008 {
                safeMatches.append(block)
            }
        }
        guard safeMatches.count == 1, let match = safeMatches.first else {
            if textMatches > 0 && safeMatches.isEmpty {
                throw ConversationSwitchError.unsafeConversationCandidate
            }
            throw ConversationSwitchError.conversationCandidateCount(safeMatches.count)
        }
        return match
    }

    static func verifiesTarget(
        _ blocks: [CaptureOCRBlock],
        target: QQConversationTarget
    ) -> Bool {
        let expected = compact(target.headerContains)
        return blocks.contains { block in
            let centerX = block.bbox.x + block.bbox.width / 2.0
            let centerY = block.bbox.y + block.bbox.height / 2.0
            let inHeaderBand = centerX > 0.25 && centerX < 0.80 && centerY > 0.85
            return inHeaderBand && compact(block.text).contains(expected)
        }
    }

    static func isVerifiedHistoryTooltip(_ texts: [String]) -> Bool {
        texts.contains { compact($0) == "聊天记录" }
    }

    @MainActor
    private static func closeExistingHistoryWindow(
        pid: pid_t,
        exactTitle: String
    ) async throws {
        let app = AXUIElementCreateApplication(pid)
        var raw: CFTypeRef?
        guard AXUIElementCopyAttributeValue(
            app,
            kAXWindowsAttribute as CFString,
            &raw
        ) == .success,
        let windows = raw as? [AXUIElement] else {
            throw ConversationSwitchError.historyWindowCloseFailed(exactTitle)
        }

        var matches: [AXUIElement] = []
        for window in windows {
            var titleRaw: CFTypeRef?
            guard AXUIElementCopyAttributeValue(
                window,
                kAXTitleAttribute as CFString,
                &titleRaw
            ) == .success,
            let title = titleRaw as? String,
            title == exactTitle else {
                continue
            }
            matches.append(window)
        }

        guard matches.count <= 1 else {
            throw ConversationSwitchError.historyWindowCloseFailed(exactTitle)
        }
        guard let existing = matches.first else { return }
        var closeButtonRaw: CFTypeRef?
        guard AXUIElementCopyAttributeValue(
            existing,
            kAXCloseButtonAttribute as CFString,
            &closeButtonRaw
        ) == .success,
        let closeButtonRaw else {
            throw ConversationSwitchError.historyWindowCloseFailed(exactTitle)
        }
        let closeButton = unsafeBitCast(closeButtonRaw, to: AXUIElement.self)
        guard AXUIElementPerformAction(closeButton, kAXPressAction as CFString) == .success else {
            throw ConversationSwitchError.historyWindowCloseFailed(exactTitle)
        }

        let checkpoints = [120, 300, 650, 1000]
        var previous = 0
        for checkpoint in checkpoints {
            let delta = checkpoint - previous
            try await Task.sleep(nanoseconds: UInt64(delta) * 1_000_000)
            previous = checkpoint
            let content = try await SCShareableContent.excludingDesktopWindows(
                false,
                onScreenWindowsOnly: true
            )
            let stillVisible = content.windows.contains { window in
                window.owningApplication?.bundleIdentifier == qqBundleID &&
                    window.isOnScreen &&
                    window.title == exactTitle
            }
            if !stillVisible { return }
        }
        throw ConversationSwitchError.historyWindowCloseFailed(exactTitle)
    }

    @MainActor
    private static func exactMainAXWindow(pid: pid_t) throws -> AXUIElement {
        let app = AXUIElementCreateApplication(pid)
        var raw: CFTypeRef?
        guard AXUIElementCopyAttributeValue(
            app,
            kAXWindowsAttribute as CFString,
            &raw
        ) == .success,
        let windows = raw as? [AXUIElement] else {
            throw ConversationSwitchError.mainAXWindowNotFound
        }

        var matches: [AXUIElement] = []
        for window in windows {
            var titleRaw: CFTypeRef?
            guard AXUIElementCopyAttributeValue(
                window,
                kAXTitleAttribute as CFString,
                &titleRaw
            ) == .success,
            let title = titleRaw as? String,
            title == mainWindowTitle else {
                continue
            }
            matches.append(window)
        }
        guard matches.count == 1, let match = matches.first else {
            throw ConversationSwitchError.mainAXWindowNotFound
        }
        return match
    }

    @MainActor
    private static func exactMainSCKWindow() async throws -> SCWindow {
        let content = try await SCShareableContent.excludingDesktopWindows(
            false,
            onScreenWindowsOnly: true
        )
        var matches: [SCWindow] = []
        for window in content.windows {
            if window.owningApplication?.bundleIdentifier == qqBundleID,
               window.isOnScreen,
               window.title == mainWindowTitle {
                matches.append(window)
            }
        }
        guard matches.count == 1, let match = matches.first else {
            throw ConversationSwitchError.mainSCKWindowNotFound
        }
        return match
    }

    @MainActor
    private static func capture(_ window: SCWindow) async throws -> CGImage {
        let filter = SCContentFilter(desktopIndependentWindow: window)
        let config = SCStreamConfiguration()
        config.width = max(1, Int(window.frame.width.rounded()))
        config.height = max(1, Int(window.frame.height.rounded()))
        config.showsCursor = false
        config.capturesAudio = false
        return try await SCScreenshotManager.captureImage(
            contentFilter: filter,
            configuration: config
        )
    }

    private static func recognizeText(_ image: CGImage) throws -> [CaptureOCRBlock] {
        try VisionTextRecognizer.recognizeBlocks(
            image,
            orientation: .up,
            usesLanguageCorrection: true
        )
    }

    private static func recognizeTooltip(_ image: CGImage) throws -> [String] {
        try VisionTextRecognizer.recognizeStrings(
            image,
            orientation: .up,
            usesLanguageCorrection: false,
            regionOfInterest: historyTooltipROI,
            minimumTextHeight: 0.01
        )
    }

    @MainActor
    private static func waitForHistoryWindow(exactTitle: String) async throws {
        let checkpoints = [150, 350, 700, 1200]
        var previous = 0
        for checkpoint in checkpoints {
            let delta = checkpoint - previous
            try await Task.sleep(nanoseconds: UInt64(delta) * 1_000_000)
            previous = checkpoint
            let content = try await SCShareableContent.excludingDesktopWindows(
                false,
                onScreenWindowsOnly: true
            )
            var count = 0
            for window in content.windows {
                if window.owningApplication?.bundleIdentifier == qqBundleID,
                   window.isOnScreen,
                   window.title == exactTitle {
                    count += 1
                }
            }
            if count == 1 {
                return
            }
        }
        throw ConversationSwitchError.historyWindowNotReady(exactTitle)
    }

    private static func screenPoint(for bbox: CaptureBBox, in frame: CGRect) -> CGPoint {
        let midX = bbox.x + bbox.width / 2.0
        let midY = bbox.y + bbox.height / 2.0
        return CGPoint(
            x: frame.origin.x + midX * frame.width,
            y: frame.origin.y + (1.0 - midY) * frame.height
        )
    }

    private static func postMouseMove(_ point: CGPoint) {
        CGEvent(
            mouseEventSource: nil,
            mouseType: .mouseMoved,
            mouseCursorPosition: point,
            mouseButton: .left
        )?.post(tap: .cghidEventTap)
    }

    @MainActor
    private static func postClick(_ point: CGPoint, in window: SCWindow) throws {
        try QQWindowInputGuard.requireExposed(window, at: point)
        postMouseMove(point)
        usleep(150_000)
        try QQWindowInputGuard.requireExposed(window, at: point)
        CGEvent(
            mouseEventSource: nil,
            mouseType: .leftMouseDown,
            mouseCursorPosition: point,
            mouseButton: .left
        )?.post(tap: .cghidEventTap)
        usleep(60_000)
        CGEvent(
            mouseEventSource: nil,
            mouseType: .leftMouseUp,
            mouseCursorPosition: point,
            mouseButton: .left
        )?.post(tap: .cghidEventTap)
    }

    private static func compact(_ text: String) -> String {
        text.replacingOccurrences(of: "＋", with: "+")
            .replacingOccurrences(of: " ", with: "")
            .replacingOccurrences(of: "\n", with: "")
    }
}
