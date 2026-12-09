import Foundation
import Vision

let arguments = CommandLine.arguments
guard arguments.count == 3 else { exit(2) }
let screenshot = URL(fileURLWithPath: arguments[1])
let request = VNRecognizeTextRequest()
request.recognitionLevel = .accurate
try VNImageRequestHandler(url: screenshot).perform([request])
let text = (request.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: " ")
exit(text.localizedCaseInsensitiveContains(arguments[2]) ? 0 : 1)
