"""Synthetic, clearly fictional credit reports with planted issues and an answer key.

Nothing here describes a real person, creditor or bureau file. Bureau names are used only as
labels because every US consumer report is organised by them; creditor names are invented.

Each tradeline/record may carry:
  plant: list of rule ids that SHOULD fire on that item (the answer key)
  decoy: True for accurate negative items that must NEVER be flagged
"""
from __future__ import annotations

import io
import json
from datetime import date
from pathlib import Path
from typing import Any

from reportlab.lib.pagesizes import LETTER
from reportlab.pdfgen import canvas

REPORT_DATE = "2026-11-30"
BUREAUS_ALL = ["Equifax", "Experian", "TransUnion"]


def _tl(creditor, last4, bureau, acct_type, opened, status, balance, limit=None,
        original=None, dofd=None, last_reported="2026-11-01", plant=None, decoy=False):
    return {
        "creditor": creditor, "last4": last4, "bureau": bureau, "account_type": acct_type,
        "date_opened": opened, "status": status, "balance": balance, "credit_limit": limit,
        "original_creditor": original, "dofd": dofd, "last_reported": last_reported,
        "plant": plant or [], "decoy": decoy,
    }


SAMPLES: list[dict[str, Any]] = [
    {
        "key": "client1",
        "name": "Avery Quillfeather",
        "email": "avery.quillfeather@example.test",
        "phone": "+15550100101",
        "report_id": "SYN-2026-0001",
        "personal": [
            {"type": "Name", "value": "Avery Quillfeather", "bureaus": BUREAUS_ALL, "answer": "recognized"},
            {"type": "Address", "value": "14 Lantern Way, Brookfield, ZZ 00011", "bureaus": BUREAUS_ALL, "answer": "recognized"},
            {"type": "Address", "value": "88 Unknown Road, Nowhere, ZZ 00099", "bureaus": ["TransUnion"],
             "answer": "not_mine", "plant": ["personal_info_disputed"],
             "statement": "I have never lived at 88 Unknown Road and have never received mail there."},
            {"type": "Employer", "value": "Sample Logistics Co", "bureaus": ["Equifax"], "answer": "recognized"},
        ],
        "tradelines": [
            _tl("Northwind Bank Card", "4821", "Equifax", "Revolving", "2018-05-02", "Closed", 1340, 1000,
                plant=["closed_balance_over_limit"]),
            _tl("Northwind Bank Card", "4821", "Experian", "Revolving", "2018-05-02", "Closed", 0, 1000),
            _tl("Bluepine Auto Finance", "7710", "Equifax", "Installment", "2019-09-14", "Paid/Closed", 0, None),
            _tl("Bluepine Auto Finance", "7710", "TransUnion", "Installment", "2019-09-14", "Collection", 2210, None,
                dofd="2024-02-01", plant=["cross_bureau_status_conflict"]),
            _tl("Harbor Medical Collections", "3302", "Experian", "Collection", "2017-04-20", "Collection", 410, None,
                original="Fictional General Clinic", dofd="2017-01-15", plant=["obsolete_negative"]),
            _tl("Copperleaf Retail Card", "5590", "TransUnion", "Revolving", "2021-02-10", "Open - 30 days late", 640, 1500,
                dofd="2025-08-01", decoy=True),
            _tl("Copperleaf Retail Card", "5590", "TransUnion", "Revolving", "2021-02-10", "Open - 30 days late", 640, 1500,
                dofd="2025-08-01", plant=["duplicate_tradeline"]),
        ],
        "public_records": [],
        "inquiries": [
            {"creditor": "Sunline Mortgage", "date": "2026-02-11", "bureau": "Experian", "type": "Hard",
             "answer": "not_mine", "plant": ["unrecognized_inquiry"],
             "statement": "I did not apply for a mortgage with Sunline Mortgage and did not authorise anyone to pull my credit."},
            {"creditor": "Copperleaf Retail Card", "date": "2025-01-05", "bureau": "TransUnion", "type": "Hard",
             "answer": "recognized", "decoy": True},
        ],
        "statements": {
            "closed_balance_over_limit": "I closed this card in 2023 and paid it down; the balance shown is higher than my limit ever was.",
            "cross_bureau_status_conflict": "I paid this auto loan in full in 2023 and have the payoff letter from the lender.",
            "obsolete_negative": "This medical bill is from early 2017, more than seven years ago.",
            "duplicate_tradeline": "I only have one Copperleaf card, but it is listed twice.",
        },
    },
    {
        "key": "client2",
        "name": "Corin Maplestone",
        "email": "corin.maplestone@example.test",
        "phone": "+15550100202",
        "report_id": "SYN-2026-0002",
        "personal": [
            {"type": "Name", "value": "Corin Maplestone", "bureaus": BUREAUS_ALL, "answer": "recognized"},
            {"type": "Address", "value": "301 Quarry Street, Eastvale, ZZ 00022", "bureaus": BUREAUS_ALL, "answer": "recognized"},
        ],
        "tradelines": [
            _tl("Redwater Card Services", "9012", "Equifax", "Revolving", "2016-07-01", "Charged Off", 2150, 2000,
                dofd="2022-03-10", decoy=True),
            _tl("Granite Personal Loans", "6634", "Experian", "Installment", "2020-01-15", "Transferred/Sold", 3200, None,
                dofd="2023-06-01", plant=["double_balance_after_transfer"]),
            _tl("Lakeside Recovery Agency", "8821", "Experian", "Collection", "2023-12-01", "Collection", 3200, None,
                original="Granite Personal Loans", dofd="2023-06-01", decoy=True),
            _tl("Orchard Telecom", "1177", "TransUnion", "Collection", "2022-05-05", "Collection", 290, None,
                dofd=None, plant=["missing_required_dates"]),
            _tl("Summit Student Lending", "4400", "Equifax", "Installment", "2012-08-20", "Paid", 1875, None,
                plant=["paid_status_with_balance"]),
            _tl("Summit Student Lending", "4400", "TransUnion", "Installment", "2012-08-20", "Paid", 0, None),
        ],
        "public_records": [
            {"type": "Bankruptcy Chapter 7", "court": "Fictional County Court", "reference": "BK-18-00412",
             "bureau": "Equifax", "date_filed": "2018-04-02", "status": "Discharged", "amount": 18400, "decoy": True},
        ],
        "inquiries": [
            {"creditor": "Redwater Card Services", "date": "2025-06-03", "bureau": "Equifax", "type": "Hard",
             "answer": "recognized", "decoy": True},
            {"creditor": "Quickfin Lending", "date": "2026-07-19", "bureau": "TransUnion", "type": "Hard",
             "answer": "not_mine", "plant": ["unrecognized_inquiry"],
             "statement": "I did not apply for a loan with Quickfin Lending and did not authorise anyone to pull my credit."},
        ],
        "statements": {
            "double_balance_after_transfer": "Granite told me the loan was sold to Lakeside; I am being shown as owing it twice.",
            "missing_required_dates": "I want to know when this telecom debt actually went delinquent.",
            "paid_status_with_balance": "My student loan was paid off and I have a zero-balance letter.",
        },
    },
    {
        "key": "client3",
        "name": "Dessa Ironvale",
        "email": "dessa.ironvale@example.test",
        "phone": "+15550100303",
        "report_id": "SYN-2026-0003",
        "personal": [
            {"type": "Name", "value": "Dessa Ironvale", "bureaus": BUREAUS_ALL, "answer": "recognized"},
            {"type": "Also Known As", "value": "D. Ironvale", "bureaus": ["Experian"], "answer": "recognized"},
            {"type": "Address", "value": "7 Saltmarsh Court, Westhaven, ZZ 00033", "bureaus": BUREAUS_ALL, "answer": "recognized"},
        ],
        "tradelines": [
            _tl("Fernbrook Credit Union", "2048", "Equifax", "Revolving", "2015-03-03", "Open - Current", 300, 2500),
            _tl("Fernbrook Credit Union", "2048", "Experian", "Revolving", "2015-03-03", "Open - Current", 300, 2500),
            _tl("Cobalt Auto Credit", "5521", "Equifax", "Installment", "2017-06-10", "Repossession", 4100, None,
                dofd="2019-11-01", decoy=True),
            _tl("Cobalt Auto Credit", "5521", "TransUnion", "Installment", "2017-06-10", "Repossession", 4100, None,
                dofd="2019-11-01", decoy=True),
            _tl("Pinecrest Collections", "7788", "Experian", "Collection", "2019-03-01", "Collection", 560, None,
                original="Fictional Dental Group", dofd="2018-12-01", plant=["obsolete_negative"]),
            _tl("Vista Card Company", "3390", "Equifax", "Revolving", None, "Closed", 0, 800,
                plant=["missing_required_dates"]),
        ],
        "public_records": [
            {"type": "Civil Judgment", "court": "Fictional District Court", "reference": "CV-16-02291",
             "bureau": "TransUnion", "date_filed": "2016-09-20", "status": "Satisfied", "amount": 2400,
             "plant": ["obsolete_public_record"]},
            {"type": "Bankruptcy Chapter 13", "court": "Fictional County Court", "reference": "BK-14-00977",
             "bureau": "Experian", "date_filed": "2014-03-15", "status": "Discharged", "amount": 9100,
             "plant": ["obsolete_public_record"]},
        ],
        "inquiries": [
            {"creditor": "Fernbrook Credit Union", "date": "2026-04-22", "bureau": "Equifax", "type": "Hard",
             "answer": "recognized", "decoy": True},
        ],
        "statements": {
            "obsolete_negative": "The dental bill is from 2018. I was told it would come off after seven years.",
            "missing_required_dates": "The Vista card shows no open date at all.",
            "obsolete_public_record": "These court records are from 2014 and 2016.",
        },
    },
]


