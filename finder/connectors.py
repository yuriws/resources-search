import json
from copy import deepcopy
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time
from urllib.parse import quote, urlencode, urlsplit

from .model import ConnectorError
from .network import request_json, fetch_page
from .parsing import disk_type, extract_page, relevant
from .social import platform_for_url
from .search_lanes import SearchLanes
from .search_cache import SearchCache


def _check_cancel(cancel_event):
    if cancel_event is not None and cancel_event.is_set():
        raise ConnectorError("操作已取消", "cancelled")


def parse_opencli(payload):
    if not isinstance(payload, dict) or "ok" not in payload:
        raise ConnectorError("OpenCLI 响应格式不正确")
    if not payload["ok"]:
        error = payload.get("error") or {}
        code = str(error.get("code", "error"))
        message = str(error.get("message", "OpenCLI 执行失败"))
        raise ConnectorError(message[:400], "login_required" if "LOGIN" in code or "AUTH" in code else "unavailable" if any(x in code for x in ["EXTENSION", "BRIDGE", "CONNECTION", "BROWSER"]) else "error")
    data = payload.get("data", [])
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        return data.get("items", data.get("results", [data]))
    raise ConnectorError("OpenCLI 没有返回可解析的数据")


def parse_serp(payload):
    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        raise ConnectorError("搜索服务没有返回结果列表")
    if not payload["results"] and payload.get("meta", {}).get("engines_failed"):
        raise ConnectorError("搜索引擎失败，请查看工具状态", "unavailable")
    if payload.get("error"):
        raise ConnectorError("搜索服务执行失败")
    return [{"title": str(x.get("title", "")), "url": x["url"], "snippet": str(x.get("snippet", x.get("description", ""))),
             "provider": x.get("engine", "openserp")} for x in payload["results"] if isinstance(x, dict) and x.get("url") and x.get("type", "organic") not in {"ad", "ads", "sponsored"}]


def parse_pansou(payload):
    if not isinstance(payload, dict) or not any(k in payload for k in ["results", "merged_by_type", "data"]):
        raise ConnectorError("PanSou 响应缺少结果字段")
    if "data" in payload and isinstance(payload["data"], dict):
        payload = payload["data"]
    if payload.get("error"):
        raise ConnectorError("PanSou 搜索失败")
    rows = []
    for item in payload.get("results") or []:
        channel = str(item.get("channel", ""))
        msg_id = str(item.get("message_id", ""))
        source_url = f"https://t.me/{channel}/{msg_id}" if channel and msg_id and re.fullmatch(r"[A-Za-z0-9_]+", channel) and msg_id.isdigit() else ""
        for link in item.get("links") or []:
            if link.get("url"):
                rows.append({"url": link["url"], "title": link.get("work_title") or item.get("title", ""),
                             "snippet": str(item.get("content", ""))[:800], "password": link.get("password", ""),
                             "disk_type": link.get("type", ""), "source_url": source_url,
                             "provider": "pansou:" + channel, "published_at": item.get("datetime", "")})
    for kind, links in (payload.get("merged_by_type") or {}).items():
        for link in links or []:
            if link.get("url"):
                rows.append({"url": link["url"], "title": str(link.get("note", "")), "snippet": str(link.get("note", "")),
                             "password": link.get("password", ""), "disk_type": kind, "provider": "pansou:" + str(link.get("source", "unknown")),
                             "published_at": link.get("datetime", "")})
    return rows


def parse_checks(payload):
    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        raise ConnectorError("检测服务响应格式不正确")
    states = {"ok", "bad", "locked", "unsupported", "uncertain"}
    return [{"url": row["url"], "validation": row.get("state") if row.get("state") in states else "uncertain",
             "validation_note": str(row.get("summary", "")), "checked_at": row.get("checked_at")}
            for row in payload["results"] if row.get("url")]


