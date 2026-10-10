import SwiftUI
import UniformTypeIdentifiers

private let paper = Color(uiColor: .systemGroupedBackground)
private let olive = Color(red: 0.36, green: 0.45, blue: 0.23)

struct LibraryView: View {
    @ObservedObject var store: LibraryStore
    @ObservedObject var downloads: Downloads
    @State private var importing = false
    @State private var settings = false
    @State private var deleting: BookSummary?
    @State private var showArchive = false
    var body: some View {
        NavigationStack {
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 18) {
                    Text("A little room for your next idea.").font(.title2.weight(.medium)).padding(.bottom, 4)
                    if !store.connected { Label("Offline · downloaded books are available", systemImage: "wifi.slash").font(.footnote).foregroundStyle(.secondary) }
                    ForEach(store.sortedBooks.filter { !($0.archived ?? false) }) { book in card(book) }
                    let archived = store.sortedBooks.filter { $0.archived ?? false }
                    if !archived.isEmpty {
                        DisclosureGroup("Archive (\(archived.count))", isExpanded: $showArchive) {
                            ForEach(archived) { book in card(book) }
                        }.padding(.top, 20)
                    }
                    if store.books.isEmpty {
                        ContentUnavailableView("Your listening library", systemImage: "books.vertical", description: Text("Import an EPUB or PDF. Your Mac prepares the narrated book and shares it with the website and this app."))
                    }
                    Text("Most recently played first. Books and highlights are shared with your Mac.").font(.footnote).foregroundStyle(.secondary).padding(.top, 14)
                }.padding(22)
            }
            .background(paper).navigationTitle("Library").tint(olive)
            .refreshable { await store.refresh() }
            .safeAreaInset(edge: .bottom, spacing: 0) {
                if !store.readerPresented, store.current?.ready == true {
                    LibraryPlayer(store: store, player: store.player)
                }
            }
            .toolbar {
                ToolbarItem(placement: .topBarLeading) { Button { settings = true } label: { Image(systemName: "gearshape") }.accessibilityLabel("Settings") }
                ToolbarItem(placement: .topBarTrailing) { Button { importing = true } label: { Label("Import book", systemImage: "plus") } }
            }
            .navigationDestination(isPresented: Binding(get: { store.readerPresented }, set: { if !$0 { store.closeBook() } })) {
                ReaderView(store: store, player: store.player)
            }
            .overlay { if store.busy { ProgressView("Opening book…").padding(24).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 18)) } }
            .sheet(isPresented: $settings) { SettingsView(store: store) }
            .fileImporter(isPresented: $importing, allowedContentTypes: [UTType(filenameExtension: "epub") ?? .data, .pdf]) { result in
                store.perform {
                    let url = try result.get(); store.busy = true; defer { store.busy = false }
                    let imported = try await store.api.importBook(url); await store.refresh(); store.message = imported.importMessage
                }
            }
            .alert("Delete book?", isPresented: Binding(get: { deleting != nil }, set: { if !$0 { deleting = nil } })) {
                Button("Delete from library", role: .destructive) { if let book = deleting { store.perform { try await store.deleteBook(book) } }; deleting = nil }
                Button("Cancel", role: .cancel) { deleting = nil }
            } message: { Text("This deletes the book, audio, highlights, and notes from your Mac library. Your original file is kept.") }
        }
    }
    private func card(_ book: BookSummary) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .top) {
                Button { store.perform { try await store.open(book.id) } } label: {
                    VStack(alignment: .leading, spacing: 8) {
                        Text(book.title).font(.title3.weight(.semibold)).foregroundStyle(.primary).multilineTextAlignment(.leading)
                        Text(book.author).font(.subheadline).foregroundStyle(.secondary)
                    }.frame(maxWidth: .infinity, alignment: .leading).contentShape(Rectangle())
                }.buttonStyle(.plain)
                Menu {
                    if book.ready && downloads.status(book.id) != "Downloaded" {
                        Button(downloads.status(book.id) == nil ? "Download for offline listening" : "Resume download", systemImage: "arrow.down.circle") { store.perform { try await store.download(book.id) } }
                    }
                    if downloads.status(book.id) != nil {
                        Button("Remove downloaded audio", systemImage: "trash") { downloads.remove(book.id) }
                    }
                    Button(book.archived ?? false ? "Move to library" : "Archive", systemImage: "archivebox") { store.perform { try await store.archive(book) } }
                    Button("Delete book…", systemImage: "trash", role: .destructive) { deleting = book }
                } label: { Image(systemName: "line.3.horizontal").padding(7).foregroundStyle(.secondary) }.accessibilityLabel("Options for \(book.title)")
            }
            let percent = store.state.positions[book.id]?.percent ?? 0
            ProgressView(value: percent, total: 100).tint(olive).accessibilityLabel("Reading progress")
            Text(percent >= 100 ? "Finished" : percent > 0 ? "\(percent < 1 ? "<1" : String(Int(percent)))% read" : "Not started").font(.caption).foregroundStyle(olive)
            HStack {
                Text(book.preparation)
                if let status = downloads.status(book.id) { Text("· " + status) }
            }.font(.caption).foregroundStyle(.secondary)
        }.padding(20).background(Color(uiColor: .secondarySystemGroupedBackground), in: RoundedRectangle(cornerRadius: 18))
    }
}

