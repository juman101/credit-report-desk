from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import jinja2
from fastapi import APIRouter
from sqlalchemy import MetaData

from .models import Base


@dataclass
class Setting:
    name: str; label: str; secret: bool = False; help: str = ""; required: bool = False


@dataclass
class Plugin:
    key: str
    name: str; tagline: str; description: str
    icon: str
    create_router: Callable[[jinja2.BaseLoader | None], APIRouter]
    metadata: MetaData
    nav: list[tuple[str, str]]
    settings: list[Setting] = field(default_factory=list)
    create_public_router: Callable[[], APIRouter] | None = None
    periodic: list[Callable] = field(default_factory=list)
    seed_demo: Callable | None = None


def _create_router(loader: jinja2.BaseLoader | None = None) -> APIRouter:
    from .web import create_router

    return create_router(loader)


def _create_public_router() -> APIRouter:
    from .web import create_public_router

    return create_public_router()


def periodic_deadlines(ctx) -> None:
    """Every ~60s: raise alerts for complaints whose company response is overdue."""
    from . import services

    if services.check_deadlines(ctx):
        ctx.db.commit()


def _seed(ctx) -> None:
    from .seed import seed_demo

    seed_demo(ctx)


PLUGIN = Plugin(
    key="creditdesk",
    name="Credit Desk",
    tagline="Evidence-based credit report review and complaint prep for licensed staff",
    description=(
        "Parses credit report PDFs, flags entries that may be inaccurate, incomplete, outdated or duplicated "
        "(each with page-and-text evidence, never accurate negatives), drafts factual narratives from the "
        "client's own statement for staff approval, builds complaint packages for manual CFPB submission, "
        "tracks response deadlines and keeps clients updated with approved messages."
    ),
    icon="⚖️",
    create_router=_create_router,
    metadata=Base.metadata,
    nav=[("Dashboard", "/"), ("Clients", "/clients"), ("Complaints", "/complaints"), ("Inbox", "/inbox"),
         ("Admin", "/admin")],
    settings=[
        Setting("storage_key", "Document encryption key (Fernet)", secret=True, required=True,
                help="Generate with `python -m creditdesk gen-key`. Uploads are refused without it. "
                     "Losing it makes stored documents unreadable."),
        Setting("org_name", "Organisation name (used on the authorization form)"),
        Setting("ghl_api_token", "GoHighLevel private integration token", secret=True,
                help="Scopes: contacts.write, opportunities.write, conversations/message.write"),
        Setting("ghl_location_id", "GoHighLevel location (sub-account) id"),
        Setting("ghl_pipeline_id", "GoHighLevel pipeline id for client files"),
        Setting("ghl_stage_map", "Stage map (JSON)",
                help='e.g. {"report_review": "<stageId>", "complaint_submitted": "<stageId>"}'),
        Setting("webhook_token", "Inbound webhook token", secret=True,
                help="Sent by your GoHighLevel workflow as header X-Creditdesk-Token to /hooks/creditdesk/<workspace>/ghl/inbound"),
        Setting("bot_auto_reply", "Bot auto-reply (on/off)",
                help="off (default): every reply waits for approval. on: only fixed FAQ answers are sent automatically."),
    ],
    create_public_router=_create_public_router,
    periodic=[periodic_deadlines],
    seed_demo=_seed,
)
