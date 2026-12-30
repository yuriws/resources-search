from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
from pathlib import Path
from urllib.parse import urlsplit, unquote

from .model import ConnectorError


def make_server(engine, static_dir, port=17860, settings=None):
    static_dir = Path(static_dir).resolve()

    class Handler(BaseHTTPRequestHandler):
        server_version = "ResourceFinder/0.1"

        def log_message(self, format, *args):
            pass

        def allowed_host(self):
            return self.headers.get("Host") in {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}

        def send(self, code, value, content_type="application/json; charset=utf-8", filename=None):
            body = value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
            if filename:
                self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if not self.allowed_host():
                return self.send(403, {"error": "只允许本机访问"})
            path = urlsplit(self.path).path
            try:
                if path == "/api/status":
                    status = engine.tools.status() if hasattr(engine.tools, "status") else []
                    return self.send(200, {"services": status, "planner": "rules", "version": "0.1.0"})
                if path == '/api/proxy' and settings:
                    return self.send(200, settings.get())
                if path == "/api/tasks":
                    return self.send(200, {"tasks": engine.list()})
                parts = path.strip("/").split("/")
                if len(parts) in {3, 4} and parts[:2] == ["api", "tasks"]:
                    task = engine.get(parts[2])
                    if len(parts) == 3:
                        return self.send(200, task)
                    if parts[3] == "export":
                        return self.send(200, task, filename=f"resource-search-{task['id'][:8]}.json")
                files = {"/": "index.html", "/app.js": "app.js", "/manga.js": "manga.js", "/style.css": "style.css", "/favicon.svg": "favicon.svg"}
                if path not in files:
                    return self.send(404, {"error": "页面不存在"})
                file = static_dir / files[path]
                if not file.is_file():
                    return self.send(404, {"error": "页面不存在"})
                content_type = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
                return self.send(200, file.read_bytes(), content_type + "; charset=utf-8")
            except KeyError:
                return self.send(404, {"error": "任务不存在"})

        def do_POST(self):
            if not self.allowed_host():
                return self.send(403, {"error": "只允许本机访问"})
            allowed_origins = {f"http://127.0.0.1:{self.server.server_port}", f"http://localhost:{self.server.server_port}"}
            origin = self.headers.get("Origin")
            if (origin and origin not in allowed_origins) or self.headers.get("X-Resource-Finder") != "1":
                return self.send(403, {"error": "拒绝跨站操作"})
            if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                return self.send(415, {"error": "请求必须是 JSON"})
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 8192:
                    return self.send(413, {"error": "请求大小无效"})
                body = json.loads(self.rfile.read(length))
                if not isinstance(body, dict):
                    raise ValueError("请求必须是对象")
                path = urlsplit(self.path).path
                if settings and path in {'/api/proxy', '/api/proxy/detect', '/api/proxy/test'}:
                    if path.endswith('/detect'):
                        return self.send(200, settings.detect())
                    if path.endswith('/test'):
                        return self.send(200, settings.test(body.get('telegram_proxy')))
                    return self.send(200, settings.save(body.get('telegram_proxy')))
                if path == "/api/tasks":
                    return self.send(201, engine.create(body.get("query", ""), body.get("kind", "novel"), body.get("author", ""), body.get("aliases", []), manga=body.get('manga'), mode=body.get('mode','standard')))
                parts = path.strip("/").split("/")
                if len(parts) == 4 and parts[:2] == ["api", "tasks"]:
                    if parts[3] == 'retry':
                        return self.send(200, engine.retry(parts[2], body.get('route'), body.get('mode')))
                    if parts[3] == "cancel":
                        engine.cancel(parts[2])
                        return self.send(200, engine.get(parts[2]))
                    if parts[3] == "check":
                        return self.send(200, engine.check(parts[2]))
                    if parts[3] == 'check-manga':
                        return self.send(200, engine.check_manga(parts[2], body.get('row_id'), body.get('url')))
                return self.send(404, {"error": "接口不存在"})
            except KeyError:
                return self.send(404, {"error": "任务不存在"})
            except (ValueError, TypeError, UnicodeDecodeError) as exc:
                return self.send(400, {"error": str(exc)[:240]})
            except ConnectorError as exc:
                return self.send(502, {"error": str(exc)[:400]})
            except OSError:
                return self.send(502, {"error": "无法读取或保存配置，请检查项目文件权限；未确认保存的设置不会应用"})

    class LocalServer(ThreadingHTTPServer):
        allow_reuse_address = False

    return LocalServer(("127.0.0.1", port), Handler)