struct ReaderView: View {
    @ObservedObject var store: LibraryStore
    @ObservedObject var player: NarrationPlayer
    @State private var contents = false
    @State private var highlights = false
    @State private var options = false
    @State private var jump: Highlight?
    @State private var jumpRevision = 0
    var body: some View {
        Group {
            if let book = store.current, book.ready {
                VStack(spacing: 0) {
                    HStack(spacing: 15) {
                        Button { player.skip(-15) } label: { Image(systemName: "gobackward.15") }.disabled(player.timing == nil).accessibilityLabel("Back 15 seconds")
                        Button { contents = true } label: {
                            Text(book.chapters[safe: player.chapter]?.title ?? "Contents").font(.footnote.weight(.medium)).lineLimit(2).frame(maxWidth: .infinity)
                        }.accessibilityLabel("Contents")
                        Button { player.skip(15) } label: { Image(systemName: "goforward.15") }.disabled(player.timing == nil).accessibilityLabel("Forward 15 seconds")
                    }.padding(.horizontal, 22).padding(.vertical, 12)
                    Divider()
                    BookTextView(book: book, player: player, onHighlight: store.addHighlight,
                                 onListen: { chapter, scalar in player.follow = true; store.perform { await player.listen(chapter: chapter, scalar: scalar) } },
                                 onSuspendFollowing: { player.follow = false }, jump: jump, jumpRevision: jumpRevision)
                    if !player.follow {
                        Button("Resume following audio", systemImage: "text.line.first.and.arrowtriangle.forward") { player.follow = true; player.seekRevision += 1 }.font(.footnote).padding(8)
                    }
                    PlayerControls(player: player, capture: store.capture)
                }
                .sheet(isPresented: $contents) {
                    NavigationStack {
                        List(Array(book.chapters.enumerated()), id: \.offset) { index, chapter in
                            Button { contents = false; player.follow = true; store.perform { await player.transition(to: index) } } label: {
                                HStack { Text(chapter.title).foregroundStyle(.primary); Spacer(); if index == player.chapter { Image(systemName: "speaker.wave.2.fill") } }
                            }
                        }.navigationTitle("Contents").toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { contents = false } } }
                    }.presentationDragIndicator(.visible)
                }
                .sheet(isPresented: $highlights) {
                    HighlightsView(store: store, player: player) { highlight in
                        highlights = false; player.follow = false; jump = highlight; jumpRevision += 1
                    }
                }
                .sheet(isPresented: $options) {
                    NavigationStack {
                        Form {
                            Section("Headphones") {
                                Toggle("Highlight mode", isOn: $player.headphoneHighlights)
                                Text("In highlight mode, Play/Pause saves a highlight while listening, including from the lock screen. Use Margin’s Pause button to pause. Next and Previous always skip forward or back 15 seconds.").font(.footnote).foregroundStyle(.secondary)
                            }
                            Section { Toggle("Follow spoken text", isOn: $player.follow) }
                        }.navigationTitle("Listening options").toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { options = false } } }
                    }.presentationDetents([.medium, .large])
                }
            } else if let book = store.current {
                ContentUnavailableView("Preparing your book", systemImage: "waveform", description: Text("\(book.title)\n\nYour Mac is generating the narrated EPUB. It will open here when the entire book is ready."))
            }
        }
        .background(Color(uiColor: .systemBackground)).navigationTitle("Margin").navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItemGroup(placement: .topBarTrailing) {
                Button { highlights = true } label: { Image(systemName: "highlighter") }.accessibilityLabel("Highlights").disabled(store.current?.ready != true)
                Button { options = true } label: { Image(systemName: "slider.horizontal.3") }.accessibilityLabel("Listening options")
            }
        }
    }
}

