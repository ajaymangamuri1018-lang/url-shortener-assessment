from __future__ import annotations

import json
import logging

from app.config import Config
from app.http import build_server


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    config = Config.from_env()
    server = build_server(config)
    print(
        json.dumps(
            {
                "event": "server_started",
                "address": f"http://{config.host}:{server.server_port}",
                "database": str(config.db_path),
            }
        ),
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
