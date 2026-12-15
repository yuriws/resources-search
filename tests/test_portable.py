import os
from pathlib import Path
import tempfile
import json
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
import unittest
from unittest.mock import patch

from finder import portable_support


class PortableTests(unittest.TestCase):
    def test_older_external_opencli_is_not_invoked_or_replaced(self):
        from finder.connectors import Connectors
        from finder.model import ConnectorError
        for version in ('1.9.0', '', '2.1.0-beta.1'):
            with self.subTest(version=version), patch('finder.connectors.request_json', return_value={
                    'extensionConnected': True, 'daemonVersion': version}), patch.object(Connectors, 'opencli') as spawn:
                with self.assertRaises(ConnectorError):
                    Connectors('.', {}).tieba('example')
                spawn.assert_not_called()

    def test_bundled_node_works_without_system_path(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            node = root / 'runtime/node/node.exe'
            node.parent.mkdir(parents=True)
            node.touch()
            with patch.dict(os.environ, {'PATH': ''}):
                self.assertEqual(portable_support.node_executable(root), str(node))

    def test_detects_edge_in_local_appdata(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            browser = root / 'Microsoft/Edge/Application/msedge.exe'
            browser.parent.mkdir(parents=True)
            browser.touch()
            with patch.dict(os.environ, {'LOCALAPPDATA': str(root), 'ProgramFiles': '', 'ProgramFiles(x86)': ''}):
                self.assertEqual(portable_support.browser_executable({}), str(browser))

    def test_configured_existing_browser_takes_priority(self):
        with tempfile.TemporaryDirectory() as folder:
            browser = Path(folder) / 'custom.exe'
            browser.touch()
            self.assertEqual(portable_support.browser_executable({'browser_path': str(browser)}), str(browser))

    def test_source_manifest_excludes_private_state_and_symlinks(self):
        from scripts.build_portable import source_files
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ['README.md', 'LICENSE', 'app.py', 'config.json', 'config.example.json', 'data/history.json',
                         'runtime/private.txt', 'finder/network.py', 'finder/__pycache__/x.pyc',
                         'docs/portable.md', 'tmp123/secret.txt', 'tests/test_example.py']:
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('example', encoding='utf-8')
            included = {path.relative_to(root).as_posix() for path in source_files(root)}
            self.assertEqual(included, {'README.md', 'LICENSE', 'app.py', 'config.example.json', 'finder/network.py',
                                        'docs/portable.md', 'tests/test_example.py'})

    @unittest.skipUnless(os.name == 'nt', 'Windows process ownership')
    def test_duplicate_launcher_and_force_close_release_port(self):
        source = Path(__file__).resolve().parent.parent
        with tempfile.TemporaryDirectory(prefix='便携版 test ') as folder:
            root = Path(folder)
            for name in ('app.py', 'portable.py'):
                shutil.copy2(source / name, root / name)
            for name in ('finder', 'static'):
                shutil.copytree(source / name, root / name, ignore=shutil.ignore_patterns('__pycache__'))
            with socket.socket() as probe:
                probe.bind(('127.0.0.1', 0))
                port = probe.getsockname()[1]
            command = [sys.executable, str(root / 'portable.py'), '--no-services', '--no-browser', '--port', str(port)]
            process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            try:
                deadline = time.monotonic() + 12
                while True:
                    try:
                        with opener.open(f'http://127.0.0.1:{port}/api/tasks', timeout=.5) as response:
                            self.assertEqual(json.load(response), {'tasks': []})
                        break
                    except OSError:
                        if process.poll() is not None or time.monotonic() >= deadline:
                            self.fail('Portable app failed to start')
                        time.sleep(.1)
                duplicate = subprocess.run(command, capture_output=True, timeout=5)
                self.assertEqual(duplicate.returncode, 0, duplicate.stderr.decode('utf-8', 'replace'))
                self.assertIn(b'already running', duplicate.stdout)
                with opener.open(f'http://127.0.0.1:{port}/api/tasks', timeout=1) as response:
                    self.assertEqual(response.status, 200)
            finally:
                process.terminate()
                process.communicate(timeout=10)
            deadline = time.monotonic() + 5
            while True:
                with socket.socket() as probe:
                    if probe.connect_ex(('127.0.0.1', port)) != 0:
                        break
                self.assertLess(time.monotonic(), deadline, 'App child remained after launcher exited')
                time.sleep(.1)

