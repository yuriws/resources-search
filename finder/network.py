import ipaddress
import base64
import json
import socket
import math
import subprocess
import sys
import time
import tempfile
from pathlib import Path
from urllib.parse import urlsplit, unquote
import urllib.error
import urllib.request

from .model import ConnectorError

MAX_BYTES = 2 * 1024 * 1024
HEADERS = {"User-Agent": "Mozilla/5.0 ResourceFinder/0.1", "Accept": "text/html,application/json;q=0.9,*/*;q=0.5"}


def validate_public_url(url):
    parts = urlsplit(url)
    host = parts.hostname or ""
    if parts.scheme not in {"http", "https"} or not host or parts.username or parts.password:
        raise ValueError("只允许公开 HTTP(S) 地址")
    if parts.port not in {None, 80, 443}:
        raise ValueError("只跟进公开网页端口")
    try:
        addresses = {x[4][0] for x in socket.getaddrinfo(host, parts.port or (443 if parts.scheme == "https" else 80), type=socket.SOCK_STREAM)}
    except socket.gaierror as exc:
        raise ValueError("域名无法解析") from exc
    if not addresses or any(not ipaddress.ip_address(ip).is_global for ip in addresses):
        raise ValueError("不能跟进本机、私网或保留地址")
    return url


class PublicRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_public_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class ExplicitProxy(urllib.request.ProxyHandler):
    """A user-selected transport must not silently fall back to direct access."""
    def proxy_open(self, req, proxy, type):
        original_type = req.type
        parts = urlsplit(proxy)
        if parts.username and parts.password:
            credentials = f'{unquote(parts.username)}:{unquote(parts.password)}'
            req.add_header('Proxy-authorization', 'Basic ' + base64.b64encode(credentials.encode()).decode('ascii'))
        host = f'[{parts.hostname}]' if ':' in parts.hostname else parts.hostname
        hostport = host + (f':{parts.port}' if parts.port else '')
        req.set_proxy(hostport, parts.scheme)
        if original_type != parts.scheme and original_type != 'https':
            return self.parent.open(req, timeout=req.timeout)


def _fetch_page(url, timeout=12, proxy=None):
    validate_public_url(url)
    handlers = [PublicRedirect()]
    if proxy:
        parts = urlsplit(proxy)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            raise ValueError("Proxy must be an HTTP(S) URL")
        handlers.append(ExplicitProxy({"http": proxy, "https": proxy}))
    opener = urllib.request.build_opener(*handlers)
    req = urllib.request.Request(url, headers=HEADERS)
    try:
        with opener.open(req, timeout=timeout) as response:
            content_type = response.headers.get("Content-Type", "")
            if "html" not in content_type and "text/plain" not in content_type:
                return {"url": response.url, "status": response.status, "html": "", "content_type": content_type}
            raw = response.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                raw = raw[:MAX_BYTES]
            encoding = response.headers.get_content_charset() or "utf-8"
            try:
                html = raw.decode(encoding, "replace")
            except LookupError:
                html = raw.decode("utf-8", "replace")
            return {"url": response.url, "status": response.status, "html": html, "content_type": content_type}
    except urllib.error.HTTPError as exc:
        code = "login_required" if exc.code == 401 else "blocked" if exc.code in {403, 429} else "error"
        raise ConnectorError(f"页面返回 HTTP {exc.code}", code) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ConnectorError("页面访问失败或超时", "unavailable") from exc


def _request_json(url, data=None, timeout=25, token="", request_headers=None, proxy=None):
    headers = {**HEADERS, "Content-Type": "application/json", **(request_headers or {})}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(url, data=None if data is None else json.dumps(data, ensure_ascii=False).encode(), headers=headers)
    open_request=urllib.request.urlopen
    if proxy:
        parts=urlsplit(proxy)
        if parts.scheme not in {'http','https'} or not parts.hostname:
            raise ValueError('Proxy must be an HTTP(S) URL')
        open_request=urllib.request.build_opener(ExplicitProxy({'http':proxy,'https':proxy})).open
    try:
        with open_request(req, timeout=timeout) as response:
            raw = response.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                raise ConnectorError("上游返回超过大小限制")
            return json.loads(raw)
    except urllib.error.HTTPError as exc:
        raise ConnectorError(f"服务返回 HTTP {exc.code}", "login_required" if exc.code in {401, 403} else "error") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ConnectorError("连接服务失败或超时", "unavailable") from exc
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ConnectorError("上游没有返回有效 JSON") from exc


def _isolated_request(operation, arguments, timeout, cancel_event=None):
    """Bound DNS, redirects and body reads with a disposable, reaped worker."""
    timeout = float(timeout)
    if not math.isfinite(timeout) or timeout <= 0:
        raise ConnectorError("请求超时", "unavailable")
    deadline = time.monotonic() + timeout
    if cancel_event is not None and cancel_event.is_set():
        raise ConnectorError("请求已取消", "cancelled")
    payload = json.dumps({"operation": operation, "arguments": arguments}, ensure_ascii=False).encode("utf-8")
    try:
        worker_input = tempfile.TemporaryFile()
    except OSError as exc:
        raise ConnectorError("无法准备网络请求数据", "unavailable") from exc
    with worker_input:
        # A regular inherited file cannot block behind a worker that has not read
        # stdin yet. Windows communicate(input=...) writes pipes synchronously.
        try:
            worker_input.write(payload)
            worker_input.seek(0)
        except OSError as exc:
            raise ConnectorError("无法准备网络请求数据", "unavailable") from exc
        worker = Path(__file__).with_name("network_worker.py")
        try:
            process = subprocess.Popen(
                [sys.executable, str(worker)], stdin=worker_input,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError as exc:
            raise ConnectorError("无法启动网络请求进程", "unavailable") from exc
        try:
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    raise ConnectorError("请求已取消", "cancelled")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise ConnectorError("请求超时", "unavailable")
                try:
                    stdout, _ = process.communicate(timeout=min(.05, remaining))
                    break
                except subprocess.TimeoutExpired:
                    continue
            if cancel_event is not None and cancel_event.is_set():
                raise ConnectorError("请求已取消", "cancelled")
            if time.monotonic() >= deadline:
                raise ConnectorError("请求超时", "unavailable")
            if process.returncode:
                raise ConnectorError("网络请求进程异常退出", "unavailable")
            try:
                result = json.loads(stdout)
            except (ValueError, UnicodeDecodeError) as exc:
                raise ConnectorError("网络请求进程返回无效数据", "unavailable") from exc
            if result.get("error"):
                if result["error"] == "ValueError":
                    raise ValueError(result["message"])
                raise ConnectorError(result["message"], result.get("code", "error"))
            return result["result"]
        finally:
            if process.poll() is None:
                process.kill()
            process.communicate()


def fetch_page(url, timeout=12, cancel_event=None, proxy=None):
    return _isolated_request("fetch_page", {"url": url, "timeout": timeout, "proxy": proxy}, timeout, cancel_event)


def request_json(url, data=None, timeout=25, token="", cancel_event=None, request_headers=None, proxy=None):
    return _isolated_request("request_json", {"url": url, "data": data, "timeout": timeout, "token": token, "request_headers": request_headers, "proxy":proxy}, timeout, cancel_event)
