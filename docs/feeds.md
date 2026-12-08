# Feeds and podcasts

Under **Feeds** on the library page, paste a feed address and choose
**Follow**. A site's own address works too: Margin finds its feed. Then choose
**Add to library** on any entry.

- **Articles** are narrated like a book.
- **Podcast episodes** keep their own audio. Margin writes a transcript on your
  computer so you can read along and highlight.

## Turn on podcast transcripts

Transcripts need one extra package:

```sh
.venv/bin/python -m pip install -r requirements-podcasts.txt
```

Transcribing a one-hour episode takes several minutes.

## Options

Set these before starting Margin if you need them.

| Setting | What it does |
| --- | --- |
| `MARGIN_WHISPER_MODEL=small` | More accurate transcripts, more slowly. The default is `base`. |
| `MARGIN_FEEDS_ALLOW_PRIVATE=1` | Allows feeds hosted on your own network. By default Margin only fetches public web addresses. |
