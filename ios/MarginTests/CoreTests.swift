import XCTest
@testable import MarginCore
final class CoreTests: XCTestCase {
    func testSplitImportResponseRemainsCompatibleWithSingleBookImports() throws {
        let base = #"{"id":"one","title":"Book","author":"Writer","chapters":[],"highlights":[]}"#
        let single = try JSONDecoder().decode(Book.self, from: Data(base.utf8))
        XCTAssertNil(single.importedParts)
        XCTAssertTrue(single.importMessage.hasPrefix("Book imported."))
        let split = String(base.dropLast()) + #", "importedParts":[{"id":"one","title":"Part 1"},{"id":"two","title":"Part 2"}]}"#
        let multiple = try JSONDecoder().decode(Book.self, from: Data(split.utf8))
        XCTAssertEqual(multiple.importedParts?.count, 2)
        XCTAssertTrue(multiple.importMessage.hasPrefix("Imported as 2 parts."))
    }
    func testLargeImportUsesACompleteMultipartFile() throws {
        let source = FileManager.default.temporaryDirectory.appendingPathComponent("\(UUID()).epub")
        defer { try? FileManager.default.removeItem(at: source) }
        FileManager.default.createFile(atPath: source.path, contents: Data("PK".utf8))
        let input = try FileHandle(forWritingTo: source)
        try input.truncate(atOffset: 50_000_001)
        try input.seek(toOffset: 50_000_000)
        try input.write(contentsOf: Data([42]))
        try input.close()
        let upload = try MarginAPI.prepareImport(source, boundary: "test-boundary")
        defer { try? FileManager.default.removeItem(at: upload) }
        let body = try FileHandle(forReadingFrom: upload)
        defer { try? body.close() }
        let header = "--test-boundary\r\nContent-Disposition: form-data; name=\"file\"; filename=\"book.epub\"\r\nContent-Type: application/octet-stream\r\n\r\n"
        XCTAssertEqual(try body.read(upToCount: header.utf8.count), Data(header.utf8))
        XCTAssertEqual(try body.read(upToCount: 2), Data("PK".utf8))
        try body.seek(toOffset: UInt64(header.utf8.count + 50_000_000))
        XCTAssertEqual(try body.readToEnd(), Data([42]) + Data("\r\n--test-boundary--\r\n".utf8))
    }
    func testImportLimitsRejectOversizeEPUBAndPDFBeforeCopying() throws {
        for (ext, size) in [("epub", UInt64(500_000_001)), ("pdf", UInt64(50_000_001))] {
            let source = FileManager.default.temporaryDirectory.appendingPathComponent("\(UUID()).\(ext)")
            defer { try? FileManager.default.removeItem(at: source) }
            FileManager.default.createFile(atPath: source.path, contents: nil)
            let file = try FileHandle(forWritingTo: source)
            try file.truncate(atOffset: size); try file.close()
            XCTAssertThrowsError(try MarginAPI.prepareImport(source, boundary: "test")) { error in
                XCTAssertEqual((error as? APIError)?.status, 413)
            }
        }
    }
    func testPlaybackSpeedSnapsToTenthsInsideThePlayerRange() {
        XCTAssertEqual(normalizedPlaybackSpeed(1.25), 1.3)
        XCTAssertEqual(normalizedPlaybackSpeed(1.7000000001), 1.7)
        XCTAssertEqual(normalizedPlaybackSpeed(0.2), 0.5)
        XCTAssertEqual(normalizedPlaybackSpeed(9), 3)
        XCTAssertEqual(normalizedPlaybackSpeed(.nan), 1)
        XCTAssertEqual(normalizedPlaybackSpeed(-.infinity), 1)
    }
    func testRemainingListeningTimeTracksSpeedSeekingAndTheEnd() {
        XCTAssertEqual(remainingListeningTime(duration: 600, time: 120, speed: 1), 480)
        XCTAssertEqual(remainingListeningTime(duration: 600, time: 120, speed: 1.5), 320)
        XCTAssertEqual(remainingListeningTime(duration: 600, time: 120, speed: 2), 240)
        XCTAssertEqual(remainingListeningTime(duration: 600, time: 660, speed: 2), 0)
        XCTAssertEqual(remainingListeningTime(duration: 600, time: -10, speed: 0), 600)
        XCTAssertEqual(clockText(3661), "1:01:01")
    }
    func testChapterDurationDecodesFromNewAndPreviouslyCachedBooks() throws {
        let old = try JSONDecoder().decode(Chapter.self, from: Data(#"{"title":"One","text":"Reading"}"#.utf8))
        XCTAssertNil(old.duration)
        let new = try JSONDecoder().decode(Chapter.self, from: Data(#"{"title":"One","text":"Reading","duration":123.5}"#.utf8))
        XCTAssertEqual(new.duration, 123.5)
    }
    func testOverlappingOfflineHighlightsKeepTextAndNotesAndSeparateSections() {
        let chapters = [Chapter(title: "One", text: "A😀 BC DE FG"), Chapter(title: "Two", text: "second")]
        func item(_ id: String, _ chapter: Int, _ range: Range<Int>, _ note: String, _ pending: Bool) -> Highlight {
            Highlight(id: id, chapter: chapter, voice: "am_michael", charStart: range.lowerBound, charEnd: range.upperBound, text: "", note: note, created: "2026-09-21", pending: pending)
        }
        let merged = coalescedHighlights([item("a", 0, 0..<5, "First", false), item("b", 0, 3..<8, "Second", true), item("c", 0, 7..<10, "Second", true), item("d", 1, 0..<5, "", true)], chapters: chapters)
        XCTAssertEqual(merged.count, 2)
        XCTAssertEqual(merged[0].text, "A😀 BC DE F")
        XCTAssertEqual(merged[0].note, "First\n\nSecond")
        XCTAssertEqual(merged[0].pending, true)
        XCTAssertEqual(merged[0].localMerged, true)
    }
    func testScalarOffsetsMatchServerEvenInsideEmojiAndCombiningSequences() {
        let text = "A😀e\u{301}B", map = TextOffsets(text)
        XCTAssertEqual(map.count, 5)
        XCTAssertEqual(map.range(1, 2), NSRange(location: 1, length: 2))
        XCTAssertEqual(map.substring(text, 1..<4), "😀e\u{301}")
        XCTAssertEqual(map.scalar(at: 3), 2)
        XCTAssertEqual(map.scalar(at: 6), 5)
    }
    func testWordLookupAndCaptureExpandWholeParagraphs() {
        let text = "First paragraph.\n\nSecond paragraph!\n\nThird paragraph?"
        let matches = try! NSRegularExpression(pattern: "\\S+").matches(in: text, range: NSRange(location: 0, length: text.utf16.count))
        let map = TextOffsets(text)
        let words = matches.enumerated().map { i,m in Word(charStart: map.scalar(at: m.range.location), charEnd: map.scalar(at: NSMaxRange(m.range)), start: Double(i*20), end: Double((i+1)*20)) }
        let timing = Timing(duration: 120, words: words)
        XCTAssertNil(timing.index(at: -1))
        XCTAssertEqual(timing.index(at: 40), 2)
        XCTAssertEqual(timing.index(at: 999), 5)
        XCTAssertEqual(map.substring(text, timing.capture(at: 60, text: text)!), "Second paragraph!")
        XCTAssertEqual(map.substring(text, timing.capture(at: 40, text: text)!), "First paragraph.\n\nSecond paragraph!")
        XCTAssertEqual(map.substring(text, timing.capture(at: 120, text: text)!), "Third paragraph?")
    }
    func testPartialSelectionKeepsWholeSpokenWords() {
        let timing = Timing(duration: 3, words: [Word(charStart: 0, charEnd: 5, start: 0, end: 1), Word(charStart: 6, charEnd: 10, start: 2, end: 3)])
        XCTAssertEqual(timing.span(2, 8).0, 0)
        XCTAssertEqual(timing.span(2, 8).1, 3)
        XCTAssertNil(timing.span(5, 6).0)
    }
    func testPositionsAndOfflineOperationsRoundTripWithoutChangingIdentity() throws {
        let pending = PendingHighlight(id: String(repeating: "a", count: 32), bookID: "book", chapter: 3, charStart: 1, charEnd: 8, note: "Personal thought", created: "2026-09-21")
        let restored = try JSONDecoder().decode(PendingHighlight.self, from: JSONEncoder().encode(pending))
        XCTAssertEqual(restored.payload["operation_id"] as? String, pending.id)
        XCTAssertEqual(restored.payload["char_start"] as? Int, 1)
        let position = ReadingPosition(chapter: 3, time: 42.5, voice: "am_michael", percent: 9, lastPlayed: 1000, updatedAt: 1001, speed: 1.5)
        XCTAssertEqual(try JSONDecoder().decode(ReadingPosition.self, from: JSONEncoder().encode(position)), position)
    }
}
