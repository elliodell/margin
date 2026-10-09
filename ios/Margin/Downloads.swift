import Foundation
import Combine

struct DownloadJob: Codable, Identifiable {
    var id: String
    var bookID: String
    var chapter: Int
    var kind: String
    var remote: URL
    var file: String
    var state: String = "queued"
    var error: String?
}

/// System-managed file transfers survive app suspension. Completed sections are
/// reused on retry, and a book is only marked downloaded after every file exists.
final class Downloads: NSObject, ObservableObject, URLSessionDownloadDelegate {
    @Published private(set) var jobs: [DownloadJob]
    @Published var message: String?
    var backgroundCompletion: (() -> Void)?
    let disk: LibraryDisk
    private var session: URLSession!
    private var fractions: [String: Double] = [:]
    private var cancelled: Set<String> = []
    private var restoring = true
    var onChange: (() -> Void)?
    init(disk: LibraryDisk) {
        self.disk = disk
        jobs = disk.read("downloads.json") ?? []
        super.init()
        let config = URLSessionConfiguration.background(withIdentifier: "app.margin.reader.downloads")
        config.sessionSendsLaunchEvents = true
        config.isDiscretionary = false
        config.httpMaximumConnectionsPerHost = 2
        config.waitsForConnectivity = true
        session = URLSession(configuration: config, delegate: self, delegateQueue: .main)
        // Reattach to transfers restored by iOS; don't enqueue duplicates.
        session.getAllTasks { tasks in
            DispatchQueue.main.async {
                let active = Set(tasks.compactMap(\.taskDescription))
                for i in self.jobs.indices where self.jobs[i].state == "working" && !active.contains(self.jobs[i].id) {
                    self.jobs[i].state = "queued"
                }
                self.restoring = false; self.resumeQueued()
            }
        }
    }
    var active: Bool { jobs.contains { ["working", "queued"].contains($0.state) } }
    func progress(_ id: String) -> Double? {
        let subset = jobs.filter { $0.bookID == id }
        guard !subset.isEmpty else { return nil }
        return subset.reduce(0) { $0 + ($1.state == "ready" ? 1 : fractions[$1.id] ?? 0) } / Double(subset.count)
    }
    func status(_ id: String) -> String? {
        let subset = jobs.filter { $0.bookID == id }
        if subset.isEmpty { return nil }
        if subset.allSatisfy({ $0.state == "ready" && FileManager.default.fileExists(atPath: disk.url($0.file).path) }) { return "Downloaded" }
        if subset.contains(where: { $0.state == "error" }) { return "Download interrupted · tap Resume download" }
        return "Downloading · \(Int((progress(id) ?? 0) * 100))%"
    }
    func start(_ book: Book, api: MarginAPI) throws {
        guard book.ready else { throw APIError(status: 409, message: "Wait until the narrated book is complete.") }
        try disk.write(book, "\(book.id)/book.json")
        for chapter in book.chapters.indices {
            for kind in ["timing", "file"] {
                let id = "\(book.id)-\(chapter)-\(kind)-\(UUID().uuidString)"
                if let existing = jobs.firstIndex(where: { $0.bookID == book.id && $0.chapter == chapter && $0.kind == kind }) {
                    if jobs[existing].state == "ready" && !FileManager.default.fileExists(atPath: disk.url(jobs[existing].file).path) { jobs[existing].state = "queued" }
                    if jobs[existing].state == "error" { jobs[existing].state = "queued"; jobs[existing].error = nil }
                    continue
                }
                let file = "\(book.id)/\(chapter).\(kind == "file" ? "m4a" : "timing.json")"
                jobs.append(DownloadJob(id: id, bookID: book.id, chapter: chapter, kind: kind,
                                        remote: api.url("api/books/\(book.id)/audio/\(chapter)/\(book.narrator)/\(kind)"), file: file))
            }
        }
        try persist(); resumeQueued()
    }
    func resumeQueued() {
        guard !restoring else { return }
        for i in jobs.indices where jobs[i].state == "queued" {
            let job = jobs[i]
            let resume = try? Data(contentsOf: disk.url("resume-\(job.id)"))
            let task = resume.map { session.downloadTask(withResumeData: $0) } ?? session.downloadTask(with: job.remote)
            task.taskDescription = job.id; jobs[i].state = "working"; task.resume()
        }
        saveOrReport()
    }
    func remove(_ bookID: String) {
        let removing = jobs.filter { $0.bookID == bookID }
        cancelled.formUnion(removing.map(\.id))
        session.getAllTasks { tasks in
            for task in tasks where removing.contains(where: { $0.id == task.taskDescription }) { task.cancel() }
        }
        jobs.removeAll { $0.bookID == bookID }
        for job in removing {
            try? FileManager.default.removeItem(at: disk.url(job.file))
            try? FileManager.default.removeItem(at: disk.url("resume-\(job.id)"))
        }
        saveOrReport()
    }
    private func persist() throws { try disk.write(jobs, "downloads.json") }
    private func saveOrReport() {
        do { try persist() } catch { message = "Couldn’t save download status: \(error.localizedDescription)" }
        onChange?()
    }
    func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask, didWriteData bytesWritten: Int64, totalBytesWritten: Int64, totalBytesExpectedToWrite: Int64) {
        guard let id = downloadTask.taskDescription, totalBytesExpectedToWrite > 0 else { return }
        let value = Double(totalBytesWritten) / Double(totalBytesExpectedToWrite)
        if abs(value - (fractions[id] ?? 0)) >= 0.01 { fractions[id] = value; objectWillChange.send() }
    }
    func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask, didFinishDownloadingTo location: URL) {
        guard let id = downloadTask.taskDescription, !cancelled.contains(id), let i = jobs.firstIndex(where: { $0.id == id }) else { return }
        do {
            guard let response = downloadTask.response else { throw APIError(status: 0, message: "No response from the Mac.") }
            try MarginAPI.validate(response)
            if jobs[i].kind == "timing" { _ = try JSONDecoder().decode(Timing.self, from: Data(contentsOf: location)) }
            else {
                let size = try location.resourceValues(forKeys: [.fileSizeKey]).fileSize ?? 0
                let contentRange = (response as? HTTPURLResponse)?.value(forHTTPHeaderField: "Content-Range")
                let expected = contentRange?.split(separator: "/").last.flatMap { Int64($0) } ?? response.expectedContentLength
                guard size > 0, expected <= 0 || Int64(size) == expected else {
                    throw APIError(status: 0, message: "The audio download was incomplete.")
                }
            }
            let destination = disk.url(jobs[i].file)
            try FileManager.default.createDirectory(at: destination.deletingLastPathComponent(), withIntermediateDirectories: true)
            if FileManager.default.fileExists(atPath: destination.path) { _ = try FileManager.default.replaceItemAt(destination, withItemAt: location) }
            else { try FileManager.default.moveItem(at: location, to: destination) }
            try FileManager.default.setAttributes([.protectionKey: FileProtectionType.completeUntilFirstUserAuthentication], ofItemAtPath: destination.path)
            var excluded = destination; var values = URLResourceValues(); values.isExcludedFromBackup = true; try excluded.setResourceValues(values)
            jobs[i].state = "ready"; jobs[i].error = nil; fractions[id] = nil
            try? FileManager.default.removeItem(at: disk.url("resume-\(id)"))
        } catch { jobs[i].state = "error"; jobs[i].error = error.localizedDescription; message = error.localizedDescription }
        saveOrReport()
    }
    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        guard let error = error as NSError?, let id = task.taskDescription, !cancelled.contains(id), let i = jobs.firstIndex(where: { $0.id == id }), jobs[i].state != "ready" else { return }
        jobs[i].state = "error"; jobs[i].error = error.localizedDescription
        if let resume = error.userInfo[NSURLSessionDownloadTaskResumeData] as? Data { try? resume.write(to: disk.url("resume-\(id)"), options: .atomic) }
        saveOrReport()
    }
    func urlSessionDidFinishEvents(forBackgroundURLSession session: URLSession) {
        let completion = backgroundCompletion; backgroundCompletion = nil; completion?()
    }
}