class Connectors:
    def manga(self, task, timeout=20, cancel_event=None):
        from .manga_sources import MangaSources
        return MangaSources(self.config).discover(task, timeout, cancel_event)

    def __init__(self, root, config):
        self.root = Path(root)
        self.config = config
        self.browser_lock = threading.Lock()
        self.search_lanes = SearchLanes()
        self.search_cache = SearchCache(config.get("search_cache_ttl", 90), config.get("search_cache_size", 128))

    def search(self, query, limit=6, timeout=66, match_terms=None, cancel_event=None, platform=None):
        _check_cancel(cancel_event)
        deadline = time.monotonic() + timeout
        base = self.config.get("openserp_url", "http://127.0.0.1:17000").rstrip("/")
        engines = list(dict.fromkeys(self.config.get("engines", ["bing", "baidu"])))
        failures = []
        keywords = re.sub(r"\bsite:\S+", "", query).strip().split()
        anchor = keywords[0] if keywords else query
        terms = match_terms or [anchor]
        site_hosts = {scope.split("/")[0].lower() for scope in re.findall(r"\bsite:([^\s)]+)", query)}
        while engines:
            _check_cancel(cancel_event)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                failures.append("搜索请求预算已用完")
                break
            key = (base, tuple(engines), query, limit)

            def load():
                lane = self.search_lanes.acquire(engines, deadline, cancel_event)
                sent_at, abandoned = None, False
                try:
                    remaining = deadline - time.monotonic()
                    _check_cancel(cancel_event)
                    if remaining <= 0:
                        raise ConnectorError("搜索请求预算已用完", "unavailable")
                    # OpenSERP v0.8.22: 14s attempt + 5s server slack; client
                    # disconnect does not cancel fasthttp's upstream request.
                    # Leave 5s for fallback only if the first attempt gets 19s.
                    reserve = 5 * (len(engines) - 1) if remaining >= 19 + 5 * (len(engines) - 1) else 0
                    budget = min(22, remaining - reserve)
                    sent_at = time.monotonic()
                    payload = request_json(base + f"/{lane}/search?" + urlencode({"text": query, "limit": limit}), timeout=budget, cancel_event=cancel_event)
                    return lane, parse_serp(payload)
                except ConnectorError as exc:
                    abandoned = exc.code in {"cancelled", "unavailable"}
                    failure = ConnectorError(f"{lane}: {exc}", exc.code)
                    failure.engine = lane
                    raise failure from exc
                finally:
                    until = sent_at + float(self.config.get("openserp_request_deadline", 22)) if sent_at is not None and abandoned else 0
                    self.search_lanes.release(lane, not_before=until)

            try:
                engine, rows = self.search_cache.get(key, load, deadline, cancel_event)
                engines.remove(engine)
                rows = [row for row in rows if relevant(row["title"] + " " + row["snippet"], terms)]
                if site_hosts:
                    rows = [row for row in rows if any((urlsplit(row["url"]).hostname or "").lower() == host or
                            (urlsplit(row["url"]).hostname or "").lower().endswith("." + host) for host in site_hosts)]
                if platform is not None:
                    rows = [row for row in rows if platform_for_url(row["url"]) == platform]
                if rows:
                    return rows[:limit]
                failures.append(f"{engine}: \u65e0\u5339\u914d")
            except ConnectorError as exc:
                if exc.code == "cancelled":
                    raise
                if getattr(exc, "retry_shared", False):
                    continue
                failures.append(str(exc))
                failed_engine = getattr(exc, "engine", None)
                if failed_engine in engines:
                    engines.remove(failed_engine)
                else:
                    break
        if any("无匹配" in x for x in failures):
            return []
        raise ConnectorError("；".join(failures), "unavailable")

    def pansou(self, query, source="all", channels=None, timeout=35, cancel_event=None, on_snapshot=None, window=None):
        """Publish callback(rows, status); return merged rows for existing callers.

        Each callback receives fresh copies. Status never claims upstream completion.
        """
        _check_cancel(cancel_event)
        # Cache polling must not leave three browser engines only ~3s each.
        # Keep a majority of this route's slot for its web fallback.
        reserve = max(0, float(self.config.get("pansou_fallback_reserve", timeout * .55)))
        deadline = time.monotonic() + max(0, timeout - reserve if window is None else timeout)
        base = self.config.get("pansou_url", "http://127.0.0.1:18888").rstrip("/")
        token = self.config.get("pansou_token", "")
        configured, providers = [], set()
        health_note = ''
        failures = {}
        if source in {'tg', 'all'} or window is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ConnectorError('PanSou 时间预算已用完', 'unavailable')
            try:
                health = request_json(base + '/api/health', timeout=min(4, remaining/4), token=token, cancel_event=cancel_event)
            except ConnectorError as exc:
                if source == 'tg' or exc.code == 'cancelled':
                    raise
                health_note, health = str(exc)[:150], {}
            for group in ('plugins', 'channels'):
                if (group == 'plugins' and source != 'tg') or (group == 'channels' and source != 'plugin'):
                    configured.extend(str(v) for v in (health.get(group) or [])[:100])
            if source == 'all' and health.get('tg', {}).get('reachable') is False:
                failures['Telegram'] = '公开频道网络不可达'
            if source == 'tg' and health.get('tg', {}).get('reachable') is False:
                raise ConnectorError('Telegram 网络不可达：' + str(health['tg'].get('reason','连接失败')), 'network_unavailable')
        body = {"kw": query, "res": "all", "src": source}
        if channels:
            body["channels"] = channels
        rows, seen = [], {}
        polls = 0
        interval = max(.001, float(self.config.get("pansou_poll_interval", 3)))
        max_polls = max(1, min(30, int(self.config.get("pansou_max_snapshots", 6))))

        retries = 0
        if window is not None:
            max_polls = window

        def publish(state, **extra):
            if on_snapshot:
                notes = {"retrying":"请求超时，保留已收集结果并自动重试。", "polling": "正在收集后到的缓存结果；上游未提供完成标记。",
                         "poll_limit": "已达到本轮快照次数，之后仍可能有新结果。",
                         "budget_exhausted": "本轮采集时间已到，已保留返回结果。",
                         "cancelled": "已停止收集，已发现结果已保留。",
                         "error": "读取失败，已保留此前结果。"}
                finished = polls > 0 and state in {'poll_limit','budget_exhausted'}
                on_snapshot(deepcopy(rows), dict(query=query, state=state, polls=polls,
                            snapshots=polls, retries=retries, configured=configured, providers=sorted(providers),
                            health_note=health_note, failures=failures, raw_links=len(rows), polling=state in {'polling','retrying'}, note=notes[state],
                            partial=not finished, round_complete=finished, complete=False, **extra))

        while True:
            if cancel_event is not None and cancel_event.is_set():
                publish("cancelled")
                return rows
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                publish("budget_exhausted")
                if not polls:
                    raise ConnectorError("PanSou 时间预算已用完", "unavailable")
                return rows
            try:
                snapshot = parse_pansou(request_json(base + "/api/search", body, timeout=min(35, remaining if retries >= 2 else max(.05, remaining * .6)), token=token, cancel_event=cancel_event))
            except ConnectorError as exc:
                timed_out = exc.code == 'timeout' or any(v in str(exc).lower() for v in ('超时','timeout','timed out'))
                delay = .35 * (retries + 1)
                if timed_out and retries < 2 and deadline - time.monotonic() > delay + .2:
                    retries += 1
                    publish('retrying')
                    if cancel_event is None:
                        time.sleep(delay)
                    else:
                        cancel_event.wait(delay)
                    continue
                publish("cancelled" if exc.code == "cancelled" else "error", error=str(exc), error_code=exc.code)
                if not polls:
                    raise
                return rows
            polls += 1
            for row in snapshot:
                name = row.get('provider','').removeprefix('pansou:')
                if name and name != 'unknown':
                    providers.add(name)
                key = row["url"]
                evidence = {name: row[name] for name in ("provider", "source_url", "published_at", "password") if row.get(name)}
                if key not in seen:
                    row["provenance"] = [evidence] if evidence else []
                    seen[key] = row
                    rows.append(row)
                else:
                    prior = seen[key]
                    if evidence and evidence not in prior["provenance"]:
                        prior["provenance"].append(evidence)
                    for name, value in row.items():
                        if value and (not prior.get(name) or (name == "provider" and prior.get(name) == "pansou:unknown")):
                            prior[name] = value
            publish("polling")
            if polls >= max_polls:
                publish("poll_limit")
                return rows
            delay = min(interval, max(0, deadline - time.monotonic()))
            if cancel_event is not None:
                cancel_event.wait(delay)
            else:
                time.sleep(delay)

    def check(self, items):
        body = {"items": [{"url": item["url"], "disk_type": item.get("disk_type") or disk_type(item["url"]), "password": item.get("password", "")} for item in items]}
        base = self.config.get("pansou_url", "http://127.0.0.1:18888").rstrip("/")
        return parse_checks(request_json(base + "/api/check/links", body, timeout=35, token=self.config.get("pansou_token", "")))

    def opencli(self, args, timeout=22, cancel_event=None):
        _check_cancel(cancel_event)
        deadline = time.monotonic() + timeout
        script = self.root / "node_modules/@jackwener/opencli/dist/src/main.js"
        from .portable_support import node_executable
        node = node_executable(self.root)
        if not node or not script.exists():
            raise ConnectorError("OpenCLI 尚未安装", "unavailable")
        while not self.browser_lock.acquire(timeout=min(.05, max(0, deadline - time.monotonic()))):
            _check_cancel(cancel_event)
            if time.monotonic() >= deadline:
                raise ConnectorError("等待浏览器连接超时", "unavailable")
        try:
            _check_cancel(cancel_event)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ConnectorError("浏览器请求预算已用完", "unavailable")
            try:
                env = dict(os.environ, OPENCLI_CONFIG_DIR=str(self.root / "runtime/opencli-state"))
                process = subprocess.Popen([node, str(script), *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                           text=True, encoding="utf-8", errors="replace", cwd=self.root, env=env,
                                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                try:
                    while True:
                        _check_cancel(cancel_event)
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise ConnectorError("OpenCLI 请求超时", "unavailable")
                        try:
                            stdout, _ = process.communicate(timeout=min(.05, remaining))
                            break
                        except subprocess.TimeoutExpired:
                            continue
                finally:
                    if process.poll() is None:
                        process.kill()
                    process.communicate()
            except OSError as exc:
                raise ConnectorError("OpenCLI 无法启动", "unavailable") from exc
        finally:
            self.browser_lock.release()
        try:
            return parse_opencli(json.loads(stdout))
        except json.JSONDecodeError as exc:
            raise ConnectorError("OpenCLI 未返回结构化结果，请运行 doctor 检查", "unavailable") from exc

    def tieba(self, query, timeout=22, cancel_event=None):
        _check_cancel(cancel_event)
        started = time.monotonic()
        self.bridge_status(timeout=min(1.5, timeout), cancel_event=cancel_event)
        return self.opencli(["tieba", "search", query, "--limit", "10"], timeout=max(.001, min(22, timeout - (time.monotonic() - started))), cancel_event=cancel_event)

    def bridge_status(self, timeout=1.5, cancel_event=None):
        try:
            health = request_json("http://127.0.0.1:19825/status", timeout=timeout,
                                  cancel_event=cancel_event, request_headers={"X-OpenCLI": "1"})
        except ConnectorError as exc:
            if exc.code == "cancelled":
                raise
            raise ConnectorError("贴吧浏览器桥接未连接；已跳过原生查询并使用公开索引", "bridge_unavailable") from exc
        if not isinstance(health, dict) or not health.get("extensionConnected") or health.get("profileDisconnected") or health.get("profileRequired"):
            raise ConnectorError("贴吧浏览器桥接未连接或未选定浏览器；已跳过原生查询并使用公开索引", "bridge_unavailable")
        version = re.fullmatch(r'v?(\d+)\.(\d+)\.(\d+)', str(health.get('daemonVersion', '')))
        if not version or tuple(map(int, version.groups())) < (2, 1, 0):
            raise ConnectorError('OpenCLI 桥接版本较旧或无法确认，请自行更新并重启桥接后重试；本程序不会替换现有桥接进程', 'bridge_unavailable')
        return health

    def read(self, url, timeout=10, cancel_event=None):
        _check_cancel(cancel_event)
        # HTTP extraction needs no login and cannot access local services.
        return fetch_page(url, timeout=min(10, timeout), cancel_event=cancel_event)

    def read_manga(self, url, timeout=5, cancel_event=None):
        _check_cancel(cancel_event)
        proxy=self.config.get('manga_proxy',self.config.get('telegram_proxy')) or None
        return fetch_page(url,timeout=min(5,timeout),cancel_event=cancel_event,proxy=proxy)

    def telegram(self, url, query, timeout=10, cancel_event=None):
        _check_cancel(cancel_event)
        path = urlsplit(url).path.strip("/").split("/")
        if path and path[0] == "s":
            path = path[1:]
        if not path or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{3,31}", path[0]) or path[0] in {"joinchat", "share", "addstickers", "proxy", "c"}:
            raise ConnectorError("私有邀请或非公开频道地址，需要账号且本版未接入", "login_required")
        public_url = "https://t.me/s/" + path[0] + "?" + urlencode({"q": query})
        return fetch_page(public_url, timeout=min(10, timeout), cancel_event=cancel_event, proxy=self.config.get("telegram_proxy"))

    def status(self):
        services = []
        telegram = {"name": "Telegram", "state": "unavailable", "message": "尚未获得公开频道网络状态"}
        for key, path, label in [("openserp_url", "/health", "OpenSERP"), ("pansou_url", "/api/health", "PanSou")]:
            base = self.config.get(key, "http://127.0.0.1:" + ("17000" if key == "openserp_url" else "18888"))
            try:
                health = request_json(base.rstrip("/") + path, timeout=2)
                services.append({"name": label, "state": "ready", "message": "服务可连接；搜索可用性以实际任务为准"})
                if key == "pansou_url":
                    tg = health.get("tg", {})
                    if tg.get("reachable") is False:
                        telegram.update(state="network_unavailable", message="公开频道网络不可达：" + str(tg.get("reason", "连接失败")))
                    elif tg.get("reachable") is True:
                        telegram.update(state="ready", message="公开频道网络可达；不包含账号全局搜索或私有群")
            except ConnectorError as exc:
                services.append({"name": label, "state": exc.code, "message": str(exc)})
        script = self.root / "node_modules/@jackwener/opencli/dist/src/main.js"
        if script.exists():
            try:
                self.bridge_status()
                services.append({"name": "OpenCLI", "state": "ready", "message": "浏览器桥接已连接；实际平台访问仍可能需要登录"})
            except ConnectorError as exc:
                services.append({"name": "OpenCLI", "state": exc.code, "message": str(exc)})
        else:
            services.append({"name": "OpenCLI", "state": "unavailable", "message": "运行 setup_tools.py 安装"})
        services.append(telegram)
        return services
