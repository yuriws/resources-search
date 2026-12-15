import tempfile
import time
import unittest
from unittest.mock import patch

from finder.connectors import Connectors
from finder.engine import Engine
from finder.model import ConnectorError
from finder.parsing import relevant, extract_page


class SearchRecoveryTests(unittest.TestCase):
    def test_book_title_punctuation_does_not_discard_search_results(self):
        for title in ["谁让他玩游戏王的! 最新章节", "《谁让他玩游戏王的》TXT 下载"]:
            with self.subTest(title=title):
                self.assertTrue(relevant(title, ["谁让他玩游戏王的！"]))
        self.assertFalse(relevant("谁让他玩游戏王 高清动画", ["谁让他玩游戏王的！"]))
        self.assertFalse(relevant("无关书籍", ["！？《》"]))
        for text, term in [("C++ 入门", "C"), ("C# 入门", "C#"), ("Python 3.12", "Python 3.12")]:
            self.assertTrue(relevant(text, [term]))
        self.assertFalse(relevant("C 入门", ["C++"]))
        self.assertFalse(relevant("C 入门", ["C#"]))
        self.assertFalse(relevant("Python 312", ["Python 3.12"]))

    def test_matching_book_with_different_punctuation_keeps_share_and_code(self):
        html = '<title>谁让他玩游戏王的!</title><p>谁让他玩游戏王的 TXT https://pan.baidu.com/s/Book 提取码: ab12</p>'
        page = extract_page(html, "https://readers.example/book", ["谁让他玩游戏王的！"])
        self.assertEqual([(r["url"], r["password"]) for r in page["links"]],
                         [("https://pan.baidu.com/s/Book", "ab12")])

    def test_general_query_reaches_fallback_after_first_engine_uses_its_slot(self):
        clock = [0.0]

        def reply(url, timeout=None, **kwargs):
            if "/bing/" in url:
                clock[0] += timeout
                raise ConnectorError("请求超时", "unavailable")
            return {"results": [{"url": "https://readers.example/book", "title": "Atlas TXT"}]}

        with patch("finder.connectors.time.monotonic", side_effect=lambda: clock[0]), patch("finder.connectors.request_json", side_effect=reply):
            rows = Connectors(".", {"engines": ["bing", "baidu"]}).search(
                "Atlas", timeout=26, match_terms=["Atlas"])
        self.assertEqual([r["url"] for r in rows], ["https://readers.example/book"])
        self.assertLess(clock[0], 26)

    def test_all_failed_queries_are_unavailable_even_after_deadline(self):
        class Offline:
            def search(self, query, **kwargs):
                raise ConnectorError("请求超时", "unavailable")

            def pansou(self, query, source="all", **kwargs):
                raise ConnectorError("请求超时", "unavailable")

            def tieba(self, query, **kwargs):
                raise ConnectorError("请求超时", "unavailable")

        with tempfile.TemporaryDirectory() as folder:
            engine = Engine(folder, Offline(), {"task_timeout": 30})
            try:
                task = engine.create("谁让他玩游戏王的！", start=False)
                task_id = task["id"]
                # Simulate a request that finishes by consuming its deadline.
                with patch.object(engine, "_alive", side_effect=[True, True, False, False]):
                    engine._search_web_channel(task_id, "general", time.monotonic() + 1)
                channel = engine.get(task_id)["routes"]["web"]["channels"]["general"]
                self.assertEqual(channel["status"], "unavailable")
                engine.run(task_id)
                result = engine.get(task_id)
                self.assertEqual(result["status"], "error")
                self.assertTrue(result.get("error"))
                self.assertTrue(all(r["status"] == "unavailable" for r in result["routes"].values()))
            finally:
                engine.pool.shutdown(wait=True)

    def test_slow_aggregate_keeps_enough_time_for_resource_search(self):
        clock = [0.0]

        def request(url, data=None, timeout=None, **kwargs):
            if "/api/search" in url:
                clock[0] += min(5, timeout)
                if timeout < 5:
                    raise ConnectorError("请求超时", "unavailable")
                return {"results": []}
            clock[0] += min(6, timeout)
            if timeout < 6:
                raise ConnectorError("请求超时", "unavailable")
            return {"results": [{"url": "https://pan.baidu.com/s/Book", "title": "Atlas TXT"}]}

        connector = Connectors(".", {"engines": ["bing", "baidu", "duckduckgo"]})
        with patch("finder.connectors.time.monotonic", side_effect=lambda: clock[0]), patch("finder.connectors.time.sleep", side_effect=lambda delay: clock.__setitem__(0, clock[0] + delay)), patch("finder.connectors.request_json", side_effect=request):
            connector.pansou("Atlas", source="plugin", timeout=39)
            rows = connector.search("Atlas 网盘", timeout=39 - clock[0], match_terms=["Atlas"])
        self.assertEqual([r["url"] for r in rows], ["https://pan.baidu.com/s/Book"])
        self.assertLessEqual(clock[0], 39)


if __name__ == "__main__":
    unittest.main()