# --------------------------------------------------------------------------- rendering

def _money(v) -> str:
    return "Not reported" if v is None else f"${v:,.0f}"


def _val(v) -> str:
    return "Not reported" if v in (None, "") else str(v)


def report_lines(sample: dict) -> list[str]:
    """Logical lines of the report; blank string separates blocks."""
    lines = [
        "PERSONAL INFORMATION",
    ]
    for p in sample["personal"]:
        lines.append(f"{p['type']}: {p['value']} [{', '.join(p['bureaus'])}]")
    lines += ["Year of Birth: 19XX (masked)", "SSN: XXX-XX-0000 (masked)", "", "ACCOUNTS", ""]
    for t in sample["tradelines"]:
        lines += [
            "ACCOUNT",
            f"Creditor: {t['creditor']}",
            f"Account Number: XXXX-XXXX-{t['last4']}",
            f"Bureau: {t['bureau']}",
            f"Account Type: {t['account_type']}",
            f"Date Opened: {_val(t['date_opened'])}",
            f"Status: {t['status']}",
            f"Balance: {_money(t['balance'])}",
            f"Credit Limit: {_money(t['credit_limit'])}",
            f"Original Creditor: {_val(t['original_creditor'])}",
            f"Date of First Delinquency: {_val(t['dofd'])}",
            f"Last Reported: {_val(t['last_reported'])}",
            "",
        ]
    lines += ["PUBLIC RECORDS", ""]
    if not sample["public_records"]:
        lines += ["None reported", ""]
    for r in sample["public_records"]:
        lines += [
            "PUBLIC RECORD",
            f"Type: {r['type']}",
            f"Court: {r['court']}",
            f"Reference: {r['reference']}",
            f"Bureau: {r['bureau']}",
            f"Date Filed: {r['date_filed']}",
            f"Status: {r['status']}",
            f"Amount: {_money(r['amount'])}",
            "",
        ]
    lines += ["INQUIRIES", ""]
    for q in sample["inquiries"]:
        lines.append(f"INQUIRY | {q['creditor']} | {q['date']} | {q['bureau']} | {q['type']}")
    lines += ["", "END OF REPORT"]
    return lines


