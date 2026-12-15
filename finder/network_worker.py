"""Subprocess entry point; imports operations without executing the app or CLI."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from finder.model import ConnectorError
from finder.network import _fetch_page, _request_json


def main():
    try:
        request = json.loads(sys.stdin.buffer.read())
        operation = {"fetch_page": _fetch_page, "request_json": _request_json}[request["operation"]]
        result = {"result": operation(**request["arguments"])}
    except (ConnectorError, ValueError) as exc:
        result = {"error": type(exc).__name__, "message": str(exc), "code": getattr(exc, "code", "error")}
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode("utf-8"))


if __name__ == "__main__":
    main()
