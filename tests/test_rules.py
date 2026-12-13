from datetime import date

import pytest

from creditdesk.evaluate import run_eval
from creditdesk.parser import ParsedItem, parse_pdf
from creditdesk.rules import load_rules, run_rules
from creditdesk.samples import SAMPLES, render_report_pdf

AS_OF = date(2026, 11, 30)


def tl(creditor="X Bank", last4="1111", bureau="Equifax", status="Open - Current", balance=0.0, limit=None,
       dofd=None, opened="2015-01-01", original=None, acct_type="Revolving", page=1):
    f = {"creditor": creditor, "account_number": f"XXXX-{last4}", "bureau": bureau, "account_type": acct_type,
         "date_opened": opened, "status": status, "balance": balance, "credit_limit": limit,
         "original_creditor": original, "dofd": dofd}
    lines = ["ACCOUNT", f"Creditor: {creditor}", f"Account Number: XXXX-{last4}", f"Bureau: {bureau}",
             f"Date Opened: {opened}", f"Status: {status}", f"Balance: {balance}", f"Credit Limit: {limit}",
             f"Original Creditor: {original}", f"Date of First Delinquency: {dofd}"]
    return ParsedItem("tradeline", creditor, bureau, f, page, lines)


def ids(hits):
    return sorted(h.rule_id for h in hits)


def test_synthetic_eval_is_perfect_and_no_decoys_flagged():
    res = run_eval()
    assert res.fp == 0 and res.fn == 0, res.details
    assert res.tp == 14
    assert res.decoys_total == 9 and res.decoys_flagged == 0


def test_accurate_negatives_never_flagged():
    items = [
        tl(status="Charged Off", balance=2150, limit=2000, dofd="2022-03-10"),           # fees after charge-off
        tl(last4="2222", status="Repossession", balance=4100, dofd="2019-11-01"),        # 7y+180d not yet passed
        tl(last4="3333", status="Open - 30 days late", balance=100, limit=900, dofd="2025-08-01"),
        tl(last4="4444", status="Collection", balance=300, dofd="2023-01-01", original="Y Clinic",
           acct_type="Collection"),
    ]
    assert run_rules(items, AS_OF) == []


def test_obsolete_uses_180_day_grace():
    # DOFD 2019-06-01 -> limit 2026-11-28: obsolete on 2026-11-30
    assert ids(run_rules([tl(status="Collection", dofd="2019-06-01")], AS_OF)) == ["obsolete_negative"]
    # DOFD 2019-07-01 -> limit 2026-12-28: not yet
    assert run_rules([tl(status="Collection", dofd="2019-07-01")], AS_OF) == []


def test_bankruptcy_ten_years_judgment_seven():
    def rec(t, filed):
        f = {"type": t, "reference": "R1", "bureau": "Experian", "date_filed": filed, "status": "Discharged"}
        return ParsedItem("public_record", t, "Experian", f, 2, ["PUBLIC RECORD", f"Type: {t}", f"Date Filed: {filed}"])

    assert run_rules([rec("Bankruptcy Chapter 7", "2017-01-01")], AS_OF) == []
    assert ids(run_rules([rec("Bankruptcy Chapter 7", "2016-01-01")], AS_OF)) == ["obsolete_public_record"]
    assert ids(run_rules([rec("Civil Judgment", "2019-01-01")], AS_OF)) == ["obsolete_public_record"]


def test_inquiry_needs_explicit_client_answer():
    q = ParsedItem("inquiry", "Q Lending", "Experian", {"creditor": "Q Lending", "date": "2026-01-01",
                                                         "bureau": "Experian", "type": "Hard"}, 3, ["INQUIRY | ..."])
    assert run_rules([q], AS_OF) == []
    q.client_answer = "recognized"
    assert run_rules([q], AS_OF) == []
    q.client_answer = "not_mine"
    assert ids(run_rules([q], AS_OF)) == ["unrecognized_inquiry"]
    q.fields["type"] = "Soft"  # soft inquiries are not disputed
    assert run_rules([q], AS_OF) == []


def test_every_hit_has_evidence_from_the_report():
    for s in SAMPLES:
        rep = parse_pdf(render_report_pdf(s))
        for it in rep.items:
            it.client_answer = "not_mine"
        for h in run_rules(rep.items, rep.report_date):
            assert h.evidence, h.rule_id
            for e in h.evidence:
                assert 1 <= e["page"] <= rep.pages
                assert any(e["text"] in i.source_lines for i in rep.items)
            assert "{" not in h.explanation  # all placeholders filled


def test_cross_bureau_conflict_flags_the_derogatory_side():
    items = [tl(bureau="Equifax", status="Paid/Closed"), tl(bureau="TransUnion", status="Collection", balance=900,
                                                           dofd="2024-01-01")]
    hits = run_rules(items, AS_OF)
    assert ids(hits) == ["cross_bureau_status_conflict"]
    assert hits[0].item_index == 1


def test_rules_yaml_can_disable_and_validates():
    rules = load_rules()
    for r in rules:
        if r.id == "paid_status_with_balance":
            r.enabled = False
    assert run_rules([tl(status="Paid", balance=50)], AS_OF, rules) == []
    with pytest.raises(ValueError):
        load_rules("rules:\n  - {id: x, check: nope, category: inaccurate, title: t, explanation: e}\n")
