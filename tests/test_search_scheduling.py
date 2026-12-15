from concurrent.futures import ThreadPoolExecutor
import threading
import time
import unittest
import tempfile
from unittest.mock import patch
from urllib.parse import urlsplit

from finder.connectors import Connectors
from finder.model import ConnectorError
from finder.engine import Engine


class SearchSchedulingTests(unittest.TestCase):
    def test_successful_empty_search_survives_fallback_queue_timeout(self):
        connector = Connectors(".", {"engines": ["bing", "baidu"]})
        with patch.object(connector.search_lanes, "acquire", side_effect=["bing", ConnectorError("queue timeout", "unavailable")]), patch("finder.connectors.request_json", return_value={"results": []}):
            self.assertEqual(connector.search("Atlas", timeout=2), [])

    def test_parallel_routes_use_separate_engines_without_overlapping_browser_lanes(self):
        active, maximum, used = {}, {}, set()
        guard = threading.Lock()
        connector = Connectors(".", {"engines": ["bing", "baidu"]})

        def request(url, **kwargs):
            engine = urlsplit(url).path.split("/")[1]
            with guard:
                active[engine] = active.get(engine, 0) + 1
                maximum[engine] = max(maximum.get(engine, 0), active[engine])
                used.add(engine)
            try:
                time.sleep(.04)
                return {"results": [{"title": "Atlas TXT", "url": "https://books.example/atlas"}]}
            finally:
                with guard:
                    active[engine] -= 1

        with patch("finder.connectors.request_json", side_effect=request), ThreadPoolExecutor(4) as pool:
            results = list(pool.map(lambda i: connector.search("Atlas " + str(i), timeout=2), range(4)))
        self.assertTrue(all(len(rows) == 1 for rows in results))
        self.assertEqual(used, {"bing", "baidu"})
        self.assertTrue(all(count == 1 for count in maximum.values()), maximum)

    def test_queue_deadline_does_not_send_another_request_to_busy_engine(self):
        entered, release = threading.Event(), threading.Event()
        connector = Connectors(".", {"engines": ["bing"]})

        def request(url, **kwargs):
            entered.set()
            release.wait(2)
            return {"results": []}

        with patch("finder.connectors.request_json", side_effect=request) as mocked, ThreadPoolExecutor(1) as pool:
            running = pool.submit(connector.search, "Atlas", timeout=2)
            self.assertTrue(entered.wait(1))
            try:
                started = time.monotonic()
                with self.assertRaises(ConnectorError) as caught:
                    connector.search("Atlas second", timeout=.04)
                self.assertIn("排队", str(caught.exception))
                self.assertLess(time.monotonic() - started, .3)
                self.assertEqual(mocked.call_count, 1)
            finally:
                release.set()
                running.result()

    def test_waiting_for_engine_is_cancellable(self):
        entered, release, stop = threading.Event(), threading.Event(), threading.Event()
        connector = Connectors(".", {"engines": ["bing"]})

        def request(url, **kwargs):
            entered.set()
            release.wait(2)
            return {"results": []}

        with patch("finder.connectors.request_json", side_effect=request) as mocked, ThreadPoolExecutor(1) as pool:
            running = pool.submit(connector.search, "Atlas", timeout=2)
            self.assertTrue(entered.wait(1))
            timer = threading.Timer(.03, stop.set)
            timer.start()
            try:
                with self.assertRaises(ConnectorError) as caught:
                    connector.search("Atlas waiting", timeout=2, cancel_event=stop)
                self.assertEqual(caught.exception.code, "cancelled")
                self.assertEqual(mocked.call_count, 1)
            finally:
                release.set()
                timer.join()
                running.result()

    def test_browser_startup_gets_time_without_exhausting_fallback(self):
        clock = [0.0]

        def request(url, timeout=None, **kwargs):
            clock[0] += min(8, timeout)
            if timeout < 8:
                raise ConnectorError("timeout", "unavailable")
            return {"results": [{"title": "Atlas", "url": "https://books.example/atlas"}]}

        with patch("finder.connectors.time.monotonic", side_effect=lambda: clock[0]), patch("finder.connectors.request_json", side_effect=request):
            rows = Connectors(".", {"engines": ["bing", "baidu", "duckduckgo"]}).search("Atlas", timeout=19.5)
        self.assertEqual(len(rows), 1)
        self.assertLess(clock[0], 19.5)

    def test_missing_browser_bridge_skips_native_search_immediately(self):
        connector = Connectors(".", {})
        with patch("finder.connectors.request_json", return_value={"extensionConnected": False}), patch.object(connector, "opencli") as native:
            with self.assertRaises(ConnectorError) as caught:
                connector.tieba("Atlas", timeout=30)
        self.assertEqual(caught.exception.code, "bridge_unavailable")
        self.assertIn("未连接", str(caught.exception))
        native.assert_not_called()

    def test_native_failures_are_preserved_when_public_fallback_finds_pages(self):
        class Tools:
            def tieba(self, *args, **kwargs):
                raise ConnectorError("浏览器桥接未连接", "bridge_unavailable")

            def pansou(self, *args, **kwargs):
                raise ConnectorError("Telegram 网络不可达", "network_unavailable")

            def search(self, query, **kwargs):
                return [{"title": "Atlas 电子书", "url": "https://tieba.baidu.com/p/123" if "tieba" in query else "https://t.me/books/123"}]

        with tempfile.TemporaryDirectory() as folder:
            engine = Engine(folder, Tools())
            try:
                task = engine.create("Atlas", start=False)
                for route, code in [("tieba", "bridge_unavailable"), ("telegram", "network_unavailable")]:
                    engine._search_route(task["id"], route, time.monotonic() + 39)
                    result = engine.get(task["id"])["routes"][route]
                    self.assertEqual(result.get("native", {}).get("status"), code)
                    self.assertEqual(result["status"], "partial")
                    self.assertGreater(result["count"], 0)
            finally:
                engine.pool.shutdown(wait=True)

    def test_tool_status_reports_missing_bridge_and_unreachable_telegram(self):
        def health(url, **kwargs):
            if url.endswith("/status"):
                return {"extensionConnected": False}
            return {"status": "ok", "tg": {"reachable": False, "reason": "network timeout"}}

        with patch("finder.connectors.request_json", side_effect=health), patch("finder.connectors.Path.exists", return_value=True):
            services = {row["name"]: row for row in Connectors(".", {}).status()}
        self.assertEqual(services["OpenCLI"]["state"], "bridge_unavailable")
        self.assertEqual(services["Telegram"]["state"], "network_unavailable")


if __name__ == "__main__":
    unittest.main()
