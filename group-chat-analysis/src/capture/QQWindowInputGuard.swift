import AppKit
import CoreGraphics
import ScreenCaptureKit

enum QQWindowInputError: Error, CustomStringConvertible {
    case notForeground
    case unsafeWindow
    case clickObstructed(expected: CGWindowID, recipient: Int)

    var description: String {
        switch self {
        case .notForeground:
            return "QQ is no longer frontmost; mouse input stopped."
        case .unsafeWindow:
            return "The verified QQ window is not safely exposed at the mouse position; mouse input stopped."
        case let .clickObstructed(expected, recipient):
            return "Click target not exposed (expected QQ window \(expected), AppKit recipient \(recipient)); no click sent."
        }
    }
}

enum QQWindowInputGuard {
    @MainActor
    static func requireExposed(_ window: SCWindow, at point: CGPoint) throws {
        guard let owner = window.owningApplication,
              owner.bundleIdentifier == "com.tencent.qq",
              NSWorkspace.shared.frontmostApplication?.processIdentifier == owner.processID else {
            throw QQWindowInputError.notForeground
        }
        let windows = CGWindowListCopyWindowInfo(
            [.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID
        ) as? [[String: Any]] ?? []
        let display = CGDisplayBounds(CGMainDisplayID())
        let recipient = inputWindow(at: point, mainDisplay: display)
        guard isExposed(windowID: window.windowID, pid: owner.processID, frame: window.frame,
                        at: point, windows: windows, mainDisplay: display, recipient: recipient) else {
            throw QQWindowInputError.clickObstructed(expected: window.windowID, recipient: recipient)
        }
        guard NSWorkspace.shared.frontmostApplication?.processIdentifier == owner.processID else {
            throw QQWindowInputError.notForeground
        }
    }

    @MainActor
    static func requireWheelTarget(_ window: SCWindow, at point: CGPoint, requireScrollArea: Bool) throws {
        guard let owner = window.owningApplication, owner.bundleIdentifier == "com.tencent.qq",
              NSWorkspace.shared.frontmostApplication?.processIdentifier == owner.processID else {
            throw QQWindowInputError.notForeground
        }

        // AppKit hit-testing excludes click-through surfaces, even when
        // WindowServer lists a full-screen Notification Center backing window.
        guard window.frame.contains(point),
              let info = (CGWindowListCopyWindowInfo(.optionIncludingWindow, window.windowID)
                          as? [[String: Any]])?.first,
              let bounds = info[kCGWindowBounds as String] as? [String: Any],
              let frame = CGRect(dictionaryRepresentation: bounds as CFDictionary),
              matches(frame, window.frame) else { throw QQWindowInputError.unsafeWindow }

        if requireScrollArea && !hitsScrollArea(at: point, pid: owner.processID) {
            throw QQWindowInputError.unsafeWindow
        }
        // AX queries can block. Check the actual input recipient last.
        guard NSWorkspace.shared.frontmostApplication?.processIdentifier == owner.processID,
              inputWindow(at: point, mainDisplay: CGDisplayBounds(CGMainDisplayID())) == Int(window.windowID) else {
            throw QQWindowInputError.unsafeWindow
        }
    }

    @MainActor
    static func inputWindow(at point: CGPoint, mainDisplay: CGRect) -> Int {
        _ = NSApplication.shared
        let appKitPoint = CGPoint(x: point.x, y: mainDisplay.maxY - point.y)
        return NSWindow.windowNumber(at: appKitPoint, belowWindowWithWindowNumber: 0)
    }

    private static func hitsScrollArea(at point: CGPoint, pid: pid_t) -> Bool {
        var hit: AXUIElement?
        guard AXUIElementCopyElementAtPosition(AXUIElementCreateSystemWide(), Float(point.x), Float(point.y), &hit) == .success,
              var element = hit else { return false }
        var hitPID: pid_t = 0
        guard AXUIElementGetPid(element, &hitPID) == .success, hitPID == pid else { return false }
        // QQ can expose the pane itself or a child inside it. Inspect roles
        // only, stopping at the window without reading any message values.
        for _ in 0..<16 {
            var role: CFTypeRef?
            guard AXUIElementCopyAttributeValue(element, kAXRoleAttribute as CFString, &role) == .success else { return false }
            if role as? String == kAXScrollAreaRole { return true }
            if role as? String == kAXWindowRole { return false }
            var parent: CFTypeRef?
            guard AXUIElementCopyAttributeValue(element, kAXParentAttribute as CFString, &parent) == .success,
                  let parent, CFGetTypeID(parent) == AXUIElementGetTypeID() else { return false }
            element = parent as! AXUIElement
        }
        return false
    }

    static func isExposed(
        windowID: CGWindowID, pid: pid_t, frame: CGRect, at point: CGPoint,
        windows: [[String: Any]], mainDisplay: CGRect, recipient: Int
    ) -> Bool {
        guard recipient == Int(windowID), frame.contains(point) else { return false }
        // The on-screen list is front to back. Use the first visible surface
        // at this point, even when the covering window is also owned by QQ.
        for window in windows {
            if let alpha = window[kCGWindowAlpha as String] as? Double, alpha == 0 { continue }
            guard let bounds = window[kCGWindowBounds as String] as? [String: Any],
                  let rect = CGRect(dictionaryRepresentation: bounds as CFDictionary) else { return false }
            guard rect.contains(point) else { continue }

            // Only the full-display system backings qualify. Their own panels,
            // banners and other windows still block, even from the same owner.
            let owner = window[kCGWindowOwnerName as String] as? String
            let layer = window[kCGWindowLayer as String] as? Int
            let dock = (owner == "Dock" || owner == "程序坞") && layer == 20
            let notificationCenter = (owner == "Notification Center" || owner == "通知中心") && layer == 21
            if (dock || notificationCenter) && matches(rect, mainDisplay) {
                continue
            }

            return window[kCGWindowNumber as String] as? CGWindowID == windowID
                && window[kCGWindowOwnerPID as String] as? pid_t == pid
                && matches(rect, frame)
        }
        return false
    }

    private static func matches(_ left: CGRect, _ right: CGRect) -> Bool {
        abs(left.minX - right.minX) <= 1 && abs(left.minY - right.minY) <= 1
            && abs(left.width - right.width) <= 1 && abs(left.height - right.height) <= 1
    }
}
