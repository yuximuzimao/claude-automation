import Foundation
import Vision

struct TextLine: Encodable {
    let text: String
    let confidence: Float
    let x: Double
    let y: Double
}

do {
    guard CommandLine.arguments.count == 2 else {
        throw CocoaError(.fileReadInvalidFileName)
    }
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.recognitionLanguages = ["zh-Hans", "en-US"]
    request.usesLanguageCorrection = false
    let handler = VNImageRequestHandler(url: URL(fileURLWithPath: CommandLine.arguments[1]))
    try handler.perform([request])
    let lines = (request.results ?? []).compactMap { observation -> TextLine? in
        guard let line = observation.topCandidates(1).first else { return nil }
        let box = observation.boundingBox
        return TextLine(text: line.string, confidence: line.confidence,
                        x: box.midX, y: 1 - box.midY)
    }
    print(String(decoding: try JSONEncoder().encode(lines), as: UTF8.self))
} catch {
    FileHandle.standardError.write(Data("\(error)\n".utf8))
    exit(2)
}
