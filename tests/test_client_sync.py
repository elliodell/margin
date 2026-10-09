import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
import server

class ClientSyncTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        p = patch.object(server, 'DATA', Path(self.temp.name)); p.start(); self.addCleanup(p.stop)
        self.book = {'id':'f'*32, 'title':'Shared book','author':'Test', 'voice':'am_michael', 'chapters':[{'title':'One','text':'Hello 😀 readers. Another thought.'}], 'highlights':[]}
        server.save(self.book); self.client = TestClient(server.app)
        self.path = server.folder(self.book['id']); self.url='/api/books/'+self.book['id']
        mapping = {'duration':10,'words':[{'charStart':0,'charEnd':5,'start':0,'end':2},{'charStart':6,'charEnd':7,'start':2,'end':3},{'charStart':8,'charEnd':16,'start':3,'end':6},{'charStart':17,'charEnd':33,'start':6,'end':10}]}
        (self.path/'0-am_michael.json').write_text(json.dumps(mapping)); (self.path/'0-am_michael.wav').write_bytes(b'fixture')
    def capture(self, operation='a'*32, start=0, end=16, note='A note'):
        return self.client.post(self.url+'/highlights/sync',json={'operation_id':operation,'chapter':0,'char_start':start,'char_end':end,'note':note})
    def test_retry_is_idempotent_and_keeps_deleted_highlight_deleted(self):
        h=self.capture().json()['highlights'][0]
        self.assertEqual(self.capture().json()['highlights'],[h])
        self.client.delete(self.url+'/highlights/'+h['id'])
        self.assertEqual(self.capture().json()['highlights'],[])
        self.assertEqual(server.load(self.book['id'])['highlights'],[])
    def test_receipts_survive_website_edits_and_merges(self):
        first=self.capture().json()['highlights'][0]
        self.client.patch(self.url+'/highlights/'+first['id'],json={'note':'Edited on website'})
        merged=self.capture('b'*32,8,33,'Offline note').json()['highlights']
        self.assertEqual(len(merged),1)
        self.assertEqual(merged[0]['text'],self.book['chapters'][0]['text'])
        self.assertEqual(merged[0]['note'],'Edited on website\n\nOffline note')
        self.assertEqual(self.capture().json()['highlights'],merged)
        self.assertEqual(self.client.get(self.url).json()['highlights'],merged)
        self.assertIn('Offline note',self.client.get(self.url+'/export/csv').text)
    def test_unicode_offsets_and_no_audio_or_book_rewrite(self):
        original=(self.path/'book.json').read_bytes()
        with patch.object(server.subprocess,'run',side_effect=AssertionError('No encoding')):
            h=self.capture(start=6,end=7).json()['highlights'][0]
        self.assertEqual(h['text'],'😀')
        self.assertEqual((self.path/'book.json').read_bytes(),original)
    def test_invalid_sync_never_records_receipt(self):
        self.assertEqual(self.capture(end=100).status_code,400)
        self.assertEqual(self.capture(operation='../escape').status_code,422)
        self.assertFalse((self.path/'highlights.json').exists())
    def test_failed_atomic_write_leaves_retry_possible(self):
        replace=Path.replace
        def fail(path, target):
            if path.name == 'highlights.tmp': raise OSError('disk full')
            return replace(path,target)
        with patch.object(Path,'replace',fail), self.assertRaises(OSError): self.capture()
        self.assertFalse((self.path/'highlights.json').exists())
        self.assertEqual(len(self.capture().json()['highlights']),1)
    def state(self, stamp, **changes):
        value={'chapter':0,'time':3,'voice':'am_michael','percent':20,'lastPlayed':stamp,'updatedAt':stamp,'speed':1.5};value.update(changes);return value
    def test_progress_sync_newest_activity_wins_including_rewind(self):
        now=time.time()*1000
        old=self.state(now-5000);new=self.state(now,time=1,percent=5)
        self.client.put(self.url+'/reading-state',json=new)
        self.assertEqual(self.client.put(self.url+'/reading-state',json=old).json(),new)
        self.assertEqual(self.client.get('/api/reading-state').json(),{self.book['id']:new})
        self.assertEqual(self.client.put(self.url+'/reading-state',json=new).json(),new)
    def test_progress_validation_and_deletion(self):
        now=time.time()*1000
        self.assertEqual(self.client.put(self.url+'/reading-state',json=self.state(now,chapter=99)).status_code,400)
        self.assertEqual(self.client.put(self.url+'/reading-state',json=self.state(now+900000)).status_code,400)
        self.assertEqual(self.client.put(self.url+'/reading-state',json=self.state(now,speed=999)).status_code,422)
        self.client.put(self.url+'/reading-state',json=self.state(now))
        self.client.delete(self.url)
        self.assertEqual(self.client.get('/api/reading-state').json(),{})
    def test_cross_origin_sync_is_denied(self):
        result=self.client.put(self.url+'/reading-state',json=self.state(time.time()*1000),headers={'Origin':'https://evil.example'})
        self.assertEqual(result.status_code,403)
