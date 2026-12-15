import unittest
from finder import manga_sources as sources


MD = {'id':'69060a67-1d4e-4110-9d29-838bfd99917f','type':'manga', 'attributes':{
    'title':{'ja-ro':'Yagate Kimi ni Naru'}, 'altTitles':[{'zh':'终将成为你'},{'en':'Bloom Into You'}],
    'originalLanguage':'ja', 'status':'completed','lastChapter':'45','tags':[],
    'availableTranslatedLanguages':['en','zh'], 'links':{'raw':'https://publisher.example/book','engtl':'https://english.example/book'}},
    'relationships':[{'type':'author','attributes':{'name':'Nakatani Nio'}}]}


class MangaSourceTests(unittest.TestCase):
    def test_public_api_identifies_json_client_instead_of_browser(self):
        from unittest.mock import patch
        from finder.manga import normalize_options
        with patch.object(sources,'request_json',return_value={}) as request:
            sources.MangaSources({'telegram_proxy':'http://127.0.0.1:7890'}).discover({'query':'Bloom','manga':normalize_options({})},timeout=1)
        self.assertEqual(request.call_count,2)
        for call in request.call_args_list:
            self.assertEqual(call.kwargs.get('request_headers',{}).get('User-Agent'),'ResourceFinder/0.1')
            self.assertEqual(call.kwargs.get('request_headers',{}).get('Accept'),'application/json')
            self.assertEqual(call.kwargs.get('proxy'),'http://127.0.0.1:7890')

    def test_malformed_json_does_not_escape_provider_boundary(self):
        from unittest.mock import patch
        from finder.manga import normalize_options
        with patch.object(sources,'request_json',return_value=[]):
            result=sources.MangaSources().discover({'query':'Bloom','manga':normalize_options({})},timeout=1)
        self.assertEqual(result['rows'],[])
        self.assertTrue(all(x['status']=='error' for x in result['sources']))

    def test_metadata_preserves_aliases_but_does_not_claim_readable_original(self):
        rows=sources.parse_mangadex(MD)
        self.assertIn('终将成为你',rows[0]['manga']['aliases'])
        self.assertEqual(rows[0]['manga']['original_language'],'ja')
        self.assertEqual(rows[0]['manga']['original_last_chapter'],45)
        self.assertIsNone(rows[0]['manga'].get('chapter_count'))
        raw=next(x for x in rows if x['url']=='https://publisher.example/book')
        self.assertEqual(raw['manga']['version']['language'],'ja')
        self.assertEqual(raw['manga']['version']['access'],'unknown')
        self.assertEqual(raw['manga']['version']['entry_role'],'official')
        self.assertEqual(rows[0]['manga']['version']['entry_role'],'reading_directory')
        self.assertIsNone(raw['manga']['version'].get('highest_chapter'))

    def test_aggregate_deduplicates_groups_and_reports_gaps_without_completeness(self):
        payload={'result':'ok','volumes':{'1':{'chapters':{'1':{'chapter':'1','count':2}, '3':{'chapter':'3','count':1},'extra':{'chapter':'extra','count':1}}}}}
        p=sources.parse_aggregate(payload)
        self.assertEqual(p['highest_chapter'],3)
        self.assertEqual(p['chapter_count'],2)
        self.assertEqual(p['continuity'],'gaps')
        self.assertEqual(p['access'],'unverified')
        self.assertIsNone(sources.parse_aggregate(payload, reset=True)['highest_chapter'])

    def test_novel_hits_are_excluded_and_exact_alias_is_recognized(self):
        payload={'results':[{'hit_title':'Bloom Into You','record':{'series_id':123,'title':'Yagate Kimi ni Naru','type':'Manga','url':'https://www.mangaupdates.com/series/test'}},
                            {'hit_title':'Bloom Into You','record':{'series_id':456,'title':'Novel','type':'Novel','url':'https://www.mangaupdates.com/series/novel'}}]}
        rows=sources.parse_mangaupdates(payload)
        self.assertEqual(len(rows),1)
        self.assertIn('Bloom Into You',rows[0]['manga']['aliases'])

