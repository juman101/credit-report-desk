"""Deterministic rules engine driven by rules.yaml.

Every hit carries evidence: the report page and the exact text lines the conclusion rests on.
Rules only fire on internal inconsistencies, legal reporting-period limits, or the client's own
explicit answer. They do not judge whether a negative item "should" be there.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from importlib import resources
from typing import Any, Callable, Iterable, Protocol

import yaml


class ItemLike(Protocol):
    kind: str
    label: str
    bureau: str
    fields: dict
    page: int
    source_lines: list


@dataclass
class Rule:
    id: str
    check: str
    category: str
    title: str
    explanation: str
    enabled: bool = True
    params: dict = field(default_factory=dict)


@dataclass
class RuleHit:
    rule_id: str
    category: str
    title: str
    item_index: int
    explanation: str
    evidence: list[dict]
    facts: dict


def load_rules(text: str | None = None) -> list[Rule]:
    if text is None:
        text = resources.files("creditdesk").joinpath("rules.yaml").read_text()
    data = yaml.safe_load(text)
    rules = []
    for r in data.get("rules", []):
        if r["check"] not in CHECKS:
            raise ValueError(f"Rule {r['id']} names unknown check {r['check']}")
        if r["category"] not in ("inaccurate", "incomplete", "outdated", "duplicate"):
            raise ValueError(f"Rule {r['id']} has unknown category {r['category']}")
        rules.append(Rule(id=r["id"], check=r["check"], category=r["category"], title=r["title"],
                          explanation=" ".join(r["explanation"].split()), enabled=r.get("enabled", True),
                          params=r.get("params") or {}))
    return rules


# --------------------------------------------------------------------------- helpers

def _money(v) -> str:
    return "not reported" if v is None else f"${v:,.0f}"


def _last4(it: ItemLike) -> str:
    return (it.fields.get("account_number") or "")[-4:]


def _has_word(text: str | None, words: Iterable[str]) -> bool:
    t = (text or "").lower()
    return any(w in t for w in words)


def _ev(it: ItemLike, *prefixes: str) -> list[dict]:
    """Evidence lines from an item; only lines starting with the given field prefixes (all if none)."""
    lines = it.source_lines
    if prefixes:
        head = [ln for ln in lines if ln.startswith(("Creditor:", "Account Number:", "Bureau:", "Type:", "Reference:"))]
        pick = [ln for ln in lines if ln.startswith(prefixes)]
        lines = head + [ln for ln in pick if ln not in head]
    return [{"page": it.page, "text": ln} for ln in lines]


def _tl_facts(it: ItemLike) -> dict:
    f = it.fields
    return {
        "creditor": f.get("creditor") or it.label, "last4": _last4(it), "bureau": it.bureau,
        "status": f.get("status") or "", "balance": _money(f.get("balance")),
        "credit_limit": _money(f.get("credit_limit")), "date_opened": f.get("date_opened") or "not reported",
        "dofd": f.get("dofd") or "not reported",
    }


def _add_years(d: date, years: int) -> date:
    try:
        return d.replace(year=d.year + years)
    except ValueError:  # 29 Feb
        return d.replace(year=d.year + years, day=28)


CheckFn = Callable[[list, Rule, date], list[tuple[int, list[dict], dict]]]


# --------------------------------------------------------------------------- checks

def duplicate_tradeline(items, rule, as_of):
    out, seen = [], {}
    for i, it in enumerate(items):
        if it.kind != "tradeline":
            continue
        f = it.fields
        key = (it.bureau.lower(), (f.get("creditor") or "").lower(), _last4(it), f.get("date_opened"),
               (f.get("account_type") or "").lower())
        if not key[2]:
            continue
        seen.setdefault(key, []).append(i)
    for idxs in seen.values():
        if len(idxs) < 2:
            continue
        first = items[idxs[0]]
        for j in idxs[1:]:
            it = items[j]
            facts = _tl_facts(it) | {"count": len(idxs)}
            ev = _ev(first, "Date Opened:") + _ev(it, "Date Opened:")
            out.append((j, ev, facts))
    return out


def closed_balance_over_limit(items, rule, as_of):
    out = []
    exempt = rule.params.get("exempt_status_words", [])
    for i, it in enumerate(items):
        if it.kind != "tradeline":
            continue
        f = it.fields
        status = f.get("status") or ""
        bal, lim = f.get("balance"), f.get("credit_limit")
        if "closed" in status.lower() and not _has_word(status, exempt) and bal is not None and lim and bal > lim:
            out.append((i, _ev(it, "Status:", "Balance:", "Credit Limit:"), _tl_facts(it)))
    return out


def paid_status_with_balance(items, rule, as_of):
    out = []
    words = rule.params.get("paid_words", ["paid"])
    for i, it in enumerate(items):
        if it.kind != "tradeline":
            continue
        f = it.fields
        if _has_word(f.get("status"), words) and (f.get("balance") or 0) > 0:
            out.append((i, _ev(it, "Status:", "Balance:"), _tl_facts(it)))
    return out


def obsolete_negative(items, rule, as_of):
    out = []
    years = int(rule.params.get("years", 7))
    grace = int(rule.params.get("grace_days", 180))
    for i, it in enumerate(items):
        if it.kind != "tradeline":
            continue
        dofd = it.fields.get("dofd")
        if not dofd:
            continue
        limit = _add_years(date.fromisoformat(dofd) + timedelta(days=grace), years)
        if as_of > limit:
            facts = _tl_facts(it) | {"limit_date": limit.isoformat(), "as_of": as_of.isoformat()}
            out.append((i, _ev(it, "Status:", "Date of First Delinquency:"), facts))
    return out


def obsolete_public_record(items, rule, as_of):
    out = []
    for i, it in enumerate(items):
        if it.kind != "public_record":
            continue
        f = it.fields
        filed = f.get("date_filed")
        if not filed:
            continue
        is_bk = "bankrupt" in (f.get("type") or "").lower()
        years = int(rule.params.get("bankruptcy_years" if is_bk else "other_years", 10 if is_bk else 7))
        limit = _add_years(date.fromisoformat(filed), years)
        if as_of > limit:
            facts = {"type": f.get("type"), "reference": f.get("reference") or "", "bureau": it.bureau,
                     "date_filed": filed, "years": years, "limit_date": limit.isoformat(),
                     "as_of": as_of.isoformat(), "creditor": f.get("type"), "last4": f.get("reference") or ""}
            out.append((i, _ev(it, "Date Filed:", "Status:"), facts))
    return out


def missing_required_dates(items, rule, as_of):
    out = []
    derog = rule.params.get("derogatory_words", ["collection", "charge"])
    for i, it in enumerate(items):
        if it.kind != "tradeline":
            continue
        f = it.fields
        missing = []
        if not f.get("date_opened"):
            missing.append("date opened")
        if _has_word(f.get("status"), derog) and not f.get("dofd"):
            missing.append("date of first delinquency")
        if missing:
            out.append((i, _ev(it, "Status:", "Date Opened:", "Date of First Delinquency:"),
                        _tl_facts(it) | {"missing": ", ".join(missing)}))
    return out


def cross_bureau_status_conflict(items, rule, as_of):
    out = []
    derog = rule.params.get("derogatory_words", [])
    pos = rule.params.get("positive_words", [])
    groups: dict[tuple, list[int]] = {}
    for i, it in enumerate(items):
        if it.kind == "tradeline" and _last4(it):
            groups.setdefault(((it.fields.get("creditor") or "").lower(), _last4(it)), []).append(i)
    for idxs in groups.values():
        bureaus = {items[i].bureau for i in idxs}
        if len(bureaus) < 2:
            continue
        bad = [i for i in idxs if _has_word(items[i].fields.get("status"), derog)]
        good = [i for i in idxs if not _has_word(items[i].fields.get("status"), derog)
                and _has_word(items[i].fields.get("status"), pos)]
        for b in bad:
            others = [g for g in good if items[g].bureau != items[b].bureau]
            if not others:
                continue
            o = items[others[0]]
            facts = _tl_facts(items[b]) | {"other_status": o.fields.get("status"), "other_bureau": o.bureau}
            out.append((b, _ev(items[b], "Status:", "Balance:") + _ev(o, "Status:", "Balance:"), facts))
    return out


def double_balance_after_transfer(items, rule, as_of):
    out = []
    for i, it in enumerate(items):
        if it.kind != "tradeline":
            continue
        f = it.fields
        st = (f.get("status") or "").lower()
        if not (("transfer" in st or "sold" in st) and (f.get("balance") or 0) > 0):
            continue
        for c in items:
            if c is it or c.kind != "tradeline" or c.bureau != it.bureau:
                continue
            oc = (c.fields.get("original_creditor") or "").lower()
            if oc and oc == (f.get("creditor") or "").lower() and (c.fields.get("balance") or 0) > 0:
                facts = _tl_facts(it) | {"collector": c.fields.get("creditor"),
                                         "collector_balance": _money(c.fields.get("balance"))}
                out.append((i, _ev(it, "Status:", "Balance:") + _ev(c, "Original Creditor:", "Balance:"), facts))
                break
    return out


def unrecognized_inquiry(items, rule, as_of):
    out = []
    for i, it in enumerate(items):
        if it.kind == "inquiry" and getattr(it, "client_answer", "") == "not_mine" \
                and (it.fields.get("type") or "").lower() == "hard":
            f = it.fields
            facts = {"creditor": f.get("creditor"), "date": f.get("date"), "bureau": it.bureau, "last4": ""}
            out.append((i, _ev(it), facts))
    return out


def personal_info_disputed(items, rule, as_of):
    out = []
    for i, it in enumerate(items):
        if it.kind == "personal_info" and getattr(it, "client_answer", "") == "not_mine":
            f = it.fields
            facts = {"type": f.get("type"), "value": f.get("value"), "bureaus": f.get("bureaus") or it.bureau,
                     "bureau": it.bureau, "creditor": f.get("type"), "last4": ""}
            out.append((i, _ev(it), facts))
    return out


CHECKS: dict[str, CheckFn] = {
    "duplicate_tradeline": duplicate_tradeline,
    "closed_balance_over_limit": closed_balance_over_limit,
    "paid_status_with_balance": paid_status_with_balance,
    "obsolete_negative": obsolete_negative,
    "obsolete_public_record": obsolete_public_record,
    "missing_required_dates": missing_required_dates,
    "cross_bureau_status_conflict": cross_bureau_status_conflict,
    "double_balance_after_transfer": double_balance_after_transfer,
    "unrecognized_inquiry": unrecognized_inquiry,
    "personal_info_disputed": personal_info_disputed,
}


class _SafeDict(dict):
    def __missing__(self, key):
        return "{" + key + "}"


def run_rules(items: list, as_of: date | None = None, rules: list[Rule] | None = None) -> list[RuleHit]:
    """Run all enabled rules. ``items`` are ParsedItem or ReportItem-like objects."""
    as_of = as_of or date.today()
    rules = rules if rules is not None else load_rules()
    hits: list[RuleHit] = []
    for rule in rules:
        if not rule.enabled:
            continue
        for idx, evidence, facts in CHECKS[rule.check](items, rule, as_of):
            if not evidence:
                continue  # never emit a flag without evidence
            hits.append(RuleHit(rule.id, rule.category, rule.title, idx,
                                rule.explanation.format_map(_SafeDict({k: v for k, v in facts.items()})),
                                evidence, facts))
    return hits
