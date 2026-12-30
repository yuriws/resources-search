import tempfile
import threading
import unittest
from pathlib import Path

from finder.engine import Engine
from finder.model import ConnectorError


class FixtureTools:
    """Only external boundaries are replaced; workflow and persistence run for real."""
    def search(self, query, limit=6, timeout=None, match_terms=None, cancel_event=None, platform=None):
        if "论坛" in query:
            return [{"url": "https://books.example.org/thread/7", "title": "红楼梦讨论及下载", "snippet": "小说资料论坛"}]
        return []

    def pansou(self, query, source="all", channels=None, timeout=None, cancel_event=None, on_snapshot=None, window=None):
        raise ConnectorError("服务未启动", "unavailable")

    def tieba(self, query, timeout=None, cancel_event=None):
        raise ConnectorError("浏览器桥接未连接", "unavailable")

    def read(self, url, timeout=None, cancel_event=None):
        return {"url": url, "status": 200, "html": '<title>红楼梦电子书</title><article>红楼梦全集 <a href="https://t.me/books_public/11">红楼梦频道</a></article>', "content_type": "text/html"}

    def telegram(self, url, query, timeout=None, cancel_event=None):
        return {"url": "https://t.me/s/books_public?q=test", "status": 200, "html": '<title>书籍频道</title><article>红楼梦 提取码: ab12 <a href="https://pan.quark.cn/s/Ab12">下载红楼梦</a></article>', "content_type": "text/html"}


