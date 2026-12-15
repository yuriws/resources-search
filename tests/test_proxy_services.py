import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from finder.services import Services


class ProxyServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        exe = self.root / 'runtime/pansou/pansou.exe'
        exe.parent.mkdir(parents=True)
        exe.touch()
        self.service = Services(self.root, {'pansou_url': 'http://127.0.0.1:18888'})

    def test_proxy_change_does_not_restart_a_remote_pansou(self):
        self.assertTrue(hasattr(self.service, 'apply_telegram_proxy'), 'Service apply is missing')
        self.service.config['pansou_url'] = 'https://pansou.example'
        result = self.service.apply_telegram_proxy('http://127.0.0.1:7890')
        self.assertEqual(result['state'], 'restart_required')

    def test_restart_failure_does_not_claim_proxy_is_applied(self):
        self.assertTrue(hasattr(self.service, 'apply_telegram_proxy'), 'Service apply is missing')
        with patch.object(self.service, '_stop_pansou', side_effect=OSError('access denied')):
            result = self.service.apply_telegram_proxy('http://127.0.0.1:7890')
        self.assertEqual(result['state'], 'restart_required')

    def test_successful_restart_launches_pansou_with_new_proxy(self):
        self.assertTrue(hasattr(self.service, 'apply_telegram_proxy'), 'Service apply is missing')
        launched = []
        with patch.object(self.service, '_stop_pansou'), patch.object(self.service, 'ready', return_value=True), patch.object(self.service, 'launch', side_effect=lambda args, cwd, env, log: launched.append(env)):
            result = self.service.apply_telegram_proxy('http://127.0.0.1:8080')
        self.assertEqual(result['state'], 'applied')
        self.assertEqual(launched[0]['PROXY'], 'http://127.0.0.1:8080')
        self.assertIn('localhost', launched[0]['NO_PROXY'])


if __name__ == '__main__':
    unittest.main()
