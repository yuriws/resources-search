import unittest
from finder.parsing import resource_links, merge_candidates, share_password


class LinkCleanupTests(unittest.TestCase):
    def test_raw_and_encoded_closing_brackets_are_not_part_of_share_password(self):
        for suffix in ['】', '%E3%80%91', '）。']:
            with self.subTest(suffix=suffix):
                url='https://pan.baidu.com/s/Book?pwd=zkhp'+suffix
                row=resource_links('Bloom 资源：【'+url,['Bloom'])[0]
                self.assertEqual(row['url'],'https://pan.baidu.com/s/Book?pwd=zkhp')
                self.assertEqual(row['password'],'zkhp')
                self.assertEqual(share_password(url),'zkhp')

    def test_normalization_merges_dirty_link_and_retains_original(self):
        dirty='https://pan.baidu.com/s/Book?pwd=zkhp】'
        rows=merge_candidates([{'url':dirty,'title':'Bloom','password':'zkhp】'},
                               {'url':'https://pan.baidu.com/s/Book?pwd=zkhp','title':'Bloom'}])
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]['url'],'https://pan.baidu.com/s/Book?pwd=zkhp')
        self.assertEqual(rows[0]['password'],'zkhp')
        self.assertEqual(rows[0]['original_url'],dirty)

    def test_balanced_parentheses_and_signed_query_remain_intact(self):
        url='https://files.example/Book_(Edition).pdf?token=A%2FB%2BC%3D&sig=abc=='
        row=merge_candidates([{'url':url,'title':'Bloom'}])[0]
        self.assertEqual(row['url'],url)
        self.assertEqual(share_password('https://pan.baidu.com/s/Book?pwd=zkhp'),'zkhp')

    def test_literal_query_parameter_names_are_not_decoded_as_html_entities(self):
        for url in ['https://files.example/Book.pdf?token=abc&copy=1&sig=xyz',
                    'https://files.example/Book.pdf?token=abc&notit=1&sig=xyz']:
            self.assertEqual(merge_candidates([{'url':url}])[0]['url'],url)
