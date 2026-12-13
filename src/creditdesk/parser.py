"""Parse the text layer of a consumer credit report PDF into structured items.

Scope (honest): this parser targets one documented line-oriented layout (the layout the bundled
synthetic generator produces, which mirrors the field names used on common consumer disclosures).
Real bureau PDFs differ per bureau and per year; each needs its own adapter. Scanned/image-only
PDFs have no text layer: OCR is out of scope and such files are reported as a parse warning.
"""
from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from pypdf import PdfReader

NOT_REPORTED = {"", "not reported", "n/a", "none", "-", "--"}
SECTION_HEADERS = {"PERSONAL INFORMATION", "ACCOUNTS", "PUBLIC RECORDS", "INQUIRIES"}

TRADELINE_FIELDS = {
    "creditor": "creditor",
    "account number": "account_number",
    "bureau": "bureau",
    "account type": "account_type",
    "date opened": "date_opened",
    "status": "status",
    "balance": "balance",
    "credit limit": "credit_limit",
    "original creditor": "original_creditor",
    "date of first delinquency": "dofd",
    "last reported": "last_reported",
}
RECORD_FIELDS = {
    "type": "type",
    "court": "court",
    "reference": "reference",
    "bureau": "bureau",
    "date filed": "date_filed",
    "status": "status",
    "amount": "amount",
}
MONEY_FIELDS = {"balance", "credit_limit", "amount"}
DATE_FIELDS = {"date_opened", "dofd", "last_reported", "date_filed", "date"}


@dataclass
class ParsedItem:
    kind: str  # tradeline | inquiry | public_record | personal_info
    label: str
    bureau: str
    fields: dict[str, Any]
    page: int
    source_lines: list[str] = field(default_factory=list)

    @property
    def last4(self) -> str:
        if self.kind == "tradeline":
            return (self.fields.get("account_number") or "")[-4:]
        if self.kind == "public_record":
            return self.fields.get("reference") or ""
        if self.kind == "inquiry":
            return self.fields.get("date") or ""
        return ""


@dataclass
class ParsedReport:
    report_id: str = ""
    report_date: date | None = None
    consumer_name: str = ""
    pages: int = 0
    items: list[ParsedItem] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def of_kind(self, kind: str) -> list[ParsedItem]:
        return [i for i in self.items if i.kind == kind]


def _clean(v: str) -> str | None:
    v = v.strip()
    return None if v.lower() in NOT_REPORTED else v


def parse_money(v: str | None) -> float | None:
    if v is None:
        return None
    m = re.sub(r"[^0-9.\-]", "", v)
    try:
        return float(m) if m not in ("", "-", ".") else None
    except ValueError:
        return None


def parse_date(v: str | None) -> str | None:
    """Return ISO date string or None. Accepts YYYY-MM-DD, MM/DD/YYYY, YYYY-MM."""
    if v is None:
        return None
    v = v.strip()
    for pat, fmt in (
        (r"^(\d{4})-(\d{2})-(\d{2})$", "ymd"),
        (r"^(\d{1,2})/(\d{1,2})/(\d{4})$", "mdy"),
        (r"^(\d{4})-(\d{2})$", "ym"),
        (r"^(\d{1,2})/(\d{4})$", "my"),
    ):
        m = re.match(pat, v)
        if not m:
            continue
        g = m.groups()
        try:
            if fmt == "ymd":
                d = date(int(g[0]), int(g[1]), int(g[2]))
            elif fmt == "mdy":
                d = date(int(g[2]), int(g[0]), int(g[1]))
            elif fmt == "ym":
                d = date(int(g[0]), int(g[1]), 1)
            else:
                d = date(int(g[1]), int(g[0]), 1)
        except ValueError:
            return None
        return d.isoformat()
    return None


def extract_pages(pdf_bytes: bytes) -> list[str]:
    reader = PdfReader(io.BytesIO(pdf_bytes))
    return [(p.extract_text() or "") for p in reader.pages]


def parse_pdf(pdf_bytes: bytes) -> ParsedReport:
    try:
        pages = extract_pages(pdf_bytes)
    except Exception as exc:  # corrupt / encrypted PDFs
        rep = ParsedReport()
        rep.warnings.append(f"Could not read PDF: {exc.__class__.__name__}")
        return rep
    return parse_text_pages(pages)


