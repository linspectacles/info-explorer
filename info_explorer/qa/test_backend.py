"""Offline Info backend and inherited transactional catalogue regressions."""
from contextlib import closing
import gzip
import bz2
import lzma
import os
import sqlite3
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from info_explorer import discovery_engine as d, search_engine as s, export_engine as e
from info_explorer.library_engine import LibraryError, Stopped


def node(manual, name, body='', **relations):
    return ('\x1f\nFile: '+manual+'.info, Node: '+name+''.join(', '+k+': '+v for k,v in relations.items())+'\n\n'+body+'\n').encode()


class InfoFixture(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.base=Path(self.tmp.name); self.root=self.base/'info'; self.root.mkdir()
        self.db=self.base/'cache'/'search.sqlite3'; self.stop=threading.Event()
        env=patch.dict(os.environ,{'INFOPATH':str(self.root)}); env.start(); self.addCleanup(env.stop)
    def write(self,name,content):
        p=self.root/name; p.write_bytes(content); return p
    def sample(self):
        self.write('dir',b'Info directory\n* Menu:\n\nUtilities\n* Foo: (foo). Demo utility.\n')
        return self.write('foo.info', node('foo','Top','* Help::',Next='Help',Up='(dir)')+node('foo','Help','unique needle and exact phrase',Prev='Top',Up='Top'))
    def scan(self,**kwargs):return s.scan(self.db,self.stop,**kwargs)
    def test_nodes_and_headers(self):
        self.sample(); result=self.scan(); self.assertEqual(result['total'],2)
        rows=s.catalogue(self.db); self.assertEqual([r['node'] for r in rows],['Top','Help'])
        self.assertEqual(rows[0]['section'],'Utilities'); self.assertEqual(rows[0]['description'],'Demo utility.')
        self.assertEqual(d.node_header(s.read_page(self.db,rows[0]['id']))['Next'],'Help')
        self.assertEqual(rows[0]['id'],d.node_identity(rows[0]['path'],'Top'))
    def test_native_dir_continuation_and_node_targets(self):
        self.write('dir',b'\x1f\nFile: dir, Node: Top\n* Menu:\n\nUtilities\n* Foo: (foo.info.gz).\n    A long manual description\n    continued here.\n\nProgramming\n* Detail: (foo)Help. Node-specific description.\n')
        self.write('foo.info.gz',gzip.compress(node('foo','Top')+node('foo','Help')+node('foo','Other')))
        self.scan(); rows={r['node']:r for r in s.catalogue(self.db)}
        self.assertEqual((rows['Top']['section'],rows['Top']['description']),('Utilities','A long manual description continued here.'))
        self.assertEqual((rows['Help']['section'],rows['Help']['description']),('Programming','Node-specific description.'))
        self.assertEqual(rows['Other']['description'],rows['Top']['description'])
        self.assertEqual([r['node'] for r in s.catalogue(self.db,section='Programming')],['Help'])
        self.assertEqual([r['node'] for r in s.catalogue(self.db,'Node-specific')],['Help'])
    def test_embedded_metadata_without_dir(self):
        preamble=b'INFO-DIR-SECTION Utilities\nSTART-INFO-DIR-ENTRY\n* Foo: (foo). Manual description.\nEND-INFO-DIR-ENTRY\n\nINFO-DIR-SECTION Programming\nSTART-INFO-DIR-ENTRY\n* Help: (foo)Help.\n    Native detail.\nEND-INFO-DIR-ENTRY\n'
        self.write('foo.info',preamble+node('foo','Top')+node('foo','Help'))
        self.scan(); rows={r['node']:r for r in s.catalogue(self.db)}
        self.assertEqual((rows['Help']['section'],rows['Help']['description']),('Programming','Native detail.'))
        self.assertEqual(rows['Top']['section'],'Utilities')
        report,_=s.acquisition_details(self.db); stats=report['metadata'][0]
        self.assertEqual((stats['state'],stats['embedded_entries'],stats['categorised'],stats['described']),('Missing',2,2,2))
    def test_metadata_absence_and_corrupt_dir(self):
        self.write('dir.gz',b'not gzip'); self.write('foo.info',node('foo','Top'))
        self.scan(); row=s.catalogue(self.db)[0]
        self.assertEqual((row['section'],row['description']),('Uncategorised',''))
        report,_=s.acquisition_details(self.db)
        self.assertEqual(report['metadata'][0]['state'],'Read failed')
        self.assertEqual(report['metadata'][0]['described'],0)
    def test_metadata_refresh_updates_cached_search(self):
        self.sample(); self.scan()
        self.write('dir',b'* Menu:\n\nNew Category\n* Foo: (foo). Updated description quux.\n')
        result=self.scan(); self.assertEqual(result['reused'],2); self.assertEqual(result['fts_updates'],2 if result['fts'] else 0)
        self.assertEqual(len(s.catalogue(self.db,'quux',section='New Category')),2)
        self.assertFalse(s.catalogue(self.db,'Demo utility'))
    @unittest.skipUnless(shutil.which('makeinfo') and shutil.which('install-info'),'GNU Info generation tools unavailable')
    def test_real_gnu_generated_info_and_directory(self):
        texi=self.base/'sample.texi'
        texi.write_text(r"""\input texinfo
@setfilename sample.info
@settitle Example
@dircategory Utilities
@direntry
* Example: (sample). This is a lengthy first line
  and a second line of native description.
@end direntry
@dircategory Programming
@direntry
* Example Detail: (sample)Detail. A node description.
@end direntry
@node Top
@top Example
@menu
* Detail::
@end menu
@node Detail
@chapter Detail
Real generated text.
@bye
""")
        source=self.root/'sample.info'
        subprocess.run(['makeinfo','--no-split','-o',str(source),str(texi)],check=True,capture_output=True,timeout=20)
        # First exercise genuine embedded metadata, without an installed dir.
        self.scan(); rows={r['node']:r for r in s.catalogue(self.db)}
        self.assertEqual((rows['Detail']['section'],rows['Detail']['description']),('Programming','A node description.'))
        self.assertIn('second line of native description.',rows['Top']['description'])
        # Then exercise GNU install-info's actual continuation-line layout.
        subprocess.run(['install-info',str(source),str(self.root/'dir')],check=True,capture_output=True,timeout=20)
        self.scan(); rows={r['node']:r for r in s.catalogue(self.db)}
        self.assertEqual((rows['Detail']['section'],rows['Detail']['description']),('Programming','A node description.'))
        self.assertEqual(rows['Top']['description'],'This is a lengthy first line and a second line of native description.')
        report,_=s.acquisition_details(self.db); stats=report['metadata'][0]
        self.assertEqual((stats['dir_entries'],stats['matched_dir_entries'],stats['categorised'],stats['described']),(2,2,2,2))

    def test_search_and_filter(self):
        self.sample(); self.scan(); self.assertEqual(s.catalogue(self.db,'needle')[0]['node'],'Help')
        self.assertEqual(s.catalogue(self.db,'"exact phrase"')[0]['node'],'Help')
        self.assertEqual(len(s.catalogue(self.db,'','Utilities')),2)
        self.assertEqual(s.catalogue(self.db,'','Missing'),[])
        self.assertEqual(s.catalogue(self.db,'hel')[0]['node'],'Help')
    def test_unchanged_reuse(self):
        self.sample(); self.scan(); result=self.scan(); self.assertEqual(result['reused'],2); self.assertEqual(result['fts_updates'],0)
    def test_node_removal_and_stable_id(self):
        p=self.sample(); self.scan(); ident=s.catalogue(self.db)[0]['id']; p.write_bytes(node('foo','Top','replacement'))
        result=self.scan(); self.assertEqual(result['removed'],1); self.assertEqual(s.catalogue(self.db)[0]['id'],ident)
        self.assertIn('replacement',s.read_page(self.db,ident)); self.assertEqual(s.catalogue(self.db,'needle'),[])
    def test_removed_source(self):
        p=self.sample(); self.scan(); p.unlink(); result=self.scan(); self.assertEqual(result['removed'],2); self.assertEqual(s.catalogue(self.db),[])
    def test_split_and_compressed(self):
        self.write('split.info.gz',gzip.compress(b'Preamble\n\x1f\nIndirect:\nsplit.info-1: 0\nsplit.info-2: 100\n\x1f\nTag Table:\n(Indirect)\n\x1f\nEnd Tag Table\n'))
        self.write('split.info-1.gz',gzip.compress(node('split','Top','first',Next='Second')))
        self.write('split.info-2.xz',lzma.compress(node('split','Second','second',Prev='Top')))
        result=self.scan(); self.assertEqual(result['total'],2); rows=s.catalogue(self.db)
        self.assertEqual(rows[1]['node'],'Second'); self.assertTrue(rows[1]['target'].endswith('split.info-2.xz'))
        self.assertIn('second',s.read_page(self.db,rows[1]['id']))
    def test_missing_split_preserves_previous(self):
        self.write('split.info',b'\x1f\nIndirect:\nsplit.info-1: 0\n\x1f\nTag Table:\n')
        part=self.write('split.info-1',node('split','Top','original')); self.scan(); old=self.db.read_bytes(); part.unlink()
        with self.assertRaises(LibraryError):self.scan()
        self.assertEqual(self.db.read_bytes(),old)
    def test_bzip_and_legacy_encoding(self):
        self.write('legacy.info.bz2',bz2.compress(b'\x1f\nFile: legacy.info, Node: Top\n\nCaf\xe9\n'))
        self.scan(); self.assertIn('Café',s.read_page(self.db,s.catalogue(self.db)[0]['id']))
    def test_corrupt_manual_retained_when_other_readable(self):
        p=self.sample(); self.write('bar.info',node('bar','Top','other')); self.scan(); p.write_bytes(b'invalid')
        result=self.scan(); self.assertEqual(result['retained'],2); self.assertTrue(result['warnings']); self.assertEqual(len(s.catalogue(self.db)),3)
    def test_cancel_preserves_previous(self):
        self.sample(); self.scan(); old=self.db.read_bytes()
        def progress(stage,current,total):
            if stage=='Indexing Info nodes':self.stop.set()
        with self.assertRaises(Stopped): self.scan(progress=progress)
        self.assertEqual(self.db.read_bytes(),old)
    def test_source_changes_before_indexing_preserve_previous(self):
        p=self.sample(); self.scan(); old=self.db.read_bytes(); original=s.discover
        def discover(*args):
            result=original(*args); p.write_bytes(node('foo','Top','changed')); return result
        with patch.object(s,'discover',side_effect=discover):
            with self.assertRaises(LibraryError):self.scan()
        self.assertEqual(self.db.read_bytes(),old)
    def test_cache_in_info_tree_rejected(self):
        self.sample(); bad=self.root/'cache'/'search.sqlite3'
        with self.assertRaises(LibraryError):s.scan(bad,self.stop)
        self.assertFalse(bad.exists())
    def test_path_order_and_default_insertion(self):
        with patch.dict(os.environ,{'INFOPATH':'/a::/b'}):
            self.assertEqual(d.manual_paths(),[Path('/a'),*map(Path,d.DEFAULT_ROOTS),Path('/b')])
    def test_reference_formats(self):
        for text,expected in [('* Help::',('','Help')),('*note Help: (foo)Help.',('foo','Help')),('*note Foo: (foo).',('foo','Top')),('*Note Long\n Name::',('','Long Name')),('*note label: (foo.info)\n Help.',('foo','Help'))]:
            match=d.REFERENCE_RE.search(text); self.assertIsNotNone(match,text); self.assertEqual(d.reference_target(match.group()),expected)
    def test_reference_resolution(self):
        self.sample(); self.scan(); rows=s.catalogue(self.db)
        self.assertEqual(s.reference_record(rows,'foo','Help')['node'],'Help')
        self.assertIsNone(s.reference_record(rows,'foo','Unknown'))
    def test_directory_metadata_across_roots_and_precedence(self):
        self.write('dir',b'* Menu:\n\nFirst Category\n* Foo: (native). First description.\n')
        second=self.base/'second'; second.mkdir()
        (second/'renamed.info').write_bytes(node('native','Top')+node('native','Help'))
        (second/'dir').write_bytes(b'* Menu:\n\nSecond Category\n* Foo: (renamed). Second description.\n')
        with patch.dict(os.environ,{'INFOPATH':f'{self.root}:{second}'}):
            self.scan()
            rows=s.catalogue(self.db)
            self.assertEqual(len(rows),2)
            self.assertTrue(all((r['section'],r['description'])==('First Category','First description.') for r in rows))
            self.assertEqual(len(s.catalogue(self.db,'First description',section='First Category')),2)
            report,_=s.acquisition_details(self.db)
            self.assertEqual(report['metadata'][0]['matched_dir_entries'],1)
            self.assertEqual(report['metadata'][0]['manuals'],0)
            self.assertEqual(report['metadata'][1]['manuals'],1)
        with patch.dict(os.environ,{'INFOPATH':f'{second}:{self.root}'}):
            self.scan()
            self.assertTrue(all(r['section']=='Second Category' for r in s.catalogue(self.db)))
    def test_dir_after_manual_root(self):
        self.write('foo.info',node('foo','Top'))
        second=self.base/'second'; second.mkdir()
        (second/'dir').write_bytes(b'* Menu:\n\nUtilities\n* Foo: (foo).\n    Later description.\n')
        with patch.dict(os.environ,{'INFOPATH':f'{self.root}:{second}'}):
            self.scan()
        row=s.catalogue(self.db)[0]
        self.assertEqual((row['section'],row['description']),('Utilities','Later description.'))
    def test_native_identity_and_reference_precedence(self):
        self.write('alias.info',node('native','Top','*note label: (other)Help, then continue.')+node('native','Help'))
        self.write('different.info',node('other','Help','external'))
        second=self.base/'second'; second.mkdir()
        (second/'native.info').write_bytes(node('native','Help','second root'))
        with patch.dict(os.environ,{'INFOPATH':f'{self.root}:{second}'}):
            self.scan()
            rows=s.catalogue(self.db)
            report,_=s.acquisition_details(self.db)
            self.assertEqual(s.reference_record(rows,'native','Help',report['roots'])['name'],'alias')
            self.assertEqual(s.reference_record(rows,'alias.info.gz','Help')['native_name'],'native')
            current=s.reference_record(rows,'alias','Top')
            self.assertTrue(s.reference_name_matches(current,'native'))
            match=d.REFERENCE_RE.search(s.read_page(self.db,current['id']))
            self.assertEqual(d.reference_target(match.group()),('other','Help'))
            self.assertEqual(s.reference_record(rows,*d.reference_target(match.group()))['name'],'different')
    @unittest.skipUnless(shutil.which('makeinfo'),'GNU makeinfo unavailable')
    def test_generated_comma_terminated_reference(self):
        texi=self.base/'refs.texi'
        texi.write_text(r"""\input texinfo
@setfilename refs.info
@settitle References
@node Top
@top References
@menu
* Detail::
@end menu
@node Detail
@chapter Detail
See @ref{Top,the top}, then continue.
@bye
""")
        source=self.root/'refs.info'
        subprocess.run(['makeinfo','--no-split','-o',str(source),str(texi)],check=True,capture_output=True,timeout=20)
        self.scan()
        rows=s.catalogue(self.db)
        body=s.read_page(self.db,s.reference_record(rows,'refs','Detail')['id'])
        self.assertIn('the top: Top,',body)
        match=d.REFERENCE_RE.search(body)
        self.assertEqual(d.reference_target(match.group()),('','Top'))
        self.assertEqual(s.reference_record(rows,'refs',d.reference_target(match.group())[1])['node'],'Top')
    def test_dotted_and_numbered_manual_discovery(self):
        self.write('example.v2',node('example.v2','Top'))
        self.write('version-2',node('version-2','Top'))
        self.write('not-a-manual.txt',b'Ordinary unrelated text.')
        self.write('split',b'\x1f\nIndirect:\nsplit-1: 0\n\x1f\nTag Table:\n')
        self.write('split-1',node('split','Top'))
        hidden=self.root/'nested'; hidden.mkdir(); (hidden/'nested.info').write_bytes(node('nested','Top'))
        result=self.scan()
        self.assertEqual({r['name'] for r in s.catalogue(self.db)},{'example.v2','version-2','split'})
        self.assertEqual(result['failed_sources'],0)
    def test_new_source_failure_totals(self):
        self.sample(); self.scan()
        bad=self.write('corrupt.info.gz',b'not gzip')
        result=self.scan(); self.assertEqual(result['failed_sources'],1)
        self.assertEqual(result['failed'],0) # node failures are a distinct count
        report,_=s.acquisition_details(self.db)
        self.assertEqual(report['counts']['failed_sources'],1)
        self.assertTrue(any(x['path']==str(bad) and x['state']=='Source failed' for x in report['outcomes']))
        self.assertTrue(s.validation(self.db)['usable'])
    def test_only_failed_source_preserves_previous_and_reports_failure(self):
        original=self.sample(); self.scan(); before=self.db.read_bytes()
        original.write_bytes(b'corrupt')
        with self.assertRaises(LibraryError):self.scan()
        self.assertEqual(self.db.read_bytes(),before)
        _,attempt=s.acquisition_details(self.db)
        self.assertEqual(attempt['failed_sources'],1)
        self.assertEqual(attempt['counts']['failed_sources'],1)
        self.assertTrue(any(x['state']=='Source failed' for x in attempt['outcomes']))
    def test_duplicate_node_rejected(self):
        with self.assertRaises(ValueError):d.parse_nodes(node('foo','Top')+node('foo','Top'))
    def test_worker_envelope_and_history(self):
        self.sample(); self.scan(); result=s.execute_read(self.db,'search',('', '', None, False, None),self.stop)
        ident=result['rows'][0]['id']; page=s.execute_read(self.db,'page',(ident,result['key']),self.stop)
        self.assertIn('Top',page['body']); self.assertEqual(page['key'],result['key'])
        history,pos=s.commit_history([], -1, ident); self.assertEqual((history,pos),([ident],0))
    def test_fallback_search(self):
        self.sample(); self.scan()
        with closing(sqlite3.connect(self.db)) as db, db:
            import json
            db.execute('DROP TABLE manual_fts'); report=json.loads(db.execute('SELECT report FROM acquisition').fetchone()[0]); report['counts']['fts']=False
            db.execute('UPDATE acquisition SET report=?',(json.dumps(report),))
        self.assertEqual(s.catalogue(self.db,'needle')[0]['node'],'Help')
        self.assertEqual(s.catalogue(self.db,'hel')[0]['node'],'Help')

if __name__=='__main__':unittest.main()
