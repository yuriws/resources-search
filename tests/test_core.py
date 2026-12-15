import unittest

from finder.planner import build_plan
from finder.parsing import canonical_url, merge_candidates, extract_page


class PlannerTests(unittest.TestCase):
    def test_discovers_sources_for_all_six_routes_without_seed_sites(self):
        plan = build_plan("红楼梦", "novel", "曹雪芹", ["石头记"])
        self.assertEqual(set(plan), {"web", "forum", "telegram", "tieba", "drive", "aggregate"})
        self.assertTrue(any("论坛" in q and "红楼梦" in q for q in plan["forum"]))
        self.assertTrue(any("site:t.me" in q for q in plan["telegram"]))
        self.assertTrue(any("石头记" in q for q in plan["web"]))

    def test_rejects_blank_and_excessive_queries(self):
        for query in ["  ", "x" * 241]:
            with self.assertRaises(ValueError):
                build_plan(query, "novel")

    def test_author_keeps_broad_resource_queries(self):
        plan = build_plan("红楼梦", "novel", "曹雪芹")
        self.assertIn("红楼梦 电子书 全本", plan["web"])
        self.assertIn("红楼梦 网盘 电子书 全本", plan["drive"])
        self.assertIn("红楼梦 资源搜索 分享", plan["aggregate"])


