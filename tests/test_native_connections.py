import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from finder.connectors import Connectors
from finder.model import ConnectorError
from finder.network import _fetch_page
from finder.services import Services


class NativeConnectionTests(unittest.TestCase):
    def test_explicit_proxy_cannot_be_bypassed_by_system_no_proxy_rules(self):
        import urllib.request
        from finder import network
        self.assertTrue(hasattr(network, 'ExplicitProxy'), 'Explicit proxy transport is missing')
        request = urllib.request.Request('https://t.me/s/books')
        with patch('urllib.request.proxy_bypass', return_value=True):
            network.ExplicitProxy({'https': 'http://127.0.0.1:7890'}).proxy_open(request, 'http://127.0.0.1:7890', 'https')
        self.assertEqual(request.host, '127.0.0.1:7890')
        self.assertEqual(request._tunnel_host, 't.me')

    def test_project_proxy_reaches_pansou_without_mutating_parent_environment(self):
        launched = []
        with tempfile.TemporaryDirectory() as folder, patch.dict('os.environ', {'HTTPS_PROXY': 'http://old.example:8'}, clear=True):
            service = Services(folder, {'pansou_url': 'http://127.0.0.1:18888', 'telegram_proxy': 'http://127.0.0.1:7890'})
            with patch.object(service, 'ready', return_value=False), patch('finder.services.Path.exists', return_value=True), patch.object(service, 'launch', side_effect=lambda args, cwd, env, log: launched.append((log, env))):
                service.start()
            import os
            self.assertEqual(os.environ['HTTPS_PROXY'], 'http://old.example:8')
        env = next(env for name, env in launched if name == 'pansou.log')
        self.assertEqual(env.get('PROXY'), 'http://127.0.0.1:7890')
        self.assertEqual(env.get('HTTPS_PROXY'), 'http://127.0.0.1:7890')
        self.assertIn('127.0.0.1', env.get('NO_PROXY', ''))

    def test_telegram_page_read_uses_project_proxy(self):
        connector = Connectors('.', {'telegram_proxy': 'http://127.0.0.1:7890'})
        with patch('finder.connectors.fetch_page', return_value={'html': 'message', 'url': 'https://t.me/s/books'}) as read:
            result = connector.telegram('https://t.me/books/123', 'Atlas', timeout=9)
        self.assertEqual(result['html'], 'message')
        self.assertEqual(read.call_args.kwargs.get('proxy'), 'http://127.0.0.1:7890')
        self.assertIn('/s/books?', read.call_args.args[0])

    def test_proxy_does_not_bypass_public_url_validation(self):
        with self.assertRaises(ValueError):
            _fetch_page('http://127.0.0.1/private', proxy='http://127.0.0.1:7890')

    def test_proxy_is_applied_to_public_page_transport(self):
        class Response(io.BytesIO):
            url, status = 'https://t.me/s/books', 200
            class Headers:
                def get(self, name, default=''):
                    return 'text/html' if name == 'Content-Type' else default
                def get_content_charset(self):
                    return 'utf-8'
            headers = Headers()
        import urllib.request
        observed = []
        def opener(*handlers):
            observed.extend(handler.proxies for handler in handlers if isinstance(handler, urllib.request.ProxyHandler))
            class Opener:
                def open(self, *args, **kwargs):
                    return Response(b'<p>Atlas</p>')
            return Opener()
        with patch('finder.network.validate_public_url'), patch('finder.network.urllib.request.build_opener', side_effect=opener):
            result = _fetch_page('https://t.me/s/books', proxy='http://127.0.0.1:7890')
        self.assertEqual(result['html'], '<p>Atlas</p>')
        self.assertIn({'http': 'http://127.0.0.1:7890', 'https': 'http://127.0.0.1:7890'}, observed)

    def test_malformed_bridge_health_is_a_connection_error(self):
        for payload in [[], None, 'not status']:
            with self.subTest(payload=payload), patch('finder.connectors.request_json', return_value=payload):
                with self.assertRaises(ConnectorError) as caught:
                    Connectors('.', {}).bridge_status()
                self.assertEqual(caught.exception.code, 'bridge_unavailable')


if __name__ == '__main__':
    unittest.main()
