"""SQLAlchemy models. Every table is prefixed ``creditdesk_`` and every row carries ``workspace_id``."""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def _uuid() -> str:
    return uuid.uuid4().hex


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class Member(Base):
    """Tool-level role override (admin | specialist | readonly)."""

    __tablename__ = "creditdesk_members"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    workspace_id: Mapped[str] = mapped_column(String(64), index=True)
    user_id: Mapped[str] = mapped_column(String(128))
    email: Mapped[str] = mapped_column(String(255), default="")
    role: Mapped[str] = mapped_column(String(20), default="specialist")


class Client(Base):
    __tablename__ = "creditdesk_clients"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    workspace_id: Mapped[str] = mapped_column(String(64), index=True)
    full_name: Mapped[str] = mapped_column(String(200))
    email: Mapped[str] = mapped_column(String(255), default="")
    phone: Mapped[str] = mapped_column(String(40), default="")
    preferred_channel: Mapped[str] = mapped_column(String(10), default="email")  # email | sms
    stage: Mapped[str] = mapped_column(String(40), default="intake")
    ghl_contact_id: Mapped[str] = mapped_column(String(64), default="")
    ghl_opportunity_id: Mapped[str] = mapped_column(String(64), default="")
    # documents the client has provided (keys of REQUIRED_DOCS) are derived from Document rows
    handoff: Mapped[bool] = mapped_column(Boolean, default=False)  # bot handed conversation to staff
    opted_out: Mapped[bool] = mapped_column(Boolean, default=False)  # replied STOP: no further messages
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Document(Base):
    """Uploaded file, Fernet-encrypted at rest. ``content`` is ciphertext (or NULL if not retained)."""

    __tablename__ = "creditdesk_documents"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    workspace_id: Mapped[str] = mapped_column(String(64), index=True)
    client_id: Mapped[str] = mapped_column(ForeignKey("creditdesk_clients.id"), index=True)
    kind: Mapped[str] = mapped_column(String(30))  # credit_report | id_proof | address_proof | authorization | other
    filename: Mapped[str] = mapped_column(String(255))
    content: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    sha256: Mapped[str] = mapped_column(String(64), default="")
    size: Mapped[int] = mapped_column(Integer, default=0)
    note: Mapped[str] = mapped_column(String(255), default="")
    uploaded_by: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Report(Base):
    __tablename__ = "creditdesk_reports"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    workspace_id: Mapped[str] = mapped_column(String(64), index=True)
    client_id: Mapped[str] = mapped_column(ForeignKey("creditdesk_clients.id"), index=True)
    document_id: Mapped[str | None] = mapped_column(ForeignKey("creditdesk_documents.id"), nullable=True)
    report_id_text: Mapped[str] = mapped_column(String(80), default="")
    report_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    pages: Mapped[int] = mapped_column(Integer, default=0)
    parse_warnings: Mapped[list] = mapped_column(JSON, default=list)
    summary: Mapped[str] = mapped_column(Text, default="")
    summary_source: Mapped[str] = mapped_column(String(20), default="rule-based")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ReportItem(Base):
    """One parsed entry: tradeline | inquiry | public_record | personal_info."""

    __tablename__ = "creditdesk_report_items"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    workspace_id: Mapped[str] = mapped_column(String(64), index=True)
    report_id: Mapped[str] = mapped_column(ForeignKey("creditdesk_reports.id"), index=True)
    seq: Mapped[int] = mapped_column(Integer, default=0)  # document order
    kind: Mapped[str] = mapped_column(String(20))
    label: Mapped[str] = mapped_column(String(255), default="")
    bureau: Mapped[str] = mapped_column(String(30), default="")
    fields: Mapped[dict] = mapped_column(JSON, default=dict)
    page: Mapped[int] = mapped_column(Integer, default=1)
    source_lines: Mapped[list] = mapped_column(JSON, default=list)
    # client's own answer for inquiries / personal info: "" | recognized | not_mine
    client_answer: Mapped[str] = mapped_column(String(20), default="")


