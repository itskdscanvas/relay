"""Run the server with `python -m relay`."""

import uvicorn

from relay.core.config import get_settings


def main() -> None:
    settings = get_settings()
    uvicorn.run(
        "relay.main:create_app",
        factory=True,
        host=settings.host,
        port=settings.port,
        log_config=None,  # configure_logging() owns the log format
        access_log=False,
        proxy_headers=False,  # core.client_ip decides which proxies to trust
        server_header=False,
    )


if __name__ == "__main__":
    main()