class ParsingTests(unittest.TestCase):
    def test_forum_search_form_and_thread_structure_detect_unfamiliar_host(self):
        page = extract_page('<form action="/lookup"><input name="srchtxt"></form><p><a href="/viewtopic.php?t=7">Atlas</a></p>', 'https://readers.example/', ['Atlas'])
        self.assertTrue(page.get('is_forum'))
        ordinary = extract_page('<form action="/search"></form><p><a href="/book">Atlas</a></p>', 'https://shop.example/', ['Atlas'])
        self.assertFalse(ordinary.get('is_forum'))

    def test_sponsored_download_block_is_excluded(self):
        page = extract_page('<title>Atlas</title><div class="sponsored"><a href="/download-ad">Download</a></div><p><a href="/asset">Download attachment</a></p>', 'https://readers.example/', ['Atlas'])
        self.assertEqual([x['url'] for x in page['links']], ['https://readers.example/asset'])

    def test_resource_labelled_blocks_can_use_matching_title(self):
        html = '<title>Atlas</title><p>Atlas discussion</p><p>Baidu drive: <a href="https://pan.baidu.com/s/BookFile">Download</a></p><p>百度网盘 提取码: ab12 <a href="https://pan.baidu.com/s/Chinese">下载</a></p><p>Other book Baidu drive: <a href="https://pan.baidu.com/s/Other">Download</a></p>'
        links = extract_page(html, 'https://readers.example/', ['Atlas'])['links']
        self.assertEqual({x['url'] for x in links}, {'https://pan.baidu.com/s/BookFile', 'https://pan.baidu.com/s/Chinese'})
        self.assertEqual(next(x for x in links if x['url'].endswith('/Chinese'))['password'], 'ab12')

    def test_duplicate_metadata_keeps_resource_hints_and_inspected_state(self):
        from finder.quality import assess_candidate
        first = {'url': 'https://books.example/book', 'kind': 'clue', 'title': 'Example Book information and discussion', 'snippet': 'Read online chapter 1', 'route': 'web', 'read_status': 'read', 'validation': 'available', 'validation_note': 'checked public entry', 'content_match': 'page_keyword', 'forum_evidence': True, 'password': 'ab12', 'provenance': [{'source_url': 'https://t.me/first/1', 'password': 'ab12'}], 'evidence': [[{'url': 'https://t.me/first/1'}]]}
        later = {'url': first['url'], 'kind': 'clue', 'title': 'Example Book EPUB download', 'snippet': 'EPUB download attachment', 'route': 'forum', 'read_status': 'unread', 'validation': 'unchecked', 'password': 'cd34', 'provenance': [{'source_url': 'https://t.me/later/2', 'password': 'cd34'}], 'evidence': [[{'url': 'https://t.me/later/2'}]]}
        merged = merge_candidates([first, later])[0]
        task = {'query': 'Example Book', 'kind': 'novel'}
        self.assertGreater(assess_candidate(merged, task)['follow_priority'], 0)
        self.assertEqual(merged['read_status'], 'read')
        self.assertEqual(merged['validation'], 'available')
        self.assertEqual(merged['validation_note'], 'checked public entry')
        self.assertEqual(merged['content_match'], 'page_keyword')
        self.assertEqual(merged['password'], 'ab12')
        self.assertTrue(merged['forum_evidence'])
        self.assertEqual(len(merged['provenance']), 2)
        self.assertEqual(len(merged['evidence']), 2)
        self.assertEqual(set(merged['routes']), {'web', 'forum'})
        self.assertEqual(merge_candidates([merged, later])[0]['snippet'], merged['snippet'])
        reverse = merge_candidates([later, first])[0]
        self.assertEqual(reverse['read_status'], 'read')
        self.assertEqual(reverse['validation'], 'available')
        self.assertEqual(reverse['validation_note'], 'checked public entry')
        self.assertEqual(assess_candidate(reverse, task)['follow_priority'], assess_candidate(merged, task)['follow_priority'])

    def test_unknown_forum_evidence_and_local_attachment_context(self):
        page = extract_page('<meta name="generator" content="Discuz! X3.5"><title>Atlas</title><form action="/lookup"><input name="srchtxt"></form><p><a href="/entry?id=7">Atlas discussion</a></p><p><a href="/asset?id=8">Download attachment</a></p><p>Other book <a href="/asset?id=9">Download</a></p>', 'https://readers.example/entry', ['Atlas'])
        self.assertTrue(page.get('is_forum'))
        self.assertIn('https://readers.example/asset?id=8', [x['url'] for x in page['links']])
        self.assertNotIn('https://readers.example/asset?id=9', [x['url'] for x in page['links']])

    def test_generic_download_anchors_do_not_borrow_neighbor_relevance(self):
        page = extract_page('<title>Other</title><p>Atlas review</p><p>Other book <a href="/download">Download</a></p>', 'https://readers.example/', ['Atlas'])
        self.assertEqual(page['links'], [])

    def test_extracts_plain_text_links_and_pairs_each_password(self):
        html = '<article><p>红楼梦 TXT https://pan.baidu.com/s/One 提取码: ab12</p><p>红楼梦 EPUB https://pan.quark.cn/s/Two 提取码: cd34</p></article>'
        links = extract_page(html, "https://example.org/book", ["红楼梦"])["links"]
        self.assertEqual({x["url"]: x["password"] for x in links}, {
            "https://pan.baidu.com/s/One": "ab12", "https://pan.quark.cn/s/Two": "cd34"})

    def test_anchor_password_is_not_taken_from_another_link(self):
        html = '<p>红楼梦 <a href="https://pan.baidu.com/s/One">TXT</a> 提取码: ab12 <a href="https://pan.quark.cn/s/Two">EPUB</a> 提取码: cd34</p>'
        links = extract_page(html, "https://example.org/book", ["红楼梦"])["links"]
        self.assertEqual({x["url"]: x["password"] for x in links}, {
            "https://pan.baidu.com/s/One": "ab12", "https://pan.quark.cn/s/Two": "cd34"})

    def test_plain_text_link_and_password_on_separate_lines(self):
        html = '<p>红楼梦 TXT<br>https://pan.quark.cn/s/Lines<br>提取码: ab12</p>'
        links = extract_page(html, "https://example.org/book", ["红楼梦"])["links"]
        self.assertEqual([(x["url"], x["password"]) for x in links], [("https://pan.quark.cn/s/Lines", "ab12")])

    def test_missing_password_does_not_reuse_previous_shares_code(self):
        html = '<p>红楼梦 <a href="https://pan.baidu.com/s/One">TXT</a> 提取码: ab12 <a href="https://pan.quark.cn/s/Two">EPUB</a></p>'
        links = extract_page(html, "https://example.org/book", ["红楼梦"])["links"]
        self.assertEqual({x["url"]: x["password"] for x in links}, {
            "https://pan.baidu.com/s/One": "ab12", "https://pan.quark.cn/s/Two": ""})

    def test_bare_download_block_uses_title_but_other_book_stays_excluded(self):
        html = '<title>红楼梦</title><p>红楼梦资料</p><p>下载链接：https://pan.baidu.com/s/One</p><p>Python 教材 https://pan.quark.cn/s/Other</p>'
        links = extract_page(html, "https://example.org/book", ["红楼梦"])["links"]
        self.assertEqual([x["url"] for x in links], ["https://pan.baidu.com/s/One"])

    def test_extracts_encoded_share_and_ignores_unrelated_paragraph(self):
        html = '<article><p>红楼梦 https%3A%2F%2Fpan.quark.cn%2Fs%2FEncoded 提取码：ef56</p><p>Python 教材 https://pan.baidu.com/s/Other 提取码: zz99</p></article>'
        links = extract_page(html, "https://example.org/book", ["红楼梦"])["links"]
        self.assertEqual([(x["url"], x["password"]) for x in links], [("https://pan.quark.cn/s/Encoded", "ef56")])

    def test_share_identity_preserves_case_and_password_remains_separate(self):
        self.assertEqual(canonical_url("https://PAN.BAIDU.COM/s/1AbC?pwd=1234&utm_source=a"),
                         "https://pan.baidu.com/s/1AbC")
        self.assertNotEqual(canonical_url("https://pan.baidu.com/s/1AbC"),
                            canonical_url("https://pan.baidu.com/s/1abc"))

    def test_dedup_combines_paths_password_and_routes(self):
        a = {"url": "https://pan.baidu.com/s/1AbC", "title": "红楼梦", "route": "web", "evidence": [[{"url": "https://example.org/a", "label": "网页"}]]}
        b = {"url": "https://pan.baidu.com/s/1AbC?pwd=1234", "title": "红楼梦全集", "route": "drive", "password": "1234", "evidence": [[{"url": "https://t.me/demo/1", "label": "频道"}]]}
        items = merge_candidates([a, b])
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["password"], "1234")
        self.assertEqual(set(items[0]["routes"]), {"web", "drive"})
        self.assertEqual(len(items[0]["evidence"]), 2)

    def test_extracts_relevant_resource_and_ignores_script_and_unrelated_nav(self):
        html = '''<title>红楼梦资料</title><nav><a href="https://t.me/advertisements">加入广告</a></nav>
        <article><p>红楼梦 电子书 提取码: ab12 <a href="https://pan.quark.cn/s/Ab12">下载红楼梦</a></p>
        <a href="https://t.me/books_public">红楼梦书籍频道</a></article>
        <script>https://evil.example/</script>'''
        page = extract_page(html, "https://example.org/book", ["红楼梦"])
        self.assertEqual(page["title"], "红楼梦资料")
        urls = [x["url"] for x in page["links"]]
        self.assertIn("https://pan.quark.cn/s/Ab12", urls)
        self.assertNotIn("https://t.me/advertisements", urls)
        share = next(x for x in page["links"] if "quark" in x["url"])
        self.assertEqual(share["password"], "ab12")

    def test_login_page_is_not_resource_validation(self):
        page = extract_page('<title>用户登录</title><form><input type="password">请登录后查看附件</form>', "https://example.org/thread/1", ["教材"])
        self.assertTrue(page["login_required"])


if __name__ == "__main__":
    unittest.main()
