import json
from pathlib import Path
import tempfile
import time
import unittest

from finder.engine import Engine
from finder.planner import build_plan
from test_engine import FixtureTools


class MangaWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.engine=Engine(self.temp.name,FixtureTools(),{})
    def tearDown(self):
        self.engine.pool.shutdown(wait=True)
        self.temp.cleanup()

    def test_reload_cleans_old_links_and_rebuilds_manga_groups(self):
        task=self.engine.create('Bloom','manga',start=False)
        dirty='https://pan.baidu.com/s/Book?pwd=zkhp】'
        self.engine._add(task['id'],[{'title':'Bloom manga','url':'https://baike.baidu.com/item/Bloom'},
                                   {'title':'Bloom manga','url':dirty}], 'web')
        saved=self.engine.get(task['id'])
        saved['candidates'][0]['manga']['page_type']='work'
        historical_share=next(r for r in saved['candidates'] if r['kind']=='share')
        historical_share.update(url=dirty,password='zkhp】')
        saved['manga_works']=[{'id':'stale','title':'Stale encyclopedia','versions':[]}]
        Path(self.temp.name,task['id']+'.json').write_text(json.dumps(saved),encoding='utf-8')
        restored=Engine(self.temp.name,FixtureTools())
        try:
            result=restored.get(task['id'])
            self.assertEqual(result['manga_works'],[])
            share=next(r for r in result['candidates'] if r['kind']=='share')
            self.assertEqual(share['url'],'https://pan.baidu.com/s/Book?pwd=zkhp')
            self.assertEqual(share['password'],'zkhp')
        finally:
            restored.pool.shutdown(wait=True)

    def test_malformed_discovery_url_is_skipped_without_breaking_task(self):
        task=self.engine.create('Bloom','manga',start=False)
        self.engine._add(task['id'],[{'title':'Bloom manga','url':'https://[invalid/book'},
                                    {'title':'Bloom manga','url':'https://reader.example/bloom'}],'web')
        self.assertEqual(len(self.engine.get(task['id'])['candidates']),1)

    def test_plan_preserves_routes_and_socials_with_translated_topic_queries(self):
        plan=build_plan('百合','manga',manga={'mode':'topic'})
        self.assertEqual(set(plan),{'web','forum','telegram','tieba','drive','aggregate'})
        for term in ["Girls' Love",'百合','weibo.com','x.com','bilibili.com','xiaohongshu.com','zhihu.com','douban.com']:
            self.assertTrue(any(term in q for q in plan['web']),term)

    def test_topic_retains_nonliteral_titles_and_survives_reload(self):
        task=self.engine.create('百合','manga',manga={'mode':'topic'},start=False)
        self.engine._add(task['id'],[{'title':'Bloom Into You manga', 'url':'https://example.org/manga/1', 'snippet':"Girls' Love fantasy"}], 'web')
        result=self.engine.get(task['id'])
        self.assertEqual(len(result['candidates']),1)
        self.assertEqual(len(result['manga_works']),1)
        restored=Engine(self.temp.name,FixtureTools())
        try:
            self.assertEqual(restored.get(task['id'])['manga_works'],result['manga_works'])
        finally:
            restored.pool.shutdown(wait=True)

    def test_provider_aliases_are_used_before_search_and_status_is_retained(self):
        class Tools(FixtureTools):
            def manga(self,task,**kwargs):
                return {'aliases':['Bloom Into You','やがて君になる'], 'sources':[{'name':'fixture','status':'ready'}],
                        'rows':[{'url':'https://example.org/manga/1','title':'Bloom Into You', 'manga':{'work_id':'md:one', 'title':'终将成为你','aliases':['Bloom Into You','终将成为你'], 'page_type':'work','identity':'source'}}]}
        self.engine.tools=Tools()
        task=self.engine.create('终将成为你','manga',start=False)
        self.engine._prepare_manga(task['id'],time.monotonic()+2)
        result=self.engine.get(task['id'])
        self.assertIn('Bloom Into You',result['discovered_aliases'])
        self.assertTrue(any('Bloom Into You' in q for q in result['plan']['web']))
        self.assertEqual(result['manga_sources'][0]['status'],'ready')
        self.assertEqual(len(result['manga_works']),1)

    def test_page_url_is_resolved_to_title_without_querying_url_as_book(self):
        class Tools(FixtureTools):
            def read(self,url,**kwargs):
                return {'url':url,'html':'<html><head><title>终将成为你 - 在线漫画阅读</title></head><body>漫画</body></html>'}
            def manga(self,task,**kwargs):
                self.last=task['query']
                return {'rows':[],'aliases':[],'sources':[]}
        tools=Tools()
        self.engine.tools=tools
        task=self.engine.create('https://example.org/book/1','manga',start=False)
        self.engine._prepare_manga(task['id'],time.monotonic()+2)
        result=self.engine.get(task['id'])
        self.assertEqual(tools.last,'终将成为你')
        self.assertEqual(result['seed_url'],'https://example.org/book/1')
        self.assertEqual(result['query'],'终将成为你')

    def test_rejects_invalid_options_and_local_url(self):
        for query,options in [('Book',{'mode':'invalid'}),('http://127.0.0.1/book',{}),('http://user:pass@example.org/book',{})]:
            with self.subTest(query=query), self.assertRaises(ValueError):
                self.engine.create(query,'manga',manga=options,start=False)

    def test_catalogue_failure_does_not_abort_existing_routes(self):
        from finder.model import ConnectorError
        class Tools(FixtureTools):
            def manga(self,task,**kwargs):
                raise ConnectorError('catalogue timeout','unavailable')
        self.engine.tools=Tools()
        self.engine.config.update(task_timeout=1,native_tieba=False)
        task=self.engine.create('Bloom','manga',start=False)
        self.engine.run(task['id'])
        result=self.engine.get(task['id'])
        self.assertFalse(result.get('error','').startswith('ConnectorError'))
        self.assertTrue(result['routes']['web']['executed_queries'])
        self.assertEqual(result['manga_sources'][0]['status'],'unavailable')

    def test_topic_page_discovers_manga_titles_without_literal_topic_name(self):
        class Tools(FixtureTools):
            def read(self,url,**kwargs):
                return {'url':url,'html':'<title>Yuri manga</title><p><a href="/series/bloom">Bloom Into You</a></p><a href="/account">Account</a>'}
        self.engine.tools=Tools()
        task=self.engine.create('百合','manga',manga={'mode':'topic'},start=False)
        self.engine._add(task['id'],[{'url':'https://example.org/tags/yuri','title':'Yuri manga','manga':{'page_type':'tag_list','tags':["Girls\' Love"],'tag_evidence':'source'}}],'web')
        self.engine._follow(task['id'],time.monotonic()+2,max_pages=1)
        rows=self.engine.get(task['id'])['candidates']
        self.assertTrue(any(x['url']=='https://example.org/series/bloom' for x in rows))
        self.assertFalse(any(x['url'].endswith('/account') for x in rows))

    def test_cancel_during_url_resolution_is_cancelled(self):
        from finder.model import ConnectorError
        engine=self.engine
        class Tools(FixtureTools):
            def read(self,url,**kwargs):
                engine.stops[task['id']].set()
                raise ConnectorError('cancelled','cancelled')
        self.engine.tools=Tools()
        task=self.engine.create('https://example.org/series/bloom','manga',start=False)
        self.engine.run(task['id'])
        result=self.engine.get(task['id'])
        self.assertEqual(result['status'],'cancelled')
        self.assertTrue(all(r['status']=='cancelled' for r in result['routes'].values()))
        self.assertTrue(all(c['status']=='cancelled' for c in result['routes']['web']['channels'].values()))

    def test_unresolved_url_finalizes_all_web_channels(self):
        from finder.model import ConnectorError
        class Tools(FixtureTools):
            def read(self,url,**kwargs):
                raise ConnectorError('unavailable','unavailable')
        self.engine.tools=Tools()
        task=self.engine.create('https://example.org/series/bloom','manga',start=False)
        self.engine.run(task['id'])
        result=self.engine.get(task['id'])
        self.assertEqual(result['status'],'partial')
        self.assertTrue(all(c['status']=='skipped' for c in result['routes']['web']['channels'].values()))

    def test_related_manga_sidebar_cannot_supply_current_work_progress(self):
        from finder.manga_pages import inspect_page
        row={'title':'Bloom manga','url':'https://example.org/manga/bloom','manga':{'page_type':'work'}}
        meta,_=inspect_page(row,'<title>Bloom manga</title><main>Latest Chapter 5</main><aside>Other Manga Chapter 100</aside>',row['url'],{})
        self.assertIsNone(meta['version']['highest_chapter'])
        meta,_=inspect_page(row,'<title>Bloom manga Chapter 5</title><aside>Other Manga Chapter 100</aside>',row['url'],{})
        self.assertEqual(meta['version']['highest_chapter'],5)

