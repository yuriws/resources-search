"""Workflow contracts across real transport, connectors and task persistence."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest

from finder.connectors import Connectors
from finder.engine import Engine


class WorkflowTests(unittest.TestCase):
    def test_later_snapshot_preserves_all_message_sources_and_codes(self):
        with tempfile.TemporaryDirectory() as temp:
            engine = Engine(Path(temp), object())
            try:
                task = engine.create("The Example Book", start=False)
                first = {"provider": "pansou:first", "source_url": "https://t.me/first/1", "password": "ab12"}
                later = {"provider": "pansou:later", "source_url": "https://t.me/later/2", "password": "cd34"}
                row = {"url": "https://pan.quark.cn/s/Example", "title": "The Example Book", "snippet": "EPUB", **first}
                engine._add(task["id"], [{**row, "provenance": [first]}], "drive")
                engine._add(task["id"], [{**row, "provenance": [first, later]}], "drive")
                merged = engine.get(task["id"])["candidates"][0]
                self.assertEqual(merged["provenance"], [first, later])
                sources = {step["url"] for chain in merged["evidence"] for step in chain}
                self.assertIn("https://t.me/first/1", sources)
                self.assertIn("https://t.me/later/2", sources)
                self.assertEqual(merged["password"], "ab12")
            finally:
                engine.pool.shutdown(wait=True)

    def test_cancel_interrupts_active_network_and_releases_task_slot(self):
        started = threading.Event()
        release = threading.Event()

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                started.set()
                release.wait(6)
                body = json.dumps({"results": []}).encode()
                try:
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        server_thread = threading.Thread(target=server.serve_forever, daemon=True)
        server_thread.start()
        address = "http://127.0.0.1:" + str(server.server_port)
        with tempfile.TemporaryDirectory() as temp:
            config = {"openserp_url": address, "pansou_url": address,
                      "engines": ["bing"], "native_tieba": False, "task_timeout": 30}
            engine = Engine(Path(temp), Connectors(Path(__file__).resolve().parents[1], config), config)
            task = engine.create("The Example Book", start=False)
            worker = threading.Thread(target=engine.run, args=(task["id"],))
            worker.start()
            try:
                self.assertTrue(started.wait(3), "real request did not start")
                before = time.monotonic()
                engine.cancel(task["id"])
                worker.join(2)
                self.assertFalse(worker.is_alive(), "cancel waited for the active socket timeout")
                result = engine.get(task["id"])
                self.assertEqual(result["status"], "cancelled")
                self.assertLess(time.monotonic() - before, 2)
                self.assertTrue(all(r["status"] == "cancelled" for r in result["routes"].values()))
                replacement = engine.create("Another Book", start=False)
                self.assertEqual(replacement["status"], "queued")
            finally:
                release.set()
                worker.join(8)
                engine.pool.shutdown(wait=True)
        server_thread.join(2)

    def test_pansou_snapshots_are_visible_before_connector_returns(self):
        published = threading.Event()
        release = threading.Event()
        stopped = threading.Event()

        class Tools:
            def search(self, query, **kwargs):
                return []

            def pansou(self, query, source="all", on_snapshot=None, cancel_event=None, **kwargs):
                if source != "all":
                    return []
                row = {"url": "https://pan.quark.cn/s/Example", "title": "The Example Book", "snippet": "EPUB"}
                if on_snapshot:
                    on_snapshot([row], {"snapshots": 1, "polling": True, "partial": True, "note": "cache snapshot"})
                published.set()
                release.wait(2)
                stopped.set()
                return [row]

        with tempfile.TemporaryDirectory() as temp:
            engine = Engine(Path(temp), Tools(), {"native_tieba": False, "task_timeout": 20})
            task = engine.create("The Example Book", start=False)
            worker = threading.Thread(target=engine.run, args=(task["id"],))
            worker.start()
            try:
                self.assertTrue(published.wait(2))
                self.assertFalse(stopped.is_set())
                snapshot = engine.get(task["id"])
                self.assertTrue(any(r["kind"] == "share" for r in snapshot["candidates"]))
                self.assertEqual(snapshot["routes"]["drive"]["pansou"]["snapshots"], 1)
            finally:
                release.set()
                worker.join(4)
                engine.pool.shutdown(wait=True)
            restored = Engine(Path(temp), Tools())
            try:
                saved = restored.get(task["id"])
                self.assertEqual(sum(r["kind"] == "share" for r in saved["candidates"]), 1)
                self.assertEqual(saved["routes"]["drive"]["status"], "partial")
            finally:
                restored.pool.shutdown(wait=True)


if __name__ == "__main__":
    unittest.main()
