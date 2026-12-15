import tempfile
import unittest
from finder.engine import Engine
from finder.manga import normalize_options
from finder.manga_pages import inspect_page
from finder.model import ConnectorError
from test_engine import FixtureTools


class MangaInspectionTests(unittest.TestCase):
    def setUp(self):
        self.task={'kind':'manga','query':'Bloom','manga':normalize_options()}
        self.row={'id':'one','title':'Bloom manga','url':'https://reader.example/manga/bloom','manga':{'title':'Bloom','page_type':'work'}}

    def test_directory_ignores_sidebar_and_cross_site_chapter_links(self):
        html='<title>Bloom manga</title><main><a href="/chapter/bloom/1">Chapter 1</a></main>'
        html+='<aside><a href="/chapter/other/100">Chapter 100</a></aside><a href="https://ads.example/chapter/1">Chapter 1</a>'
        meta,_=inspect_page(self.row,html,self.row['url'],self.task)
        check=meta['entry_checks'][self.row['url']]
        self.assertEqual(check['state'],'directory')
        self.assertEqual(check['chapter_url'],'https://reader.example/chapter/bloom/1')
        self.assertEqual(check['cost'],'unknown')

    def test_wrong_page_title_cannot_supply_reading_or_free_evidence(self):
        html='<title>Different Work manga 免费阅读 Chapter 100</title><div class="reader"><img src="/1.jpg"></div>'
        meta,_=inspect_page(self.row,html,self.row['url'],self.task)
        self.assertIn('page_title_mismatch',meta['quality_flags'])
        self.assertEqual(meta['entry_checks'][self.row['url']]['state'],'mismatch')
        self.assertEqual(meta['entry_checks'][self.row['url']]['cost'],'unknown')

    def test_reader_markup_and_payment_are_separate_from_image_verification(self):
        url='https://reader.example/chapter/bloom/1'
        html='<title>Bloom Chapter 1</title><div class="reader"><p>本章需付费</p><img src="/1.jpg"></div>'
        meta,_=inspect_page(self.row,html,url,self.task)
        check=meta['entry_checks'][url]
        self.assertEqual(check['state'],'paywall')
        self.assertEqual(check['cost'],'paid')
        self.assertFalse(check['images_verified'])
        free=html.replace('本章需付费','本章免费阅读')
        meta,_=inspect_page(self.row,free,url,self.task)
        check=meta['entry_checks'][url]
        self.assertEqual(check['state'],'chapter_page')
        self.assertEqual(check['cost'],'claimed_free')
        self.assertFalse(check['images_verified'])

    def test_empty_javascript_reader_is_unverified_and_login_has_own_state(self):
        url='https://reader.example/chapter/bloom/1'
        meta,_=inspect_page(self.row,'<title>Bloom Chapter 1</title><div id="reader"></div><script>loadImages()</script>',url,self.task)
        self.assertEqual(meta['entry_checks'][url]['state'],'unverified')
        meta,_=inspect_page(self.row,'<title>Login</title><p>Sign in to read this chapter</p><input type="password">',url,self.task)
        self.assertEqual(meta['entry_checks'][url]['state'],'login_required')

    def test_generic_site_title_and_tag_lists_do_not_create_identity_conflicts(self):
        row={**self.row,'manga':{'title':'Bloom','page_type':'work','work_id':'md:one'}}
        meta,_=inspect_page(row,'<title>MangaDex - Read Manga Online</title>',row['url'],self.task)
        self.assertEqual(meta['entry_checks'][row['url']]['state'],'unverified')
        self.assertNotIn('page_title_mismatch',meta['quality_flags'])
        for title in ['ComicWalker','MangaDex - Read Manga Online for Free','Example Reader - Read Comics Online']:
            meta,_=inspect_page(row,'<title>'+title+'</title><div id="app"></div>',row['url'],self.task)
            self.assertEqual(meta['entry_checks'][row['url']]['state'],'unverified',title)
            self.assertNotIn('page_title_mismatch',meta['quality_flags'])
        meta,_=inspect_page(row,'<title>ComicWalker</title><div class="reader"><h1>Read Manga Online</h1><img src="/ad.jpg"></div>',row['url'],self.task)
        self.assertEqual(meta['entry_checks'][row['url']]['state'],'unverified')
        self.assertNotIn('page_title_mismatch',meta['quality_flags'])
        row['manga']['page_type']='tag_list'
        meta,_=inspect_page(row,'<title>Girls Love - Manga List</title>',row['url'],self.task)
        self.assertNotIn('page_title_mismatch',meta['quality_flags'])

    def test_sidebar_paywall_and_unrelated_chapters_supply_no_evidence(self):
        html='<title>Bloom Chapter 1</title><main class="reader"><img src="/page.jpg"></main><aside>本章需付费</aside>'
        meta,_=inspect_page(self.row,html,self.row['url'],self.task)
        self.assertEqual(meta['entry_checks'][self.row['url']]['cost'],'unknown')
        html='<title>Bloom manga</title><a href="/chapter/other/1">Chapter 1</a><a href="http://user:pass@reader.example/chapter/bloom/1">Chapter 1</a>'
        meta,_=inspect_page(self.row,html,self.row['url'],self.task)
        self.assertEqual(meta['entry_checks'][self.row['url']]['state'],'unverified')


class MangaEntryWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.reads=[]
        reads=self.reads
        class Tools(FixtureTools):
            def read(self,url,**kwargs):
                reads.append(url)
                if '/chapter/' in url:
                    return {'url':url,'html':'<title>Bloom Chapter 1</title><div class="reader"><img src="/page.jpg"></div>'}
                return {'url':url,'html':'<title>Bloom manga</title><a href="/chapter/bloom/1">Chapter 1</a>'}
        self.engine=Engine(self.temp.name,Tools())
        self.task=self.engine.create('Bloom','manga',start=False)
        self.engine._add(self.task['id'],[{'title':'Bloom manga','url':'https://reader.example/manga/bloom'}],'web')
        self.engine.tasks[self.task['id']]['status']='completed'
        self.row=self.engine.get(self.task['id'])['candidates'][0]

    def tearDown(self):
        self.engine.pool.shutdown(wait=True)
        self.temp.cleanup()

    def test_check_reads_one_directory_and_one_chapter_and_persists(self):
        result=self.engine.check_manga(self.task['id'],self.row['id'],self.row['url'])
        self.assertEqual(self.reads,['https://reader.example/manga/bloom','https://reader.example/chapter/bloom/1'])
        check=result['manga_works'][0]['versions'][0]['entry_check']
        self.assertEqual(result['manga_check_revision'],1)
        self.assertEqual(check['chapter_state'],'chapter_page')
        self.assertEqual(check['cost'],'unknown')
        restored=Engine(self.temp.name,FixtureTools())
        try:
            self.assertEqual(restored.get(self.task['id'])['manga_works'][0]['versions'][0]['entry_check'],check)
        finally:
            restored.pool.shutdown(wait=True)

    def test_arbitrary_url_cannot_be_submitted_as_a_stored_version(self):
        with self.assertRaises(ValueError):
            self.engine.check_manga(self.task['id'],self.row['id'],'https://elsewhere.example/private')
        self.assertEqual(self.reads,[])

    def test_chapter_timeout_keeps_directory_evidence(self):
        original=self.engine.tools.read
        def read(url,**kwargs):
            if '/chapter/' in url:
                raise ConnectorError('timeout','unavailable')
            return original(url,**kwargs)
        self.engine.tools.read=read
        result=self.engine.check_manga(self.task['id'],self.row['id'],self.row['url'])
        check=result['manga_works'][0]['versions'][0]['entry_check']
        self.assertEqual(check['state'],'directory')
        self.assertEqual(check['chapter_state'],'unavailable')
        self.assertEqual(result['status'],'completed')

    def test_selected_language_only_receives_inspection_and_paid_evidence(self):
        live=self.engine.tasks[self.task['id']]['candidates'][0]
        live['manga']['versions']=[{'url':live['url']+'?lang=en','language':'en'}, {'url':live['url']+'?lang=ja','language':'ja'}]
        self.engine._save(self.task['id'])
        self.engine.tools.read=lambda url,**kw:{'url':url,'html':'<title>Bloom Chapter 1</title><main class="reader">本章需付费<img src="/page.jpg"></main>'}
        result=self.engine.check_manga(self.task['id'],live['id'],live['url']+'?lang=en')
        versions={v['language']:v for v in result['manga_works'][0]['versions']}
        self.assertEqual(versions['en']['cost'],'paid')
        self.assertEqual(versions['ja']['cost'],'unknown')
        self.assertNotIn('entry_check',versions['ja'])
