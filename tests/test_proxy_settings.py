import importlib
import importlib.util
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch


class ProxyTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('finder.proxy'), 'Proxy detection is not implemented')
        self.proxy = importlib.import_module('finder.proxy')

    def test_normalizes_local_http_addresses_and_rejects_unsafe_or_socks_values(self):
        self.assertEqual(self.proxy.normalize_proxy('127.0.0.1:7890'), 'http://127.0.0.1:7890')
        self.assertEqual(self.proxy.normalize_proxy('http://localhost:8888/'), 'http://localhost:8888')
        self.assertEqual(self.proxy.normalize_proxy('http://[::1]:7890'), 'http://[::1]:7890')
        for value in ['socks5://127.0.0.1:7890', 'http://example.com:7890', 'http://user:secret@localhost:7890',
                      'http://127.0.0.1:99999', 'http://localhost:7890/private', 7890]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.proxy.normalize_proxy(value)

    def test_windows_protocol_map_prefers_https_and_excludes_socks(self):
        self.assertEqual(self.proxy.parse_system_proxy('http=127.0.0.1:8080;https=127.0.0.1:7890;socks=127.0.0.1:1080'),
                         ['http://127.0.0.1:7890', 'http://127.0.0.1:8080'])

    def test_only_known_proxy_process_listeners_become_candidates(self):
        processes = '"FlClashCore.exe","44","Console","1","1 K"\n"python.exe","55","Console","1","1 K"\n'
        sockets = '  TCP    0.0.0.0:7890    0.0.0.0:0    LISTENING    44\n  TCP    127.0.0.1:17860    0.0.0.0:0    LISTENING    55\n  TCP    127.0.0.1:7890    1.1.1.1:443    ESTABLISHED    44\n'
        self.assertEqual(self.proxy.parse_proxy_listeners(processes, sockets), [('http://127.0.0.1:7890', 'FlClashCore.exe')])

    def test_detection_deduplicates_addresses_and_selects_only_verified_transport(self):
        candidates = [('127.0.0.1:7890', 'system'), ('http://127.0.0.1:7890', 'environment'),
                      ('127.0.0.1:8080', 'listener'), ('http://secret:password@localhost:9', 'environment')]
        def probe(url):
            return {'reachable': url.endswith(':8080'), 'message': 'transport result'}
        with patch.object(self.proxy, 'discover_candidates', return_value=candidates), patch.object(self.proxy, 'probe_proxy', side_effect=probe):
            result = self.proxy.detect_proxy('http://127.0.0.1:7890')
        self.assertEqual(result['selected'], 'http://127.0.0.1:8080')
        self.assertEqual(len(result['candidates']), 2)
        self.assertNotIn('password', json.dumps(result))

    def test_no_working_proxy_does_not_report_success_or_pick_a_closed_port(self):
        with patch.object(self.proxy, 'discover_candidates', return_value=[('127.0.0.1:7890', 'system')]), patch.object(self.proxy, 'probe_proxy', return_value={'reachable': False, 'message': 'unreachable'}):
            result = self.proxy.detect_proxy('')
        self.assertEqual(result['selected'], '')
        self.assertFalse(result['candidates'][0]['reachable'])


class ProxySettingsTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('finder.settings'), 'Proxy settings are not implemented')
        module = importlib.import_module('finder.settings')
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.config = {'telegram_proxy': 'http://127.0.0.1:7890', 'engines': ['bing']}
        self.root.joinpath('config.json').write_text(json.dumps({'telegram_proxy': self.config['telegram_proxy'], 'custom_option': 12}), encoding='utf-8')
        self.services = type('Service', (), {'apply_telegram_proxy': lambda _, value: {'state': 'applied', 'message': 'restarted'}})()
        self.engine = type('Engine', (), {'lock': threading.RLock(), 'tasks': {}, 'config': self.config,
                                         'tools': type('Tools', (), {'config': self.config})()})()
        self.settings = module.ProxySettings(self.root, self.engine, self.services)

    def test_save_preserves_unrelated_config_and_applies_to_live_connectors(self):
        result = self.settings.save('127.0.0.1:8080')
        saved = json.loads(self.root.joinpath('config.json').read_text(encoding='utf-8'))
        self.assertEqual(saved, {'telegram_proxy': 'http://127.0.0.1:8080', 'custom_option': 12})
        self.assertEqual(self.engine.tools.config['telegram_proxy'], 'http://127.0.0.1:8080')
        self.assertEqual(result['application']['state'], 'applied')

    def test_running_search_blocks_save_without_mutating_disk(self):
        self.engine.tasks['test'] = {'status': 'running'}
        with self.assertRaises(ValueError):
            self.settings.save('127.0.0.1:8080')
        self.assertEqual(self.settings.get()['telegram_proxy'], 'http://127.0.0.1:7890')
        self.assertIn(':7890', self.root.joinpath('config.json').read_text(encoding='utf-8'))

    def test_failed_disk_write_does_not_change_live_config_or_restart_service(self):
        with patch('finder.settings.os.replace', side_effect=OSError('read only')), patch.object(self.services, 'apply_telegram_proxy') as restart:
            with self.assertRaises(OSError):
                self.settings.save('127.0.0.1:8080')
        self.assertEqual(self.config['telegram_proxy'], 'http://127.0.0.1:7890')
        restart.assert_not_called()

    def test_failed_service_apply_is_visible_and_preserves_saved_value_for_next_start(self):
        with patch.object(self.services, 'apply_telegram_proxy', return_value={'state': 'restart_required', 'message': 'cannot restart'}):
            result = self.settings.save('127.0.0.1:8080')
        self.assertEqual(result['application']['state'], 'restart_required')
        self.assertEqual(self.settings.get()['application']['state'], 'restart_required')
        self.assertEqual(json.loads(self.root.joinpath('config.json').read_text(encoding='utf-8'))['telegram_proxy'], 'http://127.0.0.1:8080')

    def test_invalid_address_is_rejected_without_saving(self):
        with self.assertRaises(ValueError):
            self.settings.save('http://remote.example:7890')
        self.assertEqual(self.config['telegram_proxy'], 'http://127.0.0.1:7890')


if __name__ == '__main__':
    unittest.main()