struct LibraryPlayer: View {
    @ObservedObject var store: LibraryStore
    @ObservedObject var player: NarrationPlayer
    var body: some View {
        HStack(spacing: 18) {
            Button { if let book = store.current { store.perform { try await store.open(book.id) } } } label: {
                VStack(alignment: .leading, spacing: 4) {
                    Text(store.current?.title ?? "").font(.subheadline.weight(.semibold)).lineLimit(1)
                    Text(player.book?.chapters[safe: player.chapter]?.title ?? "").font(.caption).foregroundStyle(.secondary).lineLimit(1)
                }.frame(maxWidth: .infinity, alignment: .leading).contentShape(Rectangle())
            }.accessibilityLabel("Return to \(store.current?.title ?? "book")")
            Button { player.toggle() } label: {
                Image(systemName: player.playing || player.loading ? "pause.fill" : "play.fill")
                    .font(.title2).frame(width: 44, height: 44)
            }.accessibilityLabel(player.playing || player.loading ? "Pause" : "Play")
        }.buttonStyle(.plain).padding(.horizontal, 22).padding(.vertical, 10).background(.regularMaterial)
    }
}

struct PlayerControls: View {
    @ObservedObject var player: NarrationPlayer
    let capture: () -> Void
    @State private var scrubbing = false
    @State private var seek = 0.0
    @State private var speedDial = false
    var body: some View {
        VStack(spacing: 10) {
            Slider(value: Binding(get: { scrubbing ? seek : player.time }, set: { seek = $0 }), in: 0...max(1, player.duration), onEditingChanged: { active in
                if active { seek = player.time }; scrubbing = active; if !active { player.seek(seek) }
            }).accessibilityLabel("Playback position")
            HStack {
                Text(clockText(player.time)); Spacer()
                if player.loading { Text("Loading audio…") }
                Text(clockText(player.duration))
            }.font(.caption.monospacedDigit()).foregroundStyle(.secondary)
            HStack(spacing: 22) {
                Button { speedDial = true } label: { Text("\(player.speed.formatted())×").font(.subheadline.monospacedDigit()) }.accessibilityLabel("Playback speed \(player.speed.formatted())×").accessibilityHint("Opens the speed dial")
                Button { player.skip(-15) } label: { Image(systemName: "gobackward.15") }.disabled(player.timing == nil).accessibilityLabel("Back 15 seconds")
                Button(action: capture) { Image(systemName: "highlighter").font(.title2).frame(width: 62, height: 54).background(Color(red: 0.87, green: 0.93, blue: 0.71), in: Capsule()) }.accessibilityLabel("Highlight surrounding paragraphs").disabled(player.timing == nil)
                Button { player.toggle() } label: { Image(systemName: player.playing || player.loading ? "pause.fill" : "play.fill").font(.title2).frame(width: 28) }.accessibilityLabel(player.playing || player.loading ? "Pause" : "Play")
                Button { player.skip(15) } label: { Image(systemName: "goforward.15") }.disabled(player.timing == nil).accessibilityLabel("Forward 15 seconds")
            }.buttonStyle(.plain)
            VStack(spacing: 3) {
                if let remaining = player.remainingInSection {
                    Text("\(clockText(ceil(remaining))) left in section")
                } else { Text("Loading remaining time…") }
                if let remaining = player.remainingInBook {
                    Text("\(clockText(ceil(remaining))) left in book")
                }
            }.font(.caption.monospacedDigit()).foregroundStyle(.secondary)
                .accessibilityElement(children: .combine).accessibilityIdentifier("remainingTime")
                .padding(.bottom, 5)
        }.padding(.horizontal, 22).padding(.top, 12).background(.regularMaterial)
        .sheet(isPresented: $speedDial) { SpeedDialView(player: player) }
    }
}

