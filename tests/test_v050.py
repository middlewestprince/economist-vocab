import json
import plistlib
import struct
import zlib
from pathlib import Path

import pymupdf as fitz
import pytest

from economist_vocab.db import Database
from economist_vocab.longman import Longman, body_entries, entry_record
from economist_vocab.papers import import_paper, resolve_paper
from test_api import CARD
from test_sources import library
from economist_vocab.sources import import_source


def dictionary(tmp):
    root=tmp/'LDOCE5.dictionary'; resources=root/'Contents/Resources';resources.mkdir(parents=True)
    (root/'Contents/Info.plist').write_bytes(plistlib.dumps({'CFBundleIdentifier':'LDOCE5'}))
    xml=b'<d:entry xmlns:d="http://www.apple.com/DTDs/DictionaryService-1.0.rng" id="test" d:title="synthetic"><div class="Sense" id="one"><span class="DEF">An invented definition.</span><span class="DEF"><span class="cn_txt">Synthetic translation.</span></span></div><script>never execute</script></d:entry>'
    raw=struct.pack('<I',len(xml))+xml;payload=zlib.compress(raw);length=len(payload)+8
    body=bytearray(96);body.extend(struct.pack('<III',length,length-4,len(raw))+payload);struct.pack_into('<I',body,64,len(body)-64)
    (resources/'Body.data').write_bytes(body)
    fields=b''.join(struct.pack('<H',len(s.encode('utf-16-le')))+s.encode('utf-16-le') for s in ['synthetic']*3+['',''])
    record=struct.pack('<IIH',0,32,0)+fields
    section=struct.pack('<IIHHH',len(record)+10,len(record)+6,1,0,len(record))+record
    keys=bytearray(96);keys.extend(section);struct.pack_into('<I',keys,64,len(keys)-64)
    (resources/'KeyText.data').write_bytes(keys)
    return root


def test_dictionary_build_lookup_and_atomic_rebuild(tmp_path):
    bundle=dictionary(tmp_path); lookup=Longman(tmp_path/'index.sqlite3')
    assert lookup.build(bundle)['entries']==1
    result=lookup.lookup('  SYNTHETIC ')
    assert len(result['candidates'])==1
    assert result['candidates'][0]['definition_zh']=='Synthetic translation.'
    assert 'never execute' not in result['entries'][0]['text']
    before=lookup.index.read_bytes()
    (bundle/'Contents/Resources/Body.data').write_bytes(b'broken')
    with pytest.raises(ValueError): lookup.build(bundle)
    assert lookup.index.read_bytes()==before
    assert lookup.lookup('unknown')['entries']==[]


def test_dictionary_rejects_corrupt_block(tmp_path):
    bundle=dictionary(tmp_path);body=bytearray((bundle/'Contents/Resources/Body.data').read_bytes());body[-2]^=0xff
    with pytest.raises((ValueError,zlib.error)): list(body_entries(body))


def test_libraries_count_independently_and_reject_cross_merge(tmp_path):
    db=Database(tmp_path/'db.sqlite3');db.put_source({'id':'s'})
    for collection in ['economist','papers']:
        for i in range(51):
            a={'text':'same','source_id':'s','card':CARD,'collection':collection};op=f'{collection}-{i}'
            db.prepare(op,op,a,{'quote':'Invented sentence.'});db.complete(op)
        assert len(db.entries(batch=1,collection=collection))==50
        assert len(db.entries(batch=2,collection=collection))==1
    other=db.entries(collection='papers')[0]['id']
    with pytest.raises(ValueError): db.prepare('wrong','wrong',dict(a,collection='economist'),{},other)
    with pytest.raises(ValueError): db.prepare('papers-0','other',dict(a,collection='economist'),{})
    assert len(db.duplicates('same','economist'))==51


def test_pdf_only_import_dedup_and_columns(tmp_path):
    pdf=tmp_path/'example.pdf'
    doc=fitz.open();page=doc.new_page()
    page.insert_text((40,80),'A synthetic experiment endures.');page.insert_text((320,80),'This unrelated column stays separate.')
    doc.save(pdf);doc.close()
    source=import_paper(pdf,tmp_path/'sources')
    assert import_paper(pdf,tmp_path/'sources')['id']==source['id']
    with fitz.open(source['pdf']) as d:
        rects=[list(r*~d[0].transformation_matrix) for r in d[0].search_for('endures')]
    r=resolve_paper(source,'endures',0,rects)
    assert r['status']=='matched'
    assert r['candidates'][0]['quote']=='A synthetic experiment endures.'


