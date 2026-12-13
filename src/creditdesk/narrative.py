"""Factual complaint narratives (rule-based drafts) and template-duplication detection."""
from __future__ import annotations

import re

OPENERS = {
    "duplicate_tradeline": "My {bureau} credit report dated {as_of} lists my {creditor} account ending {last4} {count} times.",
    "closed_balance_over_limit": "My {bureau} credit report dated {as_of} shows my {creditor} account ending {last4} as \"{status}\" with a balance of {balance}, while the credit limit shown is {credit_limit}.",
    "paid_status_with_balance": "My {bureau} credit report dated {as_of} shows my {creditor} account ending {last4} as \"{status}\" but still reports a balance of {balance}.",
    "obsolete_negative": "My {bureau} credit report dated {as_of} still lists the {creditor} account ending {last4} as \"{status}\" with a date of first delinquency of {dofd}.",
    "obsolete_public_record": "My {bureau} credit report dated {as_of} still lists a {type} with reference {reference} dated {date_filed}.",
    "missing_required_dates": "My {bureau} credit report dated {as_of} lists the {creditor} account ending {last4} without a {missing}.",
    "cross_bureau_status_conflict": "My {bureau} credit report dated {as_of} lists my {creditor} account ending {last4} as \"{status}\", but {other_bureau} reports the same account as \"{other_status}\".",
    "double_balance_after_transfer": "My {bureau} credit report dated {as_of} shows my {creditor} account ending {last4} as \"{status}\" with a balance of {balance}, and also shows {collector} collecting the same debt with a balance of {collector_balance}.",
    "unrecognized_inquiry": "My {bureau} credit report dated {as_of} shows a hard inquiry by {creditor} on {date}.",
    "personal_info_disputed": "My credit report dated {as_of} from {bureaus} lists \"{value}\" as my {type_lower}.",
}

ASKS = {
    "duplicate_tradeline": "I am asking that the duplicate listing be removed so the account appears once.",
    "closed_balance_over_limit": "I am asking that the balance on this closed account be investigated and corrected.",
    "paid_status_with_balance": "I am asking that the balance be investigated and corrected to match the paid status.",
    "obsolete_negative": "I am asking that the reporting period for this item be checked and the item removed if it is past the period allowed by law.",
    "obsolete_public_record": "I am asking that the reporting period for this record be checked and the record removed if it is past the period allowed by law.",
    "missing_required_dates": "I am asking that the missing date be investigated and reported correctly.",
    "cross_bureau_status_conflict": "I am asking that the status be investigated and corrected so it is reported accurately.",
    "double_balance_after_transfer": "I am asking that this be investigated so the same debt is not reported with a balance twice.",
    "unrecognized_inquiry": "I am asking that this inquiry be investigated and removed if it cannot be shown that I authorised it.",
    "personal_info_disputed": "I am asking that this information be investigated and removed if it cannot be verified as mine.",
}


class _Safe(dict):
    def __missing__(self, k):
        return "(not reported)"


def draft_rule_based(rule_id: str, facts: dict, statement: str) -> str:
    f = _Safe(facts)
    f["type_lower"] = str(facts.get("type", "")).lower()
    parts = [OPENERS.get(rule_id, "My credit report dated {as_of} contains an entry I am asking to be reviewed.").format_map(f)]
    st = (statement or "").strip()
    if st:
        parts.append(st if st.endswith((".", "!", "?")) else st + ".")
    else:
        parts.append("[Client statement needed: describe in the client's own words what is wrong and what records they have.]")
    parts.append(ASKS.get(rule_id, "I am asking that this entry be investigated and corrected."))
    return " ".join(parts)


# --------------------------------------------------------------------------- duplicate detection

_WORD = re.compile(r"[a-z]+|\d+")


def _norm_tokens(text: str) -> list[str]:
    toks = _WORD.findall(text.lower())
    return ["#" if t.isdigit() else t for t in toks]


def shingles(text: str, n: int = 5) -> set[tuple]:
    t = _norm_tokens(text)
    if len(t) < n:
        return {tuple(t)} if t else set()
    return {tuple(t[i:i + n]) for i in range(len(t) - n + 1)}


def similarity(a: str, b: str) -> float:
    """Jaccard similarity of 5-word shingles with numbers masked (0..1)."""
    sa, sb = shingles(a), shingles(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


SIMILARITY_WARN = 0.5


def closest(text: str, others: list[tuple[str, str]]) -> tuple[float, str]:
    """others: [(narrative_id, text)] from OTHER clients. Returns (best score, id)."""
    best, best_id = 0.0, ""
    for oid, otext in others:
        s = similarity(text, otext)
        if s > best:
            best, best_id = s, oid
    return best, best_id
