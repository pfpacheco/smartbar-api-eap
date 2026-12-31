"""Thin ASGI entrypoint exposing the Smart Bar FastAPI app."""

from smartbar.main import app, create_app

__all__ = ["app", "create_app"]
