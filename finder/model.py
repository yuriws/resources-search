from datetime import datetime, timezone

ROUTES = {"web": "网页搜索", "forum": "论坛发现", "telegram": "Telegram", "tieba": "贴吧", "drive": "网盘链接", "aggregate": "聚合平台"}


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class ConnectorError(RuntimeError):
    def __init__(self, message, code="error"):
        super().__init__(message)
        self.code = code