def parse_text_pages(pages: list[str]) -> ParsedReport:
    rep = ParsedReport(pages=len(pages))
    if not any(p.strip() for p in pages):
        rep.warnings.append("No text layer found (scanned PDF?). OCR is out of scope; enter items manually.")
        return rep

    section = ""
    block: dict[str, Any] | None = None  # {"kind", "fields", "page", "lines"}

    def flush():
        nonlocal block
        if block is None:
            return
        b = block
        block = None
        f = b["fields"]
        if b["kind"] == "tradeline":
            if not f.get("creditor"):
                rep.warnings.append(f"Account block on page {b['page']} has no creditor; skipped.")
                return
            for k in MONEY_FIELDS & f.keys():
                f[k] = parse_money(f[k])
            for k in DATE_FIELDS & f.keys():
                raw = f[k]
                f[k] = parse_date(raw)
                if raw is not None and f[k] is None:
                    rep.warnings.append(f"Unreadable date '{raw}' on page {b['page']}.")
            rep.items.append(ParsedItem("tradeline", f["creditor"], f.get("bureau") or "", f, b["page"], b["lines"]))
        elif b["kind"] == "public_record":
            for k in MONEY_FIELDS & f.keys():
                f[k] = parse_money(f[k])
            for k in DATE_FIELDS & f.keys():
                f[k] = parse_date(f[k])
            rep.items.append(ParsedItem("public_record", f.get("type") or "Public record", f.get("bureau") or "",
                                        f, b["page"], b["lines"]))

    for pno, text in enumerate(pages, 1):
        for raw in text.splitlines():
            line = raw.strip()
            if not line:
                continue
            # page header lines
            if line.startswith("SYNTHETIC CONSUMER CREDIT REPORT") or re.match(r"^Page \d+ of \d+$", line):
                continue
            if line.startswith("Report ID:"):
                m = re.search(r"Report ID:\s*(\S+)", line)
                if m and not rep.report_id:
                    rep.report_id = m.group(1)
                m = re.search(r"Report Date:\s*(\S+)", line)
                if m and rep.report_date is None:
                    iso = parse_date(m.group(1))
                    rep.report_date = date.fromisoformat(iso) if iso else None
                m = re.search(r"Consumer:\s*(.+)$", line)
                if m and not rep.consumer_name:
                    rep.consumer_name = m.group(1).strip()
                continue
            if line.startswith("Report Date:") or line.startswith("Consumer:"):
                # some extractors split the header line
                m = re.search(r"Report Date:\s*(\S+)", line)
                if m and rep.report_date is None:
                    iso = parse_date(m.group(1))
                    rep.report_date = date.fromisoformat(iso) if iso else None
                m = re.search(r"Consumer:\s*(.+)$", line)
                if m and not rep.consumer_name:
                    rep.consumer_name = m.group(1).strip()
                continue
            if line in SECTION_HEADERS:
                flush()
                section = line
                continue
            if line == "END OF REPORT":
                flush()
                section = ""
                continue
            if line == "ACCOUNT":
                flush()
                block = {"kind": "tradeline", "fields": {}, "page": pno, "lines": [line]}
                continue
            if line == "PUBLIC RECORD":
                flush()
                block = {"kind": "public_record", "fields": {}, "page": pno, "lines": [line]}
                continue
            if line.startswith("INQUIRY |"):
                flush()
                parts = [p.strip() for p in line.split("|")]
                if len(parts) >= 5:
                    creditor, d, bureau, typ = parts[1], parts[2], parts[3], parts[4]
                    rep.items.append(ParsedItem("inquiry", creditor, bureau,
                                                {"creditor": creditor, "date": parse_date(d), "bureau": bureau,
                                                 "type": typ}, pno, [line]))
                else:
                    rep.warnings.append(f"Unreadable inquiry line on page {pno}: {line[:80]}")
                continue
            if block is not None and ":" in line:
                k, v = line.split(":", 1)
                table = TRADELINE_FIELDS if block["kind"] == "tradeline" else RECORD_FIELDS
                key = table.get(k.strip().lower())
                if key:
                    block["fields"][key] = _clean(v)
                    block["lines"].append(line)
                    continue
            if section == "PERSONAL INFORMATION" and ":" in line:
                k, v = line.split(":", 1)
                k = k.strip()
                if k.lower() in ("year of birth", "ssn"):
                    continue  # masked identifiers are never stored
                m = re.match(r"^(.*?)\s*\[(.*)\]\s*$", v.strip())
                value, bureaus = (m.group(1), m.group(2)) if m else (v.strip(), "")
                rep.items.append(ParsedItem("personal_info", f"{k}: {value}", bureaus,
                                            {"type": k, "value": value, "bureaus": bureaus}, pno, [line]))
                continue
    flush()
    if rep.report_date is None:
        rep.warnings.append("Report date not found; time-based rules use today's date.")
    if not rep.items:
        rep.warnings.append("No items recognised. This layout may need its own adapter.")
    return rep
