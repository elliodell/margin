# Margin development handoff

Start with `README.md` and `ios/README.md`; commands there are relative to the
repository root. This is a public repository: no library, credentials,
account-specific settings, hostnames or personal details belong in it.

## Architecture

`resume_audio.py` runs the FastAPI service on loopback port 19483. `server.py`
owns the API, access checks, persistence, caches, retries, and publication queue.
`audio_scheduler.py` schedules books fairly; `audio_process.py` manages reusable
narrator processes, and `audio_worker.py` loads Kokoro only when synthesis is
requested. `audio_alignment.py` retains original text offsets.

`epub_parts.py` bounds large EPUB imports, `pdf_import.py` extracts/reflows PDF
text, and `narrated_epub.py` creates and validates the completed narrated EPUB 3.
The reader opens only completed publications. Packaging uses a separate queue
and `ffmpeg`. `dist/` is the editable browser source, including offline storage
and the service worker; it is not disposable build output.

`feeds.py` follows RSS/Atom feeds: guarded fetching (public http(s) only, size
and time bounded), parsing, article extraction and transcript assembly. The
endpoints in `server.py` turn an entry into an ordinary book. An article is one
chapter queued for narration. A podcast episode is decoded with `ffmpeg` and
transcribed by `transcribe_worker.py` (optional `faster-whisper`), then written
as that chapter's `0-<voice>.wav` and timing JSON, so playback, highlights and
packaging treat it like narrated text. `data/feeds.json` holds subscriptions;
entry bodies are not stored. `dist/feeds.js` is the self-contained Feeds UI.

`readwise_sync.py` is an optional one-way upload of highlights to Readwise,
run by its own worker so saving a highlight never waits on the network. The API
key is write-only and lives in `data/readwise/` with private permissions; never
return or log it. `dist/readwise.js` is its settings dialog.

`ios/Margin/` contains the SwiftUI/UIKit app, API, native playback/downloads, and
persistent client state. `ios/Package.swift` exposes the dependency-free core for
tests. The full native project is `ios/Margin.xcodeproj`, scheme `Margin`.

## Persistence contracts

- Runtime libraries belong in ignored `data/<book-id>/`. `highlights.json` is
  authoritative when present, even if empty; it may contain both highlights and
  durable operation receipts. Do not replace it with an older bare array.
- Preserve Unicode scalar offsets, highlight IDs, receipts, and pending client
  operations. An open reader must not jump due to another device's progress.
- `reading-state.json`, `audio-jobs.json`, and `publication.json` support recovery.
  Original uploads, timing files and narrated EPUBs may coexist. Do not delete
  source material merely because a generated publication exists.
- Web caches and native storage are scoped to server origin/URL. Changing that
  address can strand pending operations in the old namespace.

## Development constraints

Use isolated synthetic fixtures for changes. The unit commands in the README
avoid live services and real TTS; preview scripts deliberately start fixtures on
19484. The smoke script and synthesis benchmarks are separate opt-in tools.
Starting the actual server can resume pending narration and migrations.

Keep loopback binding and exact-host/account checks. Every address taken from a
feed is untrusted: fetch only through `feeds.fetch`/`feeds.download`, and render
feed text escaped. `configure_phone.py` enables Tailscale Serve, never Funnel. Private connection state,
books, annotations, recordings, model caches, signing identities, and service
logs must never enter Git. Native server defaults are neutral; configure an own
private address through Settings or `MARGIN_SERVER_URL`.

The app icon is checked in; `scripts/create_app_icon.swift` redraws it. `Start Margin.command` installs dependencies on first run and starts the
server; the browser app needs no build or asset step.
No dependencies are vendored; consult `THIRD_PARTY.md` before distributing a
packaged application or model assets.

## Known limits and useful next checks

PDF extraction can misorder unusual layouts and does not perform OCR. Original
book typography/images are not reconstructed. Test AirPods, background playback,
lock-screen controls, and offline-to-online synchronization on a disposable book
before relying on a native release. Source-level test success does not establish
device signing, playback behavior, or narration quality.
