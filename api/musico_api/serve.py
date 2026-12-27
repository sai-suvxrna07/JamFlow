"""Production entrypoint: Musicly API + built Vue frontend on $PORT."""

from __future__ import annotations

import os

import uvicorn


def main() -> None:
    port = int(os.environ.get("PORT") or os.environ.get("API_PORT") or "8000")
    uvicorn.run(
        "musico_api.main:app",
        host="0.0.0.0",
        port=port,
        proxy_headers=True,
        forwarded_allow_ips="*",
        access_log=False,
    )


if __name__ == "__main__":
    main()
