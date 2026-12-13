"""Optional Claude calls (summaries and first drafts only; never used to decide flags).

Works with no credentials: when ANTHROPIC_API_KEY / ANTHROPIC_AUTH_TOKEN are unset or
CREDITDESK_NO_LLM=1, callers get ``None`` and use the rule-based path.
Data minimisation: only masked facts (account last 4, no SSN/DOB/address unless it is the
disputed item) and the client's own statement are sent.
"""
from __future__ import annotations

import json
import os
import re
from typing import Any

from pydantic import BaseModel

PRICE_IN = 4.0 / 1_000_000
PRICE_OUT = 20.0 / 1_000_000


class NarrativeOut(BaseModel):
    narrative: str


class SummaryOut(BaseModel):
    summary: str


def model_name() -> str:
    return os.environ.get("CREDITDESK_MODEL", "claude-opus-5-5")


def llm_configured() -> bool:
    if os.environ.get("CREDITDESK_NO_LLM") == "1":
        return False
    return bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))


def get_client(ctx) -> Any | None:
    """Injected client (tests) wins; otherwise a real client only when configured."""
    injected = ctx.extra.get("llm_client") if ctx is not None else None
    if injected is not None:
        return injected
    if not llm_configured():
        return None
    import anthropic  # imported lazily so the package works without network config

    return anthropic.Anthropic()


def _parse(ctx, client, system: str, user: str, out_model, effort: str = "low"):
    resp = client.beta.messages.parse(
        model=model_name(),
        max_tokens=1200,
        system=system,
        output_format=out_model,
        output_config={"effort": effort},
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        messages=[{"role": "user", "content": user}],
    )
    usage = getattr(resp, "usage", None)
    cost = 0.0
    if usage is not None:
        cost = (getattr(usage, "input_tokens", 0) or 0) * PRICE_IN + (getattr(usage, "output_tokens", 0) or 0) * PRICE_OUT
    ctx.meter("llm_call", 1, cost)
    if getattr(resp, "stop_reason", None) == "refusal" or getattr(resp, "parsed_output", None) is None:
        return None
    return resp.parsed_output


NARRATIVE_SYSTEM = (
    "You draft a first-person complaint narrative for a consumer about ONE credit report entry. "
    "Staff at a licensed credit repair organisation will review and edit it with the consumer before anything "
    "is filed. Rules: use ONLY the facts and the consumer statement given; do not add amounts, dates, names, "
    "events, legal threats or conclusions that are not in the input; do not claim the entry is false, only "
    "describe the specific inconsistency and ask for investigation and correction; plain language; at most "
    "170 words; no greeting or signature."
)


_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")


def numbers_in(text: str) -> set[str]:
    return {n.replace(",", "").rstrip(".") for n in _NUM.findall(text)}


def draft_narrative_llm(ctx, facts: dict, explanation: str, statement: str) -> str | None:
    client = get_client(ctx)
    if client is None:
        return None
    payload = {"facts": facts, "finding": explanation, "consumer_statement": statement}
    user = "Draft the narrative from this JSON:\n" + json.dumps(payload, default=str, indent=1)
    out = _parse(ctx, client, NARRATIVE_SYSTEM, user, NarrativeOut, "low")
    if out is None:
        return None
    text = out.narrative.strip()
    # hallucination guard: every number in the draft must appear in the input
    allowed = numbers_in(user)
    if not numbers_in(text) <= allowed:
        return None
    return text


SUMMARY_SYSTEM = (
    "Summarise for credit repair staff, in at most 90 words, the review findings listed. Say these are "
    "possible issues to verify with the client, not conclusions. Do not add facts."
)


def summarise_llm(ctx, findings: list[str]) -> str | None:
    client = get_client(ctx)
    if client is None or not findings:
        return None
    out = _parse(ctx, client, SUMMARY_SYSTEM, "\n".join(f"- {f}" for f in findings), SummaryOut, "low")
    return out.summary.strip() if out else None
