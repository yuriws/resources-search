import argparse
import json
from pathlib import Path

from finder.connectors import Connectors
from finder.engine import Engine
from finder.server import make_server
from finder.services import Services
from finder.settings import ProxySettings

ROOT = Path(__file__).resolve().parent
DEFAULTS = {"openserp_url": "http://127.0.0.1:17000", "pansou_url": "http://127.0.0.1:18888", "engines": ["bing", "baidu"],
            "page_budget": 12, "task_timeout": 180, "native_tieba": True}


def main():
    parser = argparse.ArgumentParser(description="六路资源查找器，本机网页")
    parser.add_argument("--port", type=int, default=17860)
    parser.add_argument("--no-services", action="store_true")
    args = parser.parse_args()
    config = DEFAULTS.copy()
    if (ROOT / "config.json").exists():
        config.update(json.loads((ROOT / "config.json").read_text(encoding="utf-8")))
    services = Services(ROOT, config)
    engine = Engine(ROOT / "data/tasks", Connectors(ROOT, config), config)
    server = make_server(engine, ROOT / "static", args.port, settings=ProxySettings(ROOT, engine, services))
    try:
        if not args.no_services:
            services.start()
        print(f"Resource Finder: http://127.0.0.1:{server.server_port}", flush=True)
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        services.close()


if __name__ == "__main__":
    main()
