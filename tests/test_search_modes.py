import tempfile, threading, time, unittest
from unittest.mock import patch
from finder.engine import Engine
from finder.connectors import Connectors, ConnectorError

class SearchModes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.engine = Engine(tmp.name, self, {'native_tieba':False,'page_budget':0})
        self.addCleanup(self.engine.pool.shutdown)
        self.calls = []
        self.web = threading.Event()

    def search(self, query, **kw):
        self.calls.append(query)
        self.web.set()
        return []

    def pansou(self, query, source, on_snapshot, **kw):
        self.calls.append(source)
        if source == 'all':
            self.parallel = self.web.wait(1)
        on_snapshot([], dict(state='poll_limit', snapshots=3, complete=False, partial=True, polling=False))
        return []

    def test_modes_and_normal_sampling(self):
        for mode, seconds in [('quick',30),('standard',90),('deep',240)]:
            t=self.engine.create('Atlas',start=False,mode=mode)
            self.engine.run(t['id'])
            t=self.engine.get(t['id'])
            self.assertEqual(t['budget']['time_limit'],seconds)
            self.assertEqual(t['routes']['drive']['status'],'no_match')
            self.assertEqual(t['routes']['aggregate']['status'],'no_match')
        with self.assertRaises(ValueError): self.engine.create('Atlas',mode='invalid')

    def test_retry_only_selected_route_and_keep_results(self):
        t=self.engine.create('Atlas',start=False,mode='quick')
        with self.assertRaises(ValueError): self.engine.retry(t['id'],'drive')
        self.engine.run(t['id'])
        self.engine._add(t['id'],[dict(url='https://pan.quark.cn/s/abc',title='Atlas',snippet='Atlas epub')],'drive')
        self.calls.clear(); self.web.clear()
        self.engine.retry(t['id'],'drive',mode='deep')
        self.engine.pool.shutdown()
        result=self.engine.get(t['id'])
        self.assertTrue(self.parallel)
        self.assertCountEqual(self.calls,['all',*t['plan']['drive']])
        self.assertEqual(result['routes']['drive']['resource_count'],1)
        self.assertEqual(result['budget']['time_limit'],240)
        self.assertEqual(result['routes']['drive']['status'],'found')

    def test_retry_deadline_and_sources(self):
        snapshots=[]
        def data(name): return {'merged_by_type':{'quark':[{'source':name,'url':'https://pan.quark.cn/s/'+name}]}}
        with patch('finder.connectors.request_json',side_effect=[{'plugins':['a','b','c']},data('a'),ConnectorError('请求超时','unavailable'),data('b')]):
            rows=Connectors('.',{'pansou_poll_interval':.001}).pansou('Atlas','all',timeout=4,window=2,on_snapshot=lambda rows,s:snapshots.append(s))
        self.assertEqual(len(rows),2)
        self.assertEqual(snapshots[-1]['retries'],1)
        self.assertEqual(snapshots[-1]['providers'],['a','b'])
        self.assertEqual(snapshots[-1]['configured'],['a','b','c'])
        self.assertNotIn('error', snapshots[-1])
