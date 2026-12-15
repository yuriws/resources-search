import unittest
from finder import manga


class MangaDomainTests(unittest.TestCase):
    def test_reader_brand_suffix_is_not_mistaken_for_a_second_work(self):
        for query,title in [('Bloom','Bloom manga | Manga Reader'),('终将成为你','终将成为你漫画_动漫之家漫画网')]:
            task={'query':query,'manga':manga.normalize_options()}
            row={'title':title,'url':'https://reader.example/book'}
            self.assertNotEqual(manga.assess_manga(row,task)['match_level'],'low')

    def test_mixed_titles_are_low_confidence_but_translated_aliases_are_allowed(self):
        task={'kind':'manga','query':'终将成为你','discovered_aliases':['Bloom Into You'],'manga':manga.normalize_options()}
        row={'id':'mixed','title':'终将成为你漫画免费阅读_顾芒陆承洲漫画免费阅读_全文阅读','url':'https://example.org/book'}
        row.update(manga.assess_manga(row,task))
        self.assertEqual(row['match_level'],'low')
        self.assertIn('mixed_titles',row['manga']['quality_flags'])
        self.assertEqual(manga.group_works([row],task),[])
        other={**row,'manga':{},'title':'终将成为你漫画免费阅读_顾芒陆承洲漫画完整版在线看_高清漫画资源网'}
        self.assertEqual(manga.assess_manga(other,task)['match_level'],'low')
        good={**row,'manga':{},'title':'终将成为你漫画_Bloom Into You manga_漫画免费阅读'}
        good.update(manga.assess_manga(good,task))
        self.assertNotEqual(good['match_level'],'low')

    def test_stale_encyclopedia_type_is_corrected(self):
        task={'query':'Bloom','manga':manga.normalize_options()}
        row={'title':'Bloom manga','url':'https://baike.baidu.com/item/Bloom','manga':{'page_type':'work'}}
        row.update(manga.assess_manga(row,task))
        self.assertEqual(row['manga']['page_type'],'discussion')
        self.assertEqual(manga.group_works([row],task),[])

    def test_free_versions_precede_official_links_even_with_less_progress(self):
        task={'query':'Bloom','manga':manga.normalize_options()}
        versions=[
            {'url':'https://publisher.example/paid','entry_role':'official','cost':'paid','cost_evidence':'Price listed','highest_chapter':100},
            {'url':'https://publisher.example/book','entry_role':'official','highest_chapter':99},
            {'url':'https://reader.example/book','entry_role':'reading_directory','highest_chapter':40},
            {'url':'https://reader.example/free','cost':'free','cost_evidence':'Chapters available without payment','highest_chapter':20},
            {'url':'https://publisher.example/free','entry_role':'official','cost':'free','cost_evidence':'Free chapters','highest_chapter':30}]
        row={'id':'a','title':'Bloom','url':'https://example.org/book','manga':{'versions':versions}}
        ranked=manga.group_works([row],task)[0]['versions']
        self.assertEqual([v['url'] for v in ranked],[versions[i]['url'] for i in (4,3,2,1,0)])

    def test_free_word_and_directory_do_not_prove_free_reading(self):
        task={'query':'Bloom','manga':manga.normalize_options()}
        rows=[{'id':'md','title':'Bloom','url':'https://mangadex.org/title/one','provider':'MangaDex'},
              {'id':'claim','title':'Bloom 免费阅读','url':'https://example.org/bloom'},
              {'id':'name','title':'Free Life Fantasy manga','url':'https://example.org/name'},
              {'id':'fake','title':'Bloom','url':'https://example.org/fake','manga':{'version':{'cost':'free'}}}]
        versions={v['row_id']:v for w in manga.group_works(rows,task) for v in w['versions']}
        self.assertEqual(versions['md']['entry_role'],'reading_directory')
        self.assertEqual(versions['md']['cost'],'unknown')
        self.assertEqual(versions['claim']['cost'],'claimed_free')
        self.assertEqual(versions['name']['cost'],'unknown')
        self.assertEqual(versions['fake']['cost'],'unknown')
        for title in ['Bloom - no free chapters','Bloom non-free manga','Bloom 不提供免费阅读']:
            with self.subTest(title=title):
                entry=manga.reading_entry({}, {'title':title,'url':'https://example.org/book'})
                self.assertEqual(entry['cost'],'unknown')
        for title in ['Bloom 免费章节','Bloom 免费试读','Bloom 免费下拉式阅读']:
            with self.subTest(title=title):
                entry=manga.reading_entry({'entry_role':'official'}, {'title':title,'url':'https://publisher.example/book'})
                self.assertEqual(entry['cost'],'claimed_free')

    def test_free_work_ranks_before_official_only_work_with_more_chapters(self):
        task={'query':'Bloom','manga':manga.normalize_options()}
        rows=[{'id':'official','title':'Official','url':'https://example.org/official','manga':{'identity':'source','version':{'entry_role':'official','chapter_count':100}}},
              {'id':'reader','title':'Reader','url':'https://example.org/reader','manga':{'identity':'possible','version':{'cost':'free','cost_evidence':'Public free chapters','chapter_count':10}}}]
        self.assertEqual([w['title'] for w in manga.group_works(rows,task)],['Reader','Official'])

    def test_social_reviews_are_clues_not_language_versions(self):
        task={'query':'Bloom','manga':manga.normalize_options()}
        for url in ['https://www.bilibili.com/video/BV1','https://tieba.baidu.com/p/123','https://baike.baidu.com/item/bloom',
                    'https://zhidao.baidu.com/question/12','https://weibo.com/ttarticle/p/show?id=1',
                    'https://example.org/review/bloom']:
            row={'id':url,'title':'Bloom manga','url':url}
            row.update(manga.assess_manga(row,task))
            self.assertEqual(row['manga']['page_type'],'discussion',url)
            self.assertEqual(manga.group_works([row],task),[])
        row={'id':'real','title':'Bloom manga','url':'https://manga.bilibili.com/detail/mc28080'}
        row.update(manga.assess_manga(row,task))
        self.assertEqual(row['manga']['page_type'],'work')

    def test_options_validate_and_keep_language_distinct_from_origin(self):
        options = manga.normalize_options({'mode': 'topic', 'languages': ['zh', 'en'], 'min_chapters': 20})
        self.assertEqual(options['languages'], ['zh', 'en'])
        self.assertEqual(options['mode'], 'topic')
        for invalid in [{'languages': 'en'}, {'languages': ['xx']}, {'mode': 'anime'}, {'min_chapters': -1}, {'min_chapters': True}, {'include_tags': [7]}]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                manga.normalize_options(invalid)

    def test_topic_expands_yuri_and_requires_all_explicit_tags(self):
        task = {'kind': 'manga', 'query': '百合', 'manga': manga.normalize_options({'mode':'topic', 'include_tags':['奇幻'], 'exclude_tags':['恐怖']})}
        terms = manga.search_terms(task)
        self.assertIn("Girls' Love", terms)
        self.assertIn('百合', terms)
        self.assertTrue(manga.accepts({'title':'Bloom', 'url':'https://example.org/1', 'manga':{'tags':["Girls' Love", 'Fantasy']}}, task))
        self.assertFalse(manga.accepts({'title':'Bloom', 'url':'https://example.org/2', 'manga':{'tags':["Girls' Love", 'Fantasy', 'Horror']}}, task))
        self.assertFalse(manga.accepts({'title':'Bloom', 'url':'https://example.org/3', 'manga':{'tags':['Fantasy']}}, task))
        self.assertFalse(manga.accepts({'title':'Single page', 'snippet':'single', 'url':'https://example.org/4'}, task))

    def test_highest_chapter_is_not_count_and_volume_is_not_chapter(self):
        p = manga.progress_from_text('更新至第68话 全8卷')
        self.assertEqual(p['highest_chapter'], 68)
        self.assertIsNone(p['chapter_count'])
        self.assertEqual(p['continuity'], 'unknown')
        self.assertIsNone(manga.progress_from_text('Volume 100')['highest_chapter'])
        self.assertIsNone(manga.progress_from_text('Recommended 100 manga')['highest_chapter'])
        self.assertIsNone(manga.progress_from_text('第8卷')['highest_chapter'])
        self.assertIsNone(manga.progress_from_text('第100名推荐漫画')['highest_chapter'])

    def test_groups_require_source_identity_and_do_not_forge_language(self):
        task = {'kind':'manga','query':'Bloom', 'aliases':[], 'manga':manga.normalize_options({})}
        rows = [
            {'id':'a', 'url':'https://example.org/a','title':'Bloom','manga':{'work_id':'md:one','title':'Bloom','version':{'language':'en','highest_chapter':30}}},
            {'id':'b', 'url':'https://example.org/b','title':'Bloom','manga':{'work_id':'md:one','title':'Bloom','version':{'language':'zh','highest_chapter':20}}},
            {'id':'c', 'url':'https://other.org/c','title':'Bloom','manga':{'title':'Bloom'}}]
        works = manga.group_works(rows, task)
        self.assertEqual(len(works), 2)
        identified = next(x for x in works if x['id']=='md:one')
        self.assertEqual([v['language'] for v in identified['versions']], ['en','zh'])
        self.assertEqual(identified['progress'], 30)
        self.assertEqual(next(x for x in works if x['id']!='md:one')['versions'][0]['language'], 'unknown')

    def test_unknown_progress_stays_and_filters_do_not_invent_values(self):
        task={'query':'百合', 'manga':manga.normalize_options({'mode':'topic','min_chapters':50})}
        rows=[{'id':'a','title':'Unknown','url':'https://example.org/a','manga':{'tags':["Girls' Love"]}},
              {'id':'b','title':'Short','url':'https://example.org/b','manga':{'tags':["Girls' Love"], 'chapter_count':2}}]
        works=manga.group_works(rows,task)
        self.assertEqual([x['title'] for x in works], ['Unknown'])
        self.assertTrue(works[0]['filter_unknown'])

    def test_language_selection_applies_to_ranked_progress(self):
        task={'query':'Bloom','manga':manga.normalize_options({'languages':['en']})}
        row={'id':'a','title':'Bloom','url':'https://example.org/a','manga':{'versions':[
            {'language':'ja','highest_chapter':100,'chapter_count':100},
            {'language':'en','highest_chapter':20,'chapter_count':20}]}}
        works=manga.group_works([row],task)
        self.assertEqual(works[0]['progress'],20)
        self.assertEqual(works[0]['chapter_count'],20)

    def test_text_topic_constraints_require_primary_and_exclude_forbidden_tags(self):
        task={'query':'百合','kind':'manga','manga':manga.normalize_options({'mode':'topic','include_tags':['奇幻'],'exclude_tags':['恐怖']})}
        for text in ['Unrelated Fantasy manga','Yuri Horror manga']:
            self.assertFalse(manga.accepts({'title':text,'url':'https://example.org/a'},task))
        row={'title':'Yuri manga','url':'https://example.org/a'}
        self.assertTrue(manga.accepts(row,task))
        row.update(manga.assess_manga(row,task))
        self.assertTrue(manga.group_works([row],task)[0]['filter_unknown'])


