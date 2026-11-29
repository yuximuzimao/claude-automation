import CoreGraphics
import Foundation

enum PixelDiffError: Error, CustomStringConvertible {
    case sizeMismatch
    case bitmapContextFailed
    case invalidRegion

    var description: String {
        switch self {
        case .sizeMismatch:
            return "Capture frames have different pixel dimensions."
        case .bitmapContextFailed:
            return "Could not render capture frame for MAD comparison."
        case .invalidRegion:
            return "MAD content region did not contain sampleable pixels."
        }
    }
}

enum ScrollStabilityResult {
    case changedAndStable(CGImage, baselineMAD: Double, adjacentMAD: Double)
    case noChange(maxBaselineMAD: Double)
    case uncertain(CGImage, previousSample: CGImage, lastBaselineMAD: Double, lastAdjacentMAD: Double?)
}

private extension CaptureBBox {
    // Vision uses a bottom-left origin. Rendered bitmap rows start at the top.
    func bitmapRanges(width: Int, height: Int) throws -> (x: Range<Int>, y: Range<Int>) {
        let left = max(0, Int(floor(x * Double(width))))
        let right = min(width, Int(ceil(maxX * Double(width))))
        let top = max(0, Int(floor((1 - maxY) * Double(height))))
        let bottom = min(height, Int(ceil((1 - y) * Double(height))))
        guard left < right, top < bottom else { throw PixelDiffError.invalidRegion }
        return (left..<right, top..<bottom)
    }
}

struct SparseRGBMAD {
    static func measure(
        _ lhs: CGImage,
        _ rhs: CGImage,
        region: CaptureBBox,
        step: Int = 8
    ) throws -> Double {
        let widthDrift = abs(lhs.width - rhs.width)
        let heightDrift = abs(lhs.height - rhs.height)
        guard widthDrift <= 3, heightDrift <= 3 else {
            throw PixelDiffError.sizeMismatch
        }
        let width = min(lhs.width, rhs.width)
        let height = min(lhs.height, rhs.height)
        let left = try rgbaBytes(lhs, width: width, height: height)
        let right = try rgbaBytes(rhs, width: width, height: height)

        let bounds = try region.bitmapRanges(width: width, height: height)

        var total = 0.0
        var channels = 0
        for y in stride(from: bounds.y.lowerBound, to: bounds.y.upperBound, by: max(1, step)) {
            for x in stride(from: bounds.x.lowerBound, to: bounds.x.upperBound, by: max(1, step)) {
                let offset = (y * width + x) * 4
                total += Double(abs(Int(left[offset]) - Int(right[offset])))
                total += Double(abs(Int(left[offset + 1]) - Int(right[offset + 1])))
                total += Double(abs(Int(left[offset + 2]) - Int(right[offset + 2])))
                channels += 3
            }
        }
        guard channels > 0 else {
            throw PixelDiffError.invalidRegion
        }
        return total / Double(channels)
    }

    fileprivate static func rgbaBytes(
        _ image: CGImage,
        width: Int,
        height: Int
    ) throws -> [UInt8] {
        let bytesPerRow = width * 4
        var bytes = [UInt8](repeating: 0, count: bytesPerRow * height)
        let colorSpace = CGColorSpaceCreateDeviceRGB()
        let bitmapInfo = CGBitmapInfo.byteOrder32Big.rawValue |
            CGImageAlphaInfo.premultipliedLast.rawValue

        let created = bytes.withUnsafeMutableBytes { buffer -> Bool in
            guard let context = CGContext(
                data: buffer.baseAddress,
                width: width,
                height: height,
                bitsPerComponent: 8,
                bytesPerRow: bytesPerRow,
                space: colorSpace,
                bitmapInfo: bitmapInfo
            ) else {
                return false
            }
            context.interpolationQuality = .none
            context.draw(
                image,
                in: CGRect(x: 0, y: 0, width: image.width, height: image.height)
            )
            return true
        }
        guard created else {
            throw PixelDiffError.bitmapContextFailed
        }
        return bytes
    }
}

