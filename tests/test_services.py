import io
import zipfile
from datetime import date, timedelta

import pytest
from pypdf import PdfReader

from creditdesk import crypto, services as svc
from creditdesk.models import AuditEntry, Document, ErrorAlert, Flag, ReportItem

from helpers import confirmed_flag, flag, ingest


def approved(ctx, c, rule_id):
    f = confirmed_flag(ctx, c, rule_id)
    n = svc.draft_narrative(ctx, f)
    svc.approve_narrative(ctx, n, ack_similarity=True)
    return f, n


def test_documents_encrypted_at_rest(make_ctx):
    ctx = make_ctx()
    c, rep = ingest(ctx)
    doc = svc.get(ctx, Document, rep.document_id)
    assert not doc.content.startswith(b"%PDF") and b"Quillfeather" not in doc.content
    assert svc.read_document(ctx, doc).startswith(b"%PDF")
    other = make_ctx(settings={"storage_key": crypto.new_key()})
    with pytest.raises(crypto.StorageKeyMissing):
        crypto.decrypt(other.settings, doc.content)


def test_upload_refused_without_key(make_ctx):
    ctx = make_ctx(settings={})
    c = svc.create_client(ctx, "Test Person")
    with pytest.raises(crypto.StorageKeyMissing):
        svc.store_document(ctx, c, "id_proof", "id.pdf", b"%PDF-1.4 x")
    with pytest.raises(crypto.StorageKeyMissing):
        crypto.fernet_from_settings({"storage_key": "not-a-key"})


def test_ingest_creates_flags_summary_stage_and_audit(make_ctx):
    ctx = make_ctx()
    c, rep = ingest(ctx)
    flags = svc.q(ctx, Flag).filter(Flag.report_id == rep.id).all()
    assert {f.rule_id for f in flags} == {"closed_balance_over_limit", "cross_bureau_status_conflict",
                                          "obsolete_negative", "duplicate_tradeline", "unrecognized_inquiry",
                                          "personal_info_disputed"}
    assert all(f.status == "open" for f in flags)
    assert rep.summary_source == "rule-based" and "6 possible issue" in rep.summary
    assert c.stage == "report_review"
    actions = {a.action for a in svc.q(ctx, AuditEntry)}
    assert {"client.create", "document.upload", "report.ingest", "client.stage"} <= actions
    assert "creditdesk.report.ingest" in ctx.extra["audit_calls"]


def test_client_answer_change_reruns_rules_but_keeps_staff_decisions(make_ctx):
    ctx = make_ctx()
    c, rep = ingest(ctx)
    inq = flag(ctx, c, "unrecognized_inquiry")
    item = svc.get(ctx, ReportItem, inq.item_id)
    svc.set_answer(ctx, item, "recognized")
    assert flag(ctx, c, "unrecognized_inquiry") is None  # open flag withdrawn
    svc.set_answer(ctx, item, "not_mine")
    f = flag(ctx, c, "unrecognized_inquiry")
    svc.review_flag(ctx, f, "confirmed", "Client confirmed by phone.", "Not my application.")
    svc.refresh_flags(ctx, rep)
    assert flag(ctx, c, "unrecognized_inquiry").status == "confirmed"


def test_unparseable_upload_raises_admin_alert(make_ctx):
    ctx = make_ctx()
    c = svc.create_client(ctx, "Scan Only")
    svc.ingest_report(ctx, c, "scan.pdf", b"%PDF-1.4 broken")
    assert svc.q(ctx, ErrorAlert).filter(ErrorAlert.source == "parser").count() == 1


def test_complaint_requires_approved_narratives(make_ctx):
    ctx = make_ctx()
    c, _ = ingest(ctx)
    f = confirmed_flag(ctx, c, "closed_balance_over_limit")
    with pytest.raises(svc.Refused):
        svc.create_complaint(ctx, c, "Northwind Bank Card", [f.id])
    svc.draft_narrative(ctx, f)
    with pytest.raises(svc.Refused):
        svc.create_complaint(ctx, c, "Northwind Bank Card", [f.id])


def test_package_contents_and_manual_submission_flow(make_ctx):
    ctx = make_ctx()
    c, _ = ingest(ctx)
    f, n = approved(ctx, c, "closed_balance_over_limit")
    comp = svc.create_complaint(ctx, c, "Northwind Bank Card", [f.id])
    with pytest.raises(svc.Refused):  # must build the package first
        svc.record_submission(ctx, comp, "X1", date(2026, 12, 1))
    data = svc.build_package(ctx, comp)
    z = zipfile.ZipFile(io.BytesIO(data))
    names = set(z.namelist())
    assert {"narrative.pdf", "authorization_form.pdf", "supporting_documents.pdf", "evidence_report_pages.pdf",
            "SUBMIT_MANUALLY.txt", "manifest.json"} <= names
    assert '"automated_submission": false' in z.read("manifest.json").decode()
    assert "CAPTCHA" in z.read("SUBMIT_MANUALLY.txt").decode()
    text = "".join(p.extract_text() for p in PdfReader(io.BytesIO(z.read("narrative.pdf"))).pages)
    assert "Northwind Bank Card" in text
    ev = PdfReader(io.BytesIO(z.read("evidence_report_pages.pdf")))
    assert len(ev.pages) == len({e["page"] for e in f.evidence})
    assert comp.status == "package_ready" and c.stage == "complaint_prepared"

    with pytest.raises(svc.Refused):
        svc.record_submission(ctx, comp, "  ", date(2026, 12, 1))
    svc.record_submission(ctx, comp, "261201-0000001", date(2026, 12, 1))
    assert comp.response_due == date(2026, 12, 16) and comp.final_response_due == date(2027, 1, 30)
    assert c.stage == "complaint_submitted"
    svc.record_response(ctx, comp, "Company corrected the balance.", date(2026, 12, 10))
    ci = svc.complaint_items(ctx, comp)[0]
    svc.set_outcome(ctx, ci, "corrected")
    svc.close_complaint(ctx, comp)
    assert comp.status == "closed" and c.stage == "closed"


def test_editing_after_approval_blocks_package(make_ctx):
    ctx = make_ctx()
    c, _ = ingest(ctx)
    f, n = approved(ctx, c, "closed_balance_over_limit")
    comp = svc.create_complaint(ctx, c, "Northwind Bank Card", [f.id])
    svc.edit_narrative(ctx, n, n.text + " Extra sentence.")
    with pytest.raises(svc.Refused):
        svc.build_package(ctx, comp)


def test_overdue_alert_raised_once(make_ctx):
    ctx = make_ctx()
    c, _ = ingest(ctx)
    f, _ = approved(ctx, c, "closed_balance_over_limit")
    comp = svc.create_complaint(ctx, c, "Northwind Bank Card", [f.id])
    svc.build_package(ctx, comp)
    svc.record_submission(ctx, comp, "A-1", ctx.extra["today"] - timedelta(days=10))
    assert svc.check_deadlines(ctx) == 0
    ctx.extra["today"] = ctx.extra["today"] + timedelta(days=6)
    assert svc.check_deadlines(ctx) == 1
    assert svc.check_deadlines(ctx) == 0
    assert svc.dashboard_stats(ctx)["overdue"] == 1


def test_seed_demo_without_key_stores_nothing_unencrypted(make_ctx):
    from creditdesk.seed import seed_demo

    ctx = make_ctx(settings={})
    seed_demo(ctx)
    assert svc.q(ctx, Document).count() == 0
    assert svc.q(ctx, Flag).count() == 14
