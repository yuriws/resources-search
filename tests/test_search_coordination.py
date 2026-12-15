from concurrent.futures import ThreadPoolExecutor
import threading
import time
import tempfile
import unittest
from unittest.mock import patch

from finder.connectors import Connectors
from finder.model import ConnectorError
from finder.search_lanes import SearchLanes
from finder.engine import Engine


class SearchCoordinationTests(unittest.TestCase):
    def test_compatible_waiters_keep_fifo_order(self):
        lanes = SearchLanes()
        lanes.acquire(['bing'], time.monotonic() + 1)
        order = []
        def take(number):
            engine = lanes.acquire(['bing'], time.monotonic() + 2)
            order.append(number)
            lanes.release(engine)
        with ThreadPoolExecutor(2) as pool:
            first = pool.submit(take, 1)
            end = time.monotonic() + 1
            while not getattr(lanes, 'waiters', []) and time.monotonic() < end:
                time.sleep(.001)
            self.assertTrue(getattr(lanes, 'waiters', []))
            second = pool.submit(take, 2)
            lanes.release('bing')
            first.result()
            second.result()
        self.assertEqual(order, [1, 2])

    def test_abandoned_upstream_lane_stays_reserved_until_its_deadline(self):
        lanes = SearchLanes()
        lanes.acquire(['bing'], time.monotonic() + 1)
        lanes.release('bing', not_before=time.monotonic() + .1)
        with self.assertRaises(ConnectorError):
            lanes.acquire(['bing'], time.monotonic() + .02)
        self.assertEqual(lanes.acquire(['bing', 'baidu'], time.monotonic() + .02), 'baidu')
        lanes.release('baidu')
        time.sleep(.11)
        self.assertEqual(lanes.acquire(['bing'], time.monotonic() + 1), 'bing')

    def test_success_cache_keeps_raw_rows_and_returns_independent_copies(self):
        connector = Connectors('.', {'engines': ['bing']})
        payload = {'results': [
            {'title': 'Atlas', 'url': 'https://www.zhihu.com/question/1'},
            {'title': 'Beta', 'url': 'https://books.example/beta'}]}
        with patch('finder.connectors.request_json', return_value=payload) as request:
            first = connector.search('library', match_terms=['Atlas'], platform='zhihu')
            first[0]['title'] = 'changed'
            second = connector.search('library', match_terms=['Beta'])
            third = connector.search('library', match_terms=['Atlas'])
        self.assertEqual(request.call_count, 1)
        self.assertEqual(second[0]['title'], 'Beta')
        self.assertEqual(third[0]['title'], 'Atlas')

    def test_concurrent_duplicate_searches_share_one_request(self):
        entered, release, follower = threading.Event(), threading.Event(), threading.Event()
        connector = Connectors('.', {'engines': ['bing', 'baidu']})
        def response(*args, **kwargs):
            entered.set()
            self.assertTrue(release.wait(2))
            return {'results': [{'title': 'Atlas', 'url': 'https://books.example/a'}]}
        def follow():
            follower.set()
            return connector.search('Atlas', timeout=2)
        with patch('finder.connectors.request_json', side_effect=response) as request, ThreadPoolExecutor(2) as pool:
            owner = pool.submit(connector.search, 'Atlas', timeout=2)
            self.assertTrue(entered.wait(1))
            waiting = pool.submit(follow)
            self.assertTrue(follower.wait(1))
            time.sleep(.03)
            release.set()
            self.assertEqual(owner.result(), waiting.result())
        self.assertEqual(request.call_count, 1)

    def test_cancelled_follower_does_not_cancel_owner(self):
        entered, release, stop = threading.Event(), threading.Event(), threading.Event()
        connector = Connectors('.', {'engines': ['bing']})
        def response(*args, **kwargs):
            entered.set()
            self.assertTrue(release.wait(2))
            return {'results': [{'title': 'Atlas', 'url': 'https://books.example/a'}]}
        with patch('finder.connectors.request_json', side_effect=response) as request, ThreadPoolExecutor(2) as pool:
            owner = pool.submit(connector.search, 'Atlas', timeout=2)
            self.assertTrue(entered.wait(1))
            timer = threading.Timer(.03, stop.set)
            timer.start()
            try:
                with self.assertRaises(ConnectorError) as caught:
                    connector.search('Atlas', timeout=1, cancel_event=stop)
                self.assertEqual(caught.exception.code, 'cancelled')
            finally:
                release.set()
                timer.join()
            self.assertTrue(owner.result())
        self.assertEqual(request.call_count, 1)

    def test_expired_cache_and_failures_can_be_retried(self):
        connector = Connectors('.', {'engines': ['bing'], 'search_cache_ttl': .02})
        with patch('finder.connectors.request_json', side_effect=[ConnectorError('HTTP failure'), {'results': []}, {'results': []}]) as request:
            with self.assertRaises(ConnectorError):
                connector.search('Atlas')
            self.assertEqual(connector.search('Atlas'), [])
            self.assertEqual(connector.search('Atlas'), [])
            with patch('finder.search_cache.time.monotonic', return_value=time.monotonic() + 1):
                self.assertEqual(connector.search('Atlas'), [])
        self.assertEqual(request.call_count, 3)

    def test_cache_evicts_least_recently_used_query_at_capacity(self):
        connector = Connectors('.', {'engines': ['bing'], 'search_cache_size': 2})
        with patch('finder.connectors.request_json', return_value={'results': []}) as request:
            for query in ['Atlas a', 'Atlas b', 'Atlas a', 'Atlas c', 'Atlas b']:
                self.assertEqual(connector.search(query), [])
        self.assertEqual(request.call_count, 4)
        self.assertEqual(len(connector.search_cache.values), 2)

    def test_follower_deadline_does_not_cancel_owner_or_duplicate_work(self):
        entered, release = threading.Event(), threading.Event()
        connector = Connectors('.', {})
        def response(*args, **kwargs):
            entered.set()
            self.assertTrue(release.wait(1))
            return {'results': [{'title': 'Atlas', 'url': 'https://books.example/a'}]}
        with patch('finder.connectors.request_json', side_effect=response) as request, ThreadPoolExecutor(1) as pool:
            owner = pool.submit(connector.search, 'Atlas', timeout=1)
            self.assertTrue(entered.wait(1))
            try:
                with self.assertRaises(ConnectorError) as caught:
                    connector.search('Atlas', timeout=.02)
                self.assertEqual(caught.exception.code, 'unavailable')
            finally:
                release.set()
            self.assertTrue(owner.result())
        self.assertEqual(request.call_count, 1)

    def test_attempt_uses_upstream_budget_instead_of_premature_twelve_second_cutoff(self):
        timeouts = []
        def response(*args, timeout, **kwargs):
            timeouts.append(timeout)
            return {'results': [{'title': 'Atlas', 'url': 'https://books.example/a'}]}
        with patch('finder.connectors.request_json', side_effect=response):
            Connectors('.', {}).search('Atlas', timeout=26)
        self.assertGreaterEqual(timeouts[0], 19)

    def test_waiter_uses_fallback_engine_that_becomes_free(self):
        connector = Connectors('.', {})
        for engine in ['bing', 'baidu']:
            connector.search_lanes.acquire([engine], time.monotonic() + 1)
        timer = threading.Timer(.02, connector.search_lanes.release, args=('baidu',))
        timer.start()
        with patch('finder.connectors.request_json', return_value={'results': [{'title': 'Atlas', 'url': 'https://books.example/a'}]}) as request:
            try:
                rows = connector.search('Atlas', timeout=.15)
            finally:
                timer.join()
                connector.search_lanes.release('bing')
                connector.search_lanes.release('baidu')
        self.assertTrue(rows)
        self.assertIn('/baidu/search?', request.call_args.args[0])

    def test_site_restriction_rejects_offsite_results_and_lookalike_domains(self):
        replies = [
            {'results': [{'title': 'Atlas', 'url': 'https://qidian.com/book/1'},
                         {'title': 'Atlas', 'url': 'https://tieba.baidu.com.evil.example/p/1'}]},
            {'results': [{'title': 'Atlas', 'url': 'https://tieba.baidu.com/p/12'}]}]
        with patch('finder.connectors.request_json', side_effect=replies) as request:
            rows = Connectors('.', {}).search('site:tieba.baidu.com/p/ Atlas', match_terms=['Atlas'])
        self.assertEqual([row['url'] for row in rows], ['https://tieba.baidu.com/p/12'])
        self.assertEqual(request.call_count, 2)

    def test_owner_cancellation_does_not_cancel_independent_follower(self):
        entered, stop, waiting = threading.Event(), threading.Event(), threading.Event()
        connector = Connectors('.', {'engines': ['bing', 'baidu']})
        def response(url, cancel_event=None, **kwargs):
            if '/bing/' in url:
                entered.set()
                self.assertTrue(stop.wait(1))
                raise ConnectorError('owner cancelled', 'cancelled')
            return {'results': [{'title': 'Atlas', 'url': 'https://books.example/a'}]}
        def follow():
            waiting.set()
            return connector.search('Atlas', timeout=2)
        with patch('finder.connectors.request_json', side_effect=response), ThreadPoolExecutor(2) as pool:
            owner = pool.submit(connector.search, 'Atlas', timeout=2, cancel_event=stop)
            self.assertTrue(entered.wait(1))
            follower = pool.submit(follow)
            self.assertTrue(waiting.wait(1))
            time.sleep(.03)
            stop.set()
            with self.assertRaises(ConnectorError) as caught:
                owner.result()
            self.assertEqual(caught.exception.code, 'cancelled')
            self.assertTrue(follower.result())

    def test_queued_owner_cancellation_allows_follower_to_take_over(self):
        connector = Connectors('.', {})
        stop, following = threading.Event(), threading.Event()
        for engine in ['bing', 'baidu']:
            connector.search_lanes.acquire([engine], time.monotonic() + 1)
        def follow():
            following.set()
            return connector.search('Atlas', timeout=1)
        with patch('finder.connectors.request_json', return_value={'results': [{'title': 'Atlas', 'url': 'https://books.example/a'}]}) as request, ThreadPoolExecutor(2) as pool:
            owner = pool.submit(connector.search, 'Atlas', timeout=1, cancel_event=stop)
            end = time.monotonic() + 1
            while not connector.search_cache.pending and time.monotonic() < end:
                time.sleep(.001)
            follower = pool.submit(follow)
            self.assertTrue(following.wait(1))
            time.sleep(.03)
            stop.set()
            try:
                with self.assertRaises(ConnectorError):
                    owner.result()
                connector.search_lanes.release('baidu')
                self.assertTrue(follower.result())
            finally:
                connector.search_lanes.release('bing')
                connector.search_lanes.release('baidu')
        self.assertEqual(request.call_count, 1)

    def test_main_routes_start_before_social_expansion(self):
        calls, guard = [], threading.Lock()
        class Tools:
            def search(self, query, platform=None, **kwargs):
                with guard:
                    calls.append(('social' if platform else 'search', query))
                time.sleep(.002)
                return []
            def pansou(self, query, source, **kwargs):
                with guard:
                    calls.append(('native', source))
                time.sleep(.01)
                return []
            def tieba(self, query, **kwargs):
                with guard:
                    calls.append(('native', 'tieba'))
                return []
        with tempfile.TemporaryDirectory() as folder:
            engine = Engine(folder, Tools())
            try:
                task = engine.create('Atlas', start=False)
                engine.run(task['id'])
                result = engine.get(task['id'])
            finally:
                engine.pool.shutdown(wait=True)
        first_social = next(i for i, (kind, _) in enumerate(calls) if kind == 'social')
        before = calls[:first_social]
        self.assertTrue(all(('native', source) in before for source in ('tg', 'plugin', 'all', 'tieba')), before)
        self.assertTrue(any(kind == 'search' and query == task['plan']['forum'][0] for kind, query in before))
        self.assertTrue(all(route['executed_queries'] for route in result['routes'].values()))
        self.assertEqual(len(result['routes']['web']['executed_queries']), 8)


if __name__ == '__main__':
    unittest.main()
