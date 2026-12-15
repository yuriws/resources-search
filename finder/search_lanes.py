"""Keep routes from dispatching overlapping work to the same browser engine."""
import threading
import time

from .model import ConnectorError


class SearchLanes:
    def __init__(self):
        self.condition = threading.Condition()
        self.busy = set()
        self.waiters = []
        self.not_before = {}

    def acquire(self, engines, deadline, cancel_event=None):
        with self.condition:
            ticket = (object(), tuple(engines))
            self.waiters.append(ticket)
            try:
                while True:
                    if cancel_event is not None and cancel_event.is_set():
                        raise ConnectorError("任务已取消", "cancelled")
                    current = time.monotonic()
                    remaining = deadline - current
                    if remaining <= 0:
                        raise ConnectorError("搜索引擎排队超时，未发送新请求", "unavailable")
                    earlier = self.waiters[:self.waiters.index(ticket)]
                    for engine in engines:
                        if (engine not in self.busy and self.not_before.get(engine, 0) <= current
                                and not any(engine in choices for _, choices in earlier)):
                            self.busy.add(engine)
                            return engine
                    self.condition.wait(min(.05, remaining))
            finally:
                self.waiters.remove(ticket)
                self.condition.notify_all()

    def release(self, engine, not_before=0):
        with self.condition:
            self.busy.discard(engine)
            self.not_before[engine] = max(self.not_before.get(engine, 0), not_before)
            self.condition.notify_all()
