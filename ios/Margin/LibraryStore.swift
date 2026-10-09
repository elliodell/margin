import Foundation
import Combine

struct ClientState: Codable {
    var positions: [String: ReadingPosition] = [:]
    var annotations: [String: [Highlight]] = [:]
    var pending: [PendingHighlight] = []
}

@MainActor final class LibraryStore: ObservableObject {
    @Published var books: [BookSummary] = []
    @Published var current: Book?
    @Published var readerPresented = false
    @Published var message: String?
    @Published var connected = false
    @Published var busy = false
    @Published private(set) var state: ClientState
    @Published private(set) var syncing = false
    let api: MarginAPI
    let disk: LibraryDisk
    let downloads: Downloads
    let player = NarrationPlayer()
    private var opening = UUID()
    private var lastSync = Date.distantPast
    private var timingCache: [String: Timing] = [:]
    private var refreshing = false
    private var uploadedPositions: [String: Double] = [:]

    init(server: URL) throws {
        api = MarginAPI(base: server); disk = try LibraryDisk(server: server)
        state = disk.read("client-state.json") ?? ClientState()
        books = disk.read("library.json") ?? []
        downloads = Downloads(disk: disk)
        player.store = self
        downloads.onChange = { [weak self] in self?.objectWillChange.send() }
    }
    var sortedBooks: [BookSummary] {
        books.sorted { (state.positions[$0.id]?.lastPlayed ?? 0) > (state.positions[$1.id]?.lastPlayed ?? 0) }
    }
    func perform(_ action: @escaping () async throws -> Void) {
        Task { do { try await action() } catch is CancellationError {} catch { message = error.localizedDescription } }
    }
    private func commit(_ value: ClientState) throws {
        try disk.write(value, "client-state.json"); state = value
    }
    func refresh() async {
        guard !refreshing else { return }; refreshing = true; defer { refreshing = false }
        do {
            let fresh: [BookSummary] = try await api.get("api/books")
            // Keep downloaded or unsynced books accessible if removed on the Mac.
            let retained = books.filter { old in !fresh.contains(where: { $0.id == old.id }) && (downloads.status(old.id) != nil || state.pending.contains(where: { $0.bookID == old.id })) }
            books = fresh + retained; try disk.write(books, "library.json"); connected = true
            let positions: [String: ReadingPosition] = try await api.get("api/reading-state")
            var next = state
            for (id, remote) in positions where remote.updatedAt > (next.positions[id]?.updatedAt ?? 0) && current?.id != id { next.positions[id] = remote }
            try commit(next)
            await sync()
            if readerPresented, let current, !current.ready, let summary = fresh.first(where: { $0.id == current.id }), summary.ready { try await open(current.id, autoplay: false) }
        } catch { connected = false; if books.isEmpty { message = "Couldn’t reach your Mac. Make sure it is awake and Tailscale is connected. Pull down to retry." } }
    }
    func open(_ id: String, autoplay: Bool = true) async throws {
        // Returning to the active book only reveals the reader; keep its live queue and position.
        if current?.id == id, current?.ready == true, player.book?.id == id {
            opening = UUID(); busy = false; readerPresented = true; return
        }
        player.pause(); let request = UUID(); opening = request; busy = true
        defer { if opening == request { busy = false } }
        var result: Book
        if !connected, let cached: Book = disk.read("\(id)/book.json"), cached.ready {
            result = cached
        } else { do {
            result = try await api.get("api/books/\(id)")
            try disk.write(result, "\(id)/book.json"); connected = true
            var next = state; next.annotations[id] = result.highlights; try commit(next)
            // A direct open also checks for progress saved by the website.
            if let remote: [String: ReadingPosition] = try? await api.get("api/reading-state"), let position = remote[id], position.updatedAt > (state.positions[id]?.updatedAt ?? 0) {
                next = state; next.positions[id] = position; try commit(next)
            }
        } catch {
            guard let cached: Book = disk.read("\(id)/book.json") else { throw error }
            result = cached; connected = false
        } }
        guard opening == request else { return }
        result.highlights = visibleHighlights(result)
        current = result; readerPresented = true
        if result.ready {
            let position = state.positions[id] ?? .beginning
            player.setBook(result)
            if position.updatedAt > UserDefaults.standard.double(forKey: "playbackSpeedUpdatedAt") { player.changeSpeed(position.speed, updatedAt: position.updatedAt) }
            try await player.load(chapter: min(position.chapter, result.chapters.count - 1), at: position.time, autoplay: autoplay)
        } else { player.clearBook() }
    }
    func closeBook() {
        opening = UUID(); player.savePosition(); readerPresented = false; busy = false
        if current?.ready != true { current = nil }
        perform { await self.refresh() }
    }
    func timing(_ book: Book, _ chapter: Int) async throws -> Timing {
        let key = "\(book.id)/\(chapter).timing.json"
        if let cached = timingCache[key] { return cached }
        let value: Timing
        if let saved: Timing = disk.read(key) { value = saved }
        else { value = try await api.get("api/books/\(book.id)/audio/\(chapter)/\(book.narrator)/timing"); try disk.write(value, key) }
        if timingCache.count >= 3 { timingCache.removeAll(keepingCapacity: true) }
        timingCache[key] = value
        return value
    }
    func audioURL(_ book: Book, _ chapter: Int) -> URL {
        disk.hasAudio(book.id, chapter) ? disk.audio(book.id, chapter) : api.url("api/books/\(book.id)/audio/\(chapter)/\(book.narrator)/file")
    }
    func record(_ position: ReadingPosition, bookID: String, syncNow: Bool = false) {
        var next = state; next.positions[bookID] = position
        do { try commit(next) } catch { message = "Couldn’t save your listening position: \(error.localizedDescription)" }
        if syncNow || Date().timeIntervalSince(lastSync) > 15 { lastSync = Date(); Task { await sync() } }
    }
    func capture() {
        guard let current, let timing = player.timing, current.chapters.indices.contains(player.chapter),
              let range = timing.capture(at: player.time, text: current.chapters[player.chapter].text) else { return }
        addHighlight(chapter: player.chapter, range: range)
    }
    func addHighlight(chapter: Int, range: Range<Int>) {
        guard let book = current, book.chapters.indices.contains(chapter), !range.isEmpty,
              range.lowerBound >= 0, range.upperBound <= book.chapters[chapter].text.unicodeScalars.count else { return }
        let pending = PendingHighlight(id: UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased(), bookID: book.id, chapter: chapter, charStart: range.lowerBound, charEnd: range.upperBound, note: "", created: ISO8601DateFormatter().string(from: Date()))
        var next = state; next.pending.append(pending)
        do {
            try commit(next); repaintHighlights(); message = "Highlight saved"
            Task { await sync() }
        } catch { message = "Couldn’t save highlight: \(error.localizedDescription)" }
    }
    func visibleHighlights(_ book: Book) -> [Highlight] {
        var result = state.annotations[book.id] ?? book.highlights
        for draft in state.pending where draft.bookID == book.id && book.chapters.indices.contains(draft.chapter) {
            let text = book.chapters[draft.chapter].text, offsets = TextOffsets(text)
            let span = timingCache["\(book.id)/\(draft.chapter).timing.json"]?.span(draft.charStart, draft.charEnd)
            result.append(Highlight(id: draft.id, chapter: draft.chapter, voice: book.narrator, charStart: draft.charStart, charEnd: draft.charEnd,
                                    text: offsets.substring(text, draft.charStart..<draft.charEnd), note: draft.note, created: draft.created, start: span?.0, end: span?.1, pending: true))
        }
        // Paint the union immediately, including overlapping offline captures.
        return coalescedHighlights(result, chapters: book.chapters)
    }
    func repaintHighlights() { if var book = current { book.highlights = visibleHighlights(book); current = book } }
    func sync() async {
        guard !syncing else { return }; syncing = true; defer { syncing = false }
        do {
            for (id, position) in state.positions where position.updatedAt > (uploadedPositions[id] ?? 0) {
                let encoded = try JSONEncoder().encode(position)
                let body = try JSONSerialization.jsonObject(with: encoded) as! [String: Any]
                // Position changes can occur while the request is in flight. Keep the latest local value.
                let data: Data
                do { data = try await api.data("api/books/\(id)/reading-state", method: "PUT", body: body) }
                catch let error as APIError where error.status == 404 { uploadedPositions[id] = position.updatedAt; continue }
                let remote = try JSONDecoder().decode(ReadingPosition.self, from: data)
                uploadedPositions[id] = position.updatedAt
                if current?.id != id && remote.updatedAt > (state.positions[id]?.updatedAt ?? 0) {
                    var next = state; next.positions[id] = remote; try commit(next)
                }
            }
            for pending in state.pending {
                let data: Data
                do { data = try await api.data("api/books/\(pending.bookID)/highlights/sync", method: "POST", body: pending.payload) }
                catch let error as APIError where error.status == 404 {
                    message = "A book was removed from the Mac. Its unsynced highlights are still on this phone and can be exported."
                    continue
                }
                let response = try JSONDecoder().decode(Annotations.self, from: data)
                var next = state; next.pending.removeAll { $0.id == pending.id }; next.annotations[pending.bookID] = response.highlights
                try commit(next); repaintHighlights()
            }
            if let book = current, book.ready {
                let annotations: Annotations = try await api.get("api/books/\(book.id)/highlights")
                var next = state; next.annotations[book.id] = annotations.highlights; try commit(next); repaintHighlights()
            }
            connected = true
        } catch {
            connected = false
            if let apiError = error as? APIError, apiError.status == 404, !state.pending.isEmpty {
                message = "A book was removed from the Mac. Its unsynced highlights are still on this phone and can be exported."
            }
        }
    }
    func updateHighlight(_ highlight: Highlight, note: String, firstWord: Int? = nil, lastWord: Int? = nil) async throws {
        guard let book = current else { return }
        if highlight.pending == true {
            guard !syncing else { throw APIError(status: 0, message: "This highlight is syncing. Please try again in a moment.") }
            var next = state
            if let index = next.pending.firstIndex(where: { $0.id == highlight.id }) { next.pending[index].note = note }
            try commit(next); repaintHighlights(); Task { await sync() }; return
        }
        var body: [String: Any] = ["note": note]
        if let firstWord, let lastWord { body["start_word"] = firstWord; body["end_word"] = lastWord }
        _ = try await api.data("api/books/\(book.id)/highlights/\(highlight.id)", method: "PATCH", body: body)
        let response: Annotations = try await api.get("api/books/\(book.id)/highlights")
        var next = state; next.annotations[book.id] = response.highlights; try commit(next); repaintHighlights()
    }
    func deleteHighlight(_ highlight: Highlight) async throws {
        guard let book = current else { return }
        if highlight.pending == true {
            guard !syncing else { throw APIError(status: 0, message: "This highlight is syncing. Please try again in a moment.") }
            var next = state; next.pending.removeAll { $0.id == highlight.id }; try commit(next)
        } else {
            _ = try await api.data("api/books/\(book.id)/highlights/\(highlight.id)", method: "DELETE")
            var next = state; next.annotations[book.id]?.removeAll { $0.id == highlight.id }; try commit(next)
        }
        repaintHighlights()
    }
    func download(_ id: String) async throws {
        let book: Book = try await api.get("api/books/\(id)")
        try downloads.start(book, api: api)
        message = "Downloading book. Completed sections are kept if the connection is interrupted."
    }
    func archive(_ book: BookSummary) async throws {
        _ = try await api.data("api/books/\(book.id)", method: "PATCH", body: ["archived": !(book.archived ?? false)])
        await refresh()
    }
    func deleteBook(_ book: BookSummary) async throws {
        _ = try await api.data("api/books/\(book.id)", method: "DELETE")
        if current?.id == book.id {
            opening = UUID(); player.clearBook(); current = nil; readerPresented = false; busy = false
        }
        downloads.remove(book.id)
        var next = state; next.positions[book.id] = nil; next.annotations[book.id] = nil; next.pending.removeAll { $0.bookID == book.id }; try commit(next)
        try? FileManager.default.removeItem(at: disk.url(book.id)); books.removeAll { $0.id == book.id }; try disk.write(books, "library.json")
    }
    func export(_ kind: String) throws -> URL {
        guard let book = current else { throw APIError(status: 0, message: "Open a book first.") }
        let highlights = visibleHighlights(book)
        let content: String
        if kind == "csv" {
            func row(_ values: [String]) -> String { values.map { "\"" + $0.replacingOccurrences(of: "\"", with: "\"\"") + "\"" }.joined(separator: ",") }
            content = "\u{feff}" + ([row(["Highlight", "Title", "Author", "Note", "Location", "Date"])] + highlights.map {
                row([$0.text, book.title, book.author, $0.note, "\(book.chapters[$0.chapter].title) · \($0.charStart)", $0.created])
            }).joined(separator: "\r\n")
        } else {
            content = "# \(book.title) — Highlights\n\n\(book.author)\n\n" + highlights.map { "> " + $0.text.replacingOccurrences(of: "\n", with: "\n> ") + "\n\n" + $0.note }.joined(separator: "\n\n")
        }
        let result = FileManager.default.temporaryDirectory.appendingPathComponent(kind == "csv" ? "readwise-highlights.csv" : "reader-highlights.md")
        try Data(content.utf8).write(to: result, options: .atomic); return result
    }
}
