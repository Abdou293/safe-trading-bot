"""A small read-only health endpoint.

It reports whether data arrives and messages leave. It exposes no balances, trades,
signals or settings, and accepts no commands.
"""

from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from tradingbot.app.config import AppConfig
from tradingbot.app.health import check
from tradingbot.data.polling import utc_now
from tradingbot.persistence.store import Store


def create_app(
    config: AppConfig, database: Path, clock: Callable[[], datetime] = utc_now
) -> FastAPI:
    app = FastAPI(title="Safe Trading Bot health", docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/health")
    def health() -> JSONResponse:
        if not database.exists():  # asking must not create a database
            return JSONResponse({"status": "no-data"}, status_code=503)
        store = Store.sqlite(database)
        try:
            result = check(store, config, clock())
        finally:
            store.close()
        code = 200 if result.status == "ok" else 503
        return JSONResponse(jsonable_encoder(asdict(result)), status_code=code)

    return app
