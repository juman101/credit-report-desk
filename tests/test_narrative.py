import pytest

from creditdesk import llm, services as svc
from creditdesk.narrative import SIMILARITY_WARN, draft_rule_based, similarity

from helpers import confirmed_flag, flag, ingest


def test_rule_based_draft_uses_only_report_facts_and_client_statement():
    facts = {"bureau": "Equifax", "as_of": "2026-11-30", "creditor": "Northwind Bank Card", "last4": "4821",
             "status": "Closed", "balance": "$1,340", "credit_limit": "$1,000"}
    t = draft_rule_based("closed_balance_over_limit", facts, "I paid it down")
    assert "Northwind Bank Card account ending 4821" in t and "$1,340" in t and "I paid it down." in t
    assert "[Client statement needed" in draft_rule_based("closed_balance_over_limit", facts, "")


def test_similarity_detects_templates_not_different_stories():
    a = "My report shows a hard inquiry by A Corp on 2026-01-01. I did not apply and did not authorise anyone to pull my credit. Please investigate and remove it."
    b = "My report shows a hard inquiry by B Corp on 2026-03-02. I did not apply and did not authorise anyone to pull my credit. Please investigate and remove it."
    c = "The closed card shows a balance above its limit; I have the closing letter from 2023 showing zero owed."
    assert similarity(a, b) >= SIMILARITY_WARN
    assert similarity(a, c) < 0.1


def test_narrative_only_for_confirmed_flags(make_ctx):
    ctx = make_ctx()
    c, _ = ingest(ctx)
    f = flag(ctx, c, "closed_balance_over_limit")
    with pytest.raises(svc.Refused):
        svc.draft_narrative(ctx, f)
    svc.review_flag(ctx, f, "dismissed", "Client confirms the balance is right.", "")
    with pytest.raises(svc.Refused):
        svc.draft_narrative(ctx, f)


def test_confirm_requires_verification_note(make_ctx):
    ctx = make_ctx()
    c, _ = ingest(ctx)
    with pytest.raises(svc.Refused):
        svc.review_flag(ctx, flag(ctx, c, "closed_balance_over_limit"), "confirmed", "  ", "x")


def test_approval_requires_client_statement(make_ctx):
    ctx = make_ctx()
    c, _ = ingest(ctx)
    f = confirmed_flag(ctx, c, "closed_balance_over_limit", statement="")
    n = svc.draft_narrative(ctx, f)
    assert n.source == "rule-based"
    with pytest.raises(svc.Refused):
        svc.approve_narrative(ctx, n)
    svc.edit_narrative(ctx, n, n.text.replace("[Client statement needed: describe in the client's own words what is wrong and what records they have.]", "I paid it off."))
    svc.approve_narrative(ctx, n)
    assert n.status == "approved" and n.approved_by == "u1@example.test"


def test_cross_client_duplicate_narrative_warns_and_blocks_until_ack(make_ctx):
    ctx = make_ctx()
    c1, _ = ingest(ctx, 0)
    c2, _ = ingest(ctx, 1)
    stmt = "I did not apply for credit with this company and did not authorise anyone to pull my credit report."
    n1 = svc.draft_narrative(ctx, confirmed_flag(ctx, c1, "unrecognized_inquiry", stmt))
    n2 = svc.draft_narrative(ctx, confirmed_flag(ctx, c2, "unrecognized_inquiry", stmt))
    assert n2.similarity >= SIMILARITY_WARN and n2.similar_to == n1.id
    with pytest.raises(svc.Refused, match="similar"):
        svc.approve_narrative(ctx, n2)
    svc.approve_narrative(ctx, n2, ack_similarity=True)
    assert n2.status == "approved" and n2.similarity_ack


def test_similarity_is_per_workspace(make_ctx):
    a, b = make_ctx("ws-a"), make_ctx("ws-b")
    stmt = "I did not apply for credit with this company and did not authorise anyone to pull my credit report."
    ca, _ = ingest(a, 0)
    svc.draft_narrative(a, confirmed_flag(a, ca, "unrecognized_inquiry", stmt)); a.db.commit()
    cb, _ = ingest(b, 1)
    nb = svc.draft_narrative(b, confirmed_flag(b, cb, "unrecognized_inquiry", stmt))
    assert nb.similarity == 0.0


def test_llm_draft_used_when_available_and_metered(make_ctx, fake_llm):
    fake = fake_llm([{"summary": "Possible issues to verify with the client."}, {"narrative": "My Equifax report shows the Northwind Bank Card account ending 4821 as Closed with a balance of $1,340 and a limit of $1,000. I paid it down. Please investigate."}])
    ctx = make_ctx(llm_client=fake)
    c, _ = ingest(ctx)
    assert svc.q(ctx, __import__("creditdesk.models", fromlist=["Report"]).Report).first().summary_source == "ai-draft"
    n = svc.draft_narrative(ctx, confirmed_flag(ctx, c, "closed_balance_over_limit"))
    assert n.source == "ai-draft" and "$1,340" in n.text
    call = fake.calls[-1]
    assert call["model"] == "claude-opus-5-5" and call["output_config"] == {"effort": "low"}
    assert call["betas"] == ["server-side-fallback-2026-07-01"] and call["fallbacks"] == "default"
    assert "thinking" not in call and "temperature" not in call and "tool_choice" not in call
    assert "XXX-XX" not in str(call["messages"])  # no SSN-like data sent
    ev, qty, cost = ctx.extra["meter_calls"][-1]
    assert ev == "llm_call" and cost == pytest.approx(1000 * 4e-6 + 200 * 20e-6)


def test_llm_refusal_and_invented_numbers_fall_back(make_ctx, fake_llm):
    fake = fake_llm(["refusal", {"narrative": "The balance was $9,999 since 2011."}])
    ctx = make_ctx(llm_client=fake)
    c, _ = ingest(ctx)
    f = confirmed_flag(ctx, c, "closed_balance_over_limit")
    fake.outputs = ["refusal", {"narrative": "The balance was $9,999 since 2011."}]
    assert svc.draft_narrative(ctx, f).source == "rule-based"   # refusal
    assert svc.draft_narrative(ctx, f).source == "rule-based"   # hallucinated numbers rejected


def test_no_llm_without_credentials(monkeypatch, make_ctx):
    monkeypatch.delenv("CREDITDESK_NO_LLM", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    assert llm.get_client(make_ctx()) is None
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-not-real")
    monkeypatch.setenv("CREDITDESK_NO_LLM", "1")
    assert llm.get_client(make_ctx()) is None