class EngineTests(unittest.TestCase):
    def test_discovered_site_queries_are_bounded_and_login_stops_extraction(self):
        class BoundedTools(FixtureTools):
            def __init__(self):
                self.queries, self.reads = [], []
            def search(self, query, **kwargs):
                self.queries.append(query)
                return []
            def read(self, url, timeout=None, cancel_event=None):
                self.reads.append(url)
                return {'url': url, 'html': '<meta name="generator" content="phpBB"><title>Atlas</title>'}
        import time
        tools = BoundedTools()
        self.engine.tools = tools
        task = self.engine.create('Atlas', start=False)
        self.engine._add(task['id'], [{'url': 'https://site%d.example/index' % i, 'title': 'Atlas'} for i in range(4)], 'web')
        self.engine._follow(task['id'], time.monotonic() + 5)
        self.assertEqual(len(tools.queries), 2)
        self.assertEqual(len(tools.reads), 4)
        self.engine._follow(task['id'], time.monotonic() - 1)
        self.assertEqual(len(tools.reads), 4)
        class LoginTools(BoundedTools):
            def read(self, url, timeout=None, cancel_event=None):
                return {'url': url, 'html': '<meta name="generator" content="phpBB"><title>Atlas</title><input type="password"><a href="https://pan.quark.cn/s/Private">Atlas</a>'}
        self.engine.tools = LoginTools()
        second = self.engine.create('Atlas', start=False)
        self.engine._add(second['id'], [{'url': 'https://private.example/index', 'title': 'Atlas'}], 'web')
        self.engine._follow(second['id'], time.monotonic() + 5)
        rows = self.engine.get(second['id'])['candidates']
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['read_status'], 'login_required')
        self.assertEqual(rows[0]['source_type'], 'forum')
        self.assertEqual(self.engine.tools.queries, [])

    def test_dynamic_follow_queue_reads_useful_attachment_with_last_page(self):
        class PriorityTools(FixtureTools):
            def __init__(self):
                self.reads = []
            def search(self, query, **kwargs):
                return [{'url': 'https://readers.example/discussion', 'title': 'Atlas discussion'}]
            def read(self, url, **kwargs):
                self.reads.append(url)
                if url.endswith('/root'):
                    html = '<meta name="generator" content="phpBB"><title>Atlas</title>'
                    html += ''.join('<p><a href="/entry%d">Atlas discussion</a></p>' % i for i in range(15))
                    html += '<p><a href="/asset">Atlas download attachment</a></p>'
                else:
                    html = '<title>Atlas</title>'
                return {'url': url, 'html': html}
        import time
        tools = PriorityTools()
        self.engine.tools = tools
        self.engine.config['page_budget'] = 2
        task = self.engine.create('Atlas', start=False)
        self.engine._add(task['id'], [{'url': 'https://readers.example/root', 'title': 'Atlas'}], 'web')
        self.engine._follow(task['id'], time.monotonic() + 5)
        self.assertEqual(tools.reads, ['https://readers.example/root', 'https://readers.example/asset'])

    def test_site_discovery_query_history_survives_active_route(self):
        import time
        first_started, release = threading.Event(), threading.Event()
        class InterleavedTools(FixtureTools):
            def search(self, query, **kwargs):
                if query == 'Atlas planned first':
                    first_started.set()
                    if not release.wait(3):
                        raise AssertionError('route was not released')
                return []
            def read(self, url, **kwargs):
                return {'url': url, 'html': '<meta name="generator" content="phpBB"><title>Atlas</title>'}
        self.engine.tools = InterleavedTools()
        task = self.engine.create('Atlas', start=False)
        self.engine.tasks[task['id']]['plan']['forum'] = ['Atlas planned first', 'Atlas planned second']
        self.engine._add(task['id'], [{'url': 'https://readers.example/root', 'title': 'Atlas'}], 'web')
        worker = threading.Thread(target=self.engine._search_route, args=(task['id'], 'forum', time.monotonic() + 5))
        worker.start()
        try:
            self.assertTrue(first_started.wait(2))
            self.engine._follow(task['id'], time.monotonic() + 5)
        finally:
            release.set()
            worker.join(3)
        self.assertFalse(worker.is_alive())
        self.assertEqual(self.engine.get(task['id'])['routes']['forum']['executed_queries'], ['Atlas planned first', 'Atlas site:readers.example', 'Atlas planned second'])

    def test_resource_metadata_from_overlapping_routes_wins_scarce_page(self):
        import time
        class ResourceTools(FixtureTools):
            def __init__(self):
                self.reads = []
            def read(self, url, **kwargs):
                self.reads.append(url)
                return {'url': url, 'html': '<title>Example Book</title>'}
        self.engine.tools = ResourceTools()
        self.engine.config['page_budget'] = 1
        task = self.engine.create('Example Book', start=False)
        self.engine._add(task['id'], [{'url': 'https://books.example/book', 'title': 'Example Book information and discussion', 'snippet': 'Read online chapter 1'}, {'url': 'https://ordinary.example/book', 'title': 'Example Book', 'snippet': 'discussion'}], 'web')
        self.engine._add(task['id'], [{'url': 'https://books.example/book', 'title': 'Example Book EPUB download', 'snippet': 'EPUB download attachment'}], 'aggregate')
        self.engine._follow(task['id'], time.monotonic() + 5)
        self.assertEqual(self.engine.tools.reads, ['https://books.example/book'])

    def test_resource_follow_priority_is_separate_from_relevance(self):
        task = self.engine.create('Atlas', author='A Writer', start=False)
        self.engine._add(task['id'], [
            {'url': 'https://shop.example/book', 'title': 'Atlas A Writer PDF buy paperback', 'snippet': 'price $19'},
            {'url': 'https://readers.example/entry', 'title': 'Atlas', 'snippet': 'attachment download'},
            {'url': 'https://en.wikipedia.org/wiki/Atlas', 'title': 'Atlas A Writer', 'snippet': 'encyclopedia'},
        ], 'web')
        rows = self.engine.get(task['id'])['candidates']
        best = max(rows, key=lambda row: row.get('follow_priority', 0))
        self.assertEqual(best['url'], 'https://readers.example/entry')

    def test_html_forum_discovery_searches_host_then_follows_attachment(self):
        class UnknownTools(FixtureTools):
            def __init__(self):
                self.queries, self.reads = [], []
            def search(self, query, **kwargs):
                self.queries.append(query)
                return [{'url': 'https://readers.example/entry?id=7', 'title': 'Atlas discussion'}]
            def read(self, url, timeout=None, cancel_event=None):
                self.reads.append(url)
                html = '<meta name="generator" content="Discuz! X3.5"><title>Atlas</title>'
                if 'id=7' in url:
                    html += '<p><a href="/asset?id=8">Download attachment</a></p>'
                return {'url': url, 'html': html}
        import time
        tools = UnknownTools()
        self.engine.tools = tools
        task = self.engine.create('Atlas', start=False)
        self.engine._add(task['id'], [{'url': 'https://readers.example/catalog', 'title': 'Atlas'}], 'web')
        self.engine._follow(task['id'], time.monotonic() + 5)
        result = self.engine.get(task['id'])
        self.assertEqual(tools.queries, ['Atlas site:readers.example'])
        attachment = next(row for row in result['candidates'] if 'id=8' in row['url'])
        self.assertEqual([x['url'] for x in attachment['evidence'][0]][-3:], ['https://readers.example/catalog', 'https://readers.example/entry?id=7', 'https://readers.example/asset?id=8'])
        root = next(row for row in result['candidates'] if row['url'].endswith('/catalog'))
        self.assertEqual(root['source_type'], 'forum')
        restored = Engine(self.temp.name, tools).get(task['id'])
        self.assertEqual(next(row for row in restored['candidates'] if row['url'].endswith('/catalog'))['source_type'], 'forum')

    def test_alias_query_can_discover_a_resource(self):
        class AliasTools(FixtureTools):
            def search(self, query, limit=6, timeout=None, match_terms=None, cancel_event=None, platform=None):
                if query.startswith("石头记"):
                    return [{"url": "https://pan.quark.cn/s/Alias", "title": "石头记 TXT", "snippet": "曹雪芹"}]
                return []
        self.engine.tools = AliasTools()
        task = self.engine.create("红楼梦", aliases=["石头记"], start=False)
        self.engine.run(task["id"])
        result = self.engine.get(task["id"])
        self.assertTrue(any(x["url"] == "https://pan.quark.cn/s/Alias" for x in result["candidates"]))

    def test_following_starts_while_another_route_is_searching(self):
        read_started = threading.Event()
        observed = []
        class SlowTools(FixtureTools):
            def search(self, query, limit=6, timeout=None, match_terms=None, cancel_event=None, platform=None):
                if "论坛" in query:
                    observed.append(read_started.wait(1))
                    return []
                if query == "红楼梦":
                    return [{"url": "https://example.org/download", "title": "红楼梦 TXT 下载", "snippet": "全文"}]
                return []
            def read(self, url, timeout=None, cancel_event=None):
                read_started.set()
                return {"url": url, "status": 200, "html": '<article>红楼梦 https://pan.quark.cn/s/Interleave 提取码: ab12</article>', "content_type": "text/html"}
        self.engine.tools = SlowTools()
        task = self.engine.create("红楼梦", start=False)
        self.engine.run(task["id"])
        self.assertEqual(observed, [True])
        self.assertTrue(any(x["url"] == "https://pan.quark.cn/s/Interleave" for x in self.engine.get(task["id"])["candidates"]))

    def test_author_and_format_rank_above_same_title_video(self):
        task = self.engine.create("红楼梦", author="曹雪芹", start=False)
        self.engine._add(task["id"], [
            {"url": "https://example.org/video", "title": "红楼梦短剧全集免费在线观看", "snippet": "高清第3集"},
            {"url": "https://example.org/book", "title": "红楼梦 EPUB 曹雪芹", "snippet": "电子书下载"},
        ], "web")
        rows = self.engine.get(task["id"])["candidates"]
        self.assertEqual(rows[0]["url"], "https://example.org/book")
        video = next(x for x in rows if x["url"].endswith("/video"))
        self.assertEqual(video.get("match_level"), "low")
        self.assertIn("作者匹配", rows[0].get("match_reasons", []))
        self.assertNotEqual(rows[0].get("content_match"), "verified")

    def test_novel_video_platform_result_is_low_but_learning_video_is_retained(self):
        row = {"url": "https://www.bilibili.com/video/BV15mhHzUE4G", "title": "我能召唤历史喵1-7合集", "snippet": "动画合集"}
        novel = self.engine.create("我能召唤历史喵", start=False)
        self.engine._add(novel["id"], [row], "forum")
        candidate = self.engine.get(novel["id"])["candidates"][0]
        self.assertEqual(candidate["match_level"], "low")
        self.assertEqual(candidate["media_type"], "video")
        learning = self.engine.create("Python 入门", kind="learning", start=False)
        self.engine._add(learning["id"], [{**row, "title": "Python 入门课程"}], "web")
        self.assertEqual(self.engine.get(learning["id"])["candidates"][0]["match_level"], "related")

    def test_formats_attached_to_chinese_title_are_recognized(self):
        task = self.engine.create("红楼梦", start=False)
        self.engine._add(task["id"], [{"url": "https://example.org/book", "title": "红楼梦txt下载_EPUB电子书", "snippet": "全文"}], "web")
        candidate = self.engine.get(task["id"])["candidates"][0]
        self.assertEqual(candidate["formats"], ["TXT", "EPUB"])

    def test_follow_keeps_supported_ebook_and_archive_files(self):
        class FileTools(FixtureTools):
            def read(self, url, timeout=None, cancel_event=None):
                return {"url": url, "status": 200, "html": '<p>红楼梦 https://example.org/book.zip</p><p>红楼梦 https://example.org/book.mobi</p><p>红楼梦 https://example.org/book.azw3</p>', "content_type": "text/html"}
        self.engine.tools = FileTools()
        task = self.engine.create("红楼梦", start=False)
        self.engine._add(task["id"], [{"url": "https://example.org/download", "title": "红楼梦下载"}], "web")
        import time
        self.engine._follow(task["id"], time.monotonic() + 5, max_pages=1)
        files = [x for x in self.engine.get(task["id"])["candidates"] if x["kind"] == "file"]
        self.assertEqual({x["url"] for x in files}, {"https://example.org/book.zip", "https://example.org/book.mobi", "https://example.org/book.azw3"})

    def test_share_in_search_snippet_keeps_source_path(self):
        task = self.engine.create("我能召唤历史喵", start=False)
        self.engine._add(task["id"], [{"url": "https://example.org/question/1", "title": "我能召唤历史喵",
            "snippet": "资料 https://pan.baidu.com/s/Ab12?pwd=tk7u"}], "aggregate")
        rows = self.engine.get(task["id"])["candidates"]
        share = next(row for row in rows if row["kind"] == "share")
        self.assertEqual(share["password"], "tk7u")
        self.assertEqual(share["evidence"][0][-2]["url"], "https://example.org/question/1")
        self.assertEqual(share["validation"], "unchecked")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = Engine(Path(self.temp.name), FixtureTools(), {"page_budget": 6, "task_timeout": 30})

    def tearDown(self):
        self.temp.cleanup()

    def test_follows_unknown_forum_to_channel_to_drive_and_persists_provenance(self):
        task = self.engine.create("红楼梦", "novel", start=False)
        self.engine.run(task["id"])
        result = self.engine.get(task["id"])
        self.assertEqual(set(result["routes"]), {"web", "forum", "telegram", "tieba", "drive", "aggregate"})
        share = next(x for x in result["candidates"] if x["url"] == "https://pan.quark.cn/s/Ab12")
        self.assertEqual(share["password"], "ab12")
        path = share["evidence"][0]
        self.assertEqual([x["url"] for x in path][-3:], ["https://books.example.org/thread/7", "https://t.me/books_public/11", "https://pan.quark.cn/s/Ab12"])
        self.assertEqual(result["routes"]["web"]["status"], "no_match")
        self.assertEqual(result["routes"]["aggregate"]["status"], "partial")
        self.assertEqual(share["validation"], "unchecked")
        self.assertTrue((Path(self.temp.name) / (task["id"] + ".json")).exists())

    def test_cancelled_task_never_starts_search(self):
        task = self.engine.create("红楼梦", "novel", start=False)
        self.engine.cancel(task["id"])
        self.engine.run(task["id"])
        result = self.engine.get(task["id"])
        self.assertEqual(result["status"], "cancelled")
        self.assertEqual(result["candidates"], [])
        self.assertTrue(all(x["status"] == "cancelled" for x in result["routes"].values()))

    def test_page_budget_limits_following_and_is_visible(self):
        self.engine.config["page_budget"] = 1
        task = self.engine.create("红楼梦", "novel", start=False)
        self.engine.run(task["id"])
        result = self.engine.get(task["id"])
        self.assertEqual(result["budget"]["pages_read"], 1)
        self.assertFalse(any("pan.quark.cn" in x["url"] for x in result["candidates"]))
        self.assertTrue(any("预算" in e["message"] for e in result["events"]))

    def test_unknown_task_id_cannot_be_used_as_filesystem_path(self):
        with self.assertRaises(KeyError):
            self.engine.get("../outside")


if __name__ == "__main__":
    unittest.main()