class Flag(Base):
    __tablename__ = "creditdesk_flags"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    workspace_id: Mapped[str] = mapped_column(String(64), index=True)
    client_id: Mapped[str] = mapped_column(ForeignKey("creditdesk_clients.id"), index=True)
    report_id: Mapped[str] = mapped_column(ForeignKey("creditdesk_reports.id"), index=True)
    item_id: Mapped[str] = mapped_column(ForeignKey("creditdesk_report_items.id"))
    rule_id: Mapped[str] = mapped_column(String(60))
    category: Mapped[str] = mapped_column(String(20))  # inaccurate | incomplete | outdated | duplicate
    title: Mapped[str] = mapped_column(String(255))
    explanation: Mapped[str] = mapped_column(Text)
    evidence: Mapped[list] = mapped_column(JSON, default=list)  # [{page, text}]
    # open -> confirmed (staff verified with client evidence) | dismissed (item is accurate)
    status: Mapped[str] = mapped_column(String(20), default="open")
    review_note: Mapped[str] = mapped_column(Text, default="")
    client_statement: Mapped[str] = mapped_column(Text, default="")
    reviewed_by: Mapped[str] = mapped_column(String(255), default="")
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Narrative(Base):
    __tablename__ = "creditdesk_narratives"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    workspace_id: Mapped[str] = mapped_column(String(64), index=True)
    client_id: Mapped[str] = mapped_column(ForeignKey("creditdesk_clients.id"), index=True)
    flag_id: Mapped[str] = mapped_column(ForeignKey("creditdesk_flags.id"), index=True)
    text: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(20), default="rule-based")  # rule-based | ai-draft | staff
    status: Mapped[str] = mapped_column(String(20), default="draft")  # draft | approved
    similarity: Mapped[float] = mapped_column(Float, default=0.0)
    similar_to: Mapped[str] = mapped_column(String(32), default="")  # narrative id of the closest other-client text
    similarity_ack: Mapped[bool] = mapped_column(Boolean, default=False)
    edited_by: Mapped[str] = mapped_column(String(255), default="")
    approved_by: Mapped[str] = mapped_column(String(255), default="")
    approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Complaint(Base):
    __tablename__ = "creditdesk_complaints"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    workspace_id: Mapped[str] = mapped_column(String(64), index=True)
    client_id: Mapped[str] = mapped_column(ForeignKey("creditdesk_clients.id"), index=True)
    company: Mapped[str] = mapped_column(String(200))
    # draft -> package_ready -> submitted -> responded -> closed
    status: Mapped[str] = mapped_column(String(20), default="draft")
    cfpb_complaint_id: Mapped[str] = mapped_column(String(40), default="")
    submitted_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    response_due: Mapped[date | None] = mapped_column(Date, nullable=True)
    final_response_due: Mapped[date | None] = mapped_column(Date, nullable=True)
    company_response: Mapped[str] = mapped_column(Text, default="")
    response_received_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    overdue_alerted: Mapped[bool] = mapped_column(Boolean, default=False)
    package_built_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ComplaintItem(Base):
    __tablename__ = "creditdesk_complaint_items"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    workspace_id: Mapped[str] = mapped_column(String(64), index=True)
    complaint_id: Mapped[str] = mapped_column(ForeignKey("creditdesk_complaints.id"), index=True)
    flag_id: Mapped[str] = mapped_column(ForeignKey("creditdesk_flags.id"))
    narrative_id: Mapped[str] = mapped_column(ForeignKey("creditdesk_narratives.id"))
    # pending | corrected | deleted | verified_as_reported | no_response
    outcome: Mapped[str] = mapped_column(String(30), default="pending")


class Message(Base):
    __tablename__ = "creditdesk_messages"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    workspace_id: Mapped[str] = mapped_column(String(64), index=True)
    client_id: Mapped[str] = mapped_column(ForeignKey("creditdesk_clients.id"), index=True)
    direction: Mapped[str] = mapped_column(String(4))  # in | out
    channel: Mapped[str] = mapped_column(String(10), default="email")
    subject: Mapped[str] = mapped_column(String(255), default="")
    body: Mapped[str] = mapped_column(Text)
    # out: pending_approval | sent | logged (no provider) | failed | discarded ; in: received
    status: Mapped[str] = mapped_column(String(20), default="pending_approval")
    kind: Mapped[str] = mapped_column(String(30), default="manual")  # stage_update | faq | doc_request | handoff | manual
    intent: Mapped[str] = mapped_column(String(30), default="")
    provider_id: Mapped[str] = mapped_column(String(80), default="")
    approved_by: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AuditEntry(Base):
    __tablename__ = "creditdesk_audit"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    workspace_id: Mapped[str] = mapped_column(String(64), index=True)
    user: Mapped[str] = mapped_column(String(255))
    action: Mapped[str] = mapped_column(String(80))
    entity: Mapped[str] = mapped_column(String(80), default="")
    detail: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class ErrorAlert(Base):
    __tablename__ = "creditdesk_errors"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    workspace_id: Mapped[str] = mapped_column(String(64), index=True)
    source: Mapped[str] = mapped_column(String(60))
    message: Mapped[str] = mapped_column(Text)
    level: Mapped[str] = mapped_column(String(10), default="error")  # error | warn
    resolved: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
