# Margin

Margin is a local EPUB/PDF reader that creates narrated EPUB 3 publications with
word timing and contextual highlights. A Python service maintains the library;
the browser interface and native iPhone app share reading progress and highlights.
Downloaded books support offline playback and later highlight synchronization.

This repository contains application source and synthetic test fixtures. It does
not contain a personal library, recordings, model weights, credentials, signing
profiles, installed dependencies, or built applications.

## Run the browser app

Use Python 3.11 on macOS. Narrated EPUB packaging also requires `ffmpeg` on `PATH`
(the Homebrew location is supported). Dependency installation and first narration
can download packages, Kokoro model/voice files, and English language resources.

From the repository root:

```sh
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python scripts/prepare_web_assets.py
.venv/bin/python resume_audio.py
```

Open <http://127.0.0.1:19483>. Keep the terminal open; Control-C stops this manually
started server. On macOS, `Start Margin.command` checks whether that address is
already running before starting a server. Use the terminal command from the
intended checkout when working with multiple copies.

`requirements-lock.txt` records the fuller development environment, including
transitive dependencies and the English spaCy model. It is a platform-specific
snapshot rather than a promise of compatibility with every Python/OS version.
For a matching environment, install it instead of `requirements.txt`.

`dist/` contains the maintained HTML, CSS, and JavaScript source. There is no
frontend dependency installation or bundler step. `prepare_web_assets.py` creates
the short silent WAV required by playback initialization and service-worker
caching; that generated file stays ignored by Git.

Import DRM-free EPUBs or text-based PDFs that you have permission to use, or choose
the built-in original sample. Margin prepares the complete narrated EPUB before
opening it. PDF scans need OCR elsewhere, and complex layouts can extract
imperfectly. Original typography and illustrations are not reconstructed.

## Native iPhone app

See [ios/README.md](ios/README.md) for asset generation, Xcode setup, and checks.
The native client defaults to the loopback development server. Set
`MARGIN_SERVER_URL` in the Xcode Run environment, or change the server address in
the app's settings. A physical phone needs your own private HTTPS server address.
No Apple development team or provisioning profile is included.

## Data and private access

Runtime state is created under the checkout's ignored `data/` directory. Each
book lives directly in `data/<book-id>/`, with text, highlights, reading state,
narration jobs, and narrated EPUB files. `data/models/` holds downloaded models.
Back up the entire private data directory separately. A narrated EPUB export does
not replace the annotation sidecars or pending highlights saved on devices.

The server binds only to loopback. For phone access, configure your own Tailscale
Serve connection to that loopback service, then deliberately run
`configure_phone.py` to record the authorized private hostname and account in
`data/phone-access.json`. The server checks the exact hostname and verified
Tailscale identity headers and rejects public Funnel access. Do not publish this
configuration or expose the service as an unauthenticated public server.

`install_background.py` writes macOS LaunchAgent files for this checkout;
`--connection` additionally expects a userspace Tailscale installation under
`data/private-network/bin/`. These are optional configuration-changing helpers,
not prerequisites for local development. No service installation or private
connection setup occurs when cloning this repository.

## Checks

The existing unit suites use synthetic fixtures and temporary libraries. Run from
the repository root after installing dependencies. Python tests also need
`httpx` (included in the lock file). Narrated EPUB tests use `ffmpeg`. Narration
is mocked in unit tests; they do not need model downloads.

```sh
PYTHONDONTWRITEBYTECODE=1 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 \
  .venv/bin/python -m unittest discover -s tests -p 'test_*.py'
node --test tests/test_*.mjs
swift test --package-path ios
```

Node 20+ is only needed for JavaScript checks. Swift package checks cover the
dependency-free native core. The full iOS interface requires Xcode and separate
simulator/device validation; AirPods and lock-screen behavior need a device.

The `tests/preview_*.py` scripts deliberately start isolated browser fixtures on
port 19484. `tests/smoke.py` sends writes to a running server on port 19483, and
the benchmarks can read an existing library or run real synthesis. Inspect and
configure those scripts before use; they are not part of the unit-test command.

## Source map

- `server.py`: API, persistence, access checks, job recovery and publication queue.
- `audio_*.py`: narration worker processes, scheduling and text alignment.
- `epub_parts.py`, `pdf_import.py`, `narrated_epub.py`: import and EPUB assembly.
- `dist/`: browser reader, offline storage and service worker.
- `ios/`: SwiftUI/UIKit app and native core tests.
- [CLAUDE.md](CLAUDE.md): repository-relative development handoff.
- [THIRD_PARTY.md](THIRD_PARTY.md): dependency and asset scope.


### Spreadsheet exports

Use **Spreadsheet CSV** to open highlights in Excel or other spreadsheet programs. It prefixes formula-like cells with a literal-text marker. **Readwise CSV** remains an unchanged, machine-readable import format; do not open that raw export in a spreadsheet. Both options work online and offline.
