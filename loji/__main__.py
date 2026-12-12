"""Run the core: python -m loji"""
import uvicorn

from .config import load_config
from .server import create_app


def main() -> None:
    cfg = load_config()
    uvicorn.run(create_app(cfg), host=cfg.host, port=cfg.port)


if __name__ == "__main__":
    main()
