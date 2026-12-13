from datetime import date

from creditdesk.parser import parse_date, parse_money, parse_pdf, parse_text_pages
from creditdesk.samples import SAMPLES, render_report_pdf


def test_parses_all_three_synthetic_reports():
    for s in SAMPLES:
        rep = parse_pdf(render_report_pdf(s))
        assert rep.report_id == s["report_id"]
        assert rep.report_date == date(2026, 11, 30)
        assert rep.consumer_name == s["name"]
        assert rep.warnings == []
        assert len(rep.of_kind("tradeline")) == len(s["tradelines"])
        assert len(rep.of_kind("inquiry")) == len(s["inquiries"])
        assert len(rep.of_kind("public_record")) == len(s["public_records"])
        assert len(rep.of_kind("personal_info")) == len(s["personal"])


def test_fields_pages_and_source_lines():
    rep = parse_pdf(render_report_pdf(SAMPLES[0]))
    assert rep.pages >= 2
    t = rep.of_kind("tradeline")[0]
    assert t.fields["creditor"] == "Northwind Bank Card"
    assert t.fields["balance"] == 1340.0 and t.fields["credit_limit"] == 1000.0
    assert t.fields["dofd"] is None  # "Not reported"
    assert t.last4 == "4821"
    assert "Balance: $1,340" in t.source_lines
    assert max(i.page for i in rep.items) == rep.pages  # items spread across pages


def test_masked_identifiers_are_not_stored():
    rep = parse_pdf(render_report_pdf(SAMPLES[0]))
    labels = " ".join(i.label for i in rep.items)
    assert "SSN" not in labels and "Birth" not in labels


def test_no_text_layer_warns():
    rep = parse_text_pages(["", "  "])
    assert rep.items == [] and "OCR" in rep.warnings[0]


def test_garbage_pdf_does_not_crash():
    rep = parse_pdf(b"%PDF-1.4 not really")
    assert rep.items == [] and rep.warnings


def test_value_parsers():
    assert parse_money("$1,234.50") == 1234.5
    assert parse_money(None) is None
    assert parse_date("03/15/2014") == "2014-03-15"
    assert parse_date("2019-11") == "2019-11-01"
    assert parse_date("2019-13-40") is None