def render_report_pdf(sample: dict) -> bytes:
    """Render a sample as a text-layer PDF (pypdf can extract it line by line)."""
    lines = report_lines(sample)
    # split into blocks so a block never straddles two pages
    blocks: list[list[str]] = []
    cur: list[str] = []
    for ln in lines:
        cur.append(ln)
        if ln == "":
            blocks.append(cur)
            cur = []
    if cur:
        blocks.append(cur)
    per_page = 44
    pages: list[list[str]] = [[]]
    for b in blocks:
        if len(pages[-1]) + len(b) > per_page and pages[-1]:
            pages.append([])
        pages[-1].extend(b)

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=LETTER)
    c.setTitle(f"Synthetic consumer report {sample['report_id']}")
    c.setAuthor("creditdesk synthetic data generator")
    w, h = LETTER
    for i, page in enumerate(pages, 1):
        c.setFont("Helvetica-Bold", 12)
        c.drawString(50, h - 45, "SYNTHETIC CONSUMER CREDIT REPORT - FICTIONAL DATA FOR TESTING ONLY")
        c.setFont("Helvetica", 9)
        c.drawString(50, h - 60, f"Report ID: {sample['report_id']}")
        c.drawString(250, h - 60, f"Report Date: {REPORT_DATE}")
        c.drawString(420, h - 60, f"Consumer: {sample['name']}")
        c.drawString(50, h - 72, f"Page {i} of {len(pages)}")
        y = h - 95
        for ln in page:
            if ln in ("PERSONAL INFORMATION", "ACCOUNTS", "PUBLIC RECORDS", "INQUIRIES"):
                c.setFont("Helvetica-Bold", 10)
            else:
                c.setFont("Helvetica", 9)
            if ln:
                c.drawString(50, y, ln)
            y -= 14
        c.showPage()
    c.save()
    return buf.getvalue()


