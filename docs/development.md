# Contribute to Margin

Contributions are welcome. Start Margin once with `./Start\ Margin.command` so
its environment exists, then run the tests:

```sh
.venv/bin/python -m unittest discover -s tests
node --test tests/test_*.mjs
swift test --package-path ios
```

The tests use made-up books in temporary folders and never touch your library
or download models. Node is only needed for the second command, and Xcode for
the third.

## Finding your way around

| Path | What it is |
| --- | --- |
| `server.py` | The API and the library on disk. |
| `audio_*.py` | Narration with Kokoro. |
| `feeds.py`, `transcribe_worker.py` | Feeds, articles and podcast transcripts. |
| `readwise_sync.py` | Optional uploads to Readwise. |
| `narrated_epub.py`, `epub_parts.py`, `pdf_import.py` | Importing books and building the narrated EPUB. |
| `dist/` | The web app, written by hand. There is no build step. |
| `ios/` | The native iPhone app. |

[CLAUDE.md](../CLAUDE.md) explains the architecture and the data formats that
must stay compatible. [THIRD_PARTY.md](../THIRD_PARTY.md) lists dependency
licenses.

## Trying changes safely

The `tests/preview_*.py` scripts start Margin on port 19484 with a temporary
library, so you can click around without touching your own. `tests/smoke.py`
and the scripts in `scripts/` act on a real running library; read them before
running them.
