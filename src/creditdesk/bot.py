"""Client communication bot: stage updates, FAQ answers from a fixed approved library, document
requests and hand-off to staff. Deterministic (keyword intents); no model generates client replies.
"""
from __future__ import annotations

import re

STAGES = [
    ("intake", "Intake"),
    ("report_review", "Report under review"),
    ("awaiting_client", "Waiting for client"),
    ("complaint_prepared", "Complaint prepared"),
    ("complaint_submitted", "Complaint submitted"),
    ("company_responded", "Company responded"),
    ("closed", "Closed"),
]
STAGE_LABELS = dict(STAGES)

STAGE_MESSAGES = {
    "intake": "Hi {first}, we have opened your file. Next we will review your credit report with you.",
    "report_review": "Hi {first}, we are reviewing your credit report. We will contact you to go through each item we want to check with you before anything is filed.",
    "awaiting_client": "Hi {first}, we need a few things from you before we can continue. Please see our document request or reply to this message.",
    "complaint_prepared": "Hi {first}, your complaint draft is ready for you to review with us. Nothing is filed until you approve the wording.",
    "complaint_submitted": "Hi {first}, your complaint has been submitted. Companies generally respond within 15 days; we will update you when they do.",
    "company_responded": "Hi {first}, the company has responded to your complaint. We will go through the response with you.",
    "closed": "Hi {first}, your complaint is now closed. Thank you for working with us. Reply if you have any questions.",
}

REQUIRED_DOCS = {
    "id_proof": "a copy of a government-issued photo ID",
    "address_proof": "a recent proof of address (utility bill or bank statement)",
    "authorization": "the signed authorization form",
}

FAQ = {
    "status": "Your file is currently at the stage: {stage}. We will message you at each step.",
    "timeline": ("After a complaint is submitted, companies generally respond within 15 days, and some take up "
                 "to 60 days for a final response. We will update you as soon as there is news."),
    "cfpb": ("The CFPB (Consumer Financial Protection Bureau) is a US government agency. Complaints are submitted "
             "through its website and forwarded to the company, which is asked to respond."),
    "documents": "We still need: {missing}. You can reply to this message with them or bring them to your next appointment.",
    "documents_none": "We have all the documents we need for now. Thank you!",
    "guarantee": ("We cannot promise that any item will be removed. Accurate information can stay on a credit report; "
                  "we only help you question items that may be inaccurate, incomplete, outdated or duplicated."),
    "handoff": "Thanks for your message. A member of our team will reply to you personally.",
}

SAFE_AUTO_INTENTS = {"status", "timeline", "cfpb", "documents", "guarantee"}

_HANDOFF = re.compile(r"\b(fee|fees|pay|paid you|charge|charged|refund|cancel|lawyer|attorney|sue|legal|complain|angry|manager)\b")
_OPTOUT = re.compile(r"^\s*(stop|unsubscribe|end|quit)\s*$")
_GUARANTEE = re.compile(r"(guarantee|promise|remove everything|delete (all|everything)|boost my score|fix my score)")
_DOCS = re.compile(r"\b(document|documents|upload|proof|id|license|send you|paperwork|form)\b")
_TIMELINE = re.compile(r"(how long|when will|timeline|how many days|how much longer)")
_STATUS = re.compile(r"\b(status|update|progress|where are we|any news)\b")
_CFPB = re.compile(r"\b(cfpb|consumer financial|what is a complaint)\b")


def classify(text: str) -> str:
    t = (text or "").lower()
    if _OPTOUT.match(t):
        return "opt_out"
    if _HANDOFF.search(t):
        return "handoff"
    if _GUARANTEE.search(t):
        return "guarantee"
    if _DOCS.search(t):
        return "documents"
    if _TIMELINE.search(t):
        return "timeline"
    if _STATUS.search(t):
        return "status"
    if _CFPB.search(t):
        return "cfpb"
    return "handoff"


def first_name(full: str) -> str:
    return (full or "there").split()[0]


def stage_message(stage: str, full_name: str) -> str:
    return STAGE_MESSAGES.get(stage, "Hi {first}, there is an update on your file.").format(first=first_name(full_name))


def missing_docs_text(missing: list[str]) -> str:
    return "; ".join(REQUIRED_DOCS[m] for m in missing if m in REQUIRED_DOCS)


def answer(intent: str, stage: str, missing: list[str]) -> str:
    if intent == "status":
        return FAQ["status"].format(stage=STAGE_LABELS.get(stage, stage))
    if intent == "documents":
        return FAQ["documents"].format(missing=missing_docs_text(missing)) if missing else FAQ["documents_none"]
    if intent in FAQ:
        return FAQ[intent]
    return FAQ["handoff"]
