import AVFoundation
import MediaPlayer
import Combine

@MainActor final class NarrationPlayer: ObservableObject {
    @Published var chapter = 0
    @Published var time = 0.0
    @Published var duration = 0.0
    @Published var playing = false
    @Published var loading = false
    @Published var wordIndex: Int?
    @Published var follow = true
    @Published var seekRevision = 0
    @Published var speed: Double = UserDefaults.standard.double(forKey: "playbackSpeed") == 0 ? 1 : UserDefaults.standard.double(forKey: "playbackSpeed")
    @Published var headphoneHighlights = UserDefaults.standard.object(forKey: "headphoneHighlights") as? Bool ?? true {
        didSet { UserDefaults.standard.set(headphoneHighlights, forKey: "headphoneHighlights") }
    }
    weak var store: LibraryStore?
    private(set) var book: Book?
    private(set) var timing: Timing?
    var remainingInSection: Double? {
        guard timing != nil else { return nil }
        return remainingListeningTime(duration: duration, time: time, speed: speed)
    }
    var remainingInBook: Double? {
        guard let book, timing != nil, book.chapters.indices.contains(chapter) else { return nil }
        var total = duration
        for section in book.chapters.dropFirst(chapter + 1) {
            guard let length = section.duration, length.isFinite, length >= 0 else { return nil }
            total += length
        }
        return remainingListeningTime(duration: total, time: time, speed: speed)
    }
    private let audio = AVQueuePlayer()
    private var tick: Any?
    private var currentObservation: NSKeyValueObservation?
    private var statusObservation: NSKeyValueObservation?
    private var controlObservation: NSKeyValueObservation?
    private var notifications: [NSObjectProtocol] = []
    private var prepared: [Int: (AVPlayerItem, Timing)] = [:]
    private var epoch = UUID()
    private var wantsPlayback = false
    private var lastSave = Date.distantPast
    private var sectionLengths: [Int] = []
    private var sectionOffsets: [Int] = []
    private var totalLength = 0
    private var recoverTask: Task<Void, Never>?
    private var retries = 0
    private var clipEnd: Double?
    private var clipObserver: Any?

