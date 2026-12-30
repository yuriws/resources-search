from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
import threading
import time
import uuid
from urllib.parse import urlsplit

from .model import ROUTES, ConnectorError, now
from .parsing import canonical_url, clean_resource_url, disk_type, extract_page, merge_candidates, relevant, route_for_url, resource_links, is_resource_file
from .planner import build_plan, build_web_channels
from .quality import assess_candidate
from .social import platform_for_url
from . import manga as manga_rules


MODES = {'quick': 30, 'standard': 90, 'deep': 240}
DISK_ROUTES = {'drive', 'aggregate'}


class Engine:
    def __init__(self, data_dir, connectors, config=None):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.tools = connectors
        self.config = config or {}
        self.lock = threading.RLock()
        self.tasks, self.stops = {}, {}
        self.manga_checks = set()
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="task")
        for file in sorted(self.data_dir.glob("*.json"))[-100:]:
            try:
                task = json.loads(file.read_text(encoding="utf-8"))
                if not re.fullmatch(r"[a-f0-9]{32}", task.get("id", "")):
                    continue
                if task.get("status") in {"queued", "running"}:
                    task["status"] = "interrupted"
                    for route in task.get("routes", {}).values():
                        if route["status"] in {"queued", "running"}:
                            route["status"] = "error"
                            route["note"] = "服务重启中断了本轮查询"
                        for channel in route.get("channels", {}).values():
                            if channel["status"] in {"queued", "running"}:
                                channel.update(status="interrupted", note="服务重启中断了本轮查询")
                task['candidates'] = merge_candidates(task.get('candidates', []))
                for row in task['candidates']:
                    row.update(assess_candidate(row, task))
                task["candidates"].sort(key=lambda x: x.get("score", 0), reverse=True)
                if task.get('kind') == 'manga':
                    task['manga_works'] = manga_rules.group_works(task['candidates'], task)
                for route, values in task.get("routes", {}).items():
                    values["resource_count"] = sum(route in x.get("routes", []) and x["kind"] in {"share", "file"} for x in task["candidates"])
                self.tasks[task["id"]] = task
                self.stops[task["id"]] = threading.Event()
            except (OSError, ValueError, KeyError):
                continue

    def _save(self, task_id):
        with self.lock:
            task = self.tasks[task_id]
            if task.get('kind') == 'manga':
                task['manga_works'] = manga_rules.group_works(task['candidates'],task)
            task["updated_at"] = now()
            path = self.data_dir / (task_id + ".json")
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(task, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(path)

    def create(self, query, kind="novel", author="", aliases=None, start=True, manga=None, mode=None):
        if mode is not None and (not isinstance(mode, str) or mode not in MODES):
            raise ValueError('无效搜索模式')
        options=manga_rules.normalize_options(manga) if kind=='manga' else None
        plan = build_plan(query, kind, author, aliases, manga=options)
        seed=''
        if kind=='manga' and query.strip().startswith(('http://','https://')):
            import ipaddress
            p=urlsplit(query.strip())
            host=p.hostname or ''
            if p.username or p.password or p.port not in {None,80,443} or not host or host=='localhost' or host.endswith(('.localhost','.local')):
                raise ValueError('请提供公开的漫画作品页面地址')
            try:
                ip=ipaddress.ip_address(host)
            except ValueError:
                ip=None
            if ip is not None and not ip.is_global:
                raise ValueError('不能读取本机或内网漫画地址')
            if options['mode']=='topic':
                raise ValueError('题材模式请输入标签名称；作品网址请使用指定作品模式')
            seed=query.strip()
        with self.lock:
            if sum(t["status"] in {"queued", "running"} for t in self.tasks.values()) >= 2:
                raise ValueError("已有两个查找任务进行中，请等待或取消后重试")
            task_id = uuid.uuid4().hex
            task = {"id": task_id, "mode": mode, "query": query.strip(), "kind": kind, "author": author.strip(), "aliases": aliases or [],
                    "created_at": now(), "status": "queued", "plan": plan, "candidates": [], "events": [],
                    "budget": {"pages_read": 0, "page_limit": self.config.get("page_budget", 12), "depth_limit": 2},
                    "routes": {key: {"label": label, "status": "queued", "count": 0, "resource_count": 0, "queries": plan[key], "executed_queries": [], "scope": "等待执行", "note": ""} for key, label in ROUTES.items()}}
            if options is not None:
                task.update(manga=options,manga_works=[],manga_sources=[],discovered_aliases=[],original_query=query.strip(),seed_url=seed)
            task["routes"]["web"]["channels"] = {
                key: {**channel, "status": "queued", "count": 0, "resource_count": 0, "executed_queries": [], "note": ""}
                for key, channel in build_web_channels(query, kind, author, aliases, manga=options).items()}
            self.tasks[task_id] = task
            self.stops[task_id] = threading.Event()
            self._save(task_id)
        if start:
            self.pool.submit(self.run, task_id)
        return self.get(task_id)

    def get(self, task_id):
        with self.lock:
            if not isinstance(task_id, str) or not re.fullmatch(r"[a-f0-9]{32}", task_id) or task_id not in self.tasks:
                raise KeyError("任务不存在")
            return deepcopy(self.tasks[task_id])

    def list(self):
        with self.lock:
            return [{k: task[k] for k in ["id", "query", "kind", "status", "created_at", "updated_at"]} | {"count": len(task["candidates"])}
                    for task in sorted(self.tasks.values(), key=lambda x: x["created_at"], reverse=True)[:50]]

    def retry(self, task_id, route, mode=None):
        with self.lock:
            self.get(task_id)
            task = self.tasks[task_id]
            if not isinstance(route, str) or route not in ROUTES or route not in task['routes']:
                raise ValueError('无效路线')
            if mode is not None and (not isinstance(mode, str) or mode not in MODES):
                raise ValueError('无效搜索模式')
            if task['status'] in {'queued','running'} or task.get('seed_unresolved'):
                raise ValueError('请等待当前查询结束，或先识别漫画名称')
            if sum(t['status'] in {'queued','running'} for t in self.tasks.values()) >= 2:
                raise ValueError('已有两个查找任务进行中')
            old = task['routes'][route]
            fresh = dict(label=ROUTES[route], status='queued', count=old['count'],
                         resource_count=old.get('resource_count',0), queries=task['plan'][route],
                         executed_queries=[], scope='等待重搜', note='')
            if route == 'web':
                channels = old.get('channels') or build_web_channels(task['query'],task['kind'],task['author'],task['aliases'],manga=task.get('manga'))
                fresh['channels'] = {k:dict(c,status='queued',count=0,resource_count=0,executed_queries=[],note='') for k,c in channels.items()}
            task['routes'][route] = fresh
            task.update(status='queued',mode=mode or task.get('mode') or 'standard',retry_route=route)
            for field in ('error','finished_at','elapsed_seconds','started_at'):
                task.pop(field,None)
            task['budget']['pages_read'] = 0
            self.stops[task_id] = threading.Event()
            self.event(task_id, '单独重搜，保留已发现的结果', route)
            self.pool.submit(self.run,task_id)
            return self.get(task_id)

    def _duration(self, task_id):
        return MODES.get(self.tasks[task_id].get('mode'), self.config.get('task_timeout',180))

    def cancel(self, task_id):
        self.get(task_id)
        self.stops[task_id].set()
        self.event(task_id, "已请求停止，正在中断当前请求并保存已发现结果")

    def event(self, task_id, message, route=""):
        with self.lock:
            self.tasks[task_id]["events"].append({"time": now(), "message": message, "route": route})
            self.tasks[task_id]["events"] = self.tasks[task_id]["events"][-150:]
            self._save(task_id)

    def _route_update(self, task_id, route, **values):
        with self.lock:
            self.tasks[task_id]["routes"][route].update(values)
            self._save(task_id)

    def _record_query(self, task_id, route, query, channel=None):
        with self.lock:
            self.tasks[task_id]["routes"][route]["executed_queries"].append(query)
            if channel is not None:
                self.tasks[task_id]["routes"][route]["channels"][channel]["executed_queries"].append(query)
            self._save(task_id)

    def _add(self, task_id, rows, route, parent=None, depth=0, search_label=""):
        if self.stops[task_id].is_set():
            return []
        task = self.get(task_id)
        terms = self._terms(task)
        accepted = []
        for row in rows:
            original_url = str(row.get("url", ""))
            try:
                url = clean_resource_url(original_url)
            except ValueError:
                continue
            if not url.startswith(("http://", "https://")):
                continue
            if not (manga_rules.accepts(row,task) if task.get('kind')=='manga' else relevant(str(row.get("title", "")) + " " + str(row.get("snippet", "")), terms)):
                continue
            try:
                key = canonical_url(url)
            except ValueError:
                continue
            candidate = dict(row)
            candidate['url'] = url
            if url != original_url:
                candidate['original_url'] = original_url
            actual_route = route_for_url(url, route)
            candidate.update({"id": hashlib.sha256(key.encode()).hexdigest()[:16], "key": key, "route": actual_route,
                              "routes": list(dict.fromkeys([route, actual_route])), "disk_type": disk_type(url), "depth": depth,
                              "title": str(row.get("title") or url)[:300], "snippet": str(row.get("snippet", ""))[:800],
                              "kind": "share" if disk_type(url) else "file" if is_resource_file(url) else "clue",
                              "validation": "unchecked", "content_match": "keyword", "read_status": "unread"})
            node = {"url": url, "label": candidate["title"]}
            if parent:
                candidate["evidence"] = [path + [node] for path in parent["evidence"][:4]]
            elif row.get("source_url") or row.get("provenance"):
                sources = row.get("provenance") or [row]
                candidate["evidence"] = []
                for source in sources:
                    path = [{"url": source.get("source_url", ""), "label": source.get("provider") or ROUTES[route] + "检索"}, node]
                    if path not in candidate["evidence"]:
                        candidate["evidence"].append(path)
            else:
                candidate["evidence"] = [[{"url": "", "label": search_label or ROUTES[route] + "检索"}, node]]
            candidate.update(assess_candidate(candidate, task))
            accepted.append(candidate)
        with self.lock:
            all_rows = merge_candidates(self.tasks[task_id]["candidates"] + accepted)
            for row in all_rows:
                row.update(assess_candidate(row, task))
            self.tasks[task_id]["candidates"] = sorted(all_rows, key=lambda x: x.get("score", 0), reverse=True)[:150]
            for key in ROUTES:
                retained = self.tasks[task_id]["candidates"]
                self.tasks[task_id]["routes"][key]["count"] = sum(key in x["routes"] for x in retained)
                self.tasks[task_id]["routes"][key]["resource_count"] = sum(key in x["routes"] and x["kind"] in {"share", "file"} for x in retained)
            self._save(task_id)
        discovered = []
        for candidate in accepted:
            if candidate["kind"] != "clue":
                continue
            embedded = []
            for row in resource_links(candidate["snippet"], terms, title=candidate["title"]):
                embedded.append({**row, "title": candidate["title"] + " · 摘要中的资源入口", "provider": "search-snippet"})
            if embedded:
                discovered.extend(self._add(task_id, embedded, route, parent=candidate, depth=depth + 1))
        return accepted + discovered

    def _terms(self, task):
        return manga_rules.search_terms(task) if task.get('kind')=='manga' else [task['query'],*task.get('aliases',[])]

    def _prepare_manga(self, task_id, deadline):
        task=self.get(task_id)
        if task.get('kind')!='manga' or not self._alive(task_id,deadline):
            return
        self.event(task_id,'识别漫画原名、别名、标签和部分语言目录；失败时继续公开网页发现')
        seed=task.get('seed_url')
        if seed:
            try:
                page=self.tools.read(seed,timeout=max(.05,min(6,deadline-time.monotonic())),cancel_event=self.stops[task_id])
                parsed=extract_page(page['html'],page['url'],[])
                title=parsed['title'].strip()
                title=re.sub(r'\s*[-|_–—]\s*(?:在线|線上|漫画|漫畫|Read|Manga|Comic).*$', '', title,flags=re.I)
                if not title or parsed['login_required'] or len(title)>180:
                    raise ValueError('页面没有可用作品名，请改为输入漫画名称')
                with self.lock:
                    self.tasks[task_id]['query']=title
                    self._save(task_id)
                task=self.get(task_id)
            except (ConnectorError,ValueError) as exc:
                with self.lock:
                    self.tasks[task_id]['manga_sources']=[{'name':'输入页面','status':'unavailable','note':str(exc)}]
                    self.tasks[task_id]['seed_unresolved']=True
                    self._save(task_id)
                self.event(task_id,'无法识别输入页面的作品名；保留网址，请改用漫画名重试。')
                self._add(task_id,[{'url':seed,'title':'漫画页面（作品名未识别）','manga':{'page_type':'work','title':'作品名未识别'}}],'web')
                return
        if hasattr(self.tools,'manga') and self._alive(task_id,deadline):
            try:
                result=self.tools.manga(task,timeout=max(.05,deadline-time.monotonic()),cancel_event=self.stops[task_id])
            except (ConnectorError,ValueError) as exc:
                result={'rows':[],'aliases':[],'sources':[{'name':'漫画资料','status':getattr(exc,'code','error'),'note':str(exc)[:240]}]}
        else:
            result={'rows':[],'aliases':[],'sources':[{'name':'漫画资料','status':'unavailable','note':'漫画资料适配器未启用，继续网页搜索'}]}
        if self.stops[task_id].is_set():
            return
        with self.lock:
            live=self.tasks[task_id]
            live['discovered_aliases']=[a for a in result.get('aliases',[]) if isinstance(a,str) and 0<len(a)<=180][:35]
            live['manga_sources']=result.get('sources',[])
            live['plan']=build_plan(live['query'],'manga',live['author'],live['aliases'],live['manga'],live['discovered_aliases'])
            channels=build_web_channels(live['query'],'manga',live['author'],live['aliases'],live['manga'],live['discovered_aliases'])
            for route in ROUTES:
                live['routes'][route]['queries']=live['plan'][route]
            live['routes']['web']['channels']={key:{**c,'status':'queued','count':0,'resource_count':0,'executed_queries':[],'note':''} for key,c in channels.items()}
            self._save(task_id)
        self._add(task_id,result.get('rows',[]),'web',search_label='漫画公开资料')
        if seed:
            self._add(task_id,[{'url':seed,'title':self.get(task_id)['query'],'manga':{'page_type':'work'}}],'web')

    def _alive(self, task_id, deadline):
        return not self.stops[task_id].is_set() and time.monotonic() < deadline

    def _channel_update(self, task_id, key, **values):
        with self.lock:
            self.tasks[task_id]["routes"]["web"]["channels"][key].update(values)
            self._save(task_id)

    def _finish_web_channels(self, task_id):
        with self.lock:
            cancelled = self.stops[task_id].is_set()
            for channel in self.tasks[task_id]["routes"]["web"]["channels"].values():
                if channel["status"] in {"queued", "running"}:
                    channel.update(status="cancelled" if cancelled else "partial" if channel["executed_queries"] else "skipped",
                                   note="已停止查询" if cancelled else "预算不足，未完成查询" if channel["executed_queries"] else "预算不足，尚未查询")
            self._save(task_id)

    def _search_web_channel(self, task_id, key, deadline):
        if not self._alive(task_id, deadline):
            return
        task = self.get(task_id)
        channel = task["routes"]["web"]["channels"][key]
        self._channel_update(task_id, key, status="running")
        errors, notes, successes, accepted = [], [], 0, {}
        for index, query in enumerate(channel["queries"]):
            if not self._alive(task_id, deadline):
                break
            self.event(task_id, channel["label"] + "公开索引：" + query, "web")
            self._record_query(task_id, "web", query, channel=key)
            try:
                timeout = max(.05, (deadline - time.monotonic()) / (len(channel["queries"]) - index))
                rows = self.tools.search(query, limit=6, timeout=timeout, match_terms=self._terms(task), cancel_event=self.stops[task_id], platform=None if key == "general" else key)
                if key != "general":
                    scoped = [row for row in rows if platform_for_url(row.get("url", "")) == key]
                    if len(scoped) < len(rows):
                        notes.append(f"已排除 {len(rows) - len(scoped)} 条非该平台索引结果")
                    rows = scoped
                for row in self._add(task_id, rows, "web", search_label=channel["label"] + "公开索引检索"):
                    accepted[row["key"]] = row
                successes += 1
            except ConnectorError as exc:
                errors.append(str(exc))
        status = "partial" if errors and successes else "unavailable" if errors else "found" if accepted else "no_match"
        if not self._alive(task_id, deadline):
            status = "cancelled" if self.stops[task_id].is_set() else "partial" if successes or accepted else "unavailable"
            errors.append("已停止查询" if status == "cancelled" else "本子渠道查询预算已用完")
        self._channel_update(task_id, key, status=status, count=len(accepted),
                             resource_count=sum(row["kind"] in {"share", "file"} for row in accepted.values()),
                             note="；".join(dict.fromkeys(errors + notes))[:400])

    def _search_web(self, task_id, deadline):
        self._route_update(task_id, "web", status="running", scope="普通网页与六个社交平台的公开网页索引；不含站内登录搜索、评论区和私有内容")
        channels = self.get(task_id)["routes"]["web"]["channels"]
        keys = [key for key, channel in channels.items() if key != "general" or not channel["executed_queries"]]

        def search_channel(key):
            # Scale public web slots with the selected budget.
            duration = self._duration(task_id) * .65
            slot = duration / (3 if key == "general" else 4.5)
            self._search_web_channel(task_id, key, min(deadline, time.monotonic() + slot))

        try:
            with ThreadPoolExecutor(max_workers=2, thread_name_prefix="web-index") as pool:
                futures = [pool.submit(search_channel, key) for key in keys]
                for future in futures:
                    future.result()
        finally:
            self._finish_web_channels(task_id)
        channels = self.get(task_id)["routes"]["web"]["channels"]
        incomplete = [c["label"] for c in channels.values() if c["status"] in {"partial", "unavailable", "skipped", "interrupted"}]
        unavailable = all(c["status"] in {"unavailable", "skipped", "interrupted"} for c in channels.values())
        status = "cancelled" if self.stops[task_id].is_set() else "unavailable" if unavailable else "partial" if incomplete else "found" if any(c["count"] for c in channels.values()) else "no_match"
        self._route_update(task_id, "web", status=status, note=("部分子渠道未完成：" + "、".join(incomplete)) if incomplete else "")

    def _disk_search(self, task_id, route, deadline):
        task = self.get(task_id)
        stop = self.stops[task_id]
        source = 'all' if route == 'drive' else 'plugin'
        scope = '插件和公开频道' if source == 'all' else '聚合插件'
        self._route_update(task_id,route,status='running',scope='PanSou '+scope+' + 并行网页补搜',fallback='running')
        self.event(task_id,'后台收集 PanSou '+scope,route)
        state = {}
        previous = []

        def snapshot(rows, info):
            nonlocal state, previous
            state = dict(info)
            if rows and rows != previous and not stop.is_set():
                self._add(task_id,rows,route)
                previous = rows
            self._route_update(task_id,route,pansou=state)
            if state.get('state') == 'retrying':
                self.event(task_id,'PanSou 请求超时，自动重试第 %s 次' % state['retries'],route)

        def collect():
            remaining = deadline - time.monotonic()
            if remaining <= 0 or stop.is_set():
                return ['未能在时限内开始采集'], False
            try:
                rows = self.tools.pansou(task['query'],source,timeout=remaining,cancel_event=stop,
                    window={'quick':5,'standard':15,'deep':40}.get(task.get('mode'),6),on_snapshot=snapshot)
                if rows and rows != previous and not stop.is_set():
                    self._add(task_id,rows,route)
                if state.get('state') == 'error' or (state.get('partial') and state.get('state') not in {'poll_limit','budget_exhausted'}):
                    return [state.get('error') or state.get('note') or '上游未完成'],bool(state.get('snapshots'))
                return [], True
            except ConnectorError as exc:
                if state.get("state") not in {"error", "cancelled"}:
                    snapshot([],dict(state='error',error=str(exc),error_code=exc.code,polling=False))
                return [str(exc)],False

        with ThreadPoolExecutor(max_workers=1,thread_name_prefix='pansou') as worker:
            native = worker.submit(collect)
            web_deadline = min(deadline,time.monotonic()+self._duration(task_id)*.45)
            errors, successes = self._public_queries(task_id,route,task,web_deadline)
            self._route_update(task_id,route,fallback='partial' if errors and successes else 'unavailable' if errors else 'completed',
                               fallback_note='；'.join(errors)[:300])
            native_errors, ok = native.result()
        errors = native_errors + errors
        count = self.get(task_id)['routes'][route]['count']
        status = 'partial' if errors and (ok or successes) else 'unavailable' if errors else 'found' if count else 'no_match'
        self._route_update(task_id,route,status='cancelled' if stop.is_set() else status,note='；'.join(errors)[:500])

    def _search_route(self, task_id, route, deadline):
        if not self._alive(task_id, deadline):
            if route == "web":
                self._finish_web_channels(task_id)
            return
        task = self.get(task_id)
        if route in DISK_ROUTES:
            return self._disk_search(task_id,route,deadline)
        task_started = time.monotonic()
        deadline = min(deadline, task_started + self._duration(task_id) * .65 / (1 if route == "web" else 3))
        if route == "web":
            self._search_web(task_id, deadline)
            return
        self._route_update(task_id, route, status="running", scope="公开网页索引；按剩余预算执行主题和别名查询")
        errors, successes, count = [], 0, 0
        pansou_state = {}
        if route == "telegram":
            self._route_update(task_id, route, native={"status": "checking", "note": "正在检查公开频道连接"})
            self.event(task_id, "查询 PanSou 已配置公开频道", route)
            try:
                def snapshot(rows, state):
                    nonlocal count
                    pansou_state.update(state)
                    if self._alive(task_id, deadline):
                        count += len(self._add(task_id, rows, route))
                    self._route_update(task_id, route, pansou=dict(pansou_state))
                rows = self.tools.pansou(task["query"], "tg", timeout=max(.05, deadline - time.monotonic()), cancel_event=self.stops[task_id], on_snapshot=snapshot)
                count += len(self._add(task_id, rows, route))
                successes += 1
                self._route_update(task_id, route, scope="PanSou 已配置来源 + 公开网页发现；不代表全平台索引")
                self._route_update(task_id, route, native={"status": "ready", "note": "公开频道接口已返回；不包含私有群或账号全局搜索"})
            except ConnectorError as exc:
                errors.append(str(exc))
                self._route_update(task_id, route, native={"status": exc.code, "note": str(exc)})
        if route == "tieba" and self.config.get("native_tieba", True) and self._alive(task_id, deadline):
            self._route_update(task_id, route, native={"status": "checking", "note": "正在检查浏览器桥接"})
            self.event(task_id, "尝试贴吧原生搜索（第一页）", route)
            try:
                rows = self.tools.tieba(task["query"], timeout=max(.05, deadline - time.monotonic()), cancel_event=self.stops[task_id])
                count += len(self._add(task_id, rows, route))
                successes += 1
                self._route_update(task_id, route, scope="贴吧原生第一页 + 公开网页索引")
                self._route_update(task_id, route, native={"status": "ready", "note": "原生搜索已返回第一页"})
            except ConnectorError as exc:
                errors.append(str(exc))
                self._route_update(task_id, route, native={"status": exc.code, "note": str(exc)})
                self.event(task_id, "原生搜索不可用，继续查询贴吧公开索引", route)
        public_errors, public_successes = self._public_queries(task_id,route,task,deadline)
        errors.extend(public_errors)
        successes += public_successes
        count = self.get(task_id)['routes'][route]['count']
        if pansou_state.get("partial") and pansou_state.get("state") not in {"poll_limit", "budget_exhausted"}:
            errors.append(pansou_state.get("note") or "上游只提供缓存快照，可能仍有后到结果")
        status = "partial" if errors and successes else "unavailable" if errors else "found" if count else "no_match"
        if not self._alive(task_id, deadline):
            status = "cancelled" if self.stops[task_id].is_set() else "partial" if successes or count else "unavailable"
            if status != "cancelled":
                errors.append("本路线搜索预算已用完；保留已发现线索并继续页面跟进")
        self._route_update(task_id, route, status=status, note="；".join(dict.fromkeys(errors))[:600])

    def _public_queries(self, task_id, route, task, deadline):
        errors, successes = [], 0
        executed = []
        for query in task["plan"][route]:
            if not self._alive(task_id, deadline):
                break
            self.event(task_id, "搜索：" + query, route)
            executed.append(query)
            self._record_query(task_id, route, query)
            try:
                remaining_queries = len(task["plan"][route]) - len(executed) + 1
                timeout = max(.05, (deadline - time.monotonic()) / remaining_queries)
                rows = self.tools.search(query, limit=6, timeout=timeout, match_terms=self._terms(task), cancel_event=self.stops[task_id])
                self._add(task_id, rows, route)
                successes += 1
            except ConnectorError as exc:
                errors.append(str(exc))
        if len(executed) < len(task['plan'][route]):
            errors.append('网页补搜未在时限内完成')
        return errors, successes

    def _mark_candidate(self, task_id, key, **values):
        with self.lock:
            for row in self.tasks[task_id]["candidates"]:
                if row["key"] == key:
                    row.update(values)
                    row.update(assess_candidate(row, self.tasks[task_id]))
            self._save(task_id)

    def _follow(self, task_id, deadline, seen=None, sites=None, max_pages=None):
        task = self.get(task_id)
        limit = task["budget"]["page_limit"]
        order = lambda x: (x.get("match_level") == "low", -x.get("follow_priority", 0), -x.get("score", 0), x.get("depth", 0))
        only = task.get('retry_route')
        queue = sorted((row for row in task['candidates'] if not only or only in row['routes']),key=order)
        seen = seen if seen is not None else set()
        sites = sites if sites is not None else set()
        pages = 0
        while queue and self._alive(task_id, deadline):
            if max_pages is not None and pages >= max_pages:
                break
            if self.get(task_id)["budget"]["pages_read"] >= limit:
                break
            candidate = queue.pop(0)
            url, key = candidate["url"], candidate["key"]
            if key in seen or candidate["kind"] == "share" or candidate["depth"] >= 2 or candidate.get("read_status") != "unread":
                continue
            seen.add(key)
            pages += 1
            with self.lock:
                self.tasks[task_id]["budget"]["pages_read"] += 1
            route = only or candidate["route"]
            self.event(task_id, "读取线索：" + candidate["title"][:80], route)
            try:
                timeout = max(.05, min(10, deadline - time.monotonic()))
                page = self.tools.telegram(url, task["query"], timeout=timeout, cancel_event=self.stops[task_id]) if route == "telegram" else self.tools.read(url, timeout=timeout, cancel_event=self.stops[task_id])
                parsed = extract_page(page["html"], page["url"], self._terms(task))
                if parsed.get("is_forum"):
                    candidate.update(forum_evidence=True, source_type="forum")
                    self._mark_candidate(task_id, key, forum_evidence=True, source_type="forum")
                if parsed["login_required"]:
                    self._mark_candidate(task_id, key, read_status="login_required", validation_note="需要登录后才能查看内容")
                    self.event(task_id, "该线索需要登录，保留入口", route)
                    continue
                if task.get('kind')=='manga':
                    from .manga_pages import inspect_page
                    metadata,comic_links=inspect_page(candidate,page['html'],page['url'],task)
                    self._mark_candidate(task_id,key,manga=metadata)
                    candidate['manga']=metadata
                    if comic_links:
                        added=self._add(task_id,comic_links[:12],route,parent=candidate,depth=candidate['depth']+1)
                        queue.extend(added)
                self._mark_candidate(task_id, key, read_status="read", content_match="page_keyword" if relevant(parsed["text"], [task["query"], *task["aliases"]]) else "unconfirmed")
                links = []
                for link in parsed["links"]:
                    if canonical_url(link["url"]) == key:
                        continue
                    target_route = route_for_url(link["url"], route)
                    if target_route in {"drive", "telegram", "tieba"} or is_resource_file(link["url"]) or re.search(r"forum|bbs|thread|topic|download", link["url"], re.I) or link.get("resource_link") or (candidate.get("source_type") == "forum" and urlsplit(link["url"]).hostname == urlsplit(page["url"]).hostname):
                        links.append(link)
                ranked_links = []
                for link in links:
                    kind = "share" if disk_type(link["url"]) else "file" if is_resource_file(link["url"]) else "clue"
                    ranked_links.append({**link, **assess_candidate({**link, "kind": kind}, task)})
                ranked_links.sort(key=order)
                new_rows = self._add(task_id, ranked_links[:12], route, parent=candidate, depth=candidate["depth"] + 1)
                queue.extend(row for row in new_rows if row["kind"] != "share")
                if new_rows:
                    self.event(task_id, f"从页面发现 {len(new_rows)} 条相关线索", route)
                if only in {None,"forum"} and candidate.get("source_type") == "forum" and candidate["depth"] == 0 and len(sites) < 2 and self._alive(task_id, deadline):
                    host = urlsplit(page["url"]).hostname
                    if host not in sites:
                        sites.add(host)
                        query = task["query"] + " site:" + host
                        self.event(task_id, "发现论坛后检索该站：" + host, "forum")
                        try:
                            self._record_query(task_id, "forum", query)
                            rows = self.tools.search(query, limit=4, timeout=max(.05, min(8, deadline - time.monotonic())), match_terms=self._terms(task), cancel_event=self.stops[task_id])
                            queue.extend(self._add(task_id, [{**row, "forum_evidence": True} for row in rows if urlsplit(row.get("url", "")).hostname == host], "forum", parent=candidate, depth=1))
                        except ConnectorError as exc:
                            self.event(task_id, "该论坛索引查询失败：" + str(exc), "forum")
                queue.sort(key=order)
            except (ConnectorError, ValueError) as exc:
                self._mark_candidate(task_id, key, read_status=getattr(exc, "code", "error"), validation_note=str(exc)[:300])
                self.event(task_id, "线索读取未完成：" + str(exc)[:160], route)
        return pages

    def run(self, task_id):
        started = time.monotonic()
        duration = self._duration(task_id)
        deadline = started + duration
        search_deadline = started + duration * .65
        try:
            with self.lock:
                self.tasks[task_id]["status"] = "running"
                self.tasks[task_id]["started_at"] = now()
                self.tasks[task_id]["budget"].update(time_limit=duration, search_time_limit=round(duration * .65, 1))
                self._save(task_id)
            seen, sites = set(), set()
            only = self.get(task_id).get('retry_route')
            if not only and self.get(task_id).get('kind')=='manga':
                self._prepare_manga(task_id,min(search_deadline,started+min(22,duration*.2)))
                if self.get(task_id).get('seed_unresolved'):
                    cancelled=self.stops[task_id].is_set()
                    self._finish_web_channels(task_id)
                    for route in ROUTES:
                        self._route_update(task_id,route,status='cancelled' if cancelled else 'skipped',note='查询已停止' if cancelled else '输入页面的作品名未识别，请输入漫画名称重试')
                    with self.lock:
                        self.tasks[task_id].update(status='cancelled' if cancelled else 'partial',finished_at=now(),elapsed_seconds=round(time.monotonic()-started,1))
                        self._save(task_id)
                    return
            self.event(task_id, f'本轮上限 {duration} 秒，结果随到随显示')
            with ThreadPoolExecutor(max_workers=3) as pool, ThreadPoolExecutor(max_workers=2) as disk_pool:
                pending = {disk_pool.submit(self._search_route,task_id,key,started+duration*.9)
                           for key in DISK_ROUTES if not only or key == only}
                if only and only not in DISK_ROUTES:
                    pending.add(pool.submit(self._search_route,task_id,only,search_deadline))
                elif not only:
                    self._route_update(task_id,'web',status='running',scope='先搜索普通网页，再扩展社交平台')
                    general = pool.submit(self._search_web_channel,task_id,'general',min(search_deadline,time.monotonic()+duration*.65/3))
                    pending.update(pool.submit(self._search_route,task_id,key,search_deadline)
                                   for key in ROUTES if key not in DISK_ROUTES and key != 'web')

                    def expand_web():
                        general.result()
                        self._search_route(task_id,'web',search_deadline)

                    pending.add(pool.submit(expand_web))
                while pending:
                    done, pending = wait(pending, timeout=.1, return_when=FIRST_COMPLETED)
                    for future in done:
                        future.result()
                    if self._alive(task_id, deadline):
                        self._follow(task_id, deadline, seen, sites, max_pages=1)
            self._follow(task_id, deadline, seen, sites)
            if self.get(task_id)["budget"]["pages_read"] >= self.get(task_id)["budget"]["page_limit"]:
                self.event(task_id, "已达到页面跟进预算；保留尚未读取的线索")
            with self.lock:
                task = self.tasks[task_id]
                cancelled = self.stops[task_id].is_set()
                for key,route in task['routes'].items():
                    if only and only != key:
                        continue
                    if cancelled and route["status"] in {"queued", "running"}:
                        route["status"] = "cancelled"
                    elif route["status"] in {"queued", "running"}:
                        route.update(status="partial", note="已达到时间预算，本路线未完成")
                    elif route["count"] and route["status"] == "no_match":
                        route["status"] = "found"
                failed = not task["candidates"] and all(r["status"] in {"unavailable", "error"} for r in task["routes"].values())
                task["status"] = "cancelled" if cancelled else "error" if failed else "partial" if any(r["status"] in {"partial", "unavailable", "error"} for r in task["routes"].values()) or any(r["status"] == "cancelled" for r in task["routes"].values()) else "completed"
                if failed and not cancelled:
                    task["error"] = "本轮搜索请求全部失败，无法判断是否存在资源。请稍后重试，并展开路线查看超时或服务错误。"
                task["finished_at"] = now()
                task["elapsed_seconds"] = round(time.monotonic() - started, 1)
                self._save(task_id)
            self.event(task_id, "本轮结束；候选仅表示已发现，链接状态与内容完整性需分别核实")
        except Exception as exc:
            with self.lock:
                self.tasks[task_id]["status"] = "error"
                self.tasks[task_id]["error"] = type(exc).__name__ + ": " + str(exc)[:300]
                self._save(task_id)
            self.event(task_id, "任务发生错误，已有结果已保存")

    def check_manga(self, task_id, row_id, url):
        from .manga_pages import entry_check
        token=(task_id,row_id,url)
        with self.lock:
            task=self.get(task_id)
            if task.get('kind')!='manga' or task['status'] in {'queued','running'}:
                raise ValueError('请等待漫画搜索结束后再检查入口')
            if not isinstance(row_id,str) or not isinstance(url,str):
                raise ValueError('入口参数无效')
            if not any(v.get('row_id')==row_id and v.get('url')==url for w in task.get('manga_works',[]) for v in w['versions']):
                raise ValueError('只能检查当前结果中保存的漫画入口')
            row=next(r for r in task['candidates'] if r['id']==row_id)
            if token in self.manga_checks:
                raise ValueError('这个入口正在检查，请稍候')
            self.manga_checks.add(token)
        deadline=time.monotonic()+9
        read=getattr(self.tools,'read_manga',self.tools.read)
        check={'url':url,'checked_at':now(),'state':'unavailable','cost':'unknown','images_verified':False}
        try:
            try:
                page=read(url,timeout=min(5,max(.05,deadline-time.monotonic())))
                check=entry_check(row,page['html'],page['url'],task)
                check['url']=url
                check['resolved_url']=page['url']
                chapter=check.get('chapter_url')
                if check['state']=='directory' and chapter:
                    try:
                        if time.monotonic()>=deadline:
                            raise ConnectorError('检查时间已用完','unavailable')
                        chapter_page=read(chapter,timeout=min(5,max(.05,deadline-time.monotonic())))
                        detail=entry_check(row,chapter_page['html'],chapter_page['url'],task)
                        check.update(chapter_state=detail['state'],chapter_note=detail['note'],chapter_resolved_url=chapter_page['url'])
                        check['cost']=detail['cost']
                        if detail.get('cost_evidence'):
                            check['cost_evidence']=detail['cost_evidence']
                    except (ConnectorError,ValueError) as exc:
                        check.update(chapter_state='unavailable',chapter_note=str(exc)[:240])
            except (ConnectorError,ValueError) as exc:
                check['note']=str(exc)[:240]
            with self.lock:
                live=next(r for r in self.tasks[task_id]['candidates'] if r['id']==row_id)
                meta=live.setdefault('manga',{})
                meta.setdefault('entry_checks',{})[url]=check
                self.tasks[task_id]['manga_check_revision']=self.tasks[task_id].get('manga_check_revision',0)+1
                # A version-specific check must not demote other language URLs.
                self._save(task_id)
                return self.get(task_id)
        finally:
            with self.lock:
                self.manga_checks.discard(token)

    def check(self, task_id):
        task = self.get(task_id)
        if task["status"] in {"running", "queued"}:
            raise ValueError("请等待搜索结束再检查链接")
        items = [row for row in task["candidates"] if row.get("disk_type")][:20]
        if not items:
            raise ValueError("当前没有可检测的网盘分享链接")
        rows = self.tools.check(items)
        for row in rows:
            self._mark_candidate(task_id, canonical_url(row["url"]), **{k: v for k, v in row.items() if k != "url"})
        self.event(task_id, f"已检测 {len(rows)} 个分享链接；不代表文件内容完整")
        return self.get(task_id)
