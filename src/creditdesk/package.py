"""Complaint package for MANUAL submission by staff on the CFPB portal.

The ZIP contains: narrative PDF (approved narratives only), client authorization form PDF,
supporting-documents checklist PDF, the cited report pages (when the encrypted original is
available), a manifest and step-by-step manual submission instructions.
"""
from __future__ import annotations

import io
import json
import zipfile
from datetime import date
from textwrap import wrap

from pypdf import PdfReader, PdfWriter
from reportlab.lib.pagesizes import LETTER
from reportlab.pdfgen import canvas


def _pdf(title: str, paragraphs: list[str]) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=LETTER)
    c.setTitle(title)
    w, h = LETTER
    y = h - 60

    def newpage():
        nonlocal y
        c.showPage()
        y = h - 60

    c.setFont("Helvetica-Bold", 13)
    c.drawString(50, y, title)
    y -= 26
    for para in paragraphs:
        bold = para.startswith("## ")
        text = para[3:] if bold else para
        c.setFont("Helvetica-Bold" if bold else "Helvetica", 10.5 if bold else 10)
        for ln in wrap(text, 95) or [""]:
            if y < 60:
                newpage()
                c.setFont("Helvetica-Bold" if bold else "Helvetica", 10.5 if bold else 10)
            c.drawString(50, y, ln)
            y -= 14
        y -= 8
    c.save()
    return buf.getvalue()


def narrative_pdf(client_name: str, company: str, items: list[dict]) -> bytes:
    paras = [f"Consumer: {client_name}", f"Company: {company}",
             "Each section below was drafted from the consumer's report and their own statement, reviewed and "
             "approved by staff and by the consumer. Copy each section into the portal's description field."]
    for n, it in enumerate(items, 1):
        paras.append(f"## Issue {n}: {it['title']}")
        paras.append(it["narrative"])
        paras.append(f"Evidence: " + "; ".join(f"page {e['page']}: {e['text']}" for e in it["evidence"]))
    return _pdf("Complaint narrative", paras)


def authorization_pdf(client_name: str, org_name: str) -> bytes:
    return _pdf("Client authorization", [
        f"I, {client_name}, authorize {org_name} and its staff to help me prepare a complaint to the Consumer "
        "Financial Protection Bureau (CFPB) about the credit report items listed in the attached narrative, and "
        "to submit it on my behalf as my authorized representative.",
        "I confirm that I reviewed the complaint text, that it is true and accurate to the best of my knowledge, "
        "and that it describes my own experience.",
        "I understand that no one can guarantee that accurate information will be removed from my credit report, "
        "and that I may withdraw this authorization at any time in writing.",
        "",
        "Client signature: ________________________________    Date: ______________",
        "",
        "Staff member: ____________________________________    Date: ______________",
    ])


def checklist_pdf(client_name: str, docs: list[dict], missing: list[str]) -> bytes:
    paras = [f"Consumer: {client_name}", "## Documents on file (attach on the portal where relevant)"]
    paras += [f"[x] {d['kind']}: {d['filename']}" for d in docs] or ["(none)"]
    paras.append("## Still missing")
    paras += [f"[ ] {m}" for m in missing] or ["(nothing missing)"]
    paras.append("## Always attach")
    paras.append("[ ] The cited credit report pages (evidence_report_pages.pdf in this package, if included)")
    paras.append("[ ] Any letters, statements or payoff letters the client provided that support each issue")
    return _pdf("Supporting documents checklist", paras)


INSTRUCTIONS = """MANUAL SUBMISSION STEPS (staff)

This package is NOT submitted automatically. A licensed staff member submits it by hand:

1. Confirm the signed client authorization is on file (authorization_form.pdf, signed).
2. Open the CFPB complaint portal in a normal browser and sign in with the account the
   client authorised for this purpose. Complete any identity or CAPTCHA checks yourself;
   this tool never automates or bypasses them.
3. Choose the product "Credit reporting" and the issue that matches each section.
4. Paste each approved narrative section from narrative.pdf. Do not add claims that are
   not in the approved text.
5. Attach the supporting documents listed in supporting_documents.pdf.
6. Submit, then record the CFPB complaint ID and submission date in creditdesk
   (Complaint page -> "Record submission"). Response deadlines are tracked from that date.
"""


def cited_pages(report_pdf: bytes | None, pages: set[int]) -> bytes | None:
    if not report_pdf or not pages:
        return None
    reader = PdfReader(io.BytesIO(report_pdf))
    writer = PdfWriter()
    for p in sorted(pages):
        if 1 <= p <= len(reader.pages):
            writer.add_page(reader.pages[p - 1])
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def build_zip(*, client_name: str, company: str, org_name: str, items: list[dict], docs: list[dict],
              missing: list[str], report_pdf: bytes | None, complaint_ref: str) -> bytes:
    pages = {e["page"] for it in items for e in it["evidence"]}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("narrative.pdf", narrative_pdf(client_name, company, items))
        z.writestr("authorization_form.pdf", authorization_pdf(client_name, org_name))
        z.writestr("supporting_documents.pdf", checklist_pdf(client_name, docs, missing))
        ev = cited_pages(report_pdf, pages)
        if ev:
            z.writestr("evidence_report_pages.pdf", ev)
        z.writestr("SUBMIT_MANUALLY.txt", INSTRUCTIONS)
        z.writestr("manifest.json", json.dumps({
            "complaint_ref": complaint_ref, "company": company, "built_on": date.today().isoformat(),
            "items": [{"title": it["title"], "rule_id": it["rule_id"], "narrative_id": it["narrative_id"],
                       "approved_by": it["approved_by"]} for it in items],
            "automated_submission": False,
        }, indent=2))
    return buf.getvalue()
