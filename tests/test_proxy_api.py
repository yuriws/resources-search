import inspect
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

from finder.engine import Engine
from finder.server import make_server
from finder.settings import ProxySettings
from test_engine import FixtureTools


class ProxyApiTests(unittest.TestCase):
    def setUp(self):
        self.assertIn('settings', inspect.signature(make_server).parameters, 'Proxy settings API is not connected')
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.tools = FixtureTools()
        self.tools.config = {'telegram_proxy': 'http://127.0.0.1:7890'}
        self.engine = Engine(self.root / 'tasks', self.tools, self.tools.config)
        services = type('Services', (), {'apply_telegram_proxy': lambda _, value: {'state': 'applied', 'message': 'updated'}})()
        self.settings = ProxySettings(self.root, self.engine, services)
        self.server = make_server(self.engine, Path(__file__).resolve().parents[1] / 'static', 0, settings=self.settings)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'

    def tearDown(self):
        if not hasattr(self, 'server'):
            return
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.engine.pool.shutdown(wait=True)
        self.temp.cleanup()

    def post(self, path, body, origin=None):
        headers = {'Content-Type': 'application/json', 'X-Resource-Finder': '1'}
        if origin:
            headers['Origin'] = origin
        request = urllib.request.Request(self.base + path, json.dumps(body).encode(), headers=headers)
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as exc:
            return exc.code, json.load(exc)

    def test_save_endpoint_applies_and_reload_returns_persisted_address(self):
        code, data = self.post('/api/proxy', {'telegram_proxy': '127.0.0.1:8888'})
        self.assertEqual(code, 200)
        self.assertEqual(data['application']['state'], 'applied')
        with urllib.request.urlopen(self.base + '/api/proxy') as response:
            self.assertEqual(json.load(response)['telegram_proxy'], 'http://127.0.0.1:8888')
        self.assertEqual(json.loads((self.root / 'config.json').read_text())['telegram_proxy'], 'http://127.0.0.1:8888')

    def test_cross_site_request_cannot_detect_or_change_proxy(self):
        for path in ['/api/proxy', '/api/proxy/detect', '/api/proxy/test']:
            code, _ = self.post(path, {'telegram_proxy': '127.0.0.1:8888'}, 'https://untrusted.example')
            self.assertEqual(code, 403)
        self.assertFalse((self.root / 'config.json').exists())

    def test_missing_address_cannot_accidentally_clear_config(self):
        code, _ = self.post('/api/proxy', {})
        self.assertEqual(code, 400)
        self.assertEqual(self.tools.config['telegram_proxy'], 'http://127.0.0.1:7890')

    def test_detect_does_not_write_config(self):
        with patch('finder.settings.detect_proxy', return_value={'selected': 'http://127.0.0.1:8888', 'candidates': []}):
            code, data = self.post('/api/proxy/detect', {})
        self.assertEqual(code, 200)
        self.assertEqual(data['selected'], 'http://127.0.0.1:8888')
        self.assertEqual(self.tools.config['telegram_proxy'], 'http://127.0.0.1:7890')
        self.assertFalse((self.root / 'config.json').exists())
