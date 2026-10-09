import SwiftUI

final class AppDelegate: NSObject, UIApplicationDelegate {
    static var downloads: Downloads?
    func application(_ application: UIApplication, handleEventsForBackgroundURLSession identifier: String, completionHandler: @escaping () -> Void) {
        Self.downloads?.backgroundCompletion = completionHandler
    }
}
@main struct MarginApp: App {
    @UIApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    @Environment(\.scenePhase) private var phase
    @StateObject private var store: LibraryStore
    init() {
        let environment = ProcessInfo.processInfo.environment["MARGIN_SERVER_URL"]
        let address = environment ?? UserDefaults.standard.string(forKey: "serverURL") ?? "http://127.0.0.1:19483"
        let server = (try? MarginAPI.validatedURL(address)) ?? URL(string: "http://127.0.0.1:19483")!
        // A sandbox storage failure is surfaced by SwiftUI's launch failure; never silently
        // replace durable highlights with an ephemeral store.
        let value = try! LibraryStore(server: server)
        _store = StateObject(wrappedValue: value)
        AppDelegate.downloads = value.downloads
    }
    var body: some Scene {
        WindowGroup {
            LibraryView(store: store, downloads: store.downloads)
                .overlay(alignment: .top) {
                    if let message = store.message {
                        HStack(alignment: .top) {
                            Text(message).font(.callout)
                            Button { store.message = nil } label: { Image(systemName: "xmark.circle.fill") }.accessibilityLabel("Dismiss message")
                        }.padding().background(.regularMaterial, in: RoundedRectangle(cornerRadius: 14)).padding()
                            .onTapGesture { store.message = nil }
                    }
                }
                .task(id: store.message) {
                    guard let message = store.message else { return }
                    try? await Task.sleep(for: .seconds(5))
                    if !Task.isCancelled && store.message == message { store.message = nil }
                }
                .task {
                    await store.refresh()
                    while !Task.isCancelled {
                        try? await Task.sleep(for: .seconds(15))
                        if UIApplication.shared.applicationState == .active { await store.refresh() }
                    }
                }
                .onChange(of: phase) { _, next in
                    if next == .active { store.perform { await store.refresh() } }
                    else { store.player.savePosition() }
                }
                .onOpenURL { url in store.perform { _ = try await store.api.importBook(url); await store.refresh() } }
        }
    }
}
