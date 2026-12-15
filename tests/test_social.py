"""Public social-index discovery, budget isolation and ebook/video regressions."""
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from finder.connectors import Connectors
from finder.engine import Engine
from finder.model import ConnectorError
from finder.planner import build_plan
from finder.quality import assess_candidate


class SocialTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = Engine(Path(self.temp.name), object(), {"task_timeout": 180})

    def tearDown(self):
        self.engine.pool.shutdown(wait=True)
        self.temp.cleanup()

    def test_plan_targets_six_platforms_and_preserves_routes_and_alias_queries(self):
        plan = build_plan("红楼梦", author="曹雪芹", aliases=["石头记"])
        self.assertEqual(set(plan), {"web", "forum", "telegram", "tieba", "drive", "aggregate"})
        for host in ["weibo.com", "weibo.cn", "x.com", "twitter.com", "bilibili.com", "zhihu.com", "xiaohongshu.com", "douban.com"]:
            with self.subTest(host=host):
                self.assertTrue(any("site:" + host in q and "红楼梦" in q for q in plan["web"]))
        self.assertIn("石头记 电子书 全本", plan["web"])
        self.assertIn("红楼梦 曹雪芹", plan["web"])
        self.assertIn("红楼梦 电子书 全本", plan["web"])

    def test_platform_outcomes_snippet_resource_and_persistence_are_truthful(self):
        queries = []
        class Tools:
            def search(self, query, **kwargs):
                queries.append(query)
                if "site:weibo.com" in query:
                    raise ConnectorError("index unavailable", "unavailable")
                if "site:x.com" in query:
                    return [{"url": "https://offsite.example/Atlas", "title": "Atlas"}]
                if "site:bilibili.com" in query:
                    return [{"url": "https://www.bilibili.com/video/BVexample", "title": "Atlas EPUB 下载",
                             "snippet": "Atlas 网盘 https://pan.baidu.com/s/Example?pwd=ab12"}]
                return []
        self.engine.tools = Tools()
        task = self.engine.create("Atlas", aliases=["Atlas Alt"], start=False)
        self.engine._search_route(task["id"], "web", time.monotonic() + 5)
        result = self.engine.get(task["id"])
        web = result["routes"]["web"]
        channels = web["channels"]
        self.assertEqual(channels["weibo"]["status"], "unavailable")
        self.assertEqual(channels["x"]["status"], "no_match")
        self.assertEqual(channels["bilibili"]["status"], "found")
        self.assertEqual(channels["zhihu"]["status"], "no_match")
        self.assertEqual(web["status"], "partial")
        self.assertCountEqual(web["executed_queries"], queries)
        self.assertTrue(any(q.startswith("Atlas Alt") for q in queries))
        self.assertTrue(all(c["executed_queries"] for c in channels.values()))
        self.assertFalse(any("offsite.example" in r["url"] for r in result["candidates"]))
        clue = next(r for r in result["candidates"] if "bilibili.com" in r["url"])
        self.assertEqual(clue["source_platform"], "bilibili")
        self.assertEqual(clue["match_level"], "related")
        share = next(r for r in result["candidates"] if r["kind"] == "share")
        self.assertEqual(share["password"], "ab12")
        self.assertEqual(share["validation"], "unchecked")
        self.assertEqual(share["evidence"][0][-2]["url"], clue["url"])
        self.assertIn("B站", share["evidence"][0][0]["label"])
        restored = Engine(self.temp.name, object())
        try:
            self.assertEqual(restored.get(task["id"])["routes"]["web"]["channels"], channels)
        finally:
            restored.pool.shutdown(wait=True)

    def test_general_budget_is_preserved_and_platform_concurrency_is_bounded(self):
        gate = threading.Event()
        lock = threading.Lock()
        calls = []
        active = maximum = social_started = 0
        class Tools:
            def search(self, query, timeout=None, **kwargs):
                nonlocal active, maximum, social_started
                with lock:
                    active += 1
                    maximum = max(maximum, active)
                    calls.append((query, timeout))
                    if "site:" in query:
                        social_started += 1
                    if social_started >= 1:
                        gate.set()
                try:
                    if not gate.wait(2):
                        raise AssertionError("social queries did not run alongside general search")
                    return []
                finally:
                    with lock:
                        active -= 1
        self.engine.tools = Tools()
        task = self.engine.create("Atlas", start=False)
        self.engine._search_route(task["id"], "web", time.monotonic() + 45)
        first_general = next(timeout for query, timeout in calls if "site:" not in query)
        first_social = next(timeout for query, timeout in calls if "site:" in query)
        self.assertGreater(first_general, 18)
        self.assertGreater(first_social, 25)
        self.assertLessEqual(maximum, 2)
        self.assertEqual(len(calls), 8)

    def test_unstarted_platforms_are_skipped_when_budget_is_exhausted(self):
        task = self.engine.create("Atlas", start=False)
        self.engine._search_route(task["id"], "web", time.monotonic() - 1)
        channels = self.engine.get(task["id"])["routes"]["web"]["channels"]
        self.assertTrue(all(c["status"] == "skipped" and not c["executed_queries"] for c in channels.values()))

    def test_cancel_stops_active_and_queued_platform_queries(self):
        started = threading.Event()
        class Tools:
            def search(self, query, cancel_event=None, **kwargs):
                started.set()
                if not cancel_event.wait(2):
                    raise AssertionError("cancel signal not passed to search")
                raise ConnectorError("cancelled", "cancelled")
        self.engine.tools = Tools()
        task = self.engine.create("Atlas", start=False)
        worker = threading.Thread(target=self.engine._search_route, args=(task["id"], "web", time.monotonic() + 10))
        worker.start()
        try:
            self.assertTrue(started.wait(2))
            self.engine.cancel(task["id"])
        finally:
            worker.join(3)
        self.assertFalse(worker.is_alive())
        channels = self.engine.get(task["id"])["routes"]["web"]["channels"]
        self.assertTrue(all(c["status"] == "cancelled" for c in channels.values()))
        self.assertLessEqual(sum(len(c["executed_queries"]) for c in channels.values()), 3)

    def test_restart_marks_unfinished_platform_states_interrupted(self):
        task = self.engine.create("Atlas", start=False)
        saved = self.engine.tasks[task["id"]]
        saved["status"] = "running"
        saved["routes"]["web"]["channels"]["weibo"]["status"] = "running"
        self.engine._save(task["id"])
        restored = Engine(self.temp.name, object())
        try:
            channels = restored.get(task["id"])["routes"]["web"]["channels"]
            self.assertTrue(all(c["status"] == "interrupted" for c in channels.values()))
        finally:
            restored.pool.shutdown(wait=True)