// Full-resolution evidence for a stopped scroll. Do not align or resize a
// different-sized pair: a 1:1 pixel count would have no defined meaning.
struct ExactFrameDifference: Codable {
    let changedWindowPixels: Int
    let changedPanePixels: Int
    let panePixels: Int

    static func measure(_ before: CGImage, _ after: CGImage, region: CaptureBBox) throws -> Self {
        let width = before.width, height = before.height
        guard width == after.width, height == after.height else { throw PixelDiffError.sizeMismatch }
        let a = try SparseRGBMAD.rgbaBytes(before, width: width, height: height)
        let b = try SparseRGBMAD.rgbaBytes(after, width: width, height: height)
        let bounds = try region.bitmapRanges(width: width, height: height)
        var windowCount = 0, paneCount = 0
        for y in 0..<height {
            for x in 0..<width {
                let i = (y * width + x) * 4
                if a[i] != b[i] || a[i+1] != b[i+1] || a[i+2] != b[i+2] || a[i+3] != b[i+3] {
                    windowCount += 1
                    if bounds.x.contains(x) && bounds.y.contains(y) { paneCount += 1 }
                }
            }
        }
        return Self(changedWindowPixels: windowCount, changedPanePixels: paneCount,
                    panePixels: bounds.x.count * bounds.y.count)
    }
}

// Visual evidence from the narrow QQ scrollbar at the window's right edge.
// A missing/ambiguous thumb, or one resized as QQ loads more history, cannot
// prove how the viewport moved.
struct HistoryScrollThumb: Equatable {
    let rows: Range<Int>
    let windowSize: CGSize

    static func locate(in image: CGImage, region: CaptureBBox) -> Self? {
        let stripWidth = 12
        let firstRow = max(0, Int((1 - region.maxY) * Double(image.height)))
        guard image.width > stripWidth, firstRow < image.height,
              let strip = image.cropping(to: CGRect(x: image.width - stripWidth, y: 0,
                                                    width: stripWidth, height: image.height)) else { return nil }
        guard let pixels = try? SparseRGBMAD.rgbaBytes(strip, width: stripWidth, height: strip.height) else {
            return nil
        }
        func insideThumb(_ row: Int) -> Bool {
            let start = row * stripWidth * 4
            let center = start + (stripWidth - 4) * 4
            let inner = start + (stripWidth - 6) * 4
            let outside = start + (stripWidth - 8) * 4
            guard pixels[center + 3] == 255, pixels[inner + 3] == 255,
                  pixels[outside + 3] == 255, pixels[start + 3] == 255 else { return false }
            return (0..<3).allSatisfy { channel in
                let track = Int(pixels[start + channel])
                let thumb = Int(pixels[center + channel])
                return (12...90).contains(track - thumb)
                    && abs(Int(pixels[outside + channel]) - track) <= 2
                    && abs(Int(pixels[inner + channel]) - thumb) <= 2
            }
        }

        var match: Range<Int>?
        var row = firstRow
        while row < strip.height {
            let start = row
            while row < strip.height && insideThumb(row) { row += 1 }
            if row - start >= 12 {
                guard match == nil else { return nil }
                match = start..<row
            }
            row += 1
        }
        guard let match else { return nil }
        return Self(rows: match, windowSize: CGSize(width: image.width, height: image.height))
    }

    func displacement(from other: Self, direction: HistoryScrollDirection) -> Int? {
        guard windowSize == other.windowSize, abs(rows.count - other.rows.count) <= 1 else { return nil }
        let pixels = rows.lowerBound - other.rows.lowerBound
        return direction == .towardHistory ? pixels : -pixels
    }
}

struct ScrollChangeDetector {
    static let quietThreshold = 0.80
    static let dynamicNoiseThreshold = 2.00
    static let changedThreshold = 2.50
    static let checkpointsMilliseconds = [100, 250, 500, 1000, 1500, 2000]

