<p align="center"><img src="dist/icon.svg" width="96" alt="Margin logo"></p>

<h1 align="center">Margin</h1>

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

On a Mac with [Homebrew](https://brew.sh):

```sh
brew install python@3.11 ffmpeg
git clone https://github.com/elliodell/margin.git && cd margin
./Start\ Margin.command
```

The first start installs Margin and opens it in your browser. Import a book or
choose **Try a sample book**. To start it again later, double-click
`Start Margin.command`.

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

Only your Tailscale account can open that address; it is never on the public
internet. Run the command with `--off` to undo it.

There is also a native iPhone app you can build yourself: see
[ios/README.md](ios/README.md).

## Your data

Your library, highlights and feeds live in the `data/` folder next to the code.
Back that folder up to keep them. Nothing leaves your computer.

## Develop

```sh
.venv/bin/python -m unittest discover -s tests
node --test tests/test_*.mjs
swift test --package-path ios
```

[CLAUDE.md](CLAUDE.md) describes the architecture, and
[THIRD_PARTY.md](THIRD_PARTY.md) lists dependency licenses.

## License

[MIT](LICENSE). Dependencies and downloaded models keep their own licenses.
