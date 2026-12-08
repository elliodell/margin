import io
import asyncio
import hashlib
import tempfile
import unittest
from unittest.mock import patch
import zipfile
from pathlib import Path
import server
from fastapi.testclient import TestClient
from fastapi import HTTPException, UploadFile

class CoreTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.old=server.DATA
        server.DATA=Path(self.temp.name)
        self.client=TestClient(server.app)
        self.submit=patch.object(server.executor, 'submit').start()
    def tearDown(self):
        patch.stopall()
        server.DATA=self.old
        self.temp.cleanup()
    def epub(self):
        buf=io.BytesIO()
        with zipfile.ZipFile(buf,'w') as z:
            z.writestr('META-INF/container.xml','<container><rootfiles><rootfile full-path="OPS/book.opf"/></rootfiles></container>')
            z.writestr('OPS/book.opf','<package xmlns="http://www.idpf.org/2007/opf"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Test, Book</dc:title><dc:creator>A Writer</dc:creator></metadata><manifest><item id="b" href="two.xhtml" media-type="application/xhtml+xml"/><item id="a" href="one.xhtml" media-type="application/xhtml+xml"/></manifest><spine><itemref idref="a"/><itemref idref="b"/></spine></package>')
            z.writestr('OPS/one.xhtml','<html><body><h1>First</h1><p>Hello &amp; welcome.</p><script>evil()</script></body></html>')
            z.writestr('OPS/two.xhtml','<html><body><h1>Second</h1><blockquote><p>Only once.</p></blockquote></body></html>')
        return buf.getvalue()
    def test_silent_lead_in_is_served_without_a_generated_file(self):
        result=self.client.get('/start-listening.wav')
        self.assertEqual((result.status_code,result.headers['content-type'],result.content[:4]),(200,'audio/wav',b'RIFF'))
    def test_epub_spine_and_safe_text(self):
        b=server.parse_epub(self.epub())
        self.assertEqual([c['title'] for c in b['chapters']],['First','Second'])
        self.assertIn('Hello & welcome.',b['chapters'][0]['text'])
        self.assertNotIn('evil',str(b))
        self.assertEqual(b['chapters'][1]['text'].count('Only once.'),1)
    def test_epub_image_alt_text_is_read(self):
        buf=io.BytesIO()
        with zipfile.ZipFile(buf,'w') as z:
            z.writestr('META-INF/container.xml','<container><rootfiles><rootfile full-path="OPS/book.opf"/></rootfiles></container>')
            z.writestr('OPS/book.opf','<package xmlns="http://www.idpf.org/2007/opf"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Pictures</dc:title></metadata><manifest><item id="a" href="one.xhtml" media-type="application/xhtml+xml"/><item id="b" href="two.xhtml" media-type="application/xhtml+xml"/></manifest><spine><itemref idref="a"/><itemref idref="b"/></spine></package>')
            z.writestr('OPS/one.xhtml','<html><body><h1>Maps</h1><p>Before <img src="a.png" alt="A  small   compass"/> after.</p>'
                       '<figure><img src="b.png" alt="Map of the harbour."/><figcaption>Fig 1</figcaption></figure>'
                       '<div><img src="c.png" alt=""/><img src="d.png"/><img src="e.png" alt="Flourish" role="presentation"/><img src="f.png" alt="Hidden" aria-hidden="true"/></div>'
                       '<ul><li><img src="g.png" alt="Bullet icon"/> Item</li></ul><p>End.</p></body></html>')
            z.writestr('OPS/two.xhtml','<html><body><div><img src="cover.png" alt="Cover art"/></div></body></html>')
        b=server.parse_epub(buf.getvalue())
        self.assertEqual(b['chapters'][0]['text'].split('\n\n'),['Maps','Before Image: A small compass. after.','Image: Map of the harbour.','Image: Bullet icon. Item','End.'])
        self.assertNotIn('Flourish',str(b))
        self.assertNotIn('Hidden',str(b))
        self.assertEqual(b['chapters'][1]['text'],'Image: Cover art.')
    def test_epub_metadata_is_capped_and_empty_values_fall_back(self):
        buf=io.BytesIO()
        with zipfile.ZipFile(buf,'w') as z:
            z.writestr('META-INF/container.xml','<container><rootfiles><rootfile full-path="OPS/book.opf"/></rootfiles></container>')
            z.writestr('OPS/book.opf','<package xmlns="http://www.idpf.org/2007/opf"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>'+'Long title. '*100+'</dc:title><dc:creator>   </dc:creator></metadata><manifest><item id="a" href="one.xhtml" media-type="application/xhtml+xml"/></manifest><spine><itemref idref="a"/></spine></package>')
            z.writestr('OPS/one.xhtml','<html><body><p>Text.</p></body></html>')
        b=server.parse_epub(buf.getvalue())
        self.assertEqual(len(b['title']),500)
        self.assertTrue(b['title'].startswith('Long title.'))
        self.assertEqual(b['author'],'Unknown author')
    def test_upload_and_invalid_epub(self):
        result=self.client.post('/api/books',files={'file':('book.epub',self.epub())}, data={'voice':'am_puck'})
        self.assertEqual(result.status_code,200)
        b=result.json()
        self.assertEqual(self.submit.call_count,2)
        self.assertEqual([c.args[2] for c in self.submit.call_args_list],[0,1])
        self.assertTrue(all(c.args[3]=='am_puck' for c in self.submit.call_args_list))
        self.assertEqual(server.status(b['id'],0,'am_puck')['state'],'preparing')
        self.assertEqual(b['chapters'],[])
        self.assertEqual((server.folder(b['id'])/'source.epub').read_bytes(),self.epub())
        server.generate(b['id'],server.Generate(chapter=0,voice='am_puck'))
        self.assertEqual(self.submit.call_count,2)
        self.assertEqual(self.client.post('/api/books',files={'file':('book.epub',self.epub())},data={'voice':'invalid'}).status_code,400)
        self.assertEqual(self.client.post('/api/books',files={'file':('bad.epub',b'bad')}).status_code,400)
    def test_new_imports_without_a_voice_use_puck_including_iphone_uploads(self):
        result = self.client.post('/api/books', files={'file': ('book.epub', self.epub())})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(server.load(result.json()['id'])['voice'], 'am_puck')
        self.assertTrue(all(c.args[3] == 'am_puck' for c in self.submit.call_args_list))
    def test_large_epub_import_keeps_original_without_reading_assets_or_whole_upload(self):
        path = server.DATA / 'large.epub'
        path.write_bytes(self.epub())
        chunk = bytes(1_000_000)
        with zipfile.ZipFile(path, 'a') as z:
            with z.open('images/large-image.bin', 'w') as out:
                for _ in range(51): out.write(chunk)
            info = zipfile.ZipInfo('images/compressed-image.bin')
            info.compress_type = zipfile.ZIP_DEFLATED
            with z.open(info, 'w') as out:
                for _ in range(201): out.write(chunk)
        self.assertGreater(path.stat().st_size, 50_000_000)
        with zipfile.ZipFile(path) as z:
            self.assertGreater(sum(i.file_size for i in z.infolist()), 200_000_000)
        class BoundedFile:
            def __init__(self, file): self.file = file
            def __getattr__(self, name): return getattr(self.file, name)
            def read(self, size=-1):
                remaining = path.stat().st_size - self.file.tell()
                if (size < 0 and remaining > 1024 * 1024) or size > 1024 * 1024:
                    raise AssertionError('Importer tried to load an entire asset/upload')
                return self.file.read(size)
        with path.open('rb') as source:
            book = asyncio.run(server.upload(UploadFile(file=BoundedFile(source), filename='large.epub'), voice='am_michael'))
        saved = server.load(book['id'])
        self.assertEqual([c['title'] for c in saved['chapters']], ['First', 'Second'])
        original = server.folder(book['id']) / 'source.epub'
        with path.open('rb') as a, original.open('rb') as b:
            self.assertEqual(hashlib.file_digest(a, 'sha256').digest(), hashlib.file_digest(b, 'sha256').digest())
        self.assertEqual(self.submit.call_count, 2)

    def test_upload_size_boundaries_reject_before_creating_books(self):
        for filename, head, limit in [('book.epub', b'PK', 500_000_000), ('book.pdf', b'%PDF-', 50_000_000), ('hidden.epub', b'%PDF-', 50_000_000)]:
            with tempfile.TemporaryFile() as source:
                source.write(head); source.truncate(limit + 1)
                with self.assertRaises(HTTPException) as caught:
                    asyncio.run(server.upload(UploadFile(file=source, filename=filename), voice='am_michael'))
                self.assertEqual(caught.exception.status_code, 413)
        self.assertFalse(list(server.DATA.glob('*/book.json')))
        self.submit.assert_not_called()
        with tempfile.TemporaryFile() as source, patch.object(server, 'parse_epub', return_value={'accepted': True}):
            source.write(b'PK'); source.truncate(500_000_000)
            self.assertEqual(server.parse_document(source, 'limit.epub'), {'accepted': True})

    def test_epub_text_limits_still_apply_when_images_are_excluded(self):
        with patch.object(server, 'MAX_EPUB_DOCUMENT_BYTES', 32), self.assertRaisesRegex(ValueError, 'too much text'):
            server.parse_epub(self.epub())
        with patch.object(server, 'MAX_EPUB_TEXT_BYTES', 600), self.assertRaisesRegex(ValueError, 'too much text'):
            server.parse_epub(self.epub())
    def test_window_boundary_and_overlap(self):
        t={'duration':70,'words':[{'start':i,'end':i+1,'charStart':i*2,'charEnd':i*2+1} for i in range(70)]}
        self.assertEqual(server.select_window(t,30),(15,45,30,89))
        self.assertEqual(server.select_window(t,2),(0,17,0,33))
        self.assertEqual(server.select_window(t,68),(53,70,106,139))
    def test_paragraph_expansion(self):
        text='First paragraph.\n\nSecond paragraph!\n\nThird paragraph?'
        words=[]
        for i,match in enumerate(__import__('re').finditer(r'\S+',text)):
            words.append({'start':i*20,'end':(i+1)*20,'charStart':match.start(),'charEnd':match.end()})
        t={'duration':120,'words':words}
        start,end,first,last=server.select_window(t,60,text)
        self.assertEqual((start,end),(40,80))
        self.assertEqual(text[first:last],'Second paragraph!')
        start,end,first,last=server.select_window(t,40,text)
        self.assertEqual((start,end),(0,80))
        self.assertEqual(text[first:last],'First paragraph.\n\nSecond paragraph!')
        self.assertEqual(server.select_window(t,0,text),(0,40,0,16))
        self.assertEqual(server.select_window(t,120,text),(80,120,37,len(text)))

    def test_persistence_export_and_clip(self):
        import numpy as np
        import soundfile as sf
        b=server.demo(); bid=b['id']; base=server.artifact(bid,0,'am_michael')
        text='\n\n'.join(' '.join(f'word{i}' for i in range(j,j+20))+'.' for j in range(0,60,20))
        b['chapters'][0]['text']=text;server.save(b)
        tokens=text.split(); words=[];cursor=0
        for i,w in enumerate(tokens):
            at=text.find(w,cursor);words.append({'start':i,'end':i+1,'charStart':at,'charEnd':at+len(w)});cursor=at+len(w)
        Path(str(base)+'.json').write_text(__import__('json').dumps({'duration':60,'words':words}))
        sf.write(str(base)+'.wav',np.zeros(60*24000),24000)
        h=self.client.post(f'/api/books/{bid}/highlights',json={'chapter':0,'at':30}).json()
        self.assertEqual((h['start'],h['end']),(0,60))
        self.assertEqual(h['text'],text)
        self.assertEqual(h['text'],text[h['charStart']:h['charEnd']])
        self.client.patch(f'/api/books/{bid}/highlights/{h["id"]}',json={'note':'A "quote", and\na line'})
        self.assertIn('A "quote", and',server.load(bid)['highlights'][0]['note'])
        result=self.client.get(f'/api/books/{bid}/highlights/{h["id"]}/clip')
        samples,sr=sf.read(io.BytesIO(result.content));self.assertEqual(len(samples)/sr,60)
        import csv
        rows=list(csv.reader(io.StringIO(self.client.get(f'/api/books/{bid}/export/csv').text.lstrip('\ufeff'))))
        self.assertEqual(rows[0],['Highlight','Title','Author','Note','Location','Date'])
        self.assertEqual(rows[1][0],h['text'])
        self.assertIn('> ',self.client.get(f'/api/books/{bid}/export/md').text)
        self.assertIn('<blockquote>',self.client.get(f'/api/books/{bid}/export/html').text)
        endpoint=f'/api/books/{bid}/highlights/{h["id"]}'
        edited=self.client.patch(endpoint,json={'start_word':5,'end_word':14})
        self.assertEqual(edited.status_code,200)
        changed=edited.json()
        self.assertEqual((changed['start'],changed['end']),(5,15))
        self.assertEqual(changed['text'],text[words[5]['charStart']:words[14]['charEnd']])
        self.assertEqual(changed['id'],h['id']);self.assertEqual(changed['created'],h['created'])
        self.assertEqual(changed['note'],'A "quote", and\na line')
        self.assertEqual(server.load(bid)['highlights'][0],changed)
        samples,sr=sf.read(io.BytesIO(self.client.get(endpoint+'/clip').content))
        self.assertEqual(len(samples)/sr,10)
        rows=list(csv.reader(io.StringIO(self.client.get(f'/api/books/{bid}/export/csv').text.lstrip('\ufeff'))))
        self.assertEqual(rows[1][0],changed['text'])
        for invalid in [{'start_word':4},{'end_word':9},{'start_word':10,'end_word':4},
                        {'start_word':0,'end_word':1000},{'start_word':-1,'end_word':5},
                        {'start_word':1.5,'end_word':5},{'start_word':None,'end_word':5},
                        {'text':'not in the EPUB'},{'chapter':1},{}, {'note':None},
                        {'note':'must not save','start_word':10,'end_word':4}]:
            self.assertIn(self.client.patch(endpoint,json=invalid).status_code,[400,422])
            self.assertEqual(server.load(bid)['highlights'][0],changed)
        self.assertEqual(self.client.patch(endpoint,json={'start_word':0,'end_word':0},headers={'origin':'https://evil.example'}).status_code,403)
        self.assertEqual(self.client.patch(endpoint+'missing',json={'start_word':0,'end_word':0}).status_code,404)
        single=self.client.patch(endpoint,json={'start_word':0,'end_word':0}).json()
        self.assertEqual(single['text'],tokens[0])
        self.assertEqual(single['end']-single['start'],1)
        self.client.delete(endpoint)
        self.assertEqual(server.load(bid)['highlights'],[])
    def test_book_audio_progress(self):
        b=server.parse_epub(self.epub())
        b['chapters'][0]['text']='a'*100
        b['chapters'][1]['text']='b'*300
        b['voice']='am_puck'
        server.save(b)
        self.assertEqual(server.audio_progress(b,'am_puck')['percent'],0)
        base=server.artifact(b['id'],0,'am_puck')
        Path(str(base)+'.json').write_text('{}')
        Path(str(base)+'.wav').write_bytes(b'cached audio')
        key=f"{b['id']}:1:am_puck"
        server.jobs[key]={'state':'working','progress':50}
        p=server.audio_progress(b,'am_puck')
        self.assertEqual((p['percent'],p['complete'],p['state']),(62,1,'working'))
        self.assertEqual(self.client.get('/api/books').json()[0]['audioProgress'],p)
        other=self.client.get(f"/api/books?active_book={b['id']}&voice=am_michael").json()[0]['audioProgress']
        self.assertEqual(other['percent'],0)
        server.jobs[key]={'state':'error'}
        self.assertEqual(server.audio_progress(b,'am_puck')['state'],'error')
        self.assertEqual(server.audio_progress(b,'am_puck')['percent'],25)
        base=server.artifact(b['id'],1,'am_puck')
        Path(str(base)+'.json').write_text('{}')
        # A timing file alone must not report complete audio.
        self.assertEqual(server.audio_progress(b,'am_puck')['percent'],25)
        Path(str(base)+'.wav').write_bytes(b'cached audio')
        server.jobs.pop(key)
        p=server.audio_progress(b,'am_puck')
        self.assertEqual((p['percent'],p['complete'],p['state']),(100,2,'ready'))

    def test_delete_book_cancels_jobs_and_removes_only_that_book(self):
        b=server.parse_epub(self.epub());server.save(b)
        other=server.demo()
        path=server.folder(b['id'])
        (path/'0-am_michael.wav').write_bytes(b'audio')
        (path/'1-am_michael.partial.wav').write_bytes(b'partial audio')
        key=f"{b['id']}:0:am_michael"
        queued=f"{b['id']}:1:am_michael"
        server.jobs[key]={'state':'working'};server.jobs[queued]={'state':'queued'}
        result=self.client.delete(f"/api/books/{b['id']}")
        self.assertEqual(result.status_code,200)
        self.assertFalse(path.exists())
        self.assertNotIn(key,server.jobs);self.assertNotIn(queued,server.jobs)
        self.assertFalse(server.update_job(b['id'],key,{'state':'ready'}))
        server.synthesize(b['id'],1,'am_michael',queued)
        self.assertFalse(path.exists());self.assertNotIn(queued,server.jobs)
        self.assertEqual(self.client.get(f"/api/books/{b['id']}").status_code,404)
        self.assertEqual(self.client.get(f"/api/books/{other['id']}").status_code,200)
        self.assertEqual(len(self.client.get('/api/books').json()),1)
        self.assertEqual(self.client.delete('/api/books/invalid').status_code,404)
        self.assertEqual(self.client.delete(f"/api/books/{other['id']}",headers={'origin':'https://evil.example'}).status_code,403)
        self.assertTrue(server.folder(other['id']).exists())

    def test_archive_preserves_audio_highlights_and_generation(self):
        b=server.parse_epub(self.epub())
        b['highlights']=[{'text':'Saved passage','note':'Keep this note'}]
        server.save(b)
        path=server.folder(b['id'])/'0-am_michael.wav';path.write_bytes(b'keep audio')
        key=f"{b['id']}:1:am_michael";server.jobs[key]={'state':'queued'}
        self.assertFalse(self.client.get('/api/books').json()[0]['archived'])
        url=f"/api/books/{b['id']}"
        result=self.client.patch(url,json={'archived':True})
        self.assertEqual(result.status_code,200)
        self.assertTrue(self.client.get('/api/books').json()[0]['archived'])
        reloaded=self.client.get(url).json()
        self.assertTrue(reloaded['archived'])
        self.assertEqual(reloaded['highlights'],b['highlights'])
        self.assertEqual(reloaded['chapters'],b['chapters'])
        self.assertEqual(path.read_bytes(),b'keep audio')
        self.assertEqual(server.jobs[key]['state'],'queued')
        self.assertEqual(self.client.patch(url,json={'archived':False}).status_code,200)
        self.assertFalse(server.load(b['id'])['archived'])
        self.assertEqual(self.client.patch(url,json={}).status_code,422)
        self.assertEqual(self.client.patch('/api/books/invalid',json={'archived':True}).status_code,404)
        self.assertEqual(self.client.patch(url,json={'archived':True},headers={'origin':'https://evil.example'}).status_code,403)
        self.assertFalse(server.load(b['id'])['archived'])
        self.client.patch(url,json={'archived':True})
        self.assertEqual(self.client.delete(url).status_code,200)
        self.assertFalse(path.exists())

    def test_direct_text_selection_and_later_audio(self):
        import json
        b=server.demo();bid=b['id']
        text='Opening 🌿.\n\nThis is the selected paragraph.\n\nAnd part of the next.'
        b['chapters'][0]['text']=text;server.save(b)
        first=text.index('This');last=text.index('part')+4
        endpoint=f'/api/books/{bid}/highlights/selection'
        payload={'chapter':0,'voice':'am_michael','char_start':first,'char_end':last}
        r=self.client.post(endpoint,json=payload);self.assertEqual(r.status_code,200)
        h=r.json();self.assertEqual(h['text'],text[first:last])
        self.assertEqual((h['charStart'],h['charEnd']),(first,last))
        self.assertIsNone(h['start']);self.assertIsNone(h['end'])
        self.assertEqual(self.client.get(f"/api/books/{bid}/highlights/{h['id']}/clip").status_code,409)
        for kind in ['csv','md','html']:
            self.assertEqual(self.client.get(f'/api/books/{bid}/export/{kind}').status_code,200)
        words=[{'charStart':m.start(),'charEnd':m.end(),'start':i,'end':i+1} for i,m in enumerate(__import__('re').finditer(r'\S+',text))]
        t={'words':words,'duration':len(words)}
        stored=server.load(bid);server.attach_selection_audio(stored,0,'am_puck',t)
        self.assertIsNone(stored['highlights'][0]['start'])
        server.attach_selection_audio(stored,0,'am_michael',t);server.save(stored)
        attached=server.load(bid)['highlights'][0]
        self.assertEqual(attached['text'],text[first:last]);self.assertEqual(attached['id'],h['id'])
        self.assertEqual(attached['start'],2);self.assertEqual(attached['end'],9)
        base=server.artifact(bid,0,'am_michael')
        Path(str(base)+'.json').write_text(json.dumps(t));Path(str(base)+'.wav').write_bytes(b'audio')
        # Partial-word selections keep exact text; audio includes the touching words.
        self.client.delete(f"/api/books/{bid}/highlights/{h['id']}")
        payload.update(char_start=text.index('selected')+2,char_end=text.index('paragraph')+4)
        h=self.client.post(endpoint,json=payload).json()
        self.assertEqual(h['text'],'lected para')
        self.assertEqual((h['start'],h['end']),(5,7))
        before=len(server.load(bid)['highlights'])
        for bad in [{'char_start':9,'char_end':9},{'char_start':10,'char_end':2},
                    {'char_start':0,'char_end':99999},{'char_start':-1,'char_end':2},
                    {'char_start':10,'char_end':12},{'char_start':1.5,'char_end':3}]:
            self.assertIn(self.client.post(endpoint,json={**payload,**bad}).status_code,[400,422])
        self.assertEqual(self.client.post(endpoint,json=payload,headers={'origin':'https://evil.example'}).status_code,403)
        self.assertEqual(len(server.load(bid)['highlights']),before)

    def test_cross_origin_and_paths(self):
        self.assertEqual(self.client.post('/api/demo',headers={'origin':'https://evil.example'}).status_code,403)
        self.assertEqual(self.client.get('/api/books/invalid').status_code,404)

    def test_private_phone_access_requires_exact_host_and_owner(self):
        import json
        host='margin.example-tail.ts.net'
        config=server.DATA/'phone-access.json'
        headers={'host':host,'tailscale-user-login':'owner@example.com'}
        self.assertEqual(self.client.get('/api/books',headers=headers).status_code,403)
        config.write_text(json.dumps({'host':host,'login':'owner@example.com'}))
        self.assertEqual(self.client.get('/api/books',headers=headers).status_code,200)
        self.assertEqual(self.client.post('/api/demo',headers={**headers,'origin':'https://'+host}).status_code,200)
        for bad in [
            {'host':host},
            {**headers,'tailscale-user-login':'someone-else@example.com'},
            {**headers,'host':'another.example-tail.ts.net'},
            {**headers,'host':'evil.example'},
            {**headers,'tailscale-funnel-request':'?1'},
            {'host':'127.0.0.1:19483','tailscale-funnel-request':'?1'},
            {**headers,'host':'localhost:19483'},
            {'host':'localhost:19483','x-forwarded-host':host},
            {'host':'localhost:19483','tailscale-user-login':'someone-else@example.com'},
        ]:
            self.assertEqual(self.client.get('/api/books',headers=bad).status_code,403)
        for origin in ['https://evil.example','http://'+host,'null','http://127.0.0.1:19483']:
            self.assertEqual(self.client.post('/api/demo',headers={**headers,'origin':origin}).status_code,403)
        self.assertEqual(self.client.get('/api/books').status_code,200)
        self.assertEqual(self.client.post('/api/demo',headers={'origin':'http://testserver'}).status_code,200)
        # A malformed configuration must never widen access.
        for data in ['not json',json.dumps({'host':'*.ts.net','login':'owner@example.com'}),json.dumps({'host':host,'login':''})]:
            config.write_text(data)
            self.assertEqual(self.client.get('/api/books',headers=headers).status_code,403)



    def test_duplicate_highlights_are_idempotent_and_notes_survive(self):
        from concurrent.futures import ThreadPoolExecutor
        import json
        b=server.demo();bid=b['id'];text=b['chapters'][0]['text']
        t={'duration':20,'words':[{'start':0,'end':20,'charStart':0,'charEnd':len(text)}]}
        base=server.artifact(bid,0,'am_michael')
        Path(str(base)+'.json').write_text(json.dumps(t))
        Path(str(base)+'.wav').write_bytes(b'cached audio')
        endpoint=f'/api/books/{bid}/highlights'
        h=self.client.post(endpoint,json={'chapter':0,'at':10}).json()
        self.client.patch(endpoint+'/'+h['id'],json={'note':'Keep this thought'})
        def capture_again(_):
            return self.client.post(endpoint,json={'chapter':0,'at':10}).json()['id']
        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(set(pool.map(capture_again,range(8))),{h['id']})
        selected=self.client.post(endpoint+'/selection',json={'chapter':0,'voice':'am_puck','char_start':h['charStart'],'char_end':h['charEnd']}).json()
        self.assertEqual(selected['id'],h['id'])
        self.assertEqual(selected['note'],'Keep this thought')
        self.assertEqual(len(server.load(bid)['highlights']),1)
        # A contained selection reuses the existing passage, too.
        other=self.client.post(endpoint+'/selection',json={'chapter':0,'char_start':0,'char_end':2}).json()
        self.assertEqual(other['id'],h['id'])
        self.assertEqual(other['text'],text)
        rows=list(__import__('csv').reader(io.StringIO(self.client.get(f'/api/books/{bid}/export/csv').text.lstrip('\ufeff'))))
        self.assertEqual(len(rows),2)

    def test_legacy_duplicate_migration_preserves_notes_and_backup(self):
        import json
        b=server.demo();bid=b['id']
        h={'id':'first','chapter':0,'charStart':0,'charEnd':7,'voice':'am_michael','start':None,'end':None,'text':'We ofte','note':'One note'}
        b['highlights']=[h,{**h,'id':'second','note':'Two notes','voice':'am_puck','start':0,'end':1},{**h,'id':'third'}, {**h,'id':'elsewhere','charStart':20,'charEnd':27}]
        server.save(b)
        migrated=server.load(bid)
        self.assertEqual(len(migrated['highlights']),2)
        kept=migrated['highlights'][0]
        self.assertEqual(kept['id'],'first')
        self.assertEqual(kept['note'],'One note\n\nTwo notes')
        self.assertEqual((kept['start'],kept['end'],kept['voice']),(0,1,'am_puck'))
        backups=list((server.DATA/'backups'/'highlight-overlaps').glob('*.json'))
        self.assertEqual(len(backups),1)
        self.assertEqual(json.loads(backups[0].read_text()),b)
        self.assertEqual(server.load(bid),migrated)
        self.assertEqual(len(list(backups[0].parent.glob('*.json'))),1)

    def overlap_fixture(self):
        import json, re
        import numpy as np
        import soundfile as sf
        b=server.demo();text='zero one two\n\nthree four five six seven eight nine'
        b['chapters']=[{'title':'First','text':text},{'title':'Second','text':text}];b['highlights']=[];server.save(b)
        words=[{'charStart':m.start(),'charEnd':m.end(),'start':i,'end':i+1}
               for i,m in enumerate(re.finditer(r'\S+',text))]
        base=server.artifact(b['id'],0,'am_michael')
        Path(str(base)+'.json').write_text(json.dumps({'words':words,'duration':10}))
        sf.write(str(base)+'.wav',np.zeros(10*24000),24000)
        return b,words

    def test_bridge_combines_passages_notes_clip_and_exports(self):
        import csv, soundfile as sf
        b,words=self.overlap_fixture();url=f"/api/books/{b['id']}/highlights"
        def select(first,last,chapter=0):
            return self.client.post(url+'/selection',json={'chapter':chapter,'char_start':words[first]['charStart'],'char_end':words[last]['charEnd']}).json()
        a=select(1,2);other=select(5,6)
        self.client.patch(url+'/'+a['id'],json={'note':'First thought'})
        self.client.patch(url+'/'+other['id'],json={'note':'Second thought'})
        merged=select(2,5)
        self.assertEqual(merged['id'],a['id'])
        self.assertEqual(merged['mergedIds'],[other['id']])
        self.assertEqual(merged['text'],b['chapters'][0]['text'][words[1]['charStart']:words[6]['charEnd']])
        self.assertEqual(merged['note'],'First thought\n\nSecond thought')
        self.assertEqual((merged['start'],merged['end']),(1,7))
        stored=server.load(b['id'])['highlights'];self.assertEqual(len(stored),1)
        self.assertNotIn('mergedIds',stored[0])
        samples,sr=sf.read(io.BytesIO(self.client.get(url+'/'+merged['id']+'/clip').content))
        self.assertEqual(len(samples)/sr,6)
        # Adjacent offsets and matching offsets in another chapter stay separate.
        adjacent=self.client.post(url+'/selection',json={'chapter':0,'char_start':0,'char_end':words[1]['charStart']}).json()
        self.assertNotEqual(adjacent['id'],merged['id'])
        self.assertNotEqual(select(1,6,chapter=1)['id'],merged['id'])
        rows=list(csv.reader(io.StringIO(self.client.get(f"/api/books/{b['id']}/export/csv").text.lstrip('\ufeff'))))
        self.assertEqual(len(rows),4)
        self.assertEqual(rows[1][0],merged['text'])
        self.assertEqual(server.load(b['id'])['highlights'][0],stored[0])

    def test_edit_and_audio_capture_merge_overlaps(self):
        b,words=self.overlap_fixture();url=f"/api/books/{b['id']}/highlights"
        def select(first,last):
            return self.client.post(url+'/selection',json={'chapter':0,'char_start':words[first]['charStart'],'char_end':words[last]['charEnd']}).json()
        a=select(1,2);other=select(5,6)
        self.client.patch(url+'/'+a['id'],json={'note':'Earlier note'})
        result=self.client.patch(url+'/'+other['id'],json={'start_word':2,'end_word':5,'note':'Edited note'})
        self.assertEqual(result.status_code,200)
        merged=result.json()
        self.assertEqual(merged['id'],a['id']);self.assertEqual(merged['mergedIds'],[other['id']])
        self.assertEqual(merged['note'],'Earlier note\n\nEdited note')
        self.assertEqual((merged['start'],merged['end']),(1,6))
        captured=self.client.post(url,json={'chapter':0,'at':5}).json()
        self.assertEqual(captured['id'],a['id'])
        self.assertEqual(captured['text'],b['chapters'][0]['text'])
        self.assertEqual((captured['start'],captured['end']),(0,10))
        self.assertEqual(captured['note'],merged['note'])
        self.assertEqual(len(server.load(b['id'])['highlights']),1)

    def test_existing_overlap_chain_without_audio_and_mixed_voices(self):
        import json
        b=server.demo();text=b['chapters'][0]['text'];bid=b['id']
        def h(id,start,end,voice='am_michael'):
            return {'id':id,'chapter':0,'charStart':start,'charEnd':end,'text':text[start:end],
                    'voice':voice,'start':None,'end':None,'note':id}
        # Stored out of text order; the last item connects both existing pieces.
        b['highlights']=[h('middle',8,16),h('right',20,28,'am_puck'),h('left',0,9),h('bridge',15,21)]
        server.save(b)
        merged=server.load(bid)['highlights']
        self.assertEqual(len(merged),1);self.assertEqual(merged[0]['id'],'middle')
        self.assertEqual(merged[0]['text'],text[:28]);self.assertIsNone(merged[0]['start'])
        self.assertEqual(merged[0]['note'],'middle\n\nright\n\nleft\n\nbridge')
        backup=list((server.DATA/'backups'/'highlight-overlaps').glob('*.json'))
        self.assertEqual(json.loads(backup[0].read_text()),b)
        # Ready voices have different clocks; use one complete word map.
        b,words=self.overlap_fixture();url=f"/api/books/{b['id']}/highlights/selection"
        base=server.artifact(b['id'],0,'am_puck')
        slower=[{**w,'start':w['start']*10,'end':w['end']*10} for w in words]
        Path(str(base)+'.json').write_text(json.dumps({'words':slower,'duration':100}))
        Path(str(base)+'.wav').write_bytes(b'cached audio')
        for voice,first,last in [('am_michael',2,4),('am_puck',3,6)]:
            result=self.client.post(url,json={'chapter':0,'voice':voice,'char_start':words[first]['charStart'],'char_end':words[last]['charEnd']}).json()
        self.assertEqual(result['voice'],'am_michael')
        self.assertEqual((result['start'],result['end']),(2,7))
        self.assertEqual(len(server.load(b['id'])['highlights']),1)

if __name__=='__main__':unittest.main()
