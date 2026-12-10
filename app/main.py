"""FastAPI application entry point for Night Watch."""

from __future__ import annotations

import logging

from fastapi import FastAPI

from app.api.routes import create_router

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)


def create_app() -> FastAPI:
    """Build and configure the FastAPI application instance."""
    application = FastAPI(
        title="Night Watch",
        version="1.0.0",
        docs_url=None,
        redoc_url=None,
    )
    application.include_router(create_router())
    return application


app = create_app()
