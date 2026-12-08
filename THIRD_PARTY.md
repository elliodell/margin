# Dependencies and source scope

Python requirements are dependency references; their installed code, shared
libraries, model weights, voices, and language resources are not vendored here.
The native app uses Apple frameworks and has no Swift package dependencies. The
browser source uses platform APIs without bundled third-party JavaScript.

The following license identifiers were recorded from locally installed package
metadata when preparing this snapshot. They describe those packages, not a new
license grant for Margin. Package versions are in the requirements files.

| Dependency | Installed package metadata |
| --- | --- |
| Kokoro, Misaki | Apache-2.0 |
| FastAPI, Beautiful Soup, spaCy, English spaCy model | MIT |
| uvicorn, psutil, pypdf, SoundFile | BSD-3-Clause |
| python-multipart | Apache-2.0 |
| pdfminer.six | MIT |
| faster-whisper, CTranslate2 (optional, podcast transcripts) | MIT |
| Torch | Multiple Apache, BSD, BSL and MIT notices |
| phonemizer-fork (transitive) | GPLv3 or later |
| espeakng-loader (transitive) | No license declared in inspected metadata |

This is not a complete transitive license inventory. Review the actual licenses
of the selected versions, model/voice downloads, `ffmpeg`, speech backends, and
other bundled components before redistributing a packaged application. Missing
license metadata is not permission to copy a dependency into this repository.

The geometric bookmark SVG and Swift icon drawing are maintained source. The
PNG icon is generated locally from that drawing. The playback lead-in is
silence the server generates with Python's standard library. Original binary assets,
third-party books/articles, crawled archives, audio, and personal fixtures are
excluded. Tests construct their synthetic documents at runtime.

Margin's own source is released under the MIT License; see `LICENSE`. That
license does not extend to dependencies, model weights or voices, which are
downloaded separately under their own terms.
