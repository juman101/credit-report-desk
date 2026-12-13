"""Seed a workspace with the three fictional clients and their synthetic reports."""
from __future__ import annotations

from datetime import timedelta

from . import crypto, services as svc
from .context import Context
from .models import Client, Flag
from .package import _pdf
from .samples import SAMPLES, client_answers, render_report_pdf


def seed_demo(ctx: Context) -> None:
    if svc.q(ctx, Client).count():
        return
    try:
        crypto.fernet_from_settings(ctx.settings)
        retain = True
    except crypto.StorageKeyMissing:
        retain = False  # parsed data only; nothing stored unencrypted

    clients = {}
    for s in SAMPLES:
        c = svc.create_client(ctx, s["name"], s["email"], s["phone"], "email" if s["key"] != "client2" else "sms")
        rep = svc.ingest_report(ctx, c, f"{s['report_id']}.pdf", render_report_pdf(s), client_answers(s), retain)
        clients[s["key"]] = (c, rep, s)
    if not retain:
        svc.record_error(ctx, "storage", "Demo seeded without a storage_key: report PDFs were not retained.", "warn")

    def confirm_all(key, note):
        c, rep, s = clients[key]
        flags = svc.q(ctx, Flag).filter(Flag.report_id == rep.id).all()
        for f in flags:
            stmt = s["statements"].get(f.rule_id, "")
            if not stmt:
                for group in ("personal", "inquiries"):
                    for x in s[group]:
                        if f.rule_id in x.get("plant", []):
                            stmt = x.get("statement", "")
            svc.review_flag(ctx, f, "confirmed", note, stmt)
        return flags

    if retain:
        c1 = clients["client1"][0]
        svc.store_document(ctx, c1, "id_proof", "id-card-sample.pdf",
                           _pdf("SAMPLE ID - FICTIONAL", ["Placeholder identity document for the demo."]))
        svc.store_document(ctx, c1, "address_proof", "utility-bill-sample.pdf",
                           _pdf("SAMPLE UTILITY BILL - FICTIONAL", ["Placeholder proof of address for the demo."]))
        svc.store_document(ctx, c1, "authorization", "signed-authorization-sample.pdf",
                           _pdf("SIGNED AUTHORIZATION - FICTIONAL", ["Placeholder signed form for the demo."]))
        svc.store_document(ctx, clients["client2"][0], "id_proof", "id-card-sample.pdf",
                           _pdf("SAMPLE ID - FICTIONAL", ["Placeholder identity document for the demo."]))

    # client 1: confirmed, narratives approved, one complaint submitted 20 days ago (overdue demo)
    flags1 = confirm_all("client1", "Reviewed report with client by phone; client provided supporting letters.")
    narrs = []
    for f in flags1:
        n = svc.draft_narrative(ctx, f)
        svc.approve_narrative(ctx, n, ack_similarity=True)
        narrs.append(n)
    c1 = clients["client1"][0]
    by_rule = {f.rule_id: f.id for f in flags1}
    comp = svc.create_complaint(ctx, c1, "Northwind Bank Card", [by_rule["closed_balance_over_limit"]])
    if retain:
        svc.build_package(ctx, comp)
        sub = svc.today(ctx) - timedelta(days=20)
        svc.record_submission(ctx, comp, sub.strftime("%y%m%d") + "-0004417 (demo)", sub)
    svc.create_complaint(ctx, c1, "Copperleaf Retail Card", [by_rule["duplicate_tradeline"]])

    # client 2: confirmed, narratives drafted and waiting for staff review. The inquiry statement was
    # written like client 1's, so its draft shows the template-similarity warning.
    flags2 = confirm_all("client2", "Client sent payoff letter and loan sale notice; copies on file.")
    for f in flags2:
        svc.draft_narrative(ctx, f)

    # client 3: fresh report, flags open for review
    c2, c3 = clients["client2"][0], clients["client3"][0]
    svc.handle_inbound(ctx, c2, "Hi, how long does this usually take?", "sms")
    svc.handle_inbound(ctx, c3, "Can I get a refund of the fee I paid?", "email")
    svc.request_documents(ctx, c3)
    svc.check_deadlines(ctx)
    ctx.db.commit()
