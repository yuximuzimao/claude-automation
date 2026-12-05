import AppKit
import ApplicationServices
import Foundation
import ScreenCaptureKit

struct QQConversationTarget {
    let groupKey: String
    let expectedHistoryTitle: String
}

enum ConversationSwitchError: Error, CustomStringConvertible {
    case qqNotRunning
    case accessibilityNotTrusted
    case mainAXWindowNotFound
    case mainSCKWindowNotFound
    case targetVerificationFailed(String)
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
        case let .targetVerificationFailed(title):
            return "QQ main view did not verify the selected group: \(title). Select that conversation in QQ before running capture."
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
        guard let pid = window.owningApplication?.processID else {
            throw ConversationSwitchError.qqNotRunning
        }
        let axWindow = try exactMainAXWindow(pid: pid)
        let verified = verifiesSelectedHeader(axWindow, frame: window.frame, target: target)
        print("MAIN_FRAME \(window.frame) target_verified=\(verified)")
        let point = historyPoint(in: window.frame)
        do {
            try QQWindowInputGuard.requireExposed(window, at: point)
            print("HISTORY_CONTROL exposed=true window=\(window.windowID) point=\(point)")
        } catch {
            print("HISTORY_CONTROL exposed=false window=\(window.windowID) point=\(point) reason=\(error)")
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

        _ = NSApplication.shared
        let axWindow = try exactMainAXWindow(pid: qq.processIdentifier)
        qq.activate(options: [])
        _ = AXUIElementPerformAction(axWindow, kAXRaiseAction as CFString)
        try await Task.sleep(nanoseconds: 500_000_000)
        let mainWindow = try await exactMainSCKWindow()
        guard verifiesSelectedHeader(axWindow, frame: mainWindow.frame, target: target) else {
            throw ConversationSwitchError.targetVerificationFailed(target.expectedHistoryTitle)
        }

        try await closeExistingHistoryWindow(pid: qq.processIdentifier, exactTitle: target.expectedHistoryTitle)
        _ = AXUIElementPerformAction(axWindow, kAXRaiseAction as CFString)
        qq.activate(options: [])
        try await Task.sleep(nanoseconds: 500_000_000)
        let selectedWindow = try await exactMainSCKWindow()
        guard selectedWindow.windowID == mainWindow.windowID,
              verifiesSelectedHeader(axWindow, frame: selectedWindow.frame, target: target) else {
            throw ConversationSwitchError.targetVerificationFailed(target.expectedHistoryTitle)
        }

        let historyPoint = Self.historyPoint(in: selectedWindow.frame)
        try QQWindowInputGuard.requireExposed(selectedWindow, at: historyPoint)
        postMouseMove(historyPoint)
        try await Task.sleep(nanoseconds: 1_000_000_000)
        let hoveredWindow = try await exactMainSCKWindow()
        guard hoveredWindow.windowID == selectedWindow.windowID,
              hoveredWindow.frame == selectedWindow.frame,
              verifiesSelectedHeader(axWindow, frame: hoveredWindow.frame, target: target) else {
            throw ConversationSwitchError.targetVerificationFailed(target.expectedHistoryTitle)
        }
        let tooltipTexts = try recognizeTooltip(try await capture(hoveredWindow))
        guard isVerifiedHistoryTooltip(tooltipTexts) else {
            throw ConversationSwitchError.historyTooltipNotVerified(tooltipTexts)
        }
        guard verifiesSelectedHeader(axWindow, frame: hoveredWindow.frame, target: target) else {
            throw ConversationSwitchError.targetVerificationFailed(target.expectedHistoryTitle)
        }
        try postClick(historyPoint, in: selectedWindow)

        try await waitForHistoryWindow(exactTitle: target.expectedHistoryTitle)
    }

    static func verifiesTitle(_ text: String, at point: CGPoint, in frame: CGRect, target: QQConversationTarget) -> Bool {
        let relativeX = (point.x - frame.minX) / frame.width
        let relativeY = (point.y - frame.minY) / frame.height
        guard relativeX > 0.25, relativeX < 0.80, relativeY >= 0, relativeY < 0.15 else { return false }
        let expected = compact(target.expectedHistoryTitle)
        let title = compact(text).replacingOccurrences(
            of: #"(?:\([0-9]+\)|（[0-9]+）)$"#, with: "", options: .regularExpression
        )
        return !expected.isEmpty && title == expected
    }

    private static func axAttribute(_ element: AXUIElement, _ name: String) -> CFTypeRef? {
        var value: CFTypeRef?
        guard AXUIElementCopyAttributeValue(element, name as CFString, &value) == .success else { return nil }
        return value
    }

    private static func verifiesSelectedHeader(_ window: AXUIElement, frame: CGRect, target: QQConversationTarget) -> Bool {
        var stack = [window]
        var matches = 0
        while let element = stack.popLast() {
            stack.append(contentsOf: axAttribute(element, kAXChildrenAttribute) as? [AXUIElement] ?? [])
            guard axAttribute(element, kAXRoleAttribute) as? String == kAXButtonRole,
                  let title = axAttribute(element, kAXDescriptionAttribute) as? String,
                  let position = axAttribute(element, kAXPositionAttribute), CFGetTypeID(position) == AXValueGetTypeID(),
                  let size = axAttribute(element, kAXSizeAttribute), CFGetTypeID(size) == AXValueGetTypeID() else { continue }
            var origin = CGPoint.zero
            var extent = CGSize.zero
            guard AXValueGetValue(unsafeBitCast(position, to: AXValue.self), .cgPoint, &origin),
                  AXValueGetValue(unsafeBitCast(size, to: AXValue.self), .cgSize, &extent),
                  extent.width > 0, extent.height > 0 else { continue }
            let center = CGPoint(x: origin.x + extent.width / 2, y: origin.y + extent.height / 2)
            if verifiesTitle(title, at: center, in: frame, target: target) {
                matches += 1
            }
            if matches > 1 { return false }
        }
        return matches == 1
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
