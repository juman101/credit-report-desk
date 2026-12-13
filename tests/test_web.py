import io
import zipfile

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from markupsafe import Markup

from creditdesk import context as cd_context
from creditdesk.context import Context
from creditdesk.models import Document, Flag, Narrative
from creditdesk.plugin import PLUGIN
from creditdesk.samples import SAMPLES, render_report_pdf
from creditdesk.seed import seed_demo

from conftest import KEY, TODAY

PREFIX = "/w/acme/apps/creditdesk"


@pytest.fixture
def host(Session):
    """A minimal host that overrides get_context like the platform does (workspace/role from headers)."""
    app = FastAPI()

    def ctx_for(request: Request, ws: str, role: str, user: str) -> Context:
        db = Session()
        request.state.db = db
        return Context(workspace_id=ws, user_id=user, user_email=f"{user}@example.test", role=role, db=db,
                       base_url=PREFIX, settings={"storage_key": KEY, "webhook_token": "hook-secret"},
                       extra={"today": TODAY,
                              "csrf_input": lambda: Markup('<input type="hidden" name="csrf" value="tok">')})

    def override(request: Request) -> Context:
        h = request.headers
        return ctx_for(request, h.get("x-ws", "ws-a"), h.get("x-role", "owner"), h.get("x-user", "u1"))

    def hook_override(workspace_id: str, request: Request) -> Context:
        return ctx_for(request, workspace_id, "system", "system")

    @app.middleware("http")
    async def close(request, call_next):
        try:
            return await call_next(request)
        finally:
            if getattr(request.state, "db", None) is not None:
                request.state.db.close()

    app.include_router(PLUGIN.create_router(None), prefix=PREFIX)
    app.include_router(PLUGIN.create_public_router(), prefix="/hooks/creditdesk/{workspace_id}")
    app.dependency_overrides[cd_context.get_context] = override
    app.dependency_overrides[cd_context.get_hook_context] = hook_override

    db = Session()
    seed_demo(Context(workspace_id="ws-a", user_id="system", user_email="seed", role="system", db=db,
                      base_url=PREFIX, settings={"storage_key": KEY}, extra={"today": TODAY}))
    db.close()
    return TestClient(app), Session


def H(ws="ws-a", role="owner", user="u1"):
    return {"x-ws": ws, "x-role": role, "x-user": user}


def test_all_pages_render_and_include_csrf(host):
    client, Session = host
    for p in ["/", "/clients", "/complaints", "/inbox", "/admin"]:
        r = client.get(PREFIX + p, headers=H())
        assert r.status_code == 200, p
    cid = client.get(PREFIX + "/api/clients", headers=H()).json()[0]["id"]
    for tab in ["report", "complaints", "messages", "documents"]:
        r = client.get(f"{PREFIX}/clients/{cid}?tab={tab}", headers=H())
        assert r.status_code == 200
        assert r.text.count('name="csrf"') == r.text.count('method="post"')
        assert f'href="{PREFIX}/clients' in r.text or tab != "report"
    r = client.get(f"{PREFIX}/clients/{cid}", headers=H())
    assert "Bureau" in r.text and "p.1" in r.text


def test_tenant_isolation_by_id(host):
    client, Session = host
    a_clients = client.get(PREFIX + "/api/clients", headers=H("ws-a")).json()
    assert len(a_clients) == 3
    assert client.get(PREFIX + "/api/clients", headers=H("ws-b")).json() == []
    db = Session()
    flag = db.query(Flag).first()
    doc = db.query(Document).first()
    narr = db.query(Narrative).first()
    db.close()
    cid = a_clients[0]["id"]
    comp = client.get(PREFIX + "/api/complaints", headers=H("ws-a")).json()[0]["id"]
    for path in [f"/clients/{cid}", f"/api/clients/{cid}", f"/api/clients/{cid}/flags", f"/flags/{flag.id}",
                 f"/documents/{doc.id}/download", f"/complaints/{comp}", f"/complaints/{comp}/package.zip"]:
        assert client.get(PREFIX + path, headers=H("ws-b")).status_code == 404, path
    before = flag.status
    r = client.post(f"{PREFIX}/flags/{flag.id}/review", headers=H("ws-b"),
                    data={"decision": "dismissed", "note": "x"}, follow_redirects=False)
    assert r.status_code == 404
    r = client.post(f"{PREFIX}/narratives/{narr.id}/edit", headers=H("ws-b"), data={"text": "hijack"},
                    follow_redirects=False)
    assert r.status_code == 404
    db = Session()
    assert db.get(Flag, flag.id).status == before
    assert db.get(Narrative, narr.id).text != "hijack"
    db.close()


