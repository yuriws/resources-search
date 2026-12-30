import unittest
import threading
import time
from unittest.mock import patch
from unittest.mock import Mock
import subprocess

from finder.connectors import Connectors, parse_opencli, parse_serp, parse_pansou, parse_checks, ConnectorError
from finder.network import validate_public_url


class ConnectorTests(unittest.TestCase):
    def test_opencli_lock_wait_is_cancelled_promptly(self):
        stop = threading.Event()
        connector = Connectors(".", {})
        connector.browser_lock.acquire()
        timer = threading.Timer(.02, stop.set)
        timer.start()
        started = time.monotonic()
        try:
            with patch("finder.connectors.shutil.which", return_value="node"), patch("finder.connectors.Path.exists", return_value=True):
                with self.assertRaises(ConnectorError) as caught:
                    connector.opencli([], timeout=20, cancel_event=stop)
            self.assertEqual(caught.exception.code, "cancelled")
            self.assertLess(time.monotonic() - started, .5)
        finally:
            timer.join()
            connector.browser_lock.release()

    def test_opencli_active_process_is_killed_and_reaped_on_cancel(self):
        stop = threading.Event()
        process = Mock()
        def communicate(**kwargs):
            if kwargs:
                stop.set()
                raise subprocess.TimeoutExpired("node", .05)
            return ("", "")
        process.communicate.side_effect = communicate
        process.poll.return_value = None
        connector = Connectors(".", {})
        with patch("finder.connectors.shutil.which", return_value="node"), patch("finder.connectors.Path.exists", return_value=True), patch("finder.connectors.subprocess.Popen", return_value=process):
            with self.assertRaises(ConnectorError) as caught:
                connector.opencli([], cancel_event=stop)
        self.assertEqual(caught.exception.code, "cancelled")
        process.kill.assert_called_once()
        self.assertEqual(process.communicate.call_count, 2)
        self.assertFalse(connector.browser_lock.locked())

    def test_stable_pansou_snapshots_do_not_imply_completion(self):
        statuses = []
        with patch("finder.connectors.request_json", return_value={"results": []}) as request:
            Connectors(".", {"pansou_max_snapshots": 3, "pansou_poll_interval": .001}).pansou("book", source="plugin", timeout=.2, on_snapshot=lambda rows, state: statuses.append(state))
        self.assertEqual(request.call_count, 3)
        self.assertEqual(statuses[-1]["snapshots"], 3)
        self.assertFalse(statuses[-1]["polling"])
        self.assertTrue(all(not state['complete'] for state in statuses))
        self.assertTrue(all(state['partial'] for state in statuses[:-1]))
        self.assertFalse(statuses[-1]['partial'])
        self.assertTrue(statuses[-1]['round_complete'])

    def test_pansou_request_reserves_web_fallback_budget(self):
        with patch("finder.connectors.request_json", return_value={"results": []}) as request:
            Connectors(".", {"pansou_max_snapshots": 1}).pansou("book", source="plugin", timeout=40)
        self.assertLessEqual(request.call_args.kwargs["timeout"], 30)

    def test_delayed_pansou_snapshots_keep_codes_and_provenance(self):
        snapshots = []
        payloads = [{"merged_by_type": {"quark": [{"url": "https://pan.quark.cn/s/a"}]}},
                    {"results": [{"channel": "books", "message_id": "12", "links": [{"url": "https://pan.quark.cn/s/a", "password": "1234"}, {"url": "https://pan.quark.cn/s/b"}]}]}]
        with patch("finder.connectors.request_json", side_effect=payloads) as request:
            rows = Connectors(".", {"pansou_poll_interval": .001, "pansou_max_snapshots": 2}).pansou("book", source="plugin", timeout=.2, on_snapshot=lambda rows, status: snapshots.append((rows, status)))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["password"], "1234")
        self.assertEqual(rows[0]["source_url"], "https://t.me/books/12")
        self.assertTrue(any(item.get("password") == "1234" for item in rows[0]["provenance"]))
        self.assertEqual(len(snapshots[0][0]), 1)
        self.assertFalse(snapshots[0][0][0].get("password"))
        self.assertEqual(len(snapshots[0][0][0]["provenance"]), 1)
        self.assertEqual(snapshots[-1][1]["state"], "poll_limit")
        self.assertFalse(snapshots[-1][1]["complete"])
        self.assertEqual(request.call_args_list[0].args[1], request.call_args_list[1].args[1])
        self.assertNotIn("refresh", request.call_args_list[0].args[1])

    def test_pansou_preserves_rows_after_poll_error(self):
        snapshots = []
        with patch("finder.connectors.request_json", side_effect=[{"merged_by_type": {"quark": [{"url": "https://pan.quark.cn/s/a"}]}}, ConnectorError("offline", "unavailable")]):
            rows = Connectors(".", {"pansou_poll_interval": .001}).pansou("book", source="plugin", timeout=.1, on_snapshot=lambda rows, status: snapshots.append(status))
        self.assertEqual(len(rows), 1)
        self.assertEqual(snapshots[-1]["state"], "error")
        self.assertEqual(snapshots[-1]["error"], "offline")

    def test_pansou_cancel_after_first_snapshot_interrupts_wait(self):
        stop = threading.Event()
        started = time.monotonic()
        with patch("finder.connectors.request_json", return_value={"results": []}) as request:
            rows = Connectors(".", {}).pansou("book", source="plugin", timeout=20, cancel_event=stop, on_snapshot=lambda rows, status: stop.set())
        self.assertEqual(rows, [])
        self.assertEqual(request.call_count, 1)
        self.assertLess(time.monotonic() - started, .5)

    def test_cancelled_connectors_do_not_start_work(self):
        stop = threading.Event()
        stop.set()
        for method, args in [("search", ("book",)), ("read", ("https://example.org",)), ("tieba", ("book",)), ("pansou", ("book",))]:
            with self.subTest(method=method), self.assertRaises(ConnectorError) as caught:
                getattr(Connectors(".", {}), method)(*args, cancel_event=stop)
            self.assertEqual(caught.exception.code, "cancelled")

    def test_engine_fallback_uses_remaining_request_budget(self):
        elapsed = [0.0]
        timeouts = []
        def response(url, **kwargs):
            timeouts.append(kwargs["timeout"])
            if len(timeouts) == 1:
                elapsed[0] += .03
                raise ConnectorError("timeout", "unavailable")
            return {"results": [{"url": "https://example.org/book", "title": "红楼梦"}]}
        with patch("finder.connectors.time.monotonic", side_effect=lambda: elapsed[0]), patch("finder.connectors.request_json", side_effect=response):
            rows = Connectors(".", {"engines": ["bing", "baidu"]}).search("红楼梦", timeout=.05)
        self.assertEqual(rows[0]["url"], "https://example.org/book")
        self.assertLessEqual(timeouts[1], .021)

    def test_irrelevant_serp_results_continue_to_next_engine(self):
        responses = [
            {"results": [{"title": "Microsoft home", "url": "https://microsoft.com", "snippet": "Welcome"}]},
            {"results": [{"title": "我能召唤历史喵", "url": "https://example.org/book"}]},
        ]
        with patch("finder.connectors.request_json", side_effect=responses) as request:
            rows = Connectors(".", {"engines": ["bing", "baidu"]}).search("我能召唤历史喵 电子书 全本")
        self.assertEqual(rows[0]["url"], "https://example.org/book")
        self.assertEqual(request.call_count, 2)

    def test_unreachable_telegram_is_not_empty_result(self):
        with patch("finder.connectors.request_json", side_effect=[{"tg": {"reachable": False, "reason": "timeout"}}, {"data": {"total": 0}}]):
            with self.assertRaises(ConnectorError) as caught:
                Connectors(".", {}).pansou("我能召唤历史喵", "tg")
        self.assertIn("timeout", str(caught.exception))

    def test_partial_title_match_does_not_suppress_engine_fallback(self):
        responses = [
            {"results": [{"title": "Welcome to Python.org", "url": "https://python.org/"}]},
            {"results": [{"title": "Python Crash Course companion resources", "url": "https://example.org/pcc"}]},
        ]
        with patch("finder.connectors.request_json", side_effect=responses) as request:
            rows = Connectors(".", {"engines": ["bing", "baidu"]}).search(
                "Python Crash Course 教材", match_terms=["Python 编程 从入门到实践", "Python Crash Course"])
        self.assertEqual(rows[0]["url"], "https://example.org/pcc")
        self.assertEqual(request.call_count, 2)

    def test_opencli_failure_is_error_not_empty_search(self):
        with self.assertRaises(ConnectorError) as caught:
            parse_opencli({"ok": False, "error": {"code": "EXTENSION_NOT_CONNECTED", "message": "Bridge missing"}})
        self.assertIn("Bridge missing", str(caught.exception))

    def test_parses_actual_serp_and_pansou_shapes(self):
        rows = parse_serp({"query": {"text": "红楼梦"}, "meta": {"engines_failed": []}, "results": [
            {"rank": 1, "type": "organic", "engine": "bing", "title": "书籍", "url": "https://example.org/book", "snippet": "红楼梦"}]})
        self.assertEqual(rows[0]["url"], "https://example.org/book")
        rows = parse_pansou({"total": 1, "results": [{"channel": "books", "message_id": "12", "title": "红楼梦", "content": "电子书", "links": [{"type": "quark", "url": "https://pan.quark.cn/s/Ab12", "password": "1234"}]}], "merged_by_type": {}})
        self.assertEqual(rows[0]["password"], "1234")
        self.assertEqual(rows[0]["source_url"], "https://t.me/books/12")

    def test_malformed_or_all_failed_search_is_not_no_match(self):
        for payload in [{"error": "blocked"}, {"meta": {"engines_failed": ["bing"]}, "results": []}]:
            with self.assertRaises(ConnectorError):
                parse_serp(payload)

    def test_check_preserves_uncertain_and_never_claims_completeness(self):
        rows = parse_checks({"results": [{"url": "https://pan.quark.cn/s/Ab12", "state": "uncertain", "summary": "检测失败"}]})
        self.assertEqual(rows[0]["validation"], "uncertain")
        self.assertNotIn("complete", rows[0])

    def test_rejects_private_and_disguised_local_urls(self):
        for url in ["file:///etc/passwd", "http://127.0.0.1/", "http://[::1]/", "http://169.254.169.254/", "http://user:pass@example.org/", "http://localhost/"]:
            with self.assertRaises(ValueError, msg=url):
                validate_public_url(url)


if __name__ == "__main__":
    unittest.main()
