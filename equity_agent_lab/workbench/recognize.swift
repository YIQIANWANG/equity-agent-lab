import Foundation
import Vision
import ImageIO
let bytes = FileHandle.standardInput.readDataToEndOfFile()
guard let image = CGImageSourceCreateWithData(bytes as CFData, nil),
      CGImageSourceGetCount(image) == 1,
      let stats = CGImageSourceCopyPropertiesAtIndex(image, 0, nil) as? [CFString: Any],
      let w = stats[kCGImagePropertyPixelWidth] as? Int, let h = stats[kCGImagePropertyPixelHeight] as? Int,
      w > 0, h > 0, w <= 10000, h <= 10000, w * h <= 20000000 else { exit(1) }
let request = VNRecognizeTextRequest()
request.recognitionLevel = .accurate
request.recognitionLanguages = ["zh-Hans", "en-US"]
let handler = VNImageRequestHandler(data: bytes, options: [:])
do {
    try handler.perform([request])
    let rows = request.results?.compactMap { $0.topCandidates(1).first?.string } ?? []
    print(rows.joined(separator: "\n").prefix(16001))
} catch { exit(1) }