struct SpeedDialView: View {
    @ObservedObject var player: NarrationPlayer
    @Environment(\.dismiss) private var dismiss
    @State private var dragging = false
    @State private var draft = 1.0
    private var shown: Double { dragging ? draft : player.speed }
    var body: some View {
        NavigationStack {
            VStack(spacing: 16) {
                Text("\(shown.formatted())×").font(.system(size: 40, weight: .semibold, design: .rounded).monospacedDigit())
                    .contentTransition(.numericText()).accessibilityHidden(true)
                HStack(spacing: 14) {
                    Button { player.changeSpeed(player.speed - 0.1) } label: { Image(systemName: "minus.circle").font(.title2) }
                        .accessibilityLabel("Slower by 0.1").disabled(player.speed <= playbackSpeedRange.lowerBound)
                    // Dragging previews the value; the rate changes once the finger lifts, like scrubbing.
                    Slider(value: Binding(get: { shown }, set: { draft = $0 }), in: playbackSpeedRange, step: 0.1,
                           label: { Text("Playback speed") }, minimumValueLabel: { Text("0.5×").font(.caption) }, maximumValueLabel: { Text("3×").font(.caption) },
                           onEditingChanged: { active in if active { draft = player.speed }; dragging = active; if !active { player.changeSpeed(draft) } })
                        .accessibilityValue("\(shown.formatted())×")
                    Button { player.changeSpeed(player.speed + 0.1) } label: { Image(systemName: "plus.circle").font(.title2) }
                        .accessibilityLabel("Faster by 0.1").disabled(player.speed >= playbackSpeedRange.upperBound)
                }.buttonStyle(.plain)
                Text("Steps of 0.1×, from 0.5× to 3×. Your speed is remembered on this device and shared with your other devices.")
                    .font(.footnote).foregroundStyle(.secondary).multilineTextAlignment(.center)
            }.padding(.horizontal, 24).padding(.top, 8).frame(maxHeight: .infinity, alignment: .top)
            .navigationTitle("Playback speed").navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } } }
        }.presentationDetents([.height(300)]).presentationDragIndicator(.visible)
    }
}

struct HighlightsView: View {
    @ObservedObject var store: LibraryStore
    @ObservedObject var player: NarrationPlayer
    var showInText: (Highlight) -> Void
    @State private var editing: Highlight?
    @State private var share: SharedFile?
    @Environment(\.dismiss) private var dismiss
    var body: some View {
        NavigationStack {
            List {
                if let book = store.current {
                    ForEach(book.highlights) { highlight in
                        VStack(alignment: .leading, spacing: 12) {
                            Text(book.chapters[safe: highlight.chapter]?.title ?? "").font(.caption).foregroundStyle(.secondary)
                            Text(highlight.text).font(.system(.body, design: .serif))
                            if !highlight.note.isEmpty { Text(highlight.note).font(.callout).foregroundStyle(.secondary) }
                            if highlight.pending == true { Text("Saved on this phone · waiting to sync").font(.caption).foregroundStyle(.secondary) }
                            HStack {
                                Button("Edit") { editing = highlight }.disabled(highlight.localMerged == true)
                                Button("In text") { showInText(highlight) }
                                Button("Play clip") { store.perform { await player.playHighlight(highlight) } }.disabled(highlight.start == nil)
                                Spacer()
                                Button(role: .destructive) { store.perform { try await store.deleteHighlight(highlight) } } label: { Image(systemName: "trash") }.disabled(highlight.localMerged == true)
                            }.font(.caption).buttonStyle(.borderless)
                        }.padding(.vertical, 10)
                    }
                    if book.highlights.isEmpty { Text("Select a passage or tap the player’s highlight button to keep a thought.").foregroundStyle(.secondary) }
                }
            }.navigationTitle("Highlights")
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Menu("Export", systemImage: "square.and.arrow.up") {
                        Button("Readwise CSV") { export("csv") }
                        Button("Reader Markdown") { export("md") }
                    }
                }
                ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } }
            }
            .sheet(item: $editing) { HighlightEditor(store: store, highlight: $0) }
            .sheet(item: $share) { ShareSheet(url: $0.url) }
        }
    }
    private func export(_ kind: String) { do { share = SharedFile(url: try store.export(kind)) } catch { store.message = error.localizedDescription } }
}

