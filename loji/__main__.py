"""Run the core: python -m loji"""
import logging

import uvicorn

from .config import load_config
from .server import create_app


def main() -> None:
    cfg = load_config()
    # The control window asks /health every few seconds; keep that out of the log.
    logging.getLogger("uvicorn.access").addFilter(lambda r: "/health" not in r.getMessage())
    uvicorn.run(create_app(cfg), host=cfg.host, port=cfg.port)


if __name__ == "__main__":
    main()
