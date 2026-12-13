"""Business logic shared by the web routes, the webhook, periodic jobs and the demo seeder.

Every query is filtered by ``ctx.workspace_id``.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from typing import Any

import httpx

from . import bot, crypto, llm, narrative as narr_mod, package as pkg
from .context import Context
from .integrations.ghl import GHLClient, GHLError
from .models import (
    AuditEntry,
    Client,
    Complaint,
    ComplaintItem,
    Document,
    ErrorAlert,
    Flag,
    Message,
    Narrative,
    Report,
    ReportItem,
    utcnow,
)
from .parser import parse_pdf
from .rules import run_rules

RESPONSE_DAYS = 15        # CFPB: companies generally respond within 15 days
FINAL_RESPONSE_DAYS = 60  # ... and give a final response within 60 days if they marked it "in progress"
DOC_KINDS = ["credit_report", "id_proof", "address_proof", "authorization", "other"]
OUTCOMES = ["pending", "corrected", "deleted", "verified_as_reported", "no_response"]


class Refused(ValueError):
    """A compliance or workflow guard refused the action; message is shown to staff."""


def today(ctx: Context) -> date:
    return ctx.extra.get("today") or date.today()


# --------------------------------------------------------------------------- audit / errors

def audit(ctx: Context, action: str, entity: str = "", detail: str = "") -> None:
    ctx.db.add(AuditEntry(workspace_id=ctx.workspace_id, user=ctx.user_email or ctx.user_id, action=action,
                          entity=entity, detail=detail[:2000]))
    try:
        ctx.audit(f"creditdesk.{action}", {"entity": entity, "detail": detail[:500]})
    except Exception:
        pass


def record_error(ctx: Context, source: str, message: str, level: str = "error") -> None:
    ctx.db.add(ErrorAlert(workspace_id=ctx.workspace_id, source=source, message=message[:2000], level=level))


# --------------------------------------------------------------------------- scoped getters

def get(ctx: Context, model, obj_id: str):
    """Fetch a row by id ONLY inside the current workspace (None otherwise)."""
    return ctx.db.query(model).filter(model.id == obj_id, model.workspace_id == ctx.workspace_id).one_or_none()


def q(ctx: Context, model):
    return ctx.db.query(model).filter(model.workspace_id == ctx.workspace_id)


# --------------------------------------------------------------------------- clients and documents

def create_client(ctx: Context, full_name: str, email: str = "", phone: str = "", channel: str = "email") -> Client:
    full_name = full_name.strip()
    if not full_name:
        raise Refused("Client name is required.")
    c = Client(workspace_id=ctx.workspace_id, full_name=full_name, email=email.strip(), phone=phone.strip(),
               preferred_channel=channel if channel in ("email", "sms") else "email")
    ctx.db.add(c)
    ctx.db.flush()
    audit(ctx, "client.create", f"client:{c.id}", full_name)
    return c


def store_document(ctx: Context, client: Client, kind: str, filename: str, data: bytes) -> Document:
    if kind not in DOC_KINDS:
        raise Refused("Unknown document type.")
    if not data:
        raise Refused("Empty file.")
    if len(data) > 15 * 1024 * 1024:
        raise Refused("File too large (15 MB max).")
    cipher, digest = crypto.encrypt(ctx.settings, data)
    d = Document(workspace_id=ctx.workspace_id, client_id=client.id, kind=kind, filename=filename[:200],
                 content=cipher, sha256=digest, size=len(data), uploaded_by=ctx.user_email)
    ctx.db.add(d)
    ctx.db.flush()
    audit(ctx, "document.upload", f"document:{d.id}", f"{kind} {filename} ({len(data)} bytes, encrypted)")
    return d


def read_document(ctx: Context, doc: Document) -> bytes:
    if doc.content is None:
        raise Refused("This document was not retained (no storage key was configured when it was added).")
    audit(ctx, "document.read", f"document:{doc.id}", doc.filename)
    return crypto.decrypt(ctx.settings, doc.content)


def missing_docs(ctx: Context, client: Client) -> list[str]:
    have = {d.kind for d in q(ctx, Document).filter(Document.client_id == client.id)}
    return [k for k in bot.REQUIRED_DOCS if k not in have]


# --------------------------------------------------------------------------- reports and flags

def ingest_report(ctx: Context, client: Client, filename: str, pdf_bytes: bytes,
                  answers: dict[str, str] | None = None, retain: bool = True) -> Report:
    doc_id = None
    if retain:
        doc_id = store_document(ctx, client, "credit_report", filename, pdf_bytes).id
    parsed = parse_pdf(pdf_bytes)
    rep = Report(workspace_id=ctx.workspace_id, client_id=client.id, document_id=doc_id,
                 report_id_text=parsed.report_id, report_date=parsed.report_date, pages=parsed.pages,
                 parse_warnings=parsed.warnings)
    ctx.db.add(rep)
    ctx.db.flush()
    for seq, it in enumerate(parsed.items):
        ans = (answers or {}).get(answer_key_for(it.kind, it.label, it.fields, it.bureau), "")
        ctx.db.add(ReportItem(workspace_id=ctx.workspace_id, report_id=rep.id, seq=seq, kind=it.kind, label=it.label,
                              bureau=it.bureau, fields=it.fields, page=it.page, source_lines=it.source_lines,
                              client_answer=ans))
    ctx.db.flush()
    if not parsed.items:
        record_error(ctx, "parser", f"No items recognised in {filename}: {'; '.join(parsed.warnings)}", "warn")
    audit(ctx, "report.ingest", f"report:{rep.id}",
          f"{filename}: {len(parsed.items)} items, {len(parsed.warnings)} warnings")
    refresh_flags(ctx, rep)
    if client.stage == "intake":
        set_stage(ctx, client, "report_review")
    return rep


def answer_key_for(kind: str, label: str, fields: dict, bureau: str) -> str:
    if kind == "personal_info":
        return f"personal_info|{label}"
    if kind == "inquiry":
        return f"inquiry|{fields.get('creditor')}|{fields.get('date')}|{bureau}"
    return ""


def report_items(ctx: Context, rep: Report) -> list[ReportItem]:
    return q(ctx, ReportItem).filter(ReportItem.report_id == rep.id).order_by(ReportItem.seq).all()


def refresh_flags(ctx: Context, rep: Report) -> list[Flag]:
    """(Re)run rules. New hits become open flags; open flags that no longer fire are removed.
    Confirmed/dismissed flags are staff decisions and are kept."""
    items = report_items(ctx, rep)
    hits = run_rules(items, rep.report_date or today(ctx))
    existing = {(f.rule_id, f.item_id): f for f in q(ctx, Flag).filter(Flag.report_id == rep.id)}
    fired = set()
    for h in hits:
        it = items[h.item_index]
        k = (h.rule_id, it.id)
        fired.add(k)
        if k in existing:
            continue
        ctx.db.add(Flag(workspace_id=ctx.workspace_id, client_id=rep.client_id, report_id=rep.id, item_id=it.id,
                        rule_id=h.rule_id, category=h.category, title=h.title, explanation=h.explanation,
                        evidence=h.evidence))
    for k, f in existing.items():
        if k not in fired and f.status == "open":
            ctx.db.delete(f)
    ctx.db.flush()
    flags = q(ctx, Flag).filter(Flag.report_id == rep.id).all()
    findings = [f"{f.title}: {f.explanation}" for f in flags]
    summary = llm.summarise_llm(ctx, findings) if findings else None
    if summary:
        rep.summary, rep.summary_source = summary, "ai-draft"
    else:
        cats: dict[str, int] = {}
        for f in flags:
            cats[f.category] = cats.get(f.category, 0) + 1
        rep.summary = ("No possible issues found by the rules." if not flags else
                       f"{len(flags)} possible issue(s) to verify with the client: " +
                       ", ".join(f"{n} {c}" for c, n in sorted(cats.items())) +
                       ". Negative items that are accurate and inside their reporting period are not flagged.")
        rep.summary_source = "rule-based"
    return flags


def set_answer(ctx: Context, item: ReportItem, answer: str) -> None:
    if answer not in ("", "recognized", "not_mine"):
        raise Refused("Unknown answer.")
    item.client_answer = answer
    audit(ctx, "item.client_answer", f"item:{item.id}", f"{item.label}: {answer or 'cleared'}")
    rep = get(ctx, Report, item.report_id)
    refresh_flags(ctx, rep)


def review_flag(ctx: Context, flag: Flag, decision: str, note: str, statement: str) -> None:
    if decision not in ("confirmed", "dismissed", "open"):
        raise Refused("Unknown decision.")
    if decision == "confirmed" and not note.strip():
        raise Refused("To confirm a flag for dispute, record what you verified with the client "
                      "(documents seen, client's account of events).")
    flag.status = decision
    flag.review_note = note.strip()
    flag.client_statement = statement.strip()
    flag.reviewed_by = ctx.user_email
    flag.reviewed_at = utcnow()
    audit(ctx, f"flag.{decision}", f"flag:{flag.id}", f"{flag.rule_id}: {note.strip()[:300]}")


# --------------------------------------------------------------------------- narratives

def flag_facts(ctx: Context, flag: Flag) -> dict:
    item = get(ctx, ReportItem, flag.item_id)
    rep = get(ctx, Report, flag.report_id)
    from .rules import load_rules, CHECKS

    facts: dict[str, Any] = {}
    # recompute the facts for this exact rule/item (deterministic)
    items = report_items(ctx, rep)
    rule = next((r for r in load_rules() if r.id == flag.rule_id), None)
    if rule is not None:
        for idx, _ev, f in CHECKS[rule.check](items, rule, rep.report_date or today(ctx)):
            if items[idx].id == item.id:
                facts = f
                break
    facts.setdefault("bureau", item.bureau)
    facts["as_of"] = (rep.report_date or today(ctx)).isoformat()
    return facts


def other_client_narratives(ctx: Context, client_id: str) -> list[tuple[str, str]]:
    rows = q(ctx, Narrative).filter(Narrative.client_id != client_id).all()
    return [(n.id, n.text) for n in rows]


def _similarity(ctx: Context, n: Narrative) -> None:
    n.similarity, n.similar_to = narr_mod.closest(n.text, other_client_narratives(ctx, n.client_id))
    n.similarity = round(n.similarity, 3)


def draft_narrative(ctx: Context, flag: Flag) -> Narrative:
    if flag.status != "confirmed":
        raise Refused("Only flags confirmed by staff can get a complaint narrative. Dismissed or unreviewed "
                      "items are never disputed.")
    facts = flag_facts(ctx, flag)
    text, source = None, "rule-based"
    try:
        text = llm.draft_narrative_llm(ctx, facts, flag.explanation, flag.client_statement)
        if text:
            source = "ai-draft"
    except Exception as exc:  # network / API errors: fall back, alert admins
        record_error(ctx, "llm", f"Narrative draft failed, used rule-based: {exc.__class__.__name__}", "warn")
    if not text:
        text = narr_mod.draft_rule_based(flag.rule_id, facts, flag.client_statement)
    n = q(ctx, Narrative).filter(Narrative.flag_id == flag.id).one_or_none()
    if n is None:
        n = Narrative(workspace_id=ctx.workspace_id, client_id=flag.client_id, flag_id=flag.id, text=text)
        ctx.db.add(n)
    n.text, n.source, n.status, n.similarity_ack = text, source, "draft", False
    n.updated_at = utcnow()
    _similarity(ctx, n)
    ctx.db.flush()
    audit(ctx, "narrative.draft", f"narrative:{n.id}", f"{source}, similarity {n.similarity:.2f}")
    return n


def edit_narrative(ctx: Context, n: Narrative, text: str) -> None:
    text = text.strip()
    if not text:
        raise Refused("Narrative cannot be empty.")
    n.text, n.source, n.status, n.similarity_ack = text, "staff", "draft", False
    n.edited_by, n.updated_at = ctx.user_email, utcnow()
    _similarity(ctx, n)
    audit(ctx, "narrative.edit", f"narrative:{n.id}", f"similarity {n.similarity:.2f}")


def approve_narrative(ctx: Context, n: Narrative, ack_similarity: bool = False) -> None:
    flag = get(ctx, Flag, n.flag_id)
    if flag is None or flag.status != "confirmed":
        raise Refused("The underlying flag is not confirmed.")
    if "[Client statement needed" in n.text:
        raise Refused("Add the client's own statement before approving.")
    _similarity(ctx, n)
    if n.similarity >= narr_mod.SIMILARITY_WARN and not ack_similarity:
        raise Refused(f"This narrative is {n.similarity:.0%} similar to another client's narrative. Rewrite it "
                      "in this client's own words, or tick the box confirming it reflects this client's facts.")
    n.status, n.similarity_ack = "approved", bool(ack_similarity)
    n.approved_by, n.approved_at = ctx.user_email, utcnow()
    audit(ctx, "narrative.approve", f"narrative:{n.id}",
          f"similarity {n.similarity:.2f}" + (" (acknowledged)" if ack_similarity else ""))


# --------------------------------------------------------------------------- complaints

def create_complaint(ctx: Context, client: Client, company: str, flag_ids: list[str]) -> Complaint:
    company = company.strip()
    if not company:
        raise Refused("Company name is required.")
    if not flag_ids:
        raise Refused("Select at least one item.")
    pairs = []
    for fid in flag_ids:
        f = get(ctx, Flag, fid)
        if f is None or f.client_id != client.id:
            raise Refused("Unknown item.")
        n = q(ctx, Narrative).filter(Narrative.flag_id == f.id).one_or_none()
        if f.status != "confirmed" or n is None or n.status != "approved":
            raise Refused(f"'{f.title}' needs a confirmed flag and an approved narrative first.")
        pairs.append((f, n))
    c = Complaint(workspace_id=ctx.workspace_id, client_id=client.id, company=company)
    ctx.db.add(c)
    ctx.db.flush()
    for f, n in pairs:
        ctx.db.add(ComplaintItem(workspace_id=ctx.workspace_id, complaint_id=c.id, flag_id=f.id, narrative_id=n.id))
    audit(ctx, "complaint.create", f"complaint:{c.id}", f"{company}: {len(pairs)} item(s)")
    return c


def complaint_items(ctx: Context, c: Complaint) -> list[ComplaintItem]:
    return q(ctx, ComplaintItem).filter(ComplaintItem.complaint_id == c.id).all()


def build_package(ctx: Context, c: Complaint) -> bytes:
    client = get(ctx, Client, c.client_id)
    items = []
    report_pdf = None
    for ci in complaint_items(ctx, c):
        f, n = get(ctx, Flag, ci.flag_id), get(ctx, Narrative, ci.narrative_id)
        if n.status != "approved":
            raise Refused("A narrative in this complaint was edited after approval; approve it again first.")
        items.append({"title": f.title, "rule_id": f.rule_id, "narrative": n.text, "evidence": f.evidence,
                      "narrative_id": n.id, "approved_by": n.approved_by})
        if report_pdf is None:
            rep = get(ctx, Report, f.report_id)
            doc = get(ctx, Document, rep.document_id) if rep and rep.document_id else None
            if doc is not None and doc.content is not None:
                try:
                    report_pdf = crypto.decrypt(ctx.settings, doc.content)
                except crypto.StorageKeyMissing:
                    report_pdf = None
    docs = [{"kind": d.kind, "filename": d.filename}
            for d in q(ctx, Document).filter(Document.client_id == client.id)]
    missing = [bot.REQUIRED_DOCS[m] for m in missing_docs(ctx, client)]
    data = pkg.build_zip(client_name=client.full_name, company=c.company,
                         org_name=ctx.settings.get("org_name") or "our organisation", items=items, docs=docs,
                         missing=missing, report_pdf=report_pdf, complaint_ref=c.id)
    if c.status == "draft":
        c.status = "package_ready"
        set_stage(ctx, client, "complaint_prepared")
    c.package_built_at = utcnow()
    audit(ctx, "complaint.package", f"complaint:{c.id}", f"{len(items)} item(s), manual submission package")
    return data


def record_submission(ctx: Context, c: Complaint, cfpb_id: str, submitted_on: date) -> None:
    cfpb_id = cfpb_id.strip()
    if not cfpb_id:
        raise Refused("Enter the complaint ID shown by the CFPB portal after you submitted it.")
    if c.package_built_at is None:
        raise Refused("Build and review the package before recording a submission.")
    c.cfpb_complaint_id = cfpb_id[:40]
    c.submitted_on = submitted_on
    c.response_due = submitted_on + timedelta(days=RESPONSE_DAYS)
    c.final_response_due = submitted_on + timedelta(days=FINAL_RESPONSE_DAYS)
    c.status = "submitted"
    c.overdue_alerted = False
    audit(ctx, "complaint.submitted", f"complaint:{c.id}", f"CFPB {cfpb_id} on {submitted_on.isoformat()} (manual)")
    set_stage(ctx, get(ctx, Client, c.client_id), "complaint_submitted")


def record_response(ctx: Context, c: Complaint, text: str, received_on: date) -> None:
    if c.status not in ("submitted", "responded"):
        raise Refused("Record the submission first.")
    c.company_response = text.strip()
    c.response_received_on = received_on
    c.status = "responded"
    audit(ctx, "complaint.response", f"complaint:{c.id}", text.strip()[:300])
    set_stage(ctx, get(ctx, Client, c.client_id), "company_responded")


def set_outcome(ctx: Context, ci: ComplaintItem, outcome: str) -> None:
    if outcome not in OUTCOMES:
        raise Refused("Unknown outcome.")
    ci.outcome = outcome
    audit(ctx, "complaint.outcome", f"complaint_item:{ci.id}", outcome)


def close_complaint(ctx: Context, c: Complaint) -> None:
    c.status = "closed"
    audit(ctx, "complaint.close", f"complaint:{c.id}")
    client = get(ctx, Client, c.client_id)
    open_left = q(ctx, Complaint).filter(Complaint.client_id == client.id, Complaint.status != "closed").count()
    if open_left == 0:
        set_stage(ctx, client, "closed")


# --------------------------------------------------------------------------- messaging

def _http(ctx: Context) -> httpx.Client:
    return ctx.extra.get("http_client") or httpx.Client(timeout=20)


def ghl_configured(ctx: Context) -> bool:
    return bool(ctx.settings.get("ghl_api_token") and ctx.settings.get("ghl_location_id"))


def set_stage(ctx: Context, client: Client, stage: str) -> None:
    if stage not in bot.STAGE_LABELS:
        raise Refused("Unknown stage.")
    if client.stage == stage:
        return
    client.stage = stage
    audit(ctx, "client.stage", f"client:{client.id}", stage)
    queue_message(ctx, client, bot.stage_message(stage, client.full_name), kind="stage_update")
    sync_stage_to_crm(ctx, client)


def sync_stage_to_crm(ctx: Context, client: Client) -> None:
    if not ghl_configured(ctx):
        return
    try:
        stage_map = json.loads(ctx.settings.get("ghl_stage_map") or "{}")
    except json.JSONDecodeError:
        record_error(ctx, "ghl", "ghl_stage_map is not valid JSON")
        return
    stage_id = stage_map.get(client.stage)
    if not stage_id:
        return
    try:
        api = GHLClient.from_settings(ctx.settings, _http(ctx))
        if not client.ghl_contact_id:
            first, _, last = client.full_name.partition(" ")
            client.ghl_contact_id = api.upsert_contact(first, last, client.email, client.phone)
        if not client.ghl_opportunity_id:
            pipeline = ctx.settings.get("ghl_pipeline_id", "")
            if not pipeline:
                return
            client.ghl_opportunity_id = api.create_opportunity(pipeline, stage_id, client.ghl_contact_id,
                                                               f"Credit file {client.id[:8]}")
        else:
            api.update_opportunity_stage(client.ghl_opportunity_id, stage_id)
    except GHLError as exc:
        record_error(ctx, "ghl", f"Stage sync failed for client {client.id[:8]}: {exc}")


def queue_message(ctx: Context, client: Client, body: str, kind: str = "manual", channel: str | None = None,
                  subject: str = "", intent: str = "", auto_send: bool = False) -> Message:
    m = Message(workspace_id=ctx.workspace_id, client_id=client.id, direction="out",
                channel=channel or client.preferred_channel, subject=subject or "Update on your file", body=body,
                status="pending_approval", kind=kind, intent=intent)
    ctx.db.add(m)
    ctx.db.flush()
    if auto_send:
        deliver(ctx, m, client, approved_by="bot (approved FAQ library)")
    return m


def deliver(ctx: Context, m: Message, client: Client, approved_by: str) -> None:
    if client.opted_out:
        m.status = "failed"
        record_error(ctx, "messaging", f"Client {client.id[:8]} opted out; message not sent.", "warn")
        return
    m.approved_by = approved_by
    if not ghl_configured(ctx):
        m.status = "logged"  # no provider configured: recorded only
        audit(ctx, "message.logged", f"message:{m.id}", "no messaging provider configured; not sent")
        return
    try:
        api = GHLClient.from_settings(ctx.settings, _http(ctx))
        if not client.ghl_contact_id:
            first, _, last = client.full_name.partition(" ")
            client.ghl_contact_id = api.upsert_contact(first, last, client.email, client.phone)
        m.provider_id = api.send_message(client.ghl_contact_id, m.channel, m.body, m.subject)
        m.status = "sent"
        ctx.meter("message_sent", 1, 0.0)
        audit(ctx, "message.sent", f"message:{m.id}", f"{m.channel} via GoHighLevel")
    except GHLError as exc:
        m.status = "failed"
        record_error(ctx, "ghl", f"Message {m.id[:8]} failed: {exc}")


def approve_message(ctx: Context, m: Message, body: str | None = None) -> None:
    if m.direction != "out" or m.status != "pending_approval":
        raise Refused("Only pending outgoing messages can be approved.")
    if body is not None and body.strip():
        m.body = body.strip()
    client = get(ctx, Client, m.client_id)
    deliver(ctx, m, client, approved_by=ctx.user_email)


def discard_message(ctx: Context, m: Message) -> None:
    if m.status != "pending_approval":
        raise Refused("Only pending messages can be discarded.")
    m.status = "discarded"
    audit(ctx, "message.discard", f"message:{m.id}")


def request_documents(ctx: Context, client: Client) -> Message | None:
    missing = missing_docs(ctx, client)
    if not missing:
        return None
    body = (f"Hi {bot.first_name(client.full_name)}, to continue we need: {bot.missing_docs_text(missing)}. "
            "Please reply to this message with them.")
    m = queue_message(ctx, client, body, kind="doc_request")
    if client.stage in ("intake", "report_review"):
        client.stage = "awaiting_client"
        audit(ctx, "client.stage", f"client:{client.id}", "awaiting_client")
    return m


def handle_inbound(ctx: Context, client: Client, text: str, channel: str = "sms") -> Message:
    inbound = Message(workspace_id=ctx.workspace_id, client_id=client.id, direction="in", channel=channel,
                      body=text[:4000], status="received", kind="inbound")
    ctx.db.add(inbound)
    intent = bot.classify(text)
    inbound.intent = intent
    if intent == "opt_out":
        client.opted_out = True
        audit(ctx, "client.opt_out", f"client:{client.id}", "replied STOP")
        return inbound
    reply = bot.answer(intent, client.stage, missing_docs(ctx, client))
    if intent == "handoff":
        client.handoff = True
        audit(ctx, "bot.handoff", f"client:{client.id}", text[:200])
    auto = ctx.settings.get("bot_auto_reply", "off") == "on" and intent in bot.SAFE_AUTO_INTENTS
    queue_message(ctx, client, reply, kind="handoff" if intent == "handoff" else "faq", channel=channel,
                  intent=intent, auto_send=auto)
    return inbound


# --------------------------------------------------------------------------- periodic + stats

def check_deadlines(ctx: Context) -> int:
    """Raise one alert per complaint whose company response is overdue. Returns alerts created."""
    t = today(ctx)
    n = 0
    for c in q(ctx, Complaint).filter(Complaint.status == "submitted", Complaint.overdue_alerted.is_(False)):
        if c.response_due and t > c.response_due:
            client = get(ctx, Client, c.client_id)
            record_error(ctx, "deadline", f"No company response for CFPB complaint {c.cfpb_complaint_id} "
                                          f"({client.full_name}, {c.company}); due {c.response_due.isoformat()}.",
                         "warn")
            c.overdue_alerted = True
            audit(ctx, "complaint.overdue", f"complaint:{c.id}", f"due {c.response_due.isoformat()}")
            n += 1
    return n


def dashboard_stats(ctx: Context) -> dict:
    t = today(ctx)
    return {
        "clients": q(ctx, Client).count(),
        "open_flags": q(ctx, Flag).filter(Flag.status == "open").count(),
        "confirmed_flags": q(ctx, Flag).filter(Flag.status == "confirmed").count(),
        "drafts": q(ctx, Narrative).filter(Narrative.status == "draft").count(),
        "pending_messages": q(ctx, Message).filter(Message.status == "pending_approval").count(),
        "handoffs": q(ctx, Client).filter(Client.handoff.is_(True)).count(),
        "awaiting_response": q(ctx, Complaint).filter(Complaint.status == "submitted").count(),
        "overdue": q(ctx, Complaint).filter(Complaint.status == "submitted", Complaint.response_due < t).count(),
        "errors": q(ctx, ErrorAlert).filter(ErrorAlert.resolved.is_(False)).count(),
    }
