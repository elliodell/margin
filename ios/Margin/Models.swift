import Foundation

struct AudioProgress: Codable, Equatable {
    var percent: Double
    var state: String
    var voice: String
}
struct Publication: Codable, Equatable {
    var state: String
    var percent: Double?
    var bytes: Int64?
}
struct BookSummary: Codable, Identifiable, Equatable {
    var id: String
    var title: String
    var author: String
    var archived: Bool?
    var audioProgress: AudioProgress?
    var publication: Publication?
    var ready: Bool { publication?.state == "ready" }
    var preparation: String {
        switch publication?.state {
        case "ready": return "Ready to listen"
        case "packaging": return "Assembling book · \(Int(publication?.percent ?? 0))%"
        case "retrying": return "Assembly interrupted · retrying automatically"
        default: return "Preparing audio · \(Int(audioProgress?.percent ?? 0))%"
        }
    }
}
struct Chapter: Codable, Equatable {
    var title: String
    var text: String
    var duration: Double? = nil
}
struct Book: Codable, Identifiable {
    var id: String
    var title: String
    var author: String
    var voice: String?
    var chapters: [Chapter]
    var highlights: [Highlight]
    var publication: Publication?
    var archived: Bool?
    var importedParts: [ImportedPart]? = nil
    var importMessage: String {
        if let parts = importedParts, parts.count > 1 {
            return "Imported as \(parts.count) parts. Your Mac is preparing their narration."
        }
        return "Book imported. Your Mac is preparing its narration."
    }
    var narrator: String { voice ?? "am_michael" }
    var ready: Bool { publication?.state == "ready" && !chapters.isEmpty }
}
struct ImportedPart: Codable {
    var id: String
    var title: String
}
struct Highlight: Codable, Identifiable, Equatable {
    var id: String
    var chapter: Int
    var voice: String
    var charStart: Int
    var charEnd: Int
    var text: String
    var note: String
    var created: String
    var start: Double?
    var end: Double?
    var pending: Bool?
    var localMerged: Bool?
}

func coalescedHighlights(_ values: [Highlight], chapters: [Chapter]) -> [Highlight] {
    var result: [Highlight] = []
    var notes: [String] = []
    for value in values.sorted(by: { ($0.chapter, $0.charStart) < ($1.chapter, $1.charStart) }) {
        guard var previous = result.last, previous.chapter == value.chapter, value.charStart < previous.charEnd,
              chapters.indices.contains(value.chapter) else { result.append(value); notes = value.note.isEmpty ? [] : [value.note]; continue }
        previous.charEnd = max(previous.charEnd, value.charEnd)
        let text = chapters[value.chapter].text
        previous.text = TextOffsets(text).substring(text, previous.charStart..<previous.charEnd)
        if !value.note.isEmpty && !notes.contains(value.note) { notes.append(value.note) }
        previous.note = notes.joined(separator: "\n\n")
        if let start = value.start { previous.start = min(previous.start ?? start, start) }
        if let end = value.end { previous.end = max(previous.end ?? end, end) }
        previous.pending = previous.pending == true || value.pending == true
        previous.localMerged = previous.pending
        result[result.count - 1] = previous
    }
    return result
}
struct Annotations: Codable { var highlights: [Highlight] }
struct Word: Codable, Equatable {
    var text: String?
    var charStart: Int
    var charEnd: Int
    var start: Double
    var end: Double
}
struct Timing: Codable {
    var duration: Double
    var words: [Word]
    func index(at seconds: Double) -> Int? {
        var lo = 0, hi = words.count
        while lo < hi {
            let mid = (lo + hi) / 2
            if words[mid].start <= seconds { lo = mid + 1 } else { hi = mid }
        }
        return lo > 0 ? lo - 1 : nil
    }
    func span(_ first: Int, _ last: Int) -> (Double?, Double?) {
        let matching = words.filter { $0.charEnd > first && $0.charStart < last }
        return (matching.first?.start, matching.last?.end)
    }
    func capture(at seconds: Double, text: String) -> Range<Int>? {
        let selected = words.filter { $0.end > max(0, seconds - 15) && $0.start < min(duration, seconds + 15) }
        guard let first = selected.first, let last = selected.last else { return nil }
        let scalars = Array(text.unicodeScalars)
        var start = min(first.charStart, scalars.count), end = min(last.charEnd, scalars.count)
        while start > 0 {
            if start >= 2 && scalars[start - 1] == "\n" && scalars[start - 2] == "\n" { break }
            start -= 1
        }
        while end < scalars.count {
            if end + 1 < scalars.count && scalars[end] == "\n" && scalars[end + 1] == "\n" { break }
            end += 1
        }
        return start..<end
    }
}
struct ReadingPosition: Codable, Equatable {
    var chapter: Int
    var time: Double
    var voice: String
    var percent: Double
    var lastPlayed: Double
    var updatedAt: Double
    var speed: Double
    static let beginning = Self(chapter: 0, time: 0, voice: "am_michael", percent: 0, lastPlayed: 0, updatedAt: 0, speed: 1)
}
struct PendingHighlight: Codable, Identifiable {
    var id: String
    var bookID: String
    var chapter: Int
    var charStart: Int
    var charEnd: Int
    var note: String
    var created: String
    var payload: [String: Any] {
        ["operation_id": id, "chapter": chapter, "char_start": charStart, "char_end": charEnd, "note": note]
    }
}

/// API offsets count Unicode scalars (Python codepoints), while UITextView uses UTF-16.
/// Cache this mapping once per section; never count through a whole book per audio tick.
struct TextOffsets {
    let utf16: [Int]
    init(_ text: String) {
        var map = [0], offset = 0
        map.reserveCapacity(text.unicodeScalars.count + 1)
        for scalar in text.unicodeScalars { offset += scalar.value > 0xffff ? 2 : 1; map.append(offset) }
        utf16 = map
    }
    var count: Int { utf16.count - 1 }
    func range(_ start: Int, _ end: Int) -> NSRange {
        let a = min(max(0, start), count), b = min(max(start, end), count)
        return NSRange(location: utf16[a], length: utf16[b] - utf16[a])
    }
    func scalar(at offset: Int) -> Int {
        var lo = 0, hi = utf16.count
        while lo < hi { let mid = (lo + hi) / 2; if utf16[mid] <= offset { lo = mid + 1 } else { hi = mid } }
        return max(0, lo - 1)
    }
    func substring(_ text: String, _ range: Range<Int>) -> String { (text as NSString).substring(with: self.range(range.lowerBound, range.upperBound)) }
}
func milliseconds() -> Double { Date().timeIntervalSince1970 * 1000 }
let playbackSpeedRange = 0.5...3.0
/// The speed dial moves in tenths of the normal rate within the player's range.
func normalizedPlaybackSpeed(_ value: Double) -> Double {
    guard value.isFinite else { return 1 }
    return (min(playbackSpeedRange.upperBound, max(playbackSpeedRange.lowerBound, value)) * 10).rounded() / 10
}
func remainingListeningTime(duration: Double, time: Double, speed: Double) -> Double {
    guard duration.isFinite, time.isFinite else { return 0 }
    let rate = speed.isFinite && speed > 0 ? speed : 1
    return max(0, duration - max(0, time)) / rate
}
func clockText(_ seconds: Double) -> String {
    let value = max(0, Int(seconds.isFinite ? seconds : 0))
    if value >= 3600 { return "\(value / 3600):\(String(format: "%02d", value / 60 % 60)):\(String(format: "%02d", value % 60))" }
    return "\(value / 60):\(String(format: "%02d", value % 60))"
}
