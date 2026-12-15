"""Bounded raw provider cache and deadline-aware duplicate request sharing."""
from collections import OrderedDict
from copy import deepcopy
import threading
import time

from .model import ConnectorError


class SearchCache:
    def __init__(self, ttl=90, capacity=128):
        self.ttl = max(0, float(ttl))
        self.capacity = max(1, min(1024, int(capacity)))
        self.condition = threading.Condition()
        self.values = OrderedDict()
        self.pending = {}

    def _expire(self):
        current = time.monotonic()
        for key in list(self.values):
            if self.values[key][0] <= current:
                del self.values[key]

    def get(self, key, load, deadline, cancel_event=None):
        with self.condition:
            self._expire()
            if key in self.values:
                self.values.move_to_end(key)
                return deepcopy(self.values[key][1])
            if key in self.pending:
                entry = self.pending[key]
                while not entry['done']:
                    if cancel_event is not None and cancel_event.is_set():
                        raise ConnectorError('任务已取消', 'cancelled')
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise ConnectorError('等待相同搜索结果超时，未发送重复请求', 'unavailable')
                    self.condition.wait(min(.05, remaining))
                if cancel_event is not None and cancel_event.is_set():
                    raise ConnectorError('任务已取消', 'cancelled')
                if time.monotonic() >= deadline:
                    raise ConnectorError('等待相同搜索结果超时', 'unavailable')
                if entry.get('error'):
                    exc = entry['error']
                    code = getattr(exc, 'code', 'error')
                    # The owner's cancellation does not cancel its followers.
                    failure = ConnectorError(str(exc), 'unavailable' if code == 'cancelled' else code)
                    failure.engine = getattr(exc, 'engine', None)
                    failure.retry_shared = failure.engine is None and code in {'cancelled', 'unavailable'}
                    raise failure
                return deepcopy(entry['rows'])
            entry = self.pending[key] = {'done': False}
        try:
            rows = load()
            with self.condition:
                entry['rows'] = deepcopy(rows)
                self.values[key] = (time.monotonic() + self.ttl, deepcopy(rows))
                self.values.move_to_end(key)
                while len(self.values) > self.capacity:
                    self.values.popitem(last=False)
            return rows
        except BaseException as exc:
            with self.condition:
                entry['error'] = exc
            raise
        finally:
            with self.condition:
                entry['done'] = True
                self.pending.pop(key, None)
                self.condition.notify_all()
