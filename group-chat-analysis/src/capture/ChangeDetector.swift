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
    struct Sample {
        let mean: Double
        let distributedChange: Bool
        let changedBounds: CGRect?
    }

    static func measure(_ lhs: CGImage, _ rhs: CGImage, region: CaptureBBox, step: Int = 8) throws -> Double {
        try sample(lhs, rhs, region: region, step: step).mean
    }

    static func sample(
        _ lhs: CGImage,
        _ rhs: CGImage,
        region: CaptureBBox,
        step: Int = 8
    ) throws -> Sample {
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
        var firstChangedRow = bounds.y.upperBound, lastChangedRow = -1
        var minX = bounds.x.upperBound, maxX = -1, minY = bounds.y.upperBound, maxY = -1
        for y in stride(from: bounds.y.lowerBound, to: bounds.y.upperBound, by: max(1, step)) {
            var changedOnRow = 0
            for x in stride(from: bounds.x.lowerBound, to: bounds.x.upperBound, by: max(1, step)) {
                let offset = (y * width + x) * 4
                let dr = abs(Int(left[offset]) - Int(right[offset]))
                let dg = abs(Int(left[offset + 1]) - Int(right[offset + 1]))
                let db = abs(Int(left[offset + 2]) - Int(right[offset + 2]))
                total += Double(dr + dg + db)
                channels += 3
                if max(dr, dg, db) >= 24 {
                    changedOnRow += 1
                    minX = min(minX, x); maxX = max(maxX, x)
                    minY = min(minY, y); maxY = max(maxY, y)
                }
            }
            if changedOnRow >= 2 {
                firstChangedRow = min(firstChangedRow, y)
                lastChangedRow = max(lastChangedRow, y)
            }
        }
        guard channels > 0 else {
            throw PixelDiffError.invalidRegion
        }
        let changedBounds = maxX >= minX
            ? CGRect(x: minX, y: minY, width: maxX - minX + 1, height: maxY - minY + 1)
            : nil
        return Sample(mean: total / Double(channels), distributedChange: lastChangedRow-firstChangedRow > bounds.y.count/3,
                      changedBounds: changedBounds)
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

    enum Detection: Equatable {
        case absent, ambiguous, present(HistoryScrollThumb)
    }

    static func locate(in image: CGImage, region: CaptureBBox) -> Self? {
        guard case let .present(thumb) = detect(in: image, region: region) else { return nil }
        return thumb
    }

    static func detect(in image: CGImage, region: CaptureBBox) -> Detection {
        let stripWidth = 12
        let firstRow = max(0, Int((1 - region.maxY) * Double(image.height)))
        guard image.width > stripWidth, firstRow < image.height,
              let strip = image.cropping(to: CGRect(x: image.width - stripWidth, y: 0,
                                                    width: stripWidth, height: image.height)) else { return .ambiguous }
        guard let pixels = try? SparseRGBMAD.rgbaBytes(strip, width: stripWidth, height: strip.height) else {
            return .ambiguous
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
                guard match == nil else { return .ambiguous }
                match = start..<row
            }
            row += 1
        }
        guard let match else { return .absent }
        return .present(Self(rows: match, windowSize: CGSize(width: image.width, height: image.height)))
    }

    func displacement(from other: Self, direction: HistoryScrollDirection) -> Int? {
        guard windowSize == other.windowSize, abs(rows.count - other.rows.count) <= 1 else { return nil }
        let pixels = rows.lowerBound - other.rows.lowerBound
        return direction == .towardHistory ? pixels : -pixels
    }

    func extendsHistory(from before: Self, allowPinnedEnd: Bool) -> Bool {
        guard windowSize == before.windowSize, rows.lowerBound <= before.rows.lowerBound - 2 else { return false }
        return rows.upperBound < before.rows.upperBound
            || (allowPinnedEnd && rows.upperBound == before.rows.upperBound)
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

    // Test the same native pixels in all observations. A changing media tile is
    // admissible only when it was already changing in place BEFORE the wheel.
    // Stationary landmarks are counted outside that tile, away from avatar/UI rails.
    private static func bodyStayedInPlace(_ images: [CGImage], region: CaptureBBox,
                                          extended: Bool, allowDynamic: Bool,
                                          allowSparseMediaWitness: Bool) throws -> Bool {
        let saved = images[0]
        guard images.allSatisfy({ $0.width == saved.width && $0.height == saved.height }) else { return false }
        let body = CaptureBBox(x: region.x, y: region.y, width: region.width, height: region.height * 0.90)
        let bounds = try body.bitmapRanges(width: saved.width, height: saved.height)
        let w = bounds.x.count, h = bounds.y.count
        let rect = CGRect(x: bounds.x.lowerBound, y: bounds.y.lowerBound, width: w, height: h)
        let rasters: [Data] = try images.map { image in
            guard let crop = image.cropping(to: rect) else { throw PixelDiffError.invalidRegion }
            return try Data(SparseRGBMAD.rgbaBytes(crop, width: w, height: h))
        }
        return rasters[0].withUnsafeBytes { a in
            rasters[1].withUnsafeBytes { b in
                rasters[2].withUnsafeBytes { c in
                    rasters[3].withUnsafeBytes { d in
                        stationaryPixels(a.bindMemory(to: UInt32.self), b.bindMemory(to: UInt32.self),
                                         c.bindMemory(to: UInt32.self), d.bindMemory(to: UInt32.self),
                                         width: w, height: h, extended: extended, allowDynamic: allowDynamic,
                                         allowSparseMediaWitness: allowSparseMediaWitness)
                    }
                }
            }
        }
    }

    // With no physical thumb, an identical second viewport can represent a wheel
    // by one full period. A proper prefix/suffix of at least the minimum provable
    // overlap admits that second interpretation, even when interior rows are unique.
    private static func hasPeriodAlias(_ pixels: UnsafeBufferPointer<UInt32>, width: Int, height: Int) -> Bool {
        let minimumOverlap = 64
        guard height > minimumOverlap, let base = pixels.baseAddress else { return false }
        func sameRow(_ a: Int, _ b: Int) -> Bool {
            memcmp(base+a*width, base+b*width, width*MemoryLayout<UInt32>.stride) == 0
        }
        // Prefix function over native rows. Equal rows are compared byte-for-byte.
        var prefix = [Int](repeating: 0, count: height)
        for y in 1..<height {
            var length = prefix[y-1]
            while length > 0 && !sameRow(y, length) { length = prefix[length-1] }
            if sameRow(y, length) { length += 1 }
            prefix[y] = length
        }
        return prefix[height-1] >= minimumOverlap
    }

    private static func stationaryPixels(_ saved: UnsafeBufferPointer<UInt32>, _ before: UnsafeBufferPointer<UInt32>,
                                         _ after: UnsafeBufferPointer<UInt32>, _ confirm: UnsafeBufferPointer<UInt32>,
                                         width: Int, height: Int, extended: Bool, allowDynamic: Bool,
                                         allowSparseMediaWitness: Bool) -> Bool {
        var left = width, right = -1, top = height, bottom = -1
        // Neighbouring pixels can anti-alias across a boundary. A 2x2 native
        // cell may vary only if it independently varies in BOTH temporal pairs.
        let cellColumns = (width+1)/2
        var temporal = [UInt8](repeating: 0, count: cellColumns*((height+1)/2))
        for y in 0..<height {
            for x in 0..<width {
                let i = y*width + x
                let cell = (y/2)*cellColumns + x/2
                if after[i] != confirm[i] { temporal[cell] |= 2 }
                if saved[i] != before[i] {
                    temporal[cell] |= 1
                    guard allowDynamic else { return false }
                    left = min(left,x); right = max(right,x)
                    top = min(top,y); bottom = max(bottom,y)
                }
            }
        }
        let dynamic = right >= left
        if dynamic && (right-left+1 > width/3 || bottom-top+1 > height/3 ||
                       top == 0 || bottom == height-1) { return false }

        var seen: [Data: Int] = [:]
        var repeated = Set<Data>()
        var activePixels = 0
        var separatorRowSeen = false
        var sparseCells = Set<Int>()
        for y in 0..<height {
            let start = y*width, movingRow = dynamic && (top...bottom).contains(y)
            var differencesOutside = 0, flatSeparator = true
            var firstChanged = width, lastChanged = -1
            var oldColor: UInt32?, newColor: UInt32?
            for x in 0..<width {
                let i = start+x
                if movingRow && temporal[(y/2)*cellColumns + x/2] == 3 {
                    if after[i] != confirm[i] { activePixels += 1 }
                    continue
                }
                if saved[i] == after[i] && saved[i] == confirm[i] { continue }
                // Two phases of the same animation can agree on an isolated cell.
                // Only an expanded range can use this bounded, local exception.
                if allowSparseMediaWitness && extended && movingRow && (left...right).contains(x)
                    && temporal[(y/2)*cellColumns + x/2] == 2 {
                    let column = x/2, row = y/2
                    let cell = row*cellColumns + column
                    if !sparseCells.contains(cell) && sparseCells.count < 2
                        && column > 0 && column + 1 < cellColumns
                        && row > 0 && row + 1 < (height+1)/2 {
                        var witnessed = 0
                        for dy in -1...1 {
                            for dx in -1...1 where temporal[(row+dy)*cellColumns + column+dx] == 3 {
                                witnessed += 1
                            }
                        }
                        if witnessed >= 5 { sparseCells.insert(cell) }
                    }
                    if sparseCells.contains(cell) { continue }
                }
                differencesOutside += 1
                firstChanged = min(firstChanged, x); lastChanged = x
                // A new history range may add/remove one horizontal divider connected
                // to a pane edge. Real glyphs or an occluding widget cannot be masked
                // merely because their colours are close to the background.
                if extended && after[i] == confirm[i] {
                    if let oldColor, let newColor {
                        if oldColor != saved[i] || newColor != after[i] { flatSeparator = false }
                    } else {
                        oldColor = saved[i]; newColor = after[i]
                    }
                } else { flatSeparator = false }
            }
            if differencesOutside > 0 {
                guard !separatorRowSeen, flatSeparator, differencesOutside >= width/2,
                      lastChanged-firstChanged+1 == differencesOutside,
                      firstChanged == 0 || lastChanged == width-1,
                      y > 0, y+1 < height,
                      let oldColor, let newColor else { return false }
                // Both adjoining rows must be untouched, uniform canvas across
                // the entire run. One observed colour must be that canvas colour;
                // this is addition/removal of a line, not one drawn across text.
                let canvas = saved[start-width+firstChanged]
                guard oldColor == canvas || newColor == canvas else { return false }
                for x in firstChanged...lastChanged {
                    for i in [start-width+x, start+width+x] {
                        if saved[i] != canvas || before[i] != canvas ||
                            after[i] != canvas || confirm[i] != canvas { return false }
                    }
                }
                separatorRowSeen = true
                continue
            }
            // Different vertical motifs must remain in place, spread over the
            // viewport. Repeated rows at separate positions cannot identify it.
            if movingRow { continue }
            let firstX = width/20
            var edges = 0
            for x in (firstX+1)..<width {
                let current = Int(saved[start+x].littleEndian & 255)
                let previous = Int(saved[start+x-1].littleEndian & 255)
                if abs(current-previous) >= 24 { edges += 1; if edges >= 2 { break } }
            }
            if edges < 2 { continue }
            let key = Data(bytes: saved.baseAddress! + start + firstX, count:(width-firstX)*4)
            if let previous = seen[key], y-previous > 4 { repeated.insert(key) }
            else if seen[key] == nil { seen[key] = y }
        }
        if dynamic && activePixels < 16 { return false }
        if !allowDynamic && hasPeriodAlias(saved, width: width, height: height) { return false }
        let bands = Set(seen.compactMap { repeated.contains($0.key) ? nil : 4*$0.value/height })
        return bands.count >= 3
    }

    static func stationaryEndpoint(saved: CGImage, baseline: CGImage, final: CGImage,
                                   confirmed: CGImage, region: CaptureBBox,
                                   allowSparseMediaWitness: Bool = false,
                                   allowPinnedEnd: Bool = false) throws -> StationaryEndpoint? {
        let initial = HistoryScrollThumb.detect(in: baseline, region: region)
        let finalThumb = HistoryScrollThumb.detect(in: final, region: region)
        guard HistoryScrollThumb.detect(in: confirmed, region: region) == finalThumb else { return nil }
        let extended: Bool
        let allowDynamic: Bool
        switch (initial, finalThumb) {
        case let (.present(before), .present(after)):
            guard before.windowSize == after.windowSize,
                  before.rows.upperBound >= baseline.height - 10 else { return nil }
            extended = after.extendsHistory(from: before, allowPinnedEnd: allowPinnedEnd)
            guard extended || after.rows == before.rows else { return nil }
            allowDynamic = true
        case (.absent, .absent):
            // Without an endpoint thumb, accept only a fully unchanged textured body.
            // A changing tile may be discounted only with independent scrollbar evidence.
            extended = false
            allowDynamic = false
        default: return nil
        }
        guard try bodyStayedInPlace([saved, baseline, final, confirmed], region: region, extended: extended,
                                    allowDynamic: allowDynamic, allowSparseMediaWitness: allowSparseMediaWitness)
            else { return nil }
        return extended ? .extendedRange : .sameEnd
    }

    // A small strip of newly exposed text can leave the whole-pane MAD below the
    // full-page threshold. Require the new dark strokes to persist in both samples.
    static func bottomContentAppeared(baseline: CGImage, previous: CGImage, current: CGImage,
                                      region: CaptureBBox) throws -> Bool {
        guard previous.width == baseline.width, current.width == baseline.width,
              previous.height == baseline.height, current.height == baseline.height else { return false }
        let tail = CaptureBBox(x: region.x, y: region.y, width: region.width, height: region.height * 0.10)
        let bounds = try tail.bitmapRanges(width: baseline.width, height: baseline.height)
        let width = bounds.x.count, height = bounds.y.count
        let rect = CGRect(x: bounds.x.lowerBound, y: bounds.y.lowerBound, width: width, height: height)
        let rasters = try [baseline, previous, current].compactMap { image -> [UInt8]? in
            guard let crop = image.cropping(to: rect) else { return nil }
            return try SparseRGBMAD.rgbaBytes(crop, width: width, height: height)
        }
        guard rasters.count == 3 else { return false }
        let old = rasters[0], first = rasters[1], last = rasters[2]
        var added = 0, removed = 0, rows = 0
        var minAddedRow = height, maxAddedRow = -1
        for y in stride(from: 0, to: height, by: 2) {
            var addedOnRow = 0
            for x in stride(from: 0, to: width, by: 2) {
                let i = (y * width + x) * 4
                guard (0..<3).allSatisfy({ abs(Int(first[i+$0]) - Int(last[i+$0])) <= 8 }) else { continue }
                if (0..<3).allSatisfy({ old[i+$0] >= 200 && Int(old[i+$0]) - Int(last[i+$0]) >= 32 }) {
                    addedOnRow += 1
                }
                if (0..<3).allSatisfy({ last[i+$0] >= 200 && Int(last[i+$0]) - Int(old[i+$0]) >= 32 }) {
                    removed += 1
                }
            }
            if addedOnRow >= 2 {
                rows += 1
                minAddedRow = min(minAddedRow, y)
                maxAddedRow = max(maxAddedRow, y)
            }
            added += addedOnRow
        }
        return rows >= 2 && added >= 12 && removed * 4 < added && maxAddedRow - minAddedRow <= max(4, height / 2)
    }

    // A local animated patch is a no-progress observation, not proof of day-end.
    static func localAnimationOnly(baseline: CGImage, previous: CGImage, current: CGImage,
                                   region: CaptureBBox) throws -> Bool {
        guard previous.width == baseline.width, current.width == baseline.width,
              previous.height == baseline.height, current.height == baseline.height,
              hasVerticalDetail(baseline, region: region) else { return false }
        let a = try SparseRGBMAD.sample(baseline, previous, region: region)
        let b = try SparseRGBMAD.sample(baseline, current, region: region)
        let motion = try SparseRGBMAD.sample(previous, current, region: region)
        guard let motionBounds = motion.changedBounds else { return false }
        let changes = [a.changedBounds, b.changedBounds].compactMap { $0 }.reduce(motionBounds) { $0.union($1) }
        return changes.width <= Double(baseline.width) * region.width / 3
            && changes.height <= Double(baseline.height) * region.height / 3
    }

    static func waitForStableChange(
        baseline: CGImage,
        region: CaptureBBox,
        direction: HistoryScrollDirection = .towardHistory,
        hasTextAnchor: Bool = true,
        imageOnly: Bool = false,
        oneLine: Bool = false,
        capture: @escaping () async throws -> CGImage
    ) async throws -> ScrollStabilityResult {
        let baselineThumb = HistoryScrollThumb.locate(in: baseline, region: region)
        var previousThumb = baselineThumb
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
            let baselineSample = try SparseRGBMAD.sample(
                baseline,
                current,
                region: region
            )
            let baselineMAD = baselineSample.mean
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
            let currentThumb = HistoryScrollThumb.locate(in: current, region: region)
            if everChanged && baselineMAD >= changedThreshold && stableNow && (!imageOnly || baselineSample.distributedChange) {
                return .changedAndStable(
                    current,
                    baselineMAD: baselineMAD,
                    adjacentMAD: adjacentMAD
                )
            }
            if oneLine, checkpoint >= 500, let baselineThumb,
               baselineThumb.rows.upperBound >= baseline.height - 10,
               let currentThumb, currentThumb == previousThumb {
                if currentThumb.extendsHistory(from: baselineThumb, allowPinnedEnd: true)
                    && (stableNow || !baselineSample.distributedChange && adjacentSameViewport) {
                    print("HISTORY_EXTENSION_CAPTURED")
                    return .changedAndStable(current, baselineMAD: baselineMAD, adjacentMAD: adjacentMAD)
                }
            }
            if oneLine, checkpoint >= 500, baselineSameViewport, currentThumb == previousThumb, currentThumb == baselineThumb,
               try bottomContentAppeared(baseline: baseline, previous: previous, current: current, region: region) {
                print("BOTTOM_CONTENT_CAPTURED")
                return .changedAndStable(current, baselineMAD: baselineMAD, adjacentMAD: adjacentMAD)
            }
            if let baselineThumb, let thumb = currentThumb {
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
                if hasTextAnchor && !imageOnly { return .noChange(maxBaselineMAD: maxBaselineMAD) }
                if imageOnly && !oneLine && adjacentMAD <= quietThreshold {
                    // Native images, independent confirmation and scrollbar checks are
                    // performed together by the saved-frame path, including quiet hints.
                    let thumb = HistoryScrollThumb.detect(in: current, region: region)
                    let atEnd = baselineThumb.map { $0.rows.upperBound >= current.height - 10 && thumb == .present($0) } ?? false
                    if atEnd ||
                        (thumb == .absent && baselineThumb == nil && hasVerticalDetail(current, region: region)) {
                        return .uncertain(current, previousSample: previous,
                                          lastBaselineMAD: baselineMAD, lastAdjacentMAD: adjacentMAD)
                    }
                }
            }
            if checkpoint == checkpointsMilliseconds.last { lastPairStart = previous }
            previous = current
            previousThumb = currentThumb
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