    // If QQ hides the scrollbar, only a pane with vertical landmarks in
    // several separated bands can contribute to an image-only end check.
    static func hasVerticalDetail(_ image: CGImage, region: CaptureBBox) -> Bool {
        let w = CGFloat(image.width), h = CGFloat(image.height)
        let rect = CGRect(x: (region.x + 0.04 * region.width) * w,
                          y: (1 - region.maxY + 0.12 * region.height) * h,
                          width: region.width * 0.55 * w, height: region.height * 0.80 * h)
        guard let crop = image.cropping(to: rect) else { return false }
        let n = 64
        var gray = [UInt8](repeating: 0, count: n * n)
        let rendered = gray.withUnsafeMutableBytes { buffer -> Bool in
            guard let ctx = CGContext(data: buffer.baseAddress, width: n, height: n, bitsPerComponent: 8,
                                      bytesPerRow: n, space: CGColorSpaceCreateDeviceGray(),
                                      bitmapInfo: CGImageAlphaInfo.none.rawValue) else { return false }
            ctx.interpolationQuality = .medium
            ctx.draw(crop, in: CGRect(x: 0, y: 0, width: n, height: n))
            return true
        }
        guard rendered else { return false }
        var bands = Set<Int>()
        for y in 1..<n {
            var differences = 0
            for x in 0..<n where abs(Int(gray[y*n+x]) - Int(gray[(y-1)*n+x])) >= 8 {
                differences += 1
            }
            if differences >= 3 { bands.insert(y / 16) }
        }
        return bands.count >= 3
    }

    enum StationaryEndpoint {
        case sameEnd, extendedRange
    }

    // At a lazy-load boundary QQ can move/resize only the scrollbar. The
    // last two live frames and the pre-wheel baseline must all match the
    // durable PNG's actual message pixels before another wheel is safe.
    static func stationaryEndpoint(saved: CGImage, baseline: CGImage, final: CGImage,
                                   confirmed: CGImage, region: CaptureBBox) throws -> StationaryEndpoint? {
        guard let before = HistoryScrollThumb.locate(in: baseline, region: region),
              let after = HistoryScrollThumb.locate(in: final, region: region),
              HistoryScrollThumb.locate(in: confirmed, region: region) == after,
              before.windowSize == after.windowSize, before.rows.upperBound >= baseline.height - 10,
              hasVerticalDetail(saved, region: region) else { return nil }
        // Keep the bottom edge in Vision coordinates and exclude the fixed date header.
        let body = CaptureBBox(x: region.x, y: region.y,
                               width: region.width, height: region.height * 0.90)
        for frame in [baseline, final, confirmed] {
            guard try SparseRGBMAD.measure(saved, frame, region: body, step: 2) <= 0.12 else { return nil }
        }
        if after.rows.lowerBound <= before.rows.lowerBound - 2 && after.rows.upperBound < before.rows.upperBound {
            return .extendedRange
        }
        if after.rows == before.rows { return .sameEnd }
        return nil
    }

