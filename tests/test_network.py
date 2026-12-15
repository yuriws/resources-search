import http.server
import io
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import patch

from finder import network
from finder.model import ConnectorError


class Handler(http.server.BaseHTTPRequestHandler):
    def handle(self):
        try:
            super().handle()
        except (ConnectionResetError, ConnectionAbortedError):
            pass

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.server.last_path=self.path
        if self.path == '/error':
            self.send_error(403)
            return
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        try:
            if self.path == '/slow':
                for byte in b'{"ok":true}':
                    self.wfile.write(bytes([byte]))
                    self.wfile.flush()
                    time.sleep(.15)
            elif self.path == '/invalid':
                self.wfile.write(b'not json')
            elif self.path == '/large':
                self.wfile.write(b'x' * (network.MAX_BYTES + 1))
            else:
                self.wfile.write(b'{"ok":true}')
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass


class NetworkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        cls.server.daemon_threads = True
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = 'http://127.0.0.1:%s' % cls.server.server_port

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def test_normal_and_http_error(self):
        self.assertEqual(network.request_json(self.url, timeout=2), {'ok': True})
        with self.assertRaises(ConnectorError) as caught:
            network.request_json(self.url + '/error', timeout=2)
        self.assertEqual(caught.exception.code, 'login_required')

    def test_json_explicit_proxy_routes_without_direct_dns(self):
        target='http://resource-finder-unresolvable.invalid/catalogue'
        self.assertEqual(network.request_json(target,timeout=2,proxy=self.url),{'ok':True})
        self.assertEqual(self.server.last_path,target)
        with self.assertRaises(ValueError):
            network.request_json(target,timeout=2,proxy='socks5://127.0.0.1:1234')

    def test_invalid_and_oversized_json_are_structured_errors(self):
        for path in ('/invalid', '/large'):
            with self.subTest(path=path), self.assertRaises(ConnectorError) as caught:
                network.request_json(self.url + path, timeout=2)
            self.assertEqual(caught.exception.code, 'error')

    def test_temp_creation_failure_is_structured(self):
        with patch.object(network.tempfile, 'TemporaryFile', side_effect=PermissionError('denied')):
            with patch.object(subprocess, 'Popen') as start:
                with self.assertRaises(ConnectorError) as caught:
                    network.request_json(self.url, timeout=2)
                self.assertEqual(caught.exception.code, 'unavailable')
                self.assertIsInstance(caught.exception.__cause__, PermissionError)
                start.assert_not_called()

    def test_temp_write_and_seek_failures_close_input(self):
        for operation in ('write', 'seek'):
            with self.subTest(operation=operation):
                stream = io.BytesIO()
                with patch.object(stream, operation, side_effect=OSError('disk failure')):
                    with patch.object(network.tempfile, 'TemporaryFile', return_value=stream):
                        with patch.object(subprocess, 'Popen') as start:
                            with self.assertRaises(ConnectorError) as caught:
                                network.request_json(self.url, timeout=2)
                            self.assertEqual(caught.exception.code, 'unavailable')
                            self.assertIsInstance(caught.exception.__cause__, OSError)
                            start.assert_not_called()
                self.assertTrue(stream.closed)

    def test_worker_start_failure_is_structured(self):
        with patch.object(subprocess, 'Popen', side_effect=OSError('cannot start')):
            with self.assertRaises(ConnectorError) as caught:
                network.request_json(self.url, timeout=2)
        self.assertEqual(caught.exception.code, 'unavailable')

    def test_pre_cancel_does_not_start_worker(self):
        cancel = threading.Event()
        cancel.set()
        with patch.object(subprocess, 'Popen') as start:
            with self.assertRaises(ConnectorError) as caught:
                network.request_json(self.url, timeout=2, cancel_event=cancel)
            self.assertEqual(caught.exception.code, 'cancelled')
            start.assert_not_called()

    def test_cancel_slow_body_reaps_child(self):
        cancel = threading.Event()
        timer = threading.Timer(.3, cancel.set)
        children, tracker = self.track_children()
        timer.start()
        try:
            with tracker, self.assertRaises(ConnectorError) as caught:
                network.request_json(self.url + '/slow', timeout=4, cancel_event=cancel)
            self.assertEqual(caught.exception.code, 'cancelled')
            self.assertTrue(children)
            self.assertTrue(all(child.poll() is not None for child in children))
            self.assertTrue(all(stream.closed for stream in self.worker_inputs))
        finally:
            timer.join()

    def track_children(self, delayed_dns=False, delayed_start=False):
        original = subprocess.Popen
        children = []
        self.worker_inputs = []
        def start(args, **kwargs):
            self.worker_inputs.append(kwargs["stdin"])
            if delayed_start:
                script = ('import time,runpy; time.sleep(1.5); '
                          'runpy.run_path(%r,run_name="__main__")' % args[1])
                args = [sys.executable, '-c', script]
            elif delayed_dns:
                script = ('import socket,time,runpy; '
                          'socket.getaddrinfo=lambda *a,**k: time.sleep(5); '
                          'runpy.run_path(%r,run_name="__main__")' % args[1])
                args = [sys.executable, '-c', script]
            child = original(args, **kwargs)
            children.append(child)
            return child
        return children, patch.object(subprocess, 'Popen', side_effect=start)

    def test_slow_body_has_elapsed_deadline_and_reaps_child(self):
        children, tracker = self.track_children()
        start = time.monotonic()
        with tracker, self.assertRaises(ConnectorError) as caught:
            network.request_json(self.url + '/slow', timeout=.4)
        self.assertEqual(caught.exception.code, 'unavailable')
        self.assertLess(time.monotonic() - start, 1.2)
        self.assertTrue(children)
        self.assertTrue(all(child.poll() is not None for child in children))
        self.assertTrue(all(stream.closed for stream in self.worker_inputs))

    def test_dns_deadline_and_cleanup(self):
        children, tracker = self.track_children(delayed_dns=True)
        start = time.monotonic()
        with tracker, self.assertRaises(ConnectorError) as caught:
            network.fetch_page('https://example.com', timeout=.4)
        self.assertEqual(caught.exception.code, 'unavailable')
        self.assertLess(time.monotonic() - start, 1.2)
        self.assertTrue(children)
        self.assertTrue(all(child.poll() is not None for child in children))
        self.assertTrue(all(stream.closed for stream in self.worker_inputs))

    def test_cancel_during_dns_reaps_child(self):
        children, tracker = self.track_children(delayed_dns=True)
        cancel = threading.Event()
        timer = threading.Timer(.3, cancel.set)
        timer.start()
        start = time.monotonic()
        try:
            with tracker, self.assertRaises(ConnectorError) as caught:
                network.fetch_page('https://example.com', timeout=5, cancel_event=cancel)
            self.assertEqual(caught.exception.code, 'cancelled')
            self.assertLess(time.monotonic() - start, 1.2)
            self.assertTrue(children)
            self.assertTrue(all(child.poll() is not None for child in children))
            self.assertTrue(all(stream.closed for stream in self.worker_inputs))
        finally:
            timer.join()

    def test_large_input_with_delayed_start_obeys_deadline(self):
        children, tracker = self.track_children(delayed_start=True)
        start = time.monotonic()
        with tracker, self.assertRaises(ConnectorError) as caught:
            network.request_json(self.url, data={'payload': 'x' * 1048576}, timeout=.2)
        self.assertEqual(caught.exception.code, 'unavailable')
        self.assertLess(time.monotonic() - start, .9)
        self.assertTrue(children)
        self.assertTrue(all(child.poll() is not None for child in children))
        self.assertTrue(all(stream.closed for stream in self.worker_inputs))

    def test_large_input_with_delayed_start_obeys_cancellation(self):
        children, tracker = self.track_children(delayed_start=True)
        cancel = threading.Event()
        timer = threading.Timer(.1, cancel.set)
        timer.start()
        start = time.monotonic()
        try:
            with tracker, self.assertRaises(ConnectorError) as caught:
                network.request_json(self.url, data={'payload': 'x' * 1048576},
                                     timeout=5, cancel_event=cancel)
            self.assertEqual(caught.exception.code, 'cancelled')
            self.assertLess(time.monotonic() - start, .9)
            self.assertTrue(children)
            self.assertTrue(all(child.poll() is not None for child in children))
            self.assertTrue(all(stream.closed for stream in self.worker_inputs))
        finally:
            timer.join()

    def test_public_guard_still_rejects_local_pages(self):
        with self.assertRaises(ValueError):
            network.fetch_page('http://127.0.0.1', timeout=2)


if __name__ == '__main__':
    unittest.main()