# --------------------------------------------------------------------------- answer key

def item_signature(kind: str, bureau: str, label: str, last4: str, nth: int) -> str:
    return f"{kind}|{bureau}|{label}|{last4}|{nth}"


def answer_key() -> dict:
    """Expected flags (rule_id + item signature) and accurate-negative decoys, per client."""
    out: dict[str, Any] = {"report_date": REPORT_DATE, "clients": {}}
    for s in SAMPLES:
        expected, decoys = [], []
        seen: dict[str, int] = {}

        def sig(kind, bureau, label, last4):
            base = f"{kind}|{bureau}|{label}|{last4}"
            seen[base] = seen.get(base, 0) + 1
            return item_signature(kind, bureau, label, last4, seen[base])

        for p in s["personal"]:
            sg = sig("personal_info", ", ".join(p["bureaus"]), f"{p['type']}: {p['value']}", "")
            for r in p.get("plant", []):
                expected.append({"rule_id": r, "item": sg})
        for t in s["tradelines"]:
            sg = sig("tradeline", t["bureau"], t["creditor"], t["last4"])
            for r in t["plant"]:
                expected.append({"rule_id": r, "item": sg})
            if t["decoy"]:
                decoys.append(sg)
        for r in s["public_records"]:
            sg = sig("public_record", r["bureau"], r["type"], r["reference"])
            for rid in r.get("plant", []):
                expected.append({"rule_id": rid, "item": sg})
            if r.get("decoy"):
                decoys.append(sg)
        for q in s["inquiries"]:
            sg = sig("inquiry", q["bureau"], q["creditor"], q["date"])
            for rid in q.get("plant", []):
                expected.append({"rule_id": rid, "item": sg})
            if q.get("decoy"):
                decoys.append(sg)
        out["clients"][s["key"]] = {"name": s["name"], "report_id": s["report_id"],
                                    "expected_flags": expected, "accurate_negative_decoys": decoys}
    return out


def client_answers(sample: dict) -> dict[str, str]:
    """Client questionnaire answers keyed by item label (inquiries + personal info)."""
    ans = {}
    for p in sample["personal"]:
        ans[f"personal_info|{p['type']}: {p['value']}"] = p.get("answer", "")
    for q in sample["inquiries"]:
        ans[f"inquiry|{q['creditor']}|{q['date']}|{q['bureau']}"] = q.get("answer", "")
    return ans


def write_samples(out_dir: str | Path) -> list[Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    paths = []
    for s in SAMPLES:
        p = out / f"{s['key']}_{s['report_id']}.pdf"
        p.write_bytes(render_report_pdf(s))
        paths.append(p)
    (out / "answer_key.json").write_text(json.dumps(answer_key(), indent=2))
    (out / "client_answers.json").write_text(
        json.dumps({s["key"]: client_answers(s) for s in SAMPLES}, indent=2))
    return paths


def report_date() -> date:
    return date.fromisoformat(REPORT_DATE)
