"""Standalone mode: one demo workspace, a dev user, seeded synthetic data."""
from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI, Request
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from .context import Context
from .crypto import new_key
from .models import Base
from .plugin import PLUGIN

DEMO_WORKSPACE = "demo-workspace"


def _dev_key(var_dir: Path) -> str:
    env = os.environ.get("CREDITDESK_STORAGE_KEY")
    if env:
        return env
    p = var_dir / ".creditdesk-dev-key"
    if not p.exists():
        p.write_text(new_key())
        p.chmod(0o600)
    return p.read_text().strip()


def create_app(database_url: str | None = None, seed: bool = True, settings: dict | None = None,
               role: str | None = None) -> FastAPI:
    var_dir = Path(os.environ.get("CREDITDESK_VAR_DIR", "var"))
    var_dir.mkdir(parents=True, exist_ok=True)
    url = database_url or os.environ.get("CREDITDESK_DATABASE_URL") or f"sqlite:///{var_dir / 'creditdesk_demo.db'}"
    engine = create_engine(url, connect_args={"check_same_thread": False} if url.startswith("sqlite") else {})
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)
    dev_settings = {
        "storage_key": _dev_key(var_dir),
        "org_name": "Example Credit Services (demo)",
        "webhook_token": "demo-webhook-token",
        "bot_auto_reply": "off",
    }
    if settings is not None:
        dev_settings = settings
    dev_role = role or os.environ.get("CREDITDESK_DEV_ROLE", "owner")

    app = FastAPI(title="Credit Desk (standalone)")
    app.state.engine = engine
    app.state.SessionLocal = SessionLocal

    def make_ctx(db, role_: str, user_id: str, email: str, workspace_id: str) -> Context:
        return Context(workspace_id=workspace_id, user_id=user_id, user_email=email, role=role_, db=db,
                       base_url="", settings=dev_settings)

    def dev_context_factory(request: Request) -> Context:
        db = SessionLocal()
        request.state.db = db
        return make_ctx(db, dev_role, "dev-user", "staff@example.test", DEMO_WORKSPACE)

    def dev_hook_context_factory(workspace_id: str, request: Request) -> Context:
        db = SessionLocal()
        request.state.db = db
        return make_ctx(db, "system", "system", "system", workspace_id)

    app.state.dev_context_factory = dev_context_factory
    app.state.dev_hook_context_factory = dev_hook_context_factory

    @app.middleware("http")
    async def close_session(request: Request, call_next):
        try:
            return await call_next(request)
        finally:
            db = getattr(request.state, "db", None)
            if db is not None:
                db.close()

    app.include_router(PLUGIN.create_router(None))
    app.include_router(PLUGIN.create_public_router(), prefix="/hooks/creditdesk/{workspace_id}")

    if seed:
        db = SessionLocal()
        try:
            PLUGIN.seed_demo(make_ctx(db, "system", "system", "demo-seed", DEMO_WORKSPACE))
            db.commit()
        finally:
            db.close()
    return app
