"""Spawn target: load only the budget and its storage, not the web test suite."""
import asyncio
import os
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from basswiesn.app import db as app_db
from basswiesn.app.core import ingress_budget
from basswiesn.app.models import RuntimeState  # noqa: F401 - register models before signalling readiness


def process_request_owner(root: Path, database_url: str, peer: str, connection, crash: bool) -> None:
    engine = create_engine(database_url)
    app_db.SessionLocal = sessionmaker(bind=engine)
    ingress_budget.lock_root = lambda: root

    async def hold():
        limits = ingress_budget.SharedIngressBudget(
            clock=lambda: 100.0, burst=2.0, rate=1.0, max_active=1, max_total=32,
        )
        connection.send("ready")
        if connection.recv() != "acquire":
            raise RuntimeError("Expected an ingress acquisition request")
        lease = await limits.acquire(peer)
        if lease is None:
            raise AssertionError("Independent owner could not reserve an ingress slot")
        connection.send("owned")
        if connection.recv() != "finish":
            raise RuntimeError("Expected an ingress release request")
        if crash:
            os._exit(7)  # Deliberately skip release to exercise kernel cleanup.
        lease.release()

    try:
        asyncio.run(hold())
    finally:
        connection.close()
        engine.dispose()