    static func waitForStableChange(
        baseline: CGImage,
        region: CaptureBBox,
        direction: HistoryScrollDirection = .towardHistory,
        hasTextAnchor: Bool = true,
        imageOnly: Bool = false,
        capture: @escaping () async throws -> CGImage
    ) async throws -> ScrollStabilityResult {
        let baselineThumb = HistoryScrollThumb.locate(in: baseline, region: region)
        var thumbMoved = false
        var previousShift = 0
        var consistentThumb = baselineThumb != nil
        var previous = baseline
        var lastPairStart = baseline
        var previousFingerprint = try VisualFingerprint.make(baseline)
        let baselineFingerprint = previousFingerprint
        var previousCheckpoint = 0
        var everChanged = false
        var allBaselineWithinDynamicNoise = true
        var allBaselineSameViewport = true
        var maxBaselineMAD = 0.0
        var lastBaselineMAD = 0.0
        var lastAdjacentMAD: Double?

        for checkpoint in checkpointsMilliseconds {
            let delta = checkpoint - previousCheckpoint
            try await Task.sleep(nanoseconds: UInt64(delta) * 1_000_000)
            previousCheckpoint = checkpoint

            let current = try await capture()
            let currentFingerprint = try VisualFingerprint.make(current)
            let baselineMAD = try SparseRGBMAD.measure(
                baseline,
                current,
                region: region
            )
            let adjacentMAD = try SparseRGBMAD.measure(
                previous,
                current,
                region: region
            )
            let baselineSameViewport = try VisualFingerprint.sameViewport(
                baselineFingerprint,
                currentFingerprint
            )
            let adjacentSameViewport = try VisualFingerprint.sameViewport(
                previousFingerprint,
                currentFingerprint
            )
            lastBaselineMAD = baselineMAD
            lastAdjacentMAD = adjacentMAD
            maxBaselineMAD = max(maxBaselineMAD, baselineMAD)

            if baselineMAD > dynamicNoiseThreshold {
                allBaselineWithinDynamicNoise = false
            }
            if !baselineSameViewport {
                allBaselineSameViewport = false
            }
            if baselineMAD >= changedThreshold {
                everChanged = true
            }
            let stableNow = adjacentMAD <= quietThreshold ||
                (adjacentMAD <= dynamicNoiseThreshold && adjacentSameViewport)
            if everChanged && baselineMAD >= changedThreshold && stableNow {
                return .changedAndStable(
                    current,
                    baselineMAD: baselineMAD,
                    adjacentMAD: adjacentMAD
                )
            }
            if let baselineThumb, let thumb = HistoryScrollThumb.locate(in: current, region: region) {
                let shift = thumb.displacement(from: baselineThumb, direction: direction)
                if shift == nil || abs(shift ?? 0) >= 2 { thumbMoved = true }
                if consistentThumb, let shift,
                   shift >= max(-1, previousShift - 1) {
                    // Detect direction, then require two settled observations
                    // and a quiet body. A thumb alone never declares an end.
                    if checkpoint >= 500 && shift >= 3 && abs(previousShift - shift) <= 1
                        && adjacentMAD <= quietThreshold {
                        print("SCROLL_PROGRESS scrollbar_pixels=\(shift)")
                        return .changedAndStable(current, baselineMAD: baselineMAD, adjacentMAD: adjacentMAD)
                    }
                    previousShift = shift
                } else {
                    consistentThumb = false
                }
            } else {
                consistentThumb = false
            }
            // Moving through a uniform long image can look stationary.
            // Without a text anchor, quiet pixels alone cannot end history.
            if !thumbMoved && checkpoint >= 500 && allBaselineWithinDynamicNoise && allBaselineSameViewport {
                if hasTextAnchor { return .noChange(maxBaselineMAD: maxBaselineMAD) }
                if imageOnly && adjacentMAD <= quietThreshold {
                    let endThumb = HistoryScrollThumb.locate(in: current, region: region)
                    if let thumb = baselineThumb, endThumb == thumb, thumb.rows.upperBound >= current.height - 10 {
                        return .noChange(maxBaselineMAD: maxBaselineMAD)
                    }
                    if baselineThumb == nil && endThumb == nil && hasVerticalDetail(current, region: region) {
                        return .noChange(maxBaselineMAD: maxBaselineMAD)
                    }
                }
            }
            if checkpoint == checkpointsMilliseconds.last { lastPairStart = previous }
            previous = current
            previousFingerprint = currentFingerprint
        }

        return .uncertain(
            previous,
            previousSample: lastPairStart,
            lastBaselineMAD: lastBaselineMAD,
            lastAdjacentMAD: lastAdjacentMAD
        )
    }
}
