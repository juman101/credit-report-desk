"""GoHighLevel (LeadConnector) API v2 client: contacts, opportunities (pipeline stage), conversation messages.

Written from the public API v2 documentation; tested only with httpx.MockTransport. Never run live.
Auth: a Private Integration token or OAuth access token (setting ``ghl_api_token``) scoped to one
sub-account (``ghl_location_id``).
"""
from __future__ import annotations

from typing import Any, Mapping

import httpx

BASE_URL = "https://services.leadconnectorhq.com"
VERSION = "2021-07-28"
CONVERSATIONS_VERSION = "2021-04-15"


class GHLError(RuntimeError):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class GHLClient:
    def __init__(self, http: httpx.Client, token: str, location_id: str, base_url: str = BASE_URL):
        if not token or not location_id:
            raise GHLError("GoHighLevel is not configured (ghl_api_token and ghl_location_id are required).")
        self.http = http
        self.token = token
        self.location_id = location_id
        self.base_url = base_url.rstrip("/")

    @classmethod
    def from_settings(cls, settings: Mapping[str, str], http: httpx.Client | None = None) -> "GHLClient":
        return cls(http or httpx.Client(timeout=20), settings.get("ghl_api_token", ""),
                   settings.get("ghl_location_id", ""))

    def _req(self, method: str, path: str, json: dict | None = None, version: str = VERSION) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {self.token}", "Version": version, "Accept": "application/json"}
        try:
            r = self.http.request(method, self.base_url + path, json=json, headers=headers)
        except httpx.HTTPError as exc:
            raise GHLError(f"GoHighLevel request failed: {exc.__class__.__name__}") from exc
        if r.status_code >= 400:
            # never echo the response body into logs verbatim: it can contain contact data
            raise GHLError(f"GoHighLevel {method} {path} returned HTTP {r.status_code}", r.status_code)
        return r.json() if r.content else {}

    # contacts -------------------------------------------------------------
    def upsert_contact(self, first_name: str, last_name: str, email: str = "", phone: str = "") -> str:
        body = {"locationId": self.location_id, "firstName": first_name, "lastName": last_name}
        if email:
            body["email"] = email
        if phone:
            body["phone"] = phone
        data = self._req("POST", "/contacts/upsert", body)
        cid = (data.get("contact") or {}).get("id")
        if not cid:
            raise GHLError("GoHighLevel upsert returned no contact id")
        return cid

    # opportunities ---------------------------------------------------------
    def create_opportunity(self, pipeline_id: str, stage_id: str, contact_id: str, name: str) -> str:
        body = {"pipelineId": pipeline_id, "locationId": self.location_id, "name": name,
                "pipelineStageId": stage_id, "status": "open", "contactId": contact_id}
        data = self._req("POST", "/opportunities/", body)
        oid = (data.get("opportunity") or {}).get("id")
        if not oid:
            raise GHLError("GoHighLevel create opportunity returned no id")
        return oid

    def update_opportunity_stage(self, opportunity_id: str, stage_id: str) -> None:
        self._req("PUT", f"/opportunities/{opportunity_id}", {"pipelineStageId": stage_id})

    # conversations ---------------------------------------------------------
    def send_message(self, contact_id: str, channel: str, body: str, subject: str = "") -> str:
        kind = "SMS" if channel == "sms" else "Email"
        payload: dict[str, Any] = {"type": kind, "contactId": contact_id, "message": body}
        if kind == "Email":
            payload["subject"] = subject or "Update on your file"
            payload["html"] = "<p>" + body.replace("&", "&amp;").replace("<", "&lt;").replace("\n", "<br>") + "</p>"
        data = self._req("POST", "/conversations/messages", payload, version=CONVERSATIONS_VERSION)
        return data.get("messageId") or data.get("id") or ""
