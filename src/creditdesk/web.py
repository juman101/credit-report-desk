"""Authenticated UI + JSON API router and the public webhook router."""
from __future__ import annotations

import hmac
import json
from datetime import date
from urllib.parse import quote

import jinja2
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from importlib import resources

from . import bot, crypto, llm, narrative as narr_mod, services as svc
from .context import Context, get_context, get_hook_context, tool_role
from .models import (
    AuditEntry,
    Client,
    Complaint,
    ComplaintItem,
    Document,
    ErrorAlert,
    Flag,
    Member,
    Message,
    Narrative,
    Report,
    ReportItem,
)
from .rules import load_rules

RANK = {"readonly": 0, "specialist": 1, "admin": 2}
NAV = [("Dashboard", "/"), ("Clients", "/clients"), ("Complaints", "/complaints"), ("Inbox", "/inbox"),
       ("Admin", "/admin")]


def require(ctx: Context, role: str) -> str:
    r = tool_role(ctx)
    if RANK[r] < RANK[role]:
        raise HTTPException(403, f"Requires the {role} role in this tool (you are {r}).")
    return r


def _404(obj):
    if obj is None:
        raise HTTPException(404, "Not found")
    return obj


def create_router(loader: jinja2.BaseLoader | None = None) -> APIRouter:
    pkg_loader = jinja2.PackageLoader("creditdesk")
    env = jinja2.Environment(loader=jinja2.ChoiceLoader([loader, pkg_loader]) if loader else pkg_loader,
                             autoescape=True)
    env.filters["money"] = lambda v: "—" if v is None else f"${v:,.0f}"
    env.filters["pct"] = lambda v: f"{(v or 0) * 100:.0f}%"
    env.globals["STAGE_LABELS"] = bot.STAGE_LABELS
    router = APIRouter()

    def render(request: Request, ctx: Context, name: str, **kw) -> HTMLResponse:
        nav = [(label, ctx.base_url + path) for label, path in NAV]
        role = tool_role(ctx)
        if role != "admin":
            nav = [n for n in nav if n[0] != "Admin"]
        csrf = ctx.extra.get("csrf_input") or getattr(request.state, "csrf_input", None)
        vars_ = dict(request=request, ctx=ctx, nav=nav, app_name="Credit Desk", tool_role=role,
                     msg=request.query_params.get("msg", ""), err=request.query_params.get("err", ""),
                     llm_on=llm.llm_configured(), **kw)
        if csrf is not None:
            vars_["csrf_input"] = csrf
        return HTMLResponse(env.get_template(f"creditdesk/{name}").render(**vars_))

    def back(ctx: Context, path: str, msg: str = "", err: str = "") -> RedirectResponse:
        sep = "&" if "?" in path else "?"
        q = ""
        if msg:
            q = f"{sep}msg={quote(msg)}"
        if err:
            q = f"{sep}err={quote(err)}"
        return RedirectResponse(ctx.base_url + path + q, status_code=303)

    def guarded(ctx: Context, path: str, fn, msg: str):
        """Run fn; on a compliance/workflow refusal redirect back with the reason."""
        try:
            fn()
            ctx.db.commit()
            return back(ctx, path, msg=msg)
        except (svc.Refused, crypto.StorageKeyMissing) as exc:
            ctx.db.rollback()
            return back(ctx, path, err=str(exc))

    # ------------------------------------------------------------------ static
    @router.get("/static/{name}")
    def static(name: str):
        if name not in ("ui.css", "app.css"):
            raise HTTPException(404)
        css = resources.files("creditdesk").joinpath("static", name).read_text()
        return Response(css, media_type="text/css")

    # ------------------------------------------------------------------ dashboard
    @router.get("/", response_class=HTMLResponse)
    def dashboard(request: Request, ctx: Context = Depends(get_context)):
        stats = svc.dashboard_stats(ctx)
        t = svc.today(ctx)
        due = (svc.q(ctx, Complaint).filter(Complaint.status == "submitted").order_by(Complaint.response_due).all())
        clients = {c.id: c for c in svc.q(ctx, Client)}
        return render(request, ctx, "dashboard.html", stats=stats, due=due, clients=clients, today=t,
                      alerts=svc.q(ctx, ErrorAlert).filter(ErrorAlert.resolved.is_(False))
                      .order_by(ErrorAlert.created_at.desc()).limit(5).all())

    # ------------------------------------------------------------------ clients
    @router.get("/clients", response_class=HTMLResponse)
    def clients(request: Request, ctx: Context = Depends(get_context)):
        rows = svc.q(ctx, Client).order_by(Client.created_at).all()
        counts = {}
        for f in svc.q(ctx, Flag):
            counts.setdefault(f.client_id, {"open": 0, "confirmed": 0, "dismissed": 0})[f.status] += 1
        return render(request, ctx, "clients.html", clients=rows, counts=counts)

    @router.post("/clients")
    def client_create(ctx: Context = Depends(get_context), full_name: str = Form(...), email: str = Form(""),
                      phone: str = Form(""), channel: str = Form("email")):
        require(ctx, "specialist")
        try:
            c = svc.create_client(ctx, full_name, email, phone, channel)
            ctx.db.commit()
            return back(ctx, f"/clients/{c.id}", msg="Client created")
        except svc.Refused as exc:
            ctx.db.rollback()
            return back(ctx, "/clients", err=str(exc))

    @router.get("/clients/{client_id}", response_class=HTMLResponse)
    def client_detail(client_id: str, request: Request, tab: str = "report", ctx: Context = Depends(get_context)):
        c = _404(svc.get(ctx, Client, client_id))
        reports = svc.q(ctx, Report).filter(Report.client_id == c.id).order_by(Report.created_at.desc()).all()
        rep = reports[0] if reports else None
        items = svc.report_items(ctx, rep) if rep else []
        flags = svc.q(ctx, Flag).filter(Flag.client_id == c.id).all()
        flags_by_item: dict[str, list] = {}
        for f in flags:
            flags_by_item.setdefault(f.item_id, []).append(f)
        narrs = {n.flag_id: n for n in svc.q(ctx, Narrative).filter(Narrative.client_id == c.id)}
        complaints = svc.q(ctx, Complaint).filter(Complaint.client_id == c.id).order_by(Complaint.created_at).all()
        msgs = svc.q(ctx, Message).filter(Message.client_id == c.id).order_by(Message.created_at).all()
        docs = svc.q(ctx, Document).filter(Document.client_id == c.id).order_by(Document.created_at).all()
        return render(request, ctx, "client.html", c=c, tab=tab, rep=rep, items=items, flags=flags,
                      flags_by_item=flags_by_item, narrs=narrs, complaints=complaints, msgs=msgs, docs=docs,
                      missing=svc.missing_docs(ctx, c), REQUIRED_DOCS=bot.REQUIRED_DOCS, stages=bot.STAGES,
                      doc_kinds=svc.DOC_KINDS)

    @router.post("/clients/{client_id}/reports")
    async def report_upload(client_id: str, ctx: Context = Depends(get_context), file: UploadFile = File(...)):
        require(ctx, "specialist")
        c = _404(svc.get(ctx, Client, client_id))
        data = await file.read()
        if not data.startswith(b"%PDF"):
            return back(ctx, f"/clients/{c.id}", err="Please upload a PDF credit report.")
        return guarded(ctx, f"/clients/{c.id}?tab=report",
                       lambda: svc.ingest_report(ctx, c, file.filename or "report.pdf", data),
                       "Report parsed; rules applied")

    @router.post("/clients/{client_id}/documents")
    async def doc_upload(client_id: str, ctx: Context = Depends(get_context), kind: str = Form(...),
                         file: UploadFile = File(...)):
        require(ctx, "specialist")
        c = _404(svc.get(ctx, Client, client_id))
        data = await file.read()
        return guarded(ctx, f"/clients/{c.id}?tab=documents",
                       lambda: svc.store_document(ctx, c, kind, file.filename or "document", data),
                       "Document stored (encrypted)")

    @router.get("/documents/{doc_id}/download")
    def doc_download(doc_id: str, ctx: Context = Depends(get_context)):
        require(ctx, "specialist")
        d = _404(svc.get(ctx, Document, doc_id))
        try:
            data = svc.read_document(ctx, d)
            ctx.db.commit()
        except (svc.Refused, crypto.StorageKeyMissing) as exc:
            return back(ctx, f"/clients/{d.client_id}?tab=documents", err=str(exc))
        media = "application/pdf" if d.filename.lower().endswith(".pdf") else "application/octet-stream"
        return Response(data, media_type=media,
                        headers={"Content-Disposition": f'attachment; filename="{quote(d.filename)}"'})

    @router.post("/clients/{client_id}/stage")
    def client_stage(client_id: str, ctx: Context = Depends(get_context), stage: str = Form(...)):
        require(ctx, "specialist")
        c = _404(svc.get(ctx, Client, client_id))
        return guarded(ctx, f"/clients/{c.id}?tab=messages", lambda: svc.set_stage(ctx, c, stage),
                       "Stage updated; status message queued for approval")

    @router.post("/items/{item_id}/answer")
    def item_answer(item_id: str, ctx: Context = Depends(get_context), answer: str = Form("")):
        require(ctx, "specialist")
        it = _404(svc.get(ctx, ReportItem, item_id))
        rep = svc.get(ctx, Report, it.report_id)
        return guarded(ctx, f"/clients/{rep.client_id}?tab=report", lambda: svc.set_answer(ctx, it, answer),
                       "Client answer saved; rules re-run")

    # ------------------------------------------------------------------ flags + narratives
    @router.get("/flags/{flag_id}", response_class=HTMLResponse)
    def flag_detail(flag_id: str, request: Request, ctx: Context = Depends(get_context)):
        f = _404(svc.get(ctx, Flag, flag_id))
        c = svc.get(ctx, Client, f.client_id)
        item = svc.get(ctx, ReportItem, f.item_id)
        n = svc.q(ctx, Narrative).filter(Narrative.flag_id == f.id).one_or_none()
        similar = svc.get(ctx, Narrative, n.similar_to) if n and n.similar_to else None
        similar_client = svc.get(ctx, Client, similar.client_id) if similar else None
        return render(request, ctx, "flag.html", f=f, c=c, item=item, n=n, similar=similar,
                      similar_client=similar_client, warn_at=narr_mod.SIMILARITY_WARN)

    @router.post("/flags/{flag_id}/review")
    def flag_review(flag_id: str, ctx: Context = Depends(get_context), decision: str = Form(...),
                    note: str = Form(""), statement: str = Form("")):
        require(ctx, "specialist")
        f = _404(svc.get(ctx, Flag, flag_id))
        return guarded(ctx, f"/flags/{f.id}", lambda: svc.review_flag(ctx, f, decision, note, statement),
                       {"confirmed": "Flag confirmed for dispute", "dismissed": "Flag dismissed: item treated as accurate",
                        "open": "Flag reopened"}.get(decision, "Saved"))

    @router.post("/flags/{flag_id}/narrative")
    def flag_narrative(flag_id: str, ctx: Context = Depends(get_context)):
        require(ctx, "specialist")
        f = _404(svc.get(ctx, Flag, flag_id))
        return guarded(ctx, f"/flags/{f.id}", lambda: svc.draft_narrative(ctx, f), "Draft created; review and edit it")

    @router.post("/narratives/{nid}/edit")
    def narrative_edit(nid: str, ctx: Context = Depends(get_context), text: str = Form(...)):
        require(ctx, "specialist")
        n = _404(svc.get(ctx, Narrative, nid))
        return guarded(ctx, f"/flags/{n.flag_id}", lambda: svc.edit_narrative(ctx, n, text), "Narrative saved")

    @router.post("/narratives/{nid}/approve")
    def narrative_approve(nid: str, ctx: Context = Depends(get_context), ack: str = Form("")):
        require(ctx, "specialist")
        n = _404(svc.get(ctx, Narrative, nid))
        return guarded(ctx, f"/flags/{n.flag_id}", lambda: svc.approve_narrative(ctx, n, ack == "1"),
                       "Narrative approved")

    # ------------------------------------------------------------------ complaints
    @router.get("/complaints", response_class=HTMLResponse)
    def complaints(request: Request, ctx: Context = Depends(get_context)):
        rows = svc.q(ctx, Complaint).order_by(Complaint.created_at.desc()).all()
        clients = {c.id: c for c in svc.q(ctx, Client)}
        return render(request, ctx, "complaints.html", rows=rows, clients=clients, today=svc.today(ctx))

    @router.post("/clients/{client_id}/complaints")
    def complaint_create(client_id: str, ctx: Context = Depends(get_context), company: str = Form(""),
                         flag_ids: list[str] = Form(default=[])):
        require(ctx, "specialist")
        c = _404(svc.get(ctx, Client, client_id))
        try:
            comp = svc.create_complaint(ctx, c, company, flag_ids)
            ctx.db.commit()
            return back(ctx, f"/complaints/{comp.id}", msg="Complaint created")
        except svc.Refused as exc:
            ctx.db.rollback()
            return back(ctx, f"/clients/{c.id}?tab=complaints", err=str(exc))

    @router.get("/complaints/{cid}", response_class=HTMLResponse)
    def complaint_detail(cid: str, request: Request, ctx: Context = Depends(get_context)):
        comp = _404(svc.get(ctx, Complaint, cid))
        c = svc.get(ctx, Client, comp.client_id)
        rows = []
        for ci in svc.complaint_items(ctx, comp):
            rows.append((ci, svc.get(ctx, Flag, ci.flag_id), svc.get(ctx, Narrative, ci.narrative_id)))
        return render(request, ctx, "complaint.html", comp=comp, c=c, rows=rows, outcomes=svc.OUTCOMES,
                      today=svc.today(ctx))

    @router.get("/complaints/{cid}/package.zip")
    def complaint_package(cid: str, ctx: Context = Depends(get_context)):
        require(ctx, "specialist")
        comp = _404(svc.get(ctx, Complaint, cid))
        try:
            data = svc.build_package(ctx, comp)
            ctx.db.commit()
        except (svc.Refused, crypto.StorageKeyMissing) as exc:
            ctx.db.rollback()
            return back(ctx, f"/complaints/{comp.id}", err=str(exc))
        return Response(data, media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="complaint-{comp.id[:8]}.zip"'})

    @router.post("/complaints/{cid}/submission")
    def complaint_submission(cid: str, ctx: Context = Depends(get_context), cfpb_id: str = Form(""),
                             submitted_on: str = Form("")):
        require(ctx, "specialist")
        comp = _404(svc.get(ctx, Complaint, cid))
        try:
            d = date.fromisoformat(submitted_on) if submitted_on else svc.today(ctx)
        except ValueError:
            return back(ctx, f"/complaints/{comp.id}", err="Invalid date.")
        return guarded(ctx, f"/complaints/{comp.id}", lambda: svc.record_submission(ctx, comp, cfpb_id, d),
                       "Submission recorded; deadlines set")

    @router.post("/complaints/{cid}/response")
    def complaint_response(cid: str, ctx: Context = Depends(get_context), text: str = Form(""),
                           received_on: str = Form("")):
        require(ctx, "specialist")
        comp = _404(svc.get(ctx, Complaint, cid))
        try:
            d = date.fromisoformat(received_on) if received_on else svc.today(ctx)
        except ValueError:
            return back(ctx, f"/complaints/{comp.id}", err="Invalid date.")
        return guarded(ctx, f"/complaints/{comp.id}", lambda: svc.record_response(ctx, comp, text, d),
                       "Company response recorded")

    @router.post("/complaint-items/{iid}/outcome")
    def complaint_outcome(iid: str, ctx: Context = Depends(get_context), outcome: str = Form(...)):
        require(ctx, "specialist")
        ci = _404(svc.get(ctx, ComplaintItem, iid))
        return guarded(ctx, f"/complaints/{ci.complaint_id}", lambda: svc.set_outcome(ctx, ci, outcome),
                       "Outcome saved")

    @router.post("/complaints/{cid}/close")
    def complaint_close(cid: str, ctx: Context = Depends(get_context)):
        require(ctx, "specialist")
        comp = _404(svc.get(ctx, Complaint, cid))
        return guarded(ctx, f"/complaints/{comp.id}", lambda: svc.close_complaint(ctx, comp), "Complaint closed")

    # ------------------------------------------------------------------ messages
    @router.get("/inbox", response_class=HTMLResponse)
    def inbox(request: Request, ctx: Context = Depends(get_context)):
        pending = svc.q(ctx, Message).filter(Message.status == "pending_approval").order_by(Message.created_at).all()
        handoffs = svc.q(ctx, Client).filter(Client.handoff.is_(True)).all()
        recent = svc.q(ctx, Message).filter(Message.status != "pending_approval") \
            .order_by(Message.created_at.desc()).limit(20).all()
        clients = {c.id: c for c in svc.q(ctx, Client)}
        last_in = {}
        for m in svc.q(ctx, Message).filter(Message.direction == "in").order_by(Message.created_at):
            last_in[m.client_id] = m
        return render(request, ctx, "inbox.html", pending=pending, handoffs=handoffs, recent=recent,
                      clients=clients, last_in=last_in, provider=svc.ghl_configured(ctx))

    @router.post("/messages/{mid}/approve")
    def message_approve(mid: str, ctx: Context = Depends(get_context), body: str = Form("")):
        require(ctx, "specialist")
        m = _404(svc.get(ctx, Message, mid))
        return guarded(ctx, "/inbox", lambda: svc.approve_message(ctx, m, body or None), "Message approved")

    @router.post("/messages/{mid}/discard")
    def message_discard(mid: str, ctx: Context = Depends(get_context)):
        require(ctx, "specialist")
        m = _404(svc.get(ctx, Message, mid))
        return guarded(ctx, "/inbox", lambda: svc.discard_message(ctx, m), "Message discarded")

    @router.post("/clients/{client_id}/messages")
    def message_compose(client_id: str, ctx: Context = Depends(get_context), body: str = Form(""),
                        channel: str = Form("")):
        require(ctx, "specialist")
        c = _404(svc.get(ctx, Client, client_id))

        def go():
            if not body.strip():
                raise svc.Refused("Message is empty.")
            svc.queue_message(ctx, c, body.strip(), channel=channel or None)
        return guarded(ctx, f"/clients/{c.id}?tab=messages", go, "Message queued for approval")

    @router.post("/clients/{client_id}/request-docs")
    def message_docs(client_id: str, ctx: Context = Depends(get_context)):
        require(ctx, "specialist")
        c = _404(svc.get(ctx, Client, client_id))

        def go():
            if svc.request_documents(ctx, c) is None:
                raise svc.Refused("Nothing is missing.")
        return guarded(ctx, f"/clients/{c.id}?tab=messages", go, "Document request queued for approval")

    @router.post("/clients/{client_id}/inbound")
    def message_inbound(client_id: str, ctx: Context = Depends(get_context), body: str = Form(""),
                        channel: str = Form("sms")):
        """Log an inbound message received outside the integration (phone call note, walk-in) or test the bot."""
        require(ctx, "specialist")
        c = _404(svc.get(ctx, Client, client_id))

        def go():
            if not body.strip():
                raise svc.Refused("Message is empty.")
            svc.handle_inbound(ctx, c, body.strip(), channel)
        return guarded(ctx, f"/clients/{c.id}?tab=messages", go, "Inbound message logged; bot reply drafted")

    @router.post("/clients/{client_id}/handoff-done")
    def handoff_done(client_id: str, ctx: Context = Depends(get_context)):
        require(ctx, "specialist")
        c = _404(svc.get(ctx, Client, client_id))

        def go():
            c.handoff = False
            svc.audit(ctx, "bot.handoff_resolved", f"client:{c.id}")
        return guarded(ctx, "/inbox", go, "Hand-off marked as handled")

    # ------------------------------------------------------------------ admin
    @router.get("/admin", response_class=HTMLResponse)
    def admin(request: Request, ctx: Context = Depends(get_context)):
        require(ctx, "admin")
        errors = svc.q(ctx, ErrorAlert).order_by(ErrorAlert.resolved, ErrorAlert.created_at.desc()).limit(50).all()
        log = svc.q(ctx, AuditEntry).order_by(AuditEntry.created_at.desc()).limit(60).all()
        members = svc.q(ctx, Member).all()
        key_ok = True
        try:
            crypto.fernet_from_settings(ctx.settings)
        except crypto.StorageKeyMissing:
            key_ok = False
        return render(request, ctx, "admin.html", errors=errors, log=log, members=members, rules=load_rules(),
                      key_ok=key_ok, provider=svc.ghl_configured(ctx),
                      auto_reply=ctx.settings.get("bot_auto_reply", "off"))

    @router.post("/admin/errors/{eid}/resolve")
    def error_resolve(eid: str, ctx: Context = Depends(get_context)):
        require(ctx, "admin")
        e = _404(svc.get(ctx, ErrorAlert, eid))

        def go():
            e.resolved = True
            svc.audit(ctx, "error.resolve", f"error:{e.id}")
        return guarded(ctx, "/admin", go, "Alert resolved")

    @router.post("/admin/members")
    def member_set(ctx: Context = Depends(get_context), user_id: str = Form(...), email: str = Form(""),
                   role: str = Form(...)):
        require(ctx, "admin")

        def go():
            if role not in RANK:
                raise svc.Refused("Unknown role.")
            m = svc.q(ctx, Member).filter(Member.user_id == user_id.strip()).one_or_none()
            if m is None:
                m = Member(workspace_id=ctx.workspace_id, user_id=user_id.strip())
                ctx.db.add(m)
            m.email, m.role = email.strip(), role
            svc.audit(ctx, "member.role", f"user:{user_id.strip()}", role)
        return guarded(ctx, "/admin", go, "Role saved")

    @router.post("/admin/run-checks")
    def run_checks(ctx: Context = Depends(get_context)):
        require(ctx, "admin")
        return guarded(ctx, "/admin", lambda: svc.check_deadlines(ctx), "Deadline checks run")

    # ------------------------------------------------------------------ JSON API
    def client_json(c: Client) -> dict:
        return {"id": c.id, "full_name": c.full_name, "stage": c.stage, "preferred_channel": c.preferred_channel,
                "handoff": c.handoff, "opted_out": c.opted_out, "created_at": c.created_at.isoformat()}

    def flag_json(f: Flag) -> dict:
        return {"id": f.id, "client_id": f.client_id, "rule_id": f.rule_id, "category": f.category,
                "title": f.title, "explanation": f.explanation, "evidence": f.evidence, "status": f.status}

    def complaint_json(c: Complaint) -> dict:
        return {"id": c.id, "client_id": c.client_id, "company": c.company, "status": c.status,
                "cfpb_complaint_id": c.cfpb_complaint_id,
                "submitted_on": c.submitted_on.isoformat() if c.submitted_on else None,
                "response_due": c.response_due.isoformat() if c.response_due else None,
                "final_response_due": c.final_response_due.isoformat() if c.final_response_due else None}

    @router.get("/api/clients")
    def api_clients(ctx: Context = Depends(get_context)):
        return [client_json(c) for c in svc.q(ctx, Client).order_by(Client.created_at)]

    @router.get("/api/clients/{client_id}")
    def api_client(client_id: str, ctx: Context = Depends(get_context)):
        return client_json(_404(svc.get(ctx, Client, client_id)))

    @router.get("/api/clients/{client_id}/flags")
    def api_flags(client_id: str, ctx: Context = Depends(get_context)):
        c = _404(svc.get(ctx, Client, client_id))
        return [flag_json(f) for f in svc.q(ctx, Flag).filter(Flag.client_id == c.id)]

    @router.get("/api/complaints")
    def api_complaints(ctx: Context = Depends(get_context)):
        return [complaint_json(c) for c in svc.q(ctx, Complaint).order_by(Complaint.created_at)]

    @router.post("/api/complaints/{cid}/submission")
    async def api_submission(cid: str, request: Request, ctx: Context = Depends(get_context)):
        require(ctx, "specialist")
        comp = _404(svc.get(ctx, Complaint, cid))
        body = await request.json()
        try:
            svc.record_submission(ctx, comp, str(body.get("cfpb_complaint_id", "")),
                                  date.fromisoformat(body.get("submitted_on") or svc.today(ctx).isoformat()))
            ctx.db.commit()
        except (svc.Refused, ValueError) as exc:
            ctx.db.rollback()
            return JSONResponse({"error": str(exc)}, status_code=400)
        return complaint_json(comp)

    @router.get("/api/rules")
    def api_rules(ctx: Context = Depends(get_context)):
        return [{"id": r.id, "category": r.category, "title": r.title, "enabled": r.enabled} for r in load_rules()]

    return router


def create_public_router() -> APIRouter:
    """Mounted at /hooks/creditdesk/{workspace_id}. GoHighLevel inbound-message webhook."""
    router = APIRouter()

    @router.post("/ghl/inbound")
    async def ghl_inbound(request: Request, ctx: Context = Depends(get_hook_context)):
        expected = ctx.settings.get("webhook_token", "")
        if not expected:
            raise HTTPException(503, "Webhook not configured")
        given = request.headers.get("x-creditdesk-token") or request.query_params.get("token", "")
        if not hmac.compare_digest(given.encode(), expected.encode()):
            raise HTTPException(401, "Bad token")
        try:
            payload = await request.json()
        except json.JSONDecodeError:
            raise HTTPException(400, "Invalid JSON")
        contact_id = str(payload.get("contactId") or "")
        body = str(payload.get("body") or payload.get("message") or "")
        channel = "email" if str(payload.get("messageType", "")).lower() == "email" else "sms"
        c = svc.q(ctx, Client).filter(Client.ghl_contact_id == contact_id).one_or_none() if contact_id else None
        if c is None or not body:
            svc.record_error(ctx, "webhook", "Inbound message for an unknown contact was ignored.", "warn")
            ctx.db.commit()
            return {"ok": True, "matched": False}
        svc.handle_inbound(ctx, c, body, channel)
        ctx.db.commit()
        return {"ok": True, "matched": True}

    return router
