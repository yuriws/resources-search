import json
import os
from pathlib import Path
import tempfile
import threading

from .proxy import detect_proxy, normalize_proxy, probe_proxy


class ProxySettings:
    def __init__(self, root, engine, services):
        self.root, self.engine, self.services = Path(root), engine, services
        self.operation = threading.Lock()
        self.application = {'state': 'unknown', 'message': '当前为启动配置；修改后请保存并应用'}

    def get(self):
        with self.engine.lock:
            return {'telegram_proxy': self.engine.tools.config.get('telegram_proxy', ''),
                    'application': dict(self.application)}

    def detect(self):
        if not self.operation.acquire(blocking=False):
            raise ValueError('代理设置正在处理，请稍后再试')
        try:
            return detect_proxy(self.get()['telegram_proxy'])
        finally:
            self.operation.release()

    def test(self, value):
        value = normalize_proxy(value)
        if not self.operation.acquire(blocking=False):
            raise ValueError('代理设置正在处理，请稍后再试')
        try:
            return {'url': value, **probe_proxy(value)}
        finally:
            self.operation.release()

    def save(self, value):
        value = normalize_proxy(value)
        if not self.operation.acquire(blocking=False):
            raise ValueError('代理设置正在处理，请稍后再试')
        try:
            with self.engine.lock:
                if any(task['status'] in {'queued', 'running'} for task in self.engine.tasks.values()):
                    raise ValueError('当前有查找任务运行，请等待完成或停止后再应用代理')
                path = self.root / 'config.json'
                saved = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
                if not isinstance(saved, dict):
                    raise ValueError('现有配置格式不正确，请先检查 config.json')
                saved['telegram_proxy'] = value
                temporary = None
                try:
                    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=self.root, prefix='.proxy-', suffix='.tmp', delete=False) as file:
                        temporary = Path(file.name)
                        json.dump(saved, file, ensure_ascii=False, indent=2)
                        file.write('\n')
                    os.replace(temporary, path)
                finally:
                    if temporary and temporary.exists():
                        temporary.unlink()
                self.engine.config['telegram_proxy'] = value
                self.engine.tools.config['telegram_proxy'] = value
                try:
                    self.application = self.services.apply_telegram_proxy(value)
                except Exception:
                    self.application = {'state': 'restart_required', 'message': '配置已保存，频道直连已更新；PanSou 应用失败，需要重启项目服务'}
                return self.get()
        finally:
            self.operation.release()