class SocialQualityTests(unittest.TestCase):
    def test_platform_timeout_reserves_time_for_fallback_engines(self):
        elapsed, timeouts = [0.0], []
        def reply(url, timeout=None, **kwargs):
            timeouts.append(timeout)
            if len(timeouts) == 1:
                elapsed[0] += timeout
                raise ConnectorError("timeout", "unavailable")
            return {"results": [{"url": "https://www.zhihu.com/question/1", "title": "Atlas PDF"}]}
        with patch("finder.connectors.time.monotonic", side_effect=lambda: elapsed[0]), patch("finder.connectors.request_json", side_effect=reply):
            rows = Connectors(".", {"engines": ["bing", "baidu"]}).search(
                "Atlas 资料 site:zhihu.com", timeout=26, match_terms=["Atlas"], platform="zhihu")
        self.assertTrue(rows)
        self.assertEqual(len(timeouts), 2)
        self.assertGreaterEqual(timeouts[1], 5)

    def test_off_platform_results_do_not_stop_engine_fallback(self):
        replies = [
            {"results": [{"url": "https://offsite.example/Atlas", "title": "Atlas"}]},
            {"results": [{"url": "https://www.zhihu.com/question/1", "title": "Atlas PDF"}]},
        ]
        with patch("finder.connectors.request_json", side_effect=replies) as request:
            rows = Connectors(".", {"engines": ["bing", "baidu"]}).search(
                "Atlas 资料 site:zhihu.com", match_terms=["Atlas"], platform="zhihu")
        self.assertEqual([r["url"] for r in rows], ["https://www.zhihu.com/question/1"])
        self.assertEqual(request.call_count, 2)

    def test_novel_ebook_share_is_retained_while_adaptations_remain_low(self):
        task = {"query": "Atlas", "kind": "novel"}
        cases = [
            ("Atlas EPUB 下载", "电子书网盘 https://pan.baidu.com/s/Example", "related"),
            ("Atlas 原著电子书下载", "TXT 提取码 ab12", "related"),
            ("Atlas 短剧原著 EPUB 下载", "电子书资源", "related"),
            ("Atlas1-7合集", "动画合集", "low"),
            ("Atlas 动画全集下载", "MP4 网盘 https://pan.baidu.com/s/Example", "low"),
            ("Atlas EPUB 格式介绍", "小说改编动画", "low"),
            ("Atlas 动画全集 MP4 下载", "根据同名电子书改编，百度网盘分享动画全集", "low"),
            ("Atlas 短剧原著电子书", "下载 https://pan.baidu.com/s/Example 提取码 ab12", "related"),
            ("Atlas 动画全集下载（改编自同名电子书）", "MP4", "low"),
        ]
        for title, snippet, level in cases:
            with self.subTest(title=title):
                row = {"url": "https://www.bilibili.com/video/BVexample", "kind": "clue", "title": title, "snippet": snippet}
                result = assess_candidate(row, task)
                self.assertEqual(result["match_level"], level)
                self.assertEqual(result["source_platform"], "bilibili")
                if level == "related":
                    self.assertGreater(result["follow_priority"], 0)

    def test_platform_recognition_uses_domain_boundaries(self):
        for url, platform in [("https://m.weibo.cn/status/1", "weibo"), ("https://twitter.com/a/status/1", "x"),
                              ("https://www.douban.com/group/topic/1", "douban"), ("https://bilibili.com.evil.example/video/1", "")]:
            with self.subTest(url=url):
                row = {"url": url, "kind": "clue", "title": "Atlas", "snippet": ""}
                self.assertEqual(assess_candidate(row, {"query": "Atlas", "kind": "learning"})["source_platform"], platform)


if __name__ == "__main__":
    unittest.main()