    init() {
        audio.automaticallyWaitsToMinimizeStalling = true
        tick = audio.addPeriodicTimeObserver(forInterval: CMTime(seconds: 0.25, preferredTimescale: 600), queue: .main) { [weak self] value in
            Task { @MainActor in self?.updateTime(value.seconds) }
        }
        currentObservation = audio.observe(\.currentItem, options: [.new]) { [weak self] _, _ in
            Task { @MainActor in self?.adoptCurrentItem() }
        }
        controlObservation = audio.observe(\.timeControlStatus, options: [.new]) { [weak self] _, _ in
            Task { @MainActor in
                guard let self else { return }
                self.playing = self.audio.timeControlStatus == .playing
                self.loading = self.wantsPlayback && self.audio.timeControlStatus == .waitingToPlayAtSpecifiedRate
                if self.loading { self.scheduleRecovery() }
                self.updateNowPlaying()
            }
        }
        notifications.append(NotificationCenter.default.addObserver(forName: .AVPlayerItemDidPlayToEndTime, object: nil, queue: .main) { [weak self] note in
            Task { @MainActor in
                guard let self, let item = note.object as? AVPlayerItem,
                      let ended = self.prepared.first(where: { $0.value.0 === item })?.key else { return }
                if self.clipEnd != nil { self.pause(); self.clipEnd = nil; return }
                if ended + 1 < (self.book?.chapters.count ?? 0) {
                    if self.audio.currentItem == nil && self.wantsPlayback { await self.transition(to: ended + 1, autoplay: true) }
                } else if self.chapter == ended { self.time = self.duration; self.pause() }
            }
        })
        notifications.append(NotificationCenter.default.addObserver(forName: AVAudioSession.interruptionNotification, object: nil, queue: .main) { [weak self] note in
            let type = note.userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt
            Task { @MainActor in if type == AVAudioSession.InterruptionType.began.rawValue { self?.pause() } }
        })
        notifications.append(NotificationCenter.default.addObserver(forName: AVAudioSession.routeChangeNotification, object: nil, queue: .main) { [weak self] note in
            let reason = note.userInfo?[AVAudioSessionRouteChangeReasonKey] as? UInt
            Task { @MainActor in if reason == AVAudioSession.RouteChangeReason.oldDeviceUnavailable.rawValue { self?.pause() } }
        })
        configureCommands()
    }
    func setBook(_ value: Book) {
        clearBook()
        book = value; totalLength = 0; sectionOffsets = []
        sectionLengths = value.chapters.map { $0.text.unicodeScalars.count }
        for length in sectionLengths { sectionOffsets.append(totalLength); totalLength += length }
        follow = true
    }
    func clearBook() {
        pause(); epoch = UUID(); statusObservation = nil
        if let clipObserver { audio.removeTimeObserver(clipObserver); self.clipObserver = nil }
        audio.removeAllItems(); prepared.removeAll(); timing = nil; book = nil; clipEnd = nil
        chapter = 0; time = 0; duration = 0; wordIndex = nil; playing = false; loading = false
        MPNowPlayingInfoCenter.default().nowPlayingInfo = nil
    }
    func load(chapter next: Int, at seconds: Double = 0, autoplay: Bool = false, recovery: Bool = false) async throws {
        guard let book, let store, book.chapters.indices.contains(next) else { return }
        let request = UUID(); epoch = request; recoverTask?.cancel(); recoverTask = nil
        if let clipObserver { audio.removeTimeObserver(clipObserver); self.clipObserver = nil }
        if !recovery { retries = 0 }
        wantsPlayback = autoplay; audio.pause(); audio.removeAllItems(); prepared.removeAll()
        chapter = next; time = max(0, seconds); duration = 0; timing = nil; wordIndex = nil; loading = true; clipEnd = nil
        do {
            let map = try await store.timing(book, next)
            guard epoch == request else { return }
            timing = map; duration = map.duration; time = min(time, duration)
            let item = AVPlayerItem(url: store.audioURL(book, next)); item.preferredForwardBufferDuration = 30
            prepared[next] = (item, map); audio.insert(item, after: nil)
            observe(item, resume: time, request: request)
            seekRevision += 1
            if wantsPlayback { try activateSession(); scheduleRecovery() }
            Task { await self.prepareNext(after: next, request: request) }
        } catch {
            guard epoch == request else { return }; loading = false; wantsPlayback = false; throw error
        }
    }
    private func observe(_ item: AVPlayerItem, resume: Double, request: UUID) {
        statusObservation = item.observe(\.status, options: [.initial, .new]) { [weak self] item, _ in
            Task { @MainActor in
                guard let self, self.epoch == request, self.audio.currentItem === item else { return }
                if item.status == .readyToPlay {
                    if resume > 0 {
                        await self.audio.seek(to: CMTime(seconds: resume, preferredTimescale: 600), toleranceBefore: .zero, toleranceAfter: .zero)
                    }
                    guard self.epoch == request else { return }
                    self.loading = false
                    if self.wantsPlayback { self.audio.playImmediately(atRate: Float(self.speed)); self.savePosition(played: true) }
                } else if item.status == .failed { self.scheduleRecovery(delay: 1) }
            }
        }
    }
    private func prepareNext(after current: Int, request: UUID) async {
        guard clipEnd == nil, let book, let store, book.chapters.indices.contains(current + 1) else { return }
        do {
            let next = current + 1, map = try await store.timing(book, next)
            guard epoch == request, chapter == current, clipEnd == nil else { return }
            let item = AVPlayerItem(url: store.audioURL(book, next)); item.preferredForwardBufferDuration = 30
            prepared[next] = (item, map)
            if audio.canInsert(item, after: audio.currentItem) { audio.insert(item, after: audio.currentItem) }
        } catch { /* A foreground retry remains available if the connection drops. */ }
    }
    private func adoptCurrentItem() {
        guard let item = audio.currentItem, let next = prepared.first(where: { $0.value.0 === item }), next.key != chapter else { return }
        savePosition(); chapter = next.key; timing = next.value.1; duration = next.value.1.duration; time = 0; wordIndex = nil; clipEnd = nil
        prepared = prepared.filter { $0.key >= chapter }
        observe(item, resume: 0, request: epoch); seekRevision += 1; retries = 0
        savePosition(); updateNowPlaying()
        Task { await self.prepareNext(after: self.chapter, request: self.epoch) }
    }
    private func updateTime(_ seconds: Double) {
        let actual = audio.currentTime().seconds
        guard actual.isFinite, timing != nil else { return }
        adoptCurrentItem(); time = max(0, actual)
        let index = timing?.index(at: time)
        if wordIndex != index { wordIndex = index }
        if let clipEnd, time >= clipEnd { pause(); self.clipEnd = nil }
        if playing && Date().timeIntervalSince(lastSave) > 5 { lastSave = Date(); retries = 0; savePosition() }
        updateNowPlaying()
    }
    func play() {
        guard book != nil else { return }
        if let clipObserver { audio.removeTimeObserver(clipObserver); self.clipObserver = nil }
        clipEnd = nil
        if timing == nil || audio.currentItem == nil || audio.currentItem?.status == .failed || time >= duration {
            Task { await transition(to: chapter, at: time >= duration ? 0 : time, autoplay: true) }; return
        }
        do { try activateSession(); wantsPlayback = true; audio.playImmediately(atRate: Float(speed)); savePosition(played: true) }
        catch { store?.message = error.localizedDescription }
    }
    func pause() { wantsPlayback = false; audio.pause(); loading = false; recoverTask?.cancel(); recoverTask = nil; savePosition(); updateNowPlaying() }
    func toggle() { if wantsPlayback { pause() } else { play() } }
    func skip(_ seconds: Double) {
        guard timing != nil else { return }
        seek(time + seconds)
    }
    func seek(_ seconds: Double) {
        if let clipObserver { audio.removeTimeObserver(clipObserver); self.clipObserver = nil }
        clipEnd = nil; time = min(max(0, seconds), duration)
        audio.seek(to: CMTime(seconds: time, preferredTimescale: 600), toleranceBefore: .zero, toleranceAfter: .zero)
        wordIndex = timing?.index(at: time); seekRevision += 1; savePosition(); updateNowPlaying()
    }
    func changeSpeed(_ value: Double, updatedAt: Double = milliseconds()) {
        speed = normalizedPlaybackSpeed(value); UserDefaults.standard.set(speed, forKey: "playbackSpeed")
        UserDefaults.standard.set(updatedAt, forKey: "playbackSpeedUpdatedAt")
        if wantsPlayback { audio.rate = Float(speed) }; savePosition(); updateNowPlaying()
    }
    func transition(to chapter: Int, at seconds: Double = 0, autoplay: Bool? = nil) async {
        savePosition(); let continuing = autoplay ?? wantsPlayback
        do { try await load(chapter: chapter, at: seconds, autoplay: continuing) }
        catch { store?.message = "Couldn’t load this section. Tap Play to retry. \(error.localizedDescription)" }
    }
    func playHighlight(_ highlight: Highlight) async {
        await transition(to: highlight.chapter, at: highlight.start ?? 0, autoplay: true); clipEnd = highlight.end
        for item in audio.items() where item !== audio.currentItem { audio.remove(item) }
        if let end = highlight.end {
            clipObserver = audio.addBoundaryTimeObserver(forTimes: [NSValue(time: CMTime(seconds: end, preferredTimescale: 600))], queue: .main) { [weak self] in
                Task { @MainActor in self?.pause() }
            }
        }
    }
    func listen(chapter: Int, scalar: Int) async {
        guard let book, let store else { return }
        do {
            let map = try await store.timing(book, chapter)
            let word = map.words.first { $0.charEnd > scalar }
            await transition(to: chapter, at: word?.start ?? 0, autoplay: true)
        } catch { store.message = error.localizedDescription }
    }
    func savePosition(played: Bool = false) {
        guard let book, let timing, totalLength > 0, sectionLengths.indices.contains(chapter) else { return }
        var char = 0.0
        if time >= duration - 0.05 { char = Double(sectionLengths[chapter]) }
        else if let index = timing.index(at: time) {
            let word = timing.words[index], fraction = min(1, max(0, (time - word.start) / max(0.001, word.end - word.start)))
            char = Double(word.charStart) + fraction * Double(word.charEnd - word.charStart)
        }
        let previous = store?.state.positions[book.id]
        let now = milliseconds(), percent = min(100, 100 * (Double(sectionOffsets[chapter]) + char) / Double(totalLength))
        // Opening/pausing an unchanged book must not eclipse another device’s newer position.
        guard played || wantsPlayback || previous?.chapter != chapter || abs((previous?.time ?? -1) - time) > 0.1 || previous?.speed != speed else { return }
        let value = ReadingPosition(chapter: chapter, time: time, voice: book.narrator, percent: percent,
                                    lastPlayed: played || wantsPlayback ? now : previous?.lastPlayed ?? 0, updatedAt: now, speed: speed)
        store?.record(value, bookID: book.id, syncNow: !wantsPlayback)
    }
    private func activateSession() throws {
        let session = AVAudioSession.sharedInstance()
        try session.setCategory(.playback, mode: .spokenAudio)
        try session.setActive(true)
    }
    private func scheduleRecovery(delay: Double = 15) {
        guard wantsPlayback, recoverTask == nil else { return }
        let request = epoch, position = time
        recoverTask = Task {
            try? await Task.sleep(for: .seconds(delay))
            guard !Task.isCancelled, epoch == request, wantsPlayback else { return }
            recoverTask = nil
            if time > position + 0.5 && audio.currentItem?.status != .failed { return }
            guard retries < 3 else { pause(); store?.message = "Audio couldn’t reconnect. Tap Play to retry."; return }
            retries += 1
            do { try await load(chapter: chapter, at: time, autoplay: true, recovery: true) }
            catch { store?.message = error.localizedDescription }
        }
    }
    private func updateNowPlaying() {
        guard let book, book.chapters.indices.contains(chapter) else { return }
        MPNowPlayingInfoCenter.default().nowPlayingInfo = [MPMediaItemPropertyTitle: book.title,
            MPMediaItemPropertyArtist: book.author, MPMediaItemPropertyAlbumTitle: book.chapters[chapter].title,
            MPMediaItemPropertyPlaybackDuration: duration, MPNowPlayingInfoPropertyElapsedPlaybackTime: time,
            MPNowPlayingInfoPropertyPlaybackRate: playing ? speed : 0, MPNowPlayingInfoPropertyDefaultPlaybackRate: speed]
    }
    private func remotePause() { if headphoneHighlights && wantsPlayback { store?.capture() } else { pause() } }
    private func configureCommands() {
        let commands = MPRemoteCommandCenter.shared()
        commands.playCommand.addTarget { [weak self] _ in Task { @MainActor in self?.play() }; return .success }
        commands.pauseCommand.addTarget { [weak self] _ in Task { @MainActor in self?.remotePause() }; return .success }
        commands.stopCommand.addTarget { [weak self] _ in Task { @MainActor in self?.pause() }; return .success }
        commands.togglePlayPauseCommand.addTarget { [weak self] _ in Task { @MainActor in
            guard let self else { return }; if self.wantsPlayback { self.remotePause() } else { self.play() }
        }; return .success }
        commands.nextTrackCommand.isEnabled = true
        commands.previousTrackCommand.isEnabled = true
        commands.nextTrackCommand.addTarget { [weak self] _ in Task { @MainActor in self?.skip(15) }; return .success }
        commands.previousTrackCommand.addTarget { [weak self] _ in Task { @MainActor in self?.skip(-15) }; return .success }
        commands.skipForwardCommand.preferredIntervals = [15]
        commands.skipBackwardCommand.preferredIntervals = [15]
        commands.skipForwardCommand.isEnabled = true
        commands.skipBackwardCommand.isEnabled = true
        commands.skipForwardCommand.addTarget { [weak self] _ in Task { @MainActor in self?.skip(15) }; return .success }
        commands.skipBackwardCommand.addTarget { [weak self] _ in Task { @MainActor in self?.skip(-15) }; return .success }
        commands.changePlaybackPositionCommand.addTarget { [weak self] event in
            guard let event = event as? MPChangePlaybackPositionCommandEvent else { return .commandFailed }
            Task { @MainActor in self?.seek(event.positionTime) }; return .success
        }
    }
}
