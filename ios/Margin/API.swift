import Foundation

struct APIError: LocalizedError {
    var status: Int
    var message: String
    var errorDescription: String? { message }
}
struct MarginAPI {
    let base: URL
    static func validatedURL(_ text: String) throws -> URL {
        guard let url = URL(string: text.trimmingCharacters(in: .whitespacesAndNewlines)),
              let host = url.host, url.user == nil, url.password == nil,
              url.query == nil, url.fragment == nil,
              url.path.isEmpty || url.path == "/",
              url.scheme == "https" || (url.scheme == "http" && ["127.0.0.1", "localhost"].contains(host)) else {
            throw APIError(status: 0, message: "Enter your Mac’s private HTTPS address, such as https://margin.your-tailnet.ts.net.")
        }
        return url
    }
    func url(_ path: String) -> URL { base.appendingPathComponent(path) }
    func data(_ path: String, method: String = "GET", body: [String: Any]? = nil) async throws -> Data {
        var request = URLRequest(url: url(path)); request.httpMethod = method; request.timeoutInterval = 20
        request.cachePolicy = .reloadIgnoringLocalCacheData
        if let body { request.httpBody = try JSONSerialization.data(withJSONObject: body); request.setValue("application/json", forHTTPHeaderField: "Content-Type") }
        let (data, response) = try await URLSession.shared.data(for: request)
        try Self.validate(response, data)
        return data
    }
    func get<T: Decodable>(_ path: String, as: T.Type = T.self) async throws -> T {
        try JSONDecoder().decode(T.self, from: await data(path))
    }
    static func validate(_ response: URLResponse, _ data: Data = Data()) throws {
        guard let response = response as? HTTPURLResponse, (200..<300).contains(response.statusCode) else {
            let status = (response as? HTTPURLResponse)?.statusCode ?? 0
            let detail = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
            throw APIError(status: status, message: detail?["detail"] as? String ?? (status == 403 ? "Connect Tailscale with the account used on your Mac." : "The Mac couldn’t complete this request (\(status))."))
        }
    }
    func importBook(_ url: URL) async throws -> Book {
        let accessing = url.startAccessingSecurityScopedResource(); defer { if accessing { url.stopAccessingSecurityScopedResource() } }
        let boundary = UUID().uuidString
        let body = try await Task.detached(priority: .userInitiated) {
            try Self.prepareImport(url, boundary: boundary)
        }.value
        defer { try? FileManager.default.removeItem(at: body) }
        try Task.checkCancellation()
        var request = URLRequest(url: self.url("api/books")); request.httpMethod = "POST"; request.timeoutInterval = 600
        request.setValue("multipart/form-data; boundary=\(boundary)", forHTTPHeaderField: "Content-Type")
        let (result, response) = try await URLSession.shared.upload(for: request, fromFile: body)
        try Self.validate(response, result)
        return try JSONDecoder().decode(Book.self, from: result)
    }
    static func prepareImport(_ url: URL, boundary: String) throws -> URL {
        let ext = url.pathExtension.lowercased()
        guard ["epub", "pdf"].contains(ext) else { throw APIError(status: 400, message: "Choose an EPUB or PDF.") }
        let limit = ext == "epub" ? 500_000_000 : 50_000_000
        let source = try FileHandle(forReadingFrom: url)
        defer { try? source.close() }
        let size = try source.seekToEnd()
        guard size > 0 else { throw APIError(status: 400, message: "This file is empty. Wait for the download to finish, then try again.") }
        let tooLarge = APIError(status: 413, message: "Choose \(ext == "pdf" ? "a PDF" : "an EPUB") of \(limit / 1_000_000) MB or smaller.")
        guard size <= limit else { throw tooLarge }
        try source.seek(toOffset: 0)
        let body = FileManager.default.temporaryDirectory.appendingPathComponent("margin-import-\(UUID().uuidString)")
        guard FileManager.default.createFile(atPath: body.path, contents: nil) else {
            throw APIError(status: 0, message: "Couldn’t prepare the import. Check that your iPhone has enough free space.")
        }
        do {
            let output = try FileHandle(forWritingTo: body)
            defer { try? output.close() }
            try output.write(contentsOf: Data("--\(boundary)\r\nContent-Disposition: form-data; name=\"file\"; filename=\"book.\(ext)\"\r\nContent-Type: application/octet-stream\r\n\r\n".utf8))
            var copied = 0
            while let chunk = try source.read(upToCount: 1024 * 1024), !chunk.isEmpty {
                copied += chunk.count
                guard copied <= limit else { throw tooLarge }
                try output.write(contentsOf: chunk)
            }
            try output.write(contentsOf: Data("\r\n--\(boundary)--\r\n".utf8))
            return body
        } catch {
            try? FileManager.default.removeItem(at: body)
            throw error
        }
    }
}

/// All durable writes are atomic. Each server has its own library and outbox.
struct LibraryDisk {
    let root: URL
    init(server: URL) throws {
        let container = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("Margin", isDirectory: true)
        let key = Data(server.absoluteString.utf8).base64EncodedString().replacingOccurrences(of: "/", with: "_")
        root = container.appendingPathComponent(key, isDirectory: true)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
    }
    func url(_ name: String) -> URL { root.appendingPathComponent(name) }
    func read<T: Decodable>(_ name: String, as: T.Type = T.self) -> T? {
        guard let data = try? Data(contentsOf: url(name)) else { return nil }
        return try? JSONDecoder().decode(T.self, from: data)
    }
    func write<T: Encodable>(_ value: T, _ name: String) throws {
        let destination = url(name)
        try FileManager.default.createDirectory(at: destination.deletingLastPathComponent(), withIntermediateDirectories: true)
        try JSONEncoder().encode(value).write(to: destination, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
    }
    func audio(_ bookID: String, _ chapter: Int) -> URL { url("\(bookID)/\(chapter).m4a") }
    func hasAudio(_ bookID: String, _ chapter: Int) -> Bool {
        let size = (try? audio(bookID, chapter).resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? 0
        return size > 0
    }
}
