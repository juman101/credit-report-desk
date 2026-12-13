from __future__ import annotations

import os
from datetime import date
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from creditdesk.context import Context
from creditdesk.models import Base

os.environ["CREDITDESK_NO_LLM"] = "1"  # never touch the network from tests
os.environ.pop("ANTHROPIC_API_KEY", None)
os.environ.pop("ANTHROPIC_AUTH_TOKEN", None)

TODAY = date(2026, 12, 13)
KEY = Fernet.generate_key().decode()


@pytest.fixture
def engine():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    return eng


@pytest.fixture
def Session(engine):
    return sessionmaker(bind=engine, expire_on_commit=False)


@pytest.fixture
def make_ctx(Session):
    sessions = []

    def _make(workspace="ws-a", role="owner", settings=None, user="u1", **extra):
        db = Session()
        sessions.append(db)
        meter_calls, audit_calls = [], []
        ctx = Context(workspace_id=workspace, user_id=user, user_email=f"{user}@example.test", role=role, db=db,
                      base_url="/w/x/apps/creditdesk",
                      settings={"storage_key": KEY, "org_name": "Test Org"} if settings is None else settings,
                      meter=lambda event, quantity=1.0, cost_usd=0.0: meter_calls.append((event, quantity, cost_usd)),
                      audit=lambda action, detail=None: audit_calls.append(action),
                      extra={"today": TODAY, **extra})
        ctx.extra["meter_calls"] = meter_calls
        ctx.extra["audit_calls"] = audit_calls
        return ctx

    yield _make
    for s in sessions:
        s.close()


class FakeLLM:
    """Mimics client.beta.messages.parse; records calls."""

    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.calls = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(parse=self._parse))

    def _parse(self, **kw):
        self.calls.append(kw)
        out = self.outputs.pop(0)
        if out == "refusal":
            return SimpleNamespace(stop_reason="refusal", parsed_output=None,
                                   usage=SimpleNamespace(input_tokens=100, output_tokens=0))
        return SimpleNamespace(stop_reason="end_turn", parsed_output=kw["output_format"](**out),
                               usage=SimpleNamespace(input_tokens=1000, output_tokens=200))


@pytest.fixture
def fake_llm():
    return FakeLLM