struct HighlightEditor: View {
    @ObservedObject var store: LibraryStore
    let highlight: Highlight
    @Environment(\.dismiss) private var dismiss
    @State private var note = ""
    @State private var timing: Timing?
    @State private var first = 0
    @State private var last = 0
    @State private var saving = false
    @State private var rangeChanged = false
    @State private var error: String?
    var body: some View {
        NavigationStack {
            Form {
                Section("Passage") {
                    if let timing, let book = store.current, let start = timing.words[safe: first], let end = timing.words[safe: last] {
                        Text(TextOffsets(book.chapters[highlight.chapter].text).substring(book.chapters[highlight.chapter].text, start.charStart..<end.charEnd)).font(.system(.body, design: .serif))
                        Stepper("Start · \(start.text ?? clockText(start.start))", value: $first, in: 0...last).onChange(of: first) { _, _ in rangeChanged = true }
                        Stepper("End · \(end.text ?? clockText(end.end))", value: $last, in: first...max(first, timing.words.count - 1)).onChange(of: last) { _, _ in rangeChanged = true }
                    } else { Text(highlight.text).font(.system(.body, design: .serif)) }
                }
                Section("Note") { TextEditor(text: $note).frame(minHeight: 120).accessibilityLabel("Highlight note") }
                if highlight.pending != true { Text("Changes to synced highlights need the Mac connection.").font(.footnote).foregroundStyle(.secondary) }
                if let error { Text(error).foregroundStyle(.red) }
            }.navigationTitle("Edit highlight").navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) { Button("Save") {
                    saving = true
                    Task {
                        do { try await store.updateHighlight(highlight, note: note, firstWord: rangeChanged ? first : nil, lastWord: rangeChanged ? last : nil); dismiss() }
                        catch { self.error = error.localizedDescription }
                        saving = false
                    }
                }.disabled(saving || note.count > 10000) }
            }
            .task {
                note = highlight.note
                if highlight.pending != true, let book = store.current, let map = try? await store.timing(book, highlight.chapter), !map.words.isEmpty {
                    first = map.words.firstIndex { $0.charEnd > highlight.charStart } ?? 0
                    last = map.words.lastIndex { $0.charStart < highlight.charEnd } ?? first
                    timing = map
                    // Initial values are not a request to expand an exact text selection.
                    await Task.yield(); rangeChanged = false
                }
            }
        }
    }
}
struct SettingsView: View {
    @ObservedObject var store: LibraryStore
    @Environment(\.dismiss) private var dismiss
    var body: some View {
        NavigationStack {
            Form {
                Section("Your Mac") {
                    Text(store.api.base.absoluteString).textSelection(.enabled)
                    Label(store.connected ? "Connected" : "Currently offline", systemImage: store.connected ? "checkmark.circle" : "wifi.slash")
                    Text("Keep Tailscale connected to stream books, import files, or sync highlights. Downloaded books play without the Mac.").font(.footnote).foregroundStyle(.secondary)
                }
                Section("Sync") {
                    Text("\(store.state.pending.count) highlights waiting to sync")
                    Button("Sync now") { store.perform { await store.refresh() } }
                }
                Section("Website") { Link("Open Margin in Safari", destination: store.api.base) }
                Section { Text("Narration is prepared on your Mac. This app reads the text and audio from the same completed EPUB 3 as the website. Downloads stay in this app; Safari downloads are separate.").font(.footnote).foregroundStyle(.secondary) }
            }.navigationTitle("Settings").toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } } }
        }
    }
}
struct SharedFile: Identifiable { let id = UUID(); let url: URL }
struct ShareSheet: UIViewControllerRepresentable {
    let url: URL
    func makeUIViewController(context: Context) -> UIActivityViewController { UIActivityViewController(activityItems: [url], applicationActivities: nil) }
    func updateUIViewController(_ uiViewController: UIActivityViewController, context: Context) {}
}