def test_roles(host):
    client, _ = host
    cid = client.get(PREFIX + "/api/clients", headers=H()).json()[0]["id"]
    # platform viewer -> readonly: can read, cannot write or download documents
    assert client.get(PREFIX + "/clients", headers=H(role="viewer")).status_code == 200
    assert client.post(PREFIX + "/clients", headers=H(role="viewer"), data={"full_name": "X"},
                       follow_redirects=False).status_code == 403
    r = client.get(f"{PREFIX}/clients/{cid}", headers=H(role="viewer"))
    assert "Upload and analyse" not in r.text
    # member -> specialist: can work files, cannot open admin
    assert client.get(PREFIX + "/admin", headers=H(role="member")).status_code == 403
    assert client.post(PREFIX + "/clients", headers=H(role="member"), data={"full_name": "New Person"},
                       follow_redirects=False).status_code == 303
    # admin can demote a member to readonly in the tool
    client.post(PREFIX + "/admin/members", headers=H(), data={"user_id": "u9", "role": "readonly"})
    assert client.post(PREFIX + "/clients", headers=H(role="member", user="u9"), data={"full_name": "Y"},
                       follow_redirects=False).status_code == 403


def test_upload_review_draft_approve_package_via_http(host):
    client, Session = host
    r = client.post(PREFIX + "/clients", headers=H(), data={"full_name": "Pat Example"}, follow_redirects=False)
    cid = r.headers["location"].split("/clients/")[1].split("?")[0]
    pdf = render_report_pdf(SAMPLES[2])
    r = client.post(f"{PREFIX}/clients/{cid}/reports", headers=H(), files={"file": ("r.pdf", pdf, "application/pdf")},
                    follow_redirects=False)
    assert r.status_code == 303 and "msg=" in r.headers["location"]
    flags = client.get(f"{PREFIX}/api/clients/{cid}/flags", headers=H()).json()
    assert {f["rule_id"] for f in flags} == {"obsolete_negative", "obsolete_public_record", "missing_required_dates"}
    f = next(x for x in flags if x["rule_id"] == "obsolete_negative")
    # confirming without a verification note is refused
    r = client.post(f"{PREFIX}/flags/{f['id']}/review", headers=H(), data={"decision": "confirmed", "note": ""},
                    follow_redirects=False)
    assert "err=" in r.headers["location"]
    client.post(f"{PREFIX}/flags/{f['id']}/review", headers=H(),
                data={"decision": "confirmed", "note": "Saw dental invoice from 2018", "statement": "The bill is from 2018."})
    client.post(f"{PREFIX}/flags/{f['id']}/narrative", headers=H())
    db = Session()
    n = db.query(Narrative).filter(Narrative.flag_id == f["id"]).one()
    db.close()
    client.post(f"{PREFIX}/narratives/{n.id}/approve", headers=H(), data={"ack": "1"})
    r = client.post(f"{PREFIX}/clients/{cid}/complaints", headers=H(),
                    data={"company": "Pinecrest Collections", "flag_ids": [f["id"]]}, follow_redirects=False)
    comp_id = r.headers["location"].split("/complaints/")[1].split("?")[0]
    r = client.get(f"{PREFIX}/complaints/{comp_id}/package.zip", headers=H())
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    assert "narrative.pdf" in zipfile.ZipFile(io.BytesIO(r.content)).namelist()
    r = client.post(f"{PREFIX}/api/complaints/{comp_id}/submission", headers=H(),
                    json={"cfpb_complaint_id": "261213-0000009", "submitted_on": "2026-12-13"})
    assert r.json()["response_due"] == "2026-12-28"


def test_non_pdf_upload_rejected(host):
    client, _ = host
    cid = client.get(PREFIX + "/api/clients", headers=H()).json()[0]["id"]
    r = client.post(f"{PREFIX}/clients/{cid}/reports", headers=H(), files={"file": ("x.txt", b"hello", "text/plain")},
                    follow_redirects=False)
    assert "err=" in r.headers["location"]


def test_webhook_token_and_inbound(host):
    client, Session = host
    from creditdesk.models import Client, Message

    db = Session()
    c = db.query(Client).filter(Client.workspace_id == "ws-a").first()
    c.ghl_contact_id = "ghl-c-1"
    db.commit()
    db.close()
    url = "/hooks/creditdesk/ws-a/ghl/inbound"
    body = {"type": "InboundMessage", "contactId": "ghl-c-1", "body": "any update on my status?", "messageType": "SMS"}
    assert client.post(url, json=body).status_code == 401
    assert client.post(url, json=body, headers={"X-Creditdesk-Token": "wrong"}).status_code == 401
    r = client.post(url, json=body, headers={"X-Creditdesk-Token": "hook-secret"})
    assert r.json() == {"ok": True, "matched": True}
    # same contact id in another workspace does not match
    r = client.post("/hooks/creditdesk/ws-b/ghl/inbound", json=body, headers={"X-Creditdesk-Token": "hook-secret"})
    assert r.json()["matched"] is False
    db = Session()
    m = db.query(Message).filter(Message.client_id == c.id, Message.intent == "status", Message.direction == "out").one()
    assert m.status == "pending_approval"
    db.close()
