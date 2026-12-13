import json

import httpx
import pytest

from creditdesk.integrations.ghl import GHLClient, GHLError


def client_with(handler):
    return GHLClient(httpx.Client(transport=httpx.MockTransport(handler)), "tok-test", "loc-1")


def test_upsert_contact_request_shape():
    seen = {}

    def h(req):
        seen["req"] = req
        return httpx.Response(200, json={"contact": {"id": "c-9"}, "new": True})

    assert client_with(h).upsert_contact("Avery", "Quillfeather", "a@example.test", "+15550100101") == "c-9"
    r = seen["req"]
    assert r.method == "POST" and str(r.url) == "https://services.leadconnectorhq.com/contacts/upsert"
    assert r.headers["Authorization"] == "Bearer tok-test" and r.headers["Version"] == "2021-07-28"
    assert json.loads(r.content) == {"locationId": "loc-1", "firstName": "Avery", "lastName": "Quillfeather",
                                     "email": "a@example.test", "phone": "+15550100101"}


def test_opportunity_create_and_stage_update():
    calls = []

    def h(req):
        calls.append((req.method, req.url.path, json.loads(req.content)))
        if req.method == "POST":
            return httpx.Response(201, json={"opportunity": {"id": "o-1"}})
        return httpx.Response(200, json={"opportunity": {"id": "o-1"}})

    api = client_with(h)
    assert api.create_opportunity("p-1", "s-1", "c-9", "Credit file") == "o-1"
    api.update_opportunity_stage("o-1", "s-2")
    assert calls[0][1] == "/opportunities/" and calls[0][2]["pipelineStageId"] == "s-1"
    assert calls[0][2]["locationId"] == "loc-1" and calls[0][2]["contactId"] == "c-9"
    assert calls[1] == ("PUT", "/opportunities/o-1", {"pipelineStageId": "s-2"})


def test_send_sms_and_email():
    calls = []

    def h(req):
        calls.append((req.headers["Version"], json.loads(req.content)))
        return httpx.Response(200, json={"conversationId": "cv", "messageId": "m-1"})

    api = client_with(h)
    assert api.send_message("c-9", "sms", "Hello") == "m-1"
    api.send_message("c-9", "email", "Line <1>\nLine 2", "Subject")
    assert calls[0] == ("2021-04-15", {"type": "SMS", "contactId": "c-9", "message": "Hello"})
    assert calls[1][1]["type"] == "Email" and calls[1][1]["html"] == "<p>Line &lt;1>\nLine 2</p>".replace("\n", "<br>")


def test_errors_do_not_leak_body():
    api = client_with(lambda req: httpx.Response(401, json={"msg": "secret contact data"}))
    with pytest.raises(GHLError) as ei:
        api.upsert_contact("A", "B")
    assert ei.value.status == 401 and "secret" not in str(ei.value)


def test_requires_configuration():
    with pytest.raises(GHLError):
        GHLClient.from_settings({}, httpx.Client())
