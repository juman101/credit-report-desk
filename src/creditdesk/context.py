from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping
from fastapi import Request
from sqlalchemy.orm import Session

@dataclass
class Context:
    workspace_id: str                 # tenant id; EVERY row you store has workspace_id and EVERY query filters by it
    user_id: str                      # "system" for webhooks / periodic jobs
    user_email: str
    role: str                         # platform role: owner | admin | member | viewer | system
    db: Session                       # shared SQLAlchemy session (same DB as platform); commit yourself
    base_url: str                     # URL prefix where your router is mounted, e.g. "/w/acme/apps/dispatch"
    settings: Mapping[str, str] = field(default_factory=dict)  # values of PLUGIN.settings for this workspace (secrets decrypted)
    meter: Callable[..., None] = lambda event, quantity=1.0, cost_usd=0.0: None   # usage metering (LLM calls, messages sent...)
    audit: Callable[..., None] = lambda action, detail=None: None                 # append to platform audit log
    extra: dict[str, Any] = field(default_factory=dict)

def get_context(request: Request) -> Context:      # overridden by Tooldesk (app.dependency_overrides)
    return request.app.state.dev_context_factory(request)

def get_hook_context(workspace_id: str, request: Request) -> Context:  # for public webhooks; overridden by Tooldesk
    return request.app.state.dev_hook_context_factory(workspace_id, request)


# ---- helpers (extensions only) ----

TOOL_ROLES = ("admin", "specialist", "readonly")


def tool_role(ctx: Context) -> str:
    """Creditdesk role for the current user.

    An explicit row in creditdesk_members wins; otherwise platform owner/admin -> admin,
    member -> specialist, viewer -> readonly. The "system" role (webhooks/periodic jobs) maps to admin.
    """
    from .models import Member  # local import to avoid cycles

    if ctx.role == "system":
        return "admin"
    row = (
        ctx.db.query(Member)
        .filter(Member.workspace_id == ctx.workspace_id, Member.user_id == ctx.user_id)
        .one_or_none()
    )
    if row is not None and row.role in TOOL_ROLES:
        # platform viewers can never be elevated above readonly by a tool row
        if ctx.role == "viewer":
            return "readonly"
        return row.role
    return {"owner": "admin", "admin": "admin", "member": "specialist"}.get(ctx.role, "readonly")
