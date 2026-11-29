import AppKit
import CryptoKit
import Foundation
import ImageIO
import ScreenCaptureKit
import UniformTypeIdentifiers

enum SavedFrameError: Error {
    case invalidFrame(String)
    case pngEncodingFailed
    case historyRangeExtended
}

struct ScrollFailureComparison: Codable {
    let observedAt: String
    let region: CaptureBBox
    let beforeSize: CapturePixelSize
    let previousSampleSize: CapturePixelSize
    let afterSize: CapturePixelSize
    let beforeToFinalSampledMAD: Double
    let lastTwoSamplesMAD: Double?
    let beforeToFinalExact: ExactFrameDifference?
    let lastTwoSamplesExact: ExactFrameDifference?
    let comparisonErrors: [String: String]

    static func save(before: CGImage, previousSample: CGImage, after: CGImage, region: CaptureBBox, baselineMAD: Double,
                     adjacentMAD: Double?, pageOutput: URL) throws -> URL {
        let fm = FileManager.default
        let root = pageOutput.deletingLastPathComponent().appendingPathComponent("scroll-failures")
        let id = UUID().uuidString
        let destination = root.appendingPathComponent("\(pageOutput.deletingPathExtension().lastPathComponent)-\(id)")
        let temp = root.appendingPathComponent(".attempt-\(id).tmp")
        try fm.createDirectory(at: root, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        try fm.createDirectory(at: temp, withIntermediateDirectories: false, attributes: [.posixPermissions: 0o700])
        defer { try? fm.removeItem(at: temp) }
        try SavedFrame.writePNG(before, to: temp.appendingPathComponent("before.png"))
        try SavedFrame.writePNG(after, to: temp.appendingPathComponent("after.png"))
        var errors: [String: String] = [:]
        func compareToFinal(_ image: CGImage, label: String) -> ExactFrameDifference? {
            do { return try ExactFrameDifference.measure(image, after, region: region) }
            catch {
                errors[label] = String(describing: error)
                return nil
            }
        }
        let beforeDiff = compareToFinal(before, label: "beforeToFinal")
        let adjacentDiff = compareToFinal(previousSample, label: "lastTwoSamples")
        let comparison = Self(observedAt: ISO8601DateFormatter().string(from: Date()), region: region,
                              beforeSize: CapturePixelSize(width: before.width, height: before.height),
                              previousSampleSize: CapturePixelSize(width: previousSample.width, height: previousSample.height),
                              afterSize: CapturePixelSize(width: after.width, height: after.height),
                              beforeToFinalSampledMAD: baselineMAD, lastTwoSamplesMAD: adjacentMAD,
                              beforeToFinalExact: beforeDiff, lastTwoSamplesExact: adjacentDiff, comparisonErrors: errors)
        let metadata = temp.appendingPathComponent("comparison.json")
        try JSONEncoder().encode(comparison).write(to: metadata)
        try fsyncPath(metadata)
        try fsyncDirectory(temp)
        try fm.moveItem(at: temp, to: destination)
        try fsyncDirectory(root)
        return destination
    }
}

// The directory is renamed into place only after the PNG and its receipt are
// synced. A receipt can never be mistaken for a completed raw OCR page.
struct SavedFrame: Codable {
    let batchID: String
    let groupKey: String
    let pageIndex: Int
    let capturedAt: String
    let window: CaptureWindowInfo
    let region: CaptureBBox
    let fingerprint: String
    let pngSHA256: String

    static func read(_ dir: URL) throws -> Self {
        try JSONDecoder().decode(Self.self, from: Data(contentsOf: dir.appendingPathComponent("meta.json")))
    }

    static func save(_ image: CGImage, to destination: URL, batch: String, group: String, index: Int,
                     capturedAt: String, window: CaptureWindowInfo, region: CaptureBBox) throws {
        let fm = FileManager.default
        let parent = destination.deletingLastPathComponent()
        try fm.createDirectory(at: parent, withIntermediateDirectories: true)
        let temp = parent.appendingPathComponent(".frame-\(UUID().uuidString).tmp")
        try fm.createDirectory(at: temp, withIntermediateDirectories: false, attributes: [.posixPermissions: 0o700])
        defer { try? fm.removeItem(at: temp) }
        let png = temp.appendingPathComponent("frame.png")
        try writePNG(image, to: png)
        let bytes = try Data(contentsOf: png, options: .mappedIfSafe)
        let meta = Self(batchID: batch, groupKey: group, pageIndex: index, capturedAt: capturedAt, window: window,
                        region: region, fingerprint: try VisualFingerprint.make(image), pngSHA256: digest(bytes))
        let receipt = temp.appendingPathComponent("meta.json")
        try JSONEncoder().encode(meta).write(to: receipt)
        try fsyncPath(receipt)
        try fsyncDirectory(temp)
        try fm.moveItem(at: temp, to: destination)
        try fsyncDirectory(parent)
    }

    static func writePNG(_ image: CGImage, to destination: URL) throws {
        guard let writer = CGImageDestinationCreateWithURL(destination as CFURL, UTType.png.identifier as CFString, 1, nil)
        else { throw SavedFrameError.pngEncodingFailed }
        CGImageDestinationAddImage(writer, image, nil)
        guard CGImageDestinationFinalize(writer) else { throw SavedFrameError.pngEncodingFailed }
        try fsyncPath(destination)
    }

    private static func digest(_ data: Data) -> String {
        SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
    }

    func image(at dir: URL) throws -> CGImage {
        let data = try Data(contentsOf: dir.appendingPathComponent("frame.png"), options: .mappedIfSafe)
        guard Self.digest(data) == pngSHA256,
              let source = CGImageSourceCreateWithData(data as CFData, nil),
              let image = CGImageSourceCreateImageAtIndex(source, 0, nil),
              image.width == window.captureSizePixels.width, image.height == window.captureSizePixels.height else {
            throw SavedFrameError.invalidFrame("PNG integrity or dimensions")
        }
        return image
    }

    func recognize(at dir: URL) throws -> RawCapturePage {
        let image = try image(at: dir)
        return try QQHistoryCapture.recognizePage(image, window: window, capturedAt: capturedAt, batchID: batchID,
                                                  groupKey: groupKey, pageIndex: pageIndex, fingerprint: fingerprint)
    }

    // Only the toolbar is recognized at initial calibration. Subsequent pages
    // inherit this region while the exact window, frame and viewport match.
    static func calibrateRegion(_ image: CGImage) throws -> CaptureBBox {
        let height = image.height / 4
        guard height > 0, let toolbar = image.cropping(to: CGRect(x: 0, y: 0, width: image.width, height: height))
        else { throw ContentRegionError.toolbarNotFound }
        let scale = Double(height) / Double(image.height)
        var best: (region: CaptureBBox, score: Int)?
        for orientation: CGImagePropertyOrientation in [.up, .down, .right, .left] {
            let blocks = try VisionTextRecognizer.recognizeBlocks(toolbar, orientation: orientation).map {
                CaptureOCRBlock(blockIndex: $0.blockIndex, text: $0.text,
                                bbox: CaptureBBox(x: $0.bbox.x, y: 1 - scale + $0.bbox.y * scale,
                                                  width: $0.bbox.width, height: $0.bbox.height * scale),
                                confidence: $0.confidence)
            }
            guard let region = try? ContentRegionLocator.locate(from: blocks) else { continue }
            if orientation == .up { return region }
            let score = ContentRegionLocator.toolbarEvidenceScore(from: blocks)
            if best == nil || score > best!.score { best = (region, score) }
        }
        guard let best else { throw ContentRegionError.toolbarNotFound }
        return best.region
    }

}