def test_scanned_pdf_is_rejected(tmp_path):
    doc=fitz.open();doc.new_page();path=tmp_path/'scan.pdf';doc.save(path);doc.close()
    with pytest.raises(ValueError,match='文字层'): import_paper(path,tmp_path/'sources')


def test_paper_upload_enable_and_two_attachments(tmp_path):
    from fastapi.testclient import TestClient
    from economist_vocab.app import create_app
    from economist_vocab.config import Paths
    paths=Paths(tmp_path/'app',tmp_path/'library');app=create_app(paths,object());c=TestClient(app)
    headers={'Authorization':'Bearer '+paths.token_path.read_text()}
    doc=fitz.open();doc.new_page().insert_text((50,80),'A synthetic paper endures.');pdf=tmp_path/'paper.pdf';doc.save(pdf);doc.close()
    r=c.post('/api/papers/upload?title=Sample',headers=headers,content=pdf.read_bytes());assert r.status_code==200,r.text
    source=r.json()
    for key in ['ABCD2345','BCDE3456']:
        r=c.post('/api/papers/enable',headers=headers,json={'pdf_path':str(pdf),'attachment_key':key});assert r.status_code==200,r.text
        assert r.json()['id']==source['id']
        assert app.state.db.bound(source['id'],key)
    assert len(c.get('/api/papers',headers=headers).json())==1
    assert c.get('/api/plugin/sources',headers=headers).json()==[]


def test_ai_sense_ids_are_checked_against_dictionary(tmp_path,monkeypatch):
    import asyncio,httpx
    from economist_vocab.ai import Tutor
    from economist_vocab.config import Paths
    paths=Paths(tmp_path/'app',tmp_path/'library');paths.initialize();paths.save_settings({'api_key_configured':True})
    monkeypatch.setattr('economist_vocab.ai.get_key',lambda:'synthetic')
    original=httpx.AsyncClient
    def handler(request):
        data=json.loads(request.content);payload=json.loads(data['messages'][1]['content'])
        assert payload['dictionary_candidates']==[{'id':'real','definition_en':'Synthetic sense.'}]
        return httpx.Response(200,json={'choices':[{'message':{'content':json.dumps(dict(CARD,selected_sense_ids=['fake']))}}]})
    monkeypatch.setattr('economist_vocab.ai.httpx.AsyncClient',lambda **kw:original(transport=httpx.MockTransport(handler),**kw))
    with pytest.raises(ValueError,match='无效朗文义项'):
        asyncio.run(Tutor(paths).explain('word','A word.',[{'id':'real','definition_en':'Synthetic sense.'}]))


def test_mixed_pdf_backup_restores_and_keeps_bindings(tmp_path, library):
    import subprocess,sys
    from economist_vocab.app import create_app
    from economist_vocab.config import Paths
    paths=Paths(tmp_path/'app',library);app=create_app(paths,object())
    economist=import_source(library,paths.sources,'2026-01-01');app.state.db.put_source(economist)
    doc=fitz.open();doc.new_page().insert_text((50,80),'Synthetic paper.');pdf=tmp_path/'p.pdf';doc.save(pdf);doc.close()
    source=import_paper(pdf,paths.sources);app.state.db.put_source(source);app.state.db.bind(source['id'],'ABCD2345')
    backup=app.state.backup();home=tmp_path/'restored'
    r=subprocess.run([sys.executable,'-m','economist_vocab','restore','--home',str(home),'--backup',str(backup)],capture_output=True,text=True)
    assert r.returncode==0,r.stderr
    db=Database(home/'vocab.sqlite3');assert db.bound(source['id'],'ABCD2345');assert Path(db.source(source['id'])['pdf']).is_file();assert Path(db.source(economist['id'])['epub']).is_file();assert len(db.sources())==2


def test_cross_page_phrase_keeps_authentic_sentence(tmp_path):
    doc=fitz.open();doc.new_page().insert_text((40,80),'A synthetic paper can');doc.new_page().insert_text((40,80),'endure through careful planning.')
    path=tmp_path/'cross.pdf';doc.save(path);doc.close();source=import_paper(path,tmp_path/'sources')
    with fitz.open(source['pdf']) as d:
        first=[list(r*~d[0].transformation_matrix) for r in d[0].search_for('can')]
        second=[list(r*~d[1].transformation_matrix) for r in d[1].search_for('endure')]
    r=resolve_paper(source,'can endure',0,first,second)
    assert r['status']=='matched' and r['candidates'][0]['quote']=='A synthetic paper can endure through careful planning.'
