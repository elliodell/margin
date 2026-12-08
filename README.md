# Margin

Margin is a self-hosted reader for things you would rather listen to. It is
intended as an open-source take on [Snipd](https://www.snipd.com): press one
button while listening and Margin saves the passage you just heard, with its
text and its audio. It works for books, articles and podcasts, and everything
stays on your own computer.

- **Books**: import a DRM-free EPUB or a text PDF. Margin narrates it locally
  with the open-source Kokoro voice and follows along word by word.
- **Feeds**: follow any RSS or Atom feed, whether a podcast, a blog or a
  newsletter. Articles are narrated; podcast episodes keep their own audio and
  get a transcript made on your computer.
- **Highlights**: a tap saves 15 seconds either side, extended to whole
  paragraphs. Select text for exact highlights. Export to Markdown, CSV or
  Readwise, or as audio clips.
- **Phone**: a web app and a native iPhone app that sync progress and
  highlights, and play downloaded books offline.

Margin is an independent project and is not affiliated with Snipd.

## Set up

You need macOS, Python 3.11 and `ffmpeg` (`brew install ffmpeg`).

```sh
git clone https://github.com/elliodell/margin.git && cd margin
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python scripts/prepare_web_assets.py
.venv/bin/python resume_audio.py
```

Open <http://127.0.0.1:19483> and import a book, or choose **Try a sample
book**. The first narration downloads the Kokoro voice model. Keep the terminal
open while you use Margin; Control-C stops it. Later, double-click
`Start Margin.command` to start it again.

## Feeds

Under **Feeds** on the library page, paste a feed address, or a site's address
and Margin finds its feed. Then choose **Add to library** on any entry.

Podcast episodes need one optional package for local transcription:

```sh
.venv/bin/python -m pip install -r requirements-podcasts.txt
```

Transcription runs on your computer with Whisper, so a one-hour episode takes
several minutes. Set `MARGIN_WHISPER_MODEL` (for example `small`) for better
accuracy at lower speed. Margin fetches public web addresses only; set
`MARGIN_FEEDS_ALLOW_PRIVATE=1` to follow feeds on your own network.

## Use it on your phone

Margin only listens on your own computer. To reach it from your phone, use
[Tailscale](https://tailscale.com/download), a free private network between
your devices:

1. Install Tailscale on the computer and the phone, and sign in to both with
   the same account.
2. On the computer, run:

   ```sh
   .venv/bin/python configure_phone.py
   ```

3. Open the `https://…ts.net` address it prints on your phone.

That command turns on Tailscale Serve for Margin and records the one address
and account allowed to use it. Margin is never placed on the public internet,
and it refuses Tailscale Funnel requests. Run it with `--off` to undo it. If
Tailscale asks you to enable HTTPS for your tailnet, open the link it prints.

To keep Margin running after you log in, run
`.venv/bin/python install_background.py` once.

For the native iPhone app, see [ios/README.md](ios/README.md). You build it
with your own Apple developer team; none is included.

## Your data

Everything lives in the `data/` folder next to the code, which Git ignores:
books, highlights, reading positions, followed feeds, audio and downloaded
models. Back that folder up to keep your library. Nothing is sent anywhere
except the requests you ask for: feed and article fetches, and the one-time
model downloads.

Import only material you have the right to use. PDF scans need OCR first, and
complex PDF layouts can extract imperfectly.

## Develop

```sh
.venv/bin/python -m pip install httpx
PYTHONDONTWRITEBYTECODE=1 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 \
  .venv/bin/python -m unittest discover -s tests -p 'test_*.py'
node --test tests/test_*.mjs
swift test --package-path ios
```

The tests use synthetic fixtures and temporary libraries, and they mock
narration and transcription, so no models are downloaded. `dist/` is the
hand-written web app; there is no build step. [CLAUDE.md](CLAUDE.md) describes
the architecture and the data contracts to preserve, and
[THIRD_PARTY.md](THIRD_PARTY.md) lists dependency licenses.

## License

[MIT](LICENSE). Dependencies and downloaded models keep their own licenses.
