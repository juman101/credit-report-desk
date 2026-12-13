import json

import httpx
import pytest

from creditdesk import bot, services as svc
from creditdesk.models import ErrorAlert, Message


@pytest.mark.parametrize("text,intent", [
    ("What's the status of my file?", "status"),
    ("How long will this take?", "timeline"),
    ("What is the CFPB?", "cfpb"),
    ("Which documents do you need?", "documents"),
    ("Can you guarantee everything gets removed?", "guarantee"),
    ("I want a refund of my fee", "handoff"),
    ("I want to cancel", "handoff"),
    ("My cat likes boxes", "handoff"),
    ("STOP", "opt_out"),
])
def test_classify(text, intent):
    assert bot.classify(text) == intent


def test_guarantee_answer_never_promises_removal():
    a = bot.answer("guarantee", "intake", [])
    assert "cannot promise" in a and "Accurate information can stay" in a


def test_inbound_faq_waits_for_approval_by_default(make_ctx):
    ctx = make_ctx()
    c = svc.create_client(ctx, "Corin Maplestone", phone="+15550100202", channel="sms")
    svc.handle_inbound(ctx, c, "how long does this take?")
    out = svc.q(ctx, Message).filter(Message.direction == "out").all()
    assert len(out) == 1 and out[0].status == "pending_approval" and out[0].intent == "timeline"
    svc.approve_message(ctx, out[0])
    assert out[0].status == "logged"  # no provider configured -> recorded, not sent


def test_handoff_and_documents(make_ctx):
    ctx = make_ctx()
    c = svc.create_client(ctx, "Dessa Ironvale")
    svc.handle_inbound(ctx, c, "I want my money back, refund please")
    assert c.handoff
    m = svc.request_documents(ctx, c)
    assert "photo ID" in m.body and m.status == "pending_approval" and c.stage == "awaiting_client"


def test_auto_reply_only_for_safe_faq_and_sends_via_ghl(make_ctx):
    sent = []

    def h(req):
        body = json.loads(req.content)
        if req.url.path == "/contacts/upsert":
            return httpx.Response(200, json={"contact": {"id": "c-77"}})
        sent.append(body)
        return httpx.Response(200, json={"messageId": "m-5"})

    http = httpx.Client(transport=httpx.MockTransport(h))
    ctx = make_ctx(settings={"ghl_api_token": "t", "ghl_location_id": "l", "bot_auto_reply": "on"}, http_client=http)
    c = svc.create_client(ctx, "Corin Maplestone", phone="+15550100202", channel="sms")
    svc.handle_inbound(ctx, c, "what's the status?")
    svc.handle_inbound(ctx, c, "I need to talk about my fee")
    out = svc.q(ctx, Message).filter(Message.direction == "out").order_by(Message.created_at).all()
    assert [m.status for m in out] == ["sent", "pending_approval"]
    assert c.ghl_contact_id == "c-77" and sent[0]["type"] == "SMS" and sent[0]["contactId"] == "c-77"
    assert ("message_sent", 1, 0.0) in ctx.extra["meter_calls"]


def test_stop_opts_out_and_blocks_sending(make_ctx):
    ctx = make_ctx()
    c = svc.create_client(ctx, "Avery Quillfeather")
    svc.handle_inbound(ctx, c, "STOP")
    assert c.opted_out
    m = svc.queue_message(ctx, c, "hello")
    svc.approve_message(ctx, m)
    assert m.status == "failed"
    assert svc.q(ctx, ErrorAlert).filter(ErrorAlert.source == "messaging").count() == 1


def test_provider_failure_raises_alert(make_ctx):
    http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    ctx = make_ctx(settings={"ghl_api_token": "t", "ghl_location_id": "l"}, http_client=http)
    c = svc.create_client(ctx, "Avery Quillfeather")
    m = svc.queue_message(ctx, c, "hello")
    svc.approve_message(ctx, m)
    assert m.status == "failed"
    assert svc.q(ctx, ErrorAlert).filter(ErrorAlert.source == "ghl").count() == 1


def test_stage_sync_to_pipeline(make_ctx):
    calls = []

    def h(req):
        calls.append((req.method, req.url.path))
        if req.url.path == "/contacts/upsert":
            return httpx.Response(200, json={"contact": {"id": "c-1"}})
        if req.url.path == "/opportunities/":
            return httpx.Response(201, json={"opportunity": {"id": "o-1"}})
        return httpx.Response(200, json={})

    settings = {"ghl_api_token": "t", "ghl_location_id": "l", "ghl_pipeline_id": "p",
                "ghl_stage_map": json.dumps({"report_review": "s1", "awaiting_client": "s2"})}
    ctx = make_ctx(settings=settings, http_client=httpx.Client(transport=httpx.MockTransport(h)))
    c = svc.create_client(ctx, "Avery Quillfeather")
    svc.set_stage(ctx, c, "report_review")
    svc.set_stage(ctx, c, "awaiting_client")
    assert ("POST", "/opportunities/") in calls and ("PUT", "/opportunities/o-1") in calls
    assert c.ghl_opportunity_id == "o-1"
