import io
import json
import tempfile
import threading
import unittest
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import feeds
import narrated_epub
import server

ARTICLE = ' '.join(['Listening changes the shape of attention.'] * 12)
RSS = '''<?xml version="1.0"?>
<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/" xmlns:atom="http://www.w3.org/2005/Atom">
<channel><title>Synthetic Show</title><link>{base}/</link><atom:link rel="self" href="{base}/feed.xml"/>
<item><title>Long &amp; readable</title><link>{base}/post</link><guid>post-1</guid>
<pubDate>Tue, 01 Dec 2026 10:00:00 GMT</pubDate>
<content:encoded><![CDATA[<p>First paragraph. ''' + ARTICLE + '''</p><script>evil()</script><p>Second paragraph. ''' + ARTICLE + '''</p>]]></content:encoded></item>
<item><title>Short teaser</title><link>{base}/page</link><guid>post-2</guid><description>Read more on the site.</description></item>
<item><title>Episode one</title><guid>episode-1</guid><link>javascript:alert(1)</link>
<enclosure url="{base}/episode.wav" type="audio/wav" length="1"/></item>
</channel></rss>'''
ATOM = '''<feed xmlns="http://www.w3.org/2005/Atom"><title>Atom Notes</title>
<link rel="alternate" href="https://example.com/"/>
<entry><title>An entry</title><id>urn:1</id><updated>2026-12-01T10:00:00Z</updated>
<link href="/relative"/><content type="html">&lt;p&gt;Hello there.&lt;/p&gt;</content></entry></feed>'''
PAGE = '<html><head><link rel="alternate" type="application/rss+xml" href="/feed.xml"></head><body><nav>Menu</nav><article><h1>Full page</h1><p>' + ARTICLE + '</p><p>' + ARTICLE + '</p></article><footer>Footer words</footer></body></html>'


def silent_wav(seconds=4):
    out = io.BytesIO()
    with wave.open(out, 'wb') as wav:
        wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(8000)
        wav.writeframes(bytes(2 * 8000 * seconds))
    return out.getvalue()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        base = f'http://127.0.0.1:{self.server.server_port}'
        pages = {'/feed.xml': ('application/rss+xml', RSS.format(base=base).encode()),
                 '/atom.xml': ('application/atom+xml', ATOM.encode()),
                 '/': ('text/html', PAGE.encode()), '/page': ('text/html', PAGE.encode()),
                 '/plain': ('text/html', b'<html><body>No feed here</body></html>'),
                 '/episode.wav': ('audio/wav', silent_wav())}
        if self.path == '/redirect':
            self.send_response(302); self.send_header('Location', 'file:///etc/hosts'); self.end_headers(); return
        if self.path not in pages:
            self.send_response(404); self.end_headers(); return
        kind, body = pages[self.path]
        self.send_response(200)
        self.send_header('Content-Type', kind); self.send_header('Content-Length', str(len(body)))
        self.end_headers(); self.wfile.write(body)


class FeedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.http = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=cls.http.serve_forever, daemon=True).start()
        cls.base = f'http://127.0.0.1:{cls.http.server_port}'

    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown(); cls.http.server_close()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.old = server.DATA
        server.DATA = Path(self.temp.name)
        server.feed_jobs.clear()
        self.client = TestClient(server.app)
        self.submit = patch.object(server.executor, 'submit').start()
        patch.object(server.feed_executor, 'submit', side_effect=lambda fn, *args: fn(*args)).start()
        patch.object(server.publication_executor, 'submit', side_effect=lambda fn, *args: fn(*args)).start()
        patch.object(feeds, 'ALLOW_PRIVATE_HOSTS', True).start()

    def tearDown(self):
        patch.stopall()
        server.DATA = self.old
        server.feed_jobs.clear()
        self.temp.cleanup()

    def follow(self, path='/feed.xml'):
        result = self.client.post('/api/feeds', json={'url': self.base + path})
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def test_rss_and_atom_entries_are_parsed_without_markup_or_unsafe_links(self):
        parsed = feeds.parse_feed(RSS.format(base='https://example.com').encode(), 'https://example.com/feed.xml')
        self.assertEqual(parsed['title'], 'Synthetic Show')
        self.assertEqual(parsed['link'], 'https://example.com/')
        first, teaser, episode = parsed['items']
        self.assertEqual(first['title'], 'Long & readable')
        self.assertEqual(first['published'], '2026-12-01T10:00:00+00:00')
        self.assertNotIn('evil', first['text'])
        self.assertEqual(first['text'].count('\n\n'), 1)
        self.assertEqual(episode['audio'], 'https://example.com/episode.wav')
        self.assertEqual(episode['link'], '')
        self.assertFalse(teaser['audio'])
        atom = feeds.parse_feed(ATOM.encode(), 'https://example.com/atom.xml')
        self.assertEqual(atom['title'], 'Atom Notes')
        self.assertEqual(atom['items'][0]['link'], 'https://example.com/relative')
        self.assertEqual(atom['items'][0]['text'], 'Hello there.')
        self.assertEqual(len({i['id'] for i in parsed['items']}), 3)

    def test_malformed_and_entity_feeds_are_refused(self):
        for raw in [b'not xml', b'<html></html>', b'<!DOCTYPE x [<!ENTITY a "b">]><rss><channel/></rss>', b'<rss></rss>']:
            with self.assertRaises(feeds.FeedError):
                feeds.parse_feed(raw, 'https://example.com/')

    def test_only_public_web_addresses_are_fetched(self):
        with patch.object(feeds, 'ALLOW_PRIVATE_HOSTS', False):
            with self.assertRaisesRegex(feeds.FeedError, 'private network'):
                feeds.fetch(self.base + '/feed.xml')
            self.assertEqual(self.client.post('/api/feeds', json={'url': self.base + '/feed.xml'}).status_code, 400)
        for address in ['file:///etc/hosts', 'ftp://example.com/feed', 'http://user:secret@example.com/', 'javascript:alert(1)']:
            self.assertEqual(feeds.clean_url(address), '')
            with self.assertRaises(feeds.FeedError):
                feeds.fetch(address)
        with self.assertRaises(feeds.FeedError):
            feeds.fetch(self.base + '/redirect')
        for address, public in [('127.0.0.1', False), ('10.0.0.5', False), ('169.254.169.254', False), ('100.100.1.1', False),
                                ('::1', False), ('::ffff:127.0.0.1', False), ('fd7a:115c:a1e0::1', False), ('93.184.216.34', True)]:
            self.assertEqual(feeds.public_address(address), public, address)

    def test_oversized_responses_stop_at_the_limit(self):
        with self.assertRaisesRegex(feeds.FeedError, 'too large'):
            feeds.fetch(self.base + '/feed.xml', limit=100)

    def test_follow_discovers_a_site_feed_and_lists_entries_without_bodies(self):
        feed = self.follow('/')
        self.assertEqual(feed['url'], self.base + '/feed.xml')
        self.assertEqual([i['title'] for i in feed['items']], ['Long & readable', 'Short teaser', 'Episode one'])
        self.assertEqual([i['audio'] for i in feed['items']], [False, False, True])
        self.assertNotIn('text', feed['items'][0])
        self.assertNotIn('text', json.loads((server.DATA / 'feeds.json').read_text())['feeds'][0]['items'][0])
        self.assertEqual(self.follow('/feed.xml')['id'], feed['id'])
        self.assertEqual(len(self.client.get('/api/feeds').json()['feeds']), 1)
        self.assertEqual(self.client.post('/api/feeds', json={'url': self.base + '/plain'}).status_code, 400)
        self.assertEqual(self.client.post('/api/feeds', json={'url': 'file:///etc/hosts'}).status_code, 400)

    def test_refresh_records_errors_and_unfollow_removes_the_feed(self):
        feed = self.follow()
        store = feeds.load_store(server.DATA)
        store['feeds'][0].update(url=self.base + '/missing', refreshedAt=0)
        feeds.save_store(server.DATA, store)
        refreshed = self.client.post('/api/feeds/refresh').json()['feeds'][0]
        self.assertIn('404', refreshed['error'])
        self.assertEqual(len(refreshed['items']), 3)
        self.assertEqual(self.client.post('/api/feeds/refresh?feed=nope').status_code, 404)
        self.assertEqual(self.client.delete(f"/api/feeds/{feed['id']}").status_code, 200)
        self.assertEqual(self.client.get('/api/feeds').json()['feeds'], [])
        self.assertEqual(self.client.delete(f"/api/feeds/{feed['id']}").status_code, 404)

    def test_article_becomes_a_book_queued_for_narration(self):
        feed = self.follow()
        item = feed['items'][0]
        path = f"/api/feeds/{feed['id']}/items/{item['id']}/import"
        self.assertEqual(self.client.post(path, json={'voice': 'nope'}).status_code, 400)
        self.assertEqual(self.client.post(path, json={'voice': 'am_fenrir'}).status_code, 200)
        listed = self.client.get('/api/feeds').json()['feeds'][0]['items'][0]
        book = server.load(listed['bookId'])
        self.assertEqual((book['title'], book['author'], book['voice'], book['sourceFormat']),
                         ('Long & readable', 'Synthetic Show', 'am_fenrir', 'article'))
        self.assertTrue(book['chapters'][0]['text'].startswith('First paragraph.'))
        self.assertEqual(self.submit.call_count, 1)
        # Adding it again returns the existing book rather than a duplicate.
        self.assertEqual(self.client.post(path, json={}).json(), {'state': 'ready', 'bookId': book['id']})
        self.assertEqual(len(self.client.get('/api/books').json()), 1)
        # Deleting the book makes the entry available again.
        self.client.delete(f"/api/books/{book['id']}")
        self.assertNotIn('bookId', self.client.get('/api/feeds').json()['feeds'][0]['items'][0])

    def test_short_entries_use_the_linked_page_text(self):
        feed = self.follow()
        item = feed['items'][1]
        self.client.post(f"/api/feeds/{feed['id']}/items/{item['id']}/import", json={})
        text = server.load(self.client.get('/api/feeds').json()['feeds'][0]['items'][1]['bookId'])['chapters'][0]['text']
        self.assertTrue(text.startswith('Full page'))
        self.assertNotIn('Menu', text)
        self.assertNotIn('Footer', text)

    def test_episode_needs_the_optional_transcriber(self):
        feed = self.follow()
        item = feed['items'][2]
        with patch.object(feeds, 'podcast_support', return_value='Install the transcriber.'):
            result = self.client.post(f"/api/feeds/{feed['id']}/items/{item['id']}/import", json={})
            self.assertEqual(result.status_code, 409)
            self.assertEqual(self.client.get('/api/feeds').json()['podcastSetup'], 'Install the transcriber.')
        self.assertEqual(self.client.get('/api/books').json(), [])

    def test_episode_keeps_its_audio_and_gains_a_highlightable_transcript(self):
        feed = self.follow()
        item = feed['items'][2]
        segments = [{'start': 0.2, 'end': 0.9, 'words': [{'text': ' Hello', 'start': 0.2, 'end': 0.5}, {'text': ' there,', 'start': 0.5, 'end': 0.7}, {'text': ' listener.', 'start': 0.7, 'end': 0.9}]},
                    {'start': 3.0, 'end': 3.8, 'words': [{'text': ' Welcome', 'start': 3.0, 'end': 3.4}, {'text': ' back.', 'start': 3.4, 'end': 3.8}]}]
        with patch.object(feeds, 'podcast_support', return_value=None), patch.object(feeds, 'transcribe', return_value=segments) as transcribe:
            result = self.client.post(f"/api/feeds/{feed['id']}/items/{item['id']}/import", json={})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(server.feed_jobs, {})
        self.assertEqual(transcribe.call_count, 1)
        self.assertEqual(self.submit.call_count, 0)  # No synthetic narration for an episode.
        book_id = self.client.get('/api/feeds').json()['feeds'][0]['items'][2]['bookId']
        saved = server.load(book_id)
        self.assertEqual((saved['sourceFormat'], saved['narration'], saved['author']), ('podcast', 'original', 'Synthetic Show'))
        self.assertNotIn('sourceUrl', saved)
        self.assertTrue(server.publication_path(saved).exists())
        book = self.client.get(f'/api/books/{book_id}').json()
        self.assertEqual(book['publication']['state'], 'ready')
        self.assertEqual(book['chapters'][0]['text'], 'Hello there, listener.\n\nWelcome back.')
        timing = self.client.get(f'/api/books/{book_id}/audio/0/am_puck/timing').json()
        self.assertAlmostEqual(timing['duration'], 4, places=1)
        self.assertEqual([w['text'] for w in timing['words']], ['Hello', 'there,', 'listener.', 'Welcome', 'back.'])
        highlight = self.client.post(f'/api/books/{book_id}/highlights', json={'chapter': 0, 'voice': 'am_puck', 'at': 1}).json()
        self.assertEqual(highlight['text'], 'Hello there, listener.\n\nWelcome back.')
        self.assertFalse(list(server.DATA.glob('.import-*')))

    def test_failed_entries_report_a_reason_and_can_be_retried(self):
        feed = self.follow()
        item = feed['items'][0]
        with patch.object(feeds, 'article', side_effect=feeds.FeedError('Too little text.')):
            self.client.post(f"/api/feeds/{feed['id']}/items/{item['id']}/import", json={})
        job = self.client.get('/api/feeds').json()['feeds'][0]['items'][0]['job']
        self.assertEqual((job['state'], job['message']), ('error', 'Too little text.'))
        self.client.post(f"/api/feeds/{feed['id']}/items/{item['id']}/import", json={})
        self.assertIn('bookId', self.client.get('/api/feeds').json()['feeds'][0]['items'][0])

    def test_text_files_are_never_handed_to_the_decoder(self):
        source = server.DATA / 'playlist.audio'
        source.write_text('#EXTM3U\nfile:///etc/hosts\n')
        with self.assertRaisesRegex(feeds.FeedError, 'not an audio file'):
            feeds.to_wav(source, server.DATA / 'out.wav')

    def test_transcript_alignment_is_valid_for_packaging(self):
        segments = [{'start': 0, 'end': 2, 'words': [{'text': ' One', 'start': 0.5, 'end': 0.4}, {'text': ' two', 'start': 0.3, 'end': 0.9},
                                                     {'text': '-part', 'start': 0.9, 'end': 1.2}, {'text': ' late', 'start': 9, 'end': 99},
                                                     {'text': '  ', 'start': 1, 'end': 2}, {'text': ' bad', 'start': 'x', 'end': None}]},
                    {'start': 2, 'end': 3, 'words': []}]
        text, words = feeds.transcript_document(segments, 5)
        self.assertEqual(text, 'One two-part late bad')
        self.assertEqual([text[w['charStart']:w['charEnd']] for w in words], ['One', 'two-part'[:3], '-part'])
        narrated_epub.content_documents({'title': 'T', 'text': text}, {'duration': 5, 'words': words}, 0)
        with self.assertRaises(feeds.FeedError):
            feeds.transcript_document([{'start': 0, 'end': 1, 'words': []}], 5)


if __name__ == '__main__':
    unittest.main()
