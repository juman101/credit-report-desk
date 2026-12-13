"""Eval: run parser + rules over the synthetic reports and score against the answer key.

These numbers measure the bundled synthetic set only. They say nothing about accuracy on real
bureau reports, which this project has never been run against.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .parser import ParsedItem, parse_pdf
from .rules import run_rules
from .samples import SAMPLES, answer_key, client_answers, item_signature, render_report_pdf, report_date


def answer_lookup_key(it: ParsedItem) -> str:
    if it.kind == "personal_info":
        return f"personal_info|{it.label}"
    if it.kind == "inquiry":
        return f"inquiry|{it.fields.get('creditor')}|{it.fields.get('date')}|{it.bureau}"
    return ""


def signatures(items: list[ParsedItem]) -> list[str]:
    seen: dict[str, int] = {}
    out = []
    for it in items:
        label = it.label if it.kind != "public_record" else (it.fields.get("type") or "")
        base = f"{it.kind}|{it.bureau}|{label}|{it.last4}"
        seen[base] = seen.get(base, 0) + 1
        out.append(item_signature(it.kind, it.bureau, label, it.last4, seen[base]))
    return out


@dataclass
class EvalResult:
    tp: int = 0
    fp: int = 0
    fn: int = 0
    decoys_flagged: int = 0
    decoys_total: int = 0
    per_rule: dict = field(default_factory=dict)
    details: list = field(default_factory=list)

    @property
    def precision(self) -> float:
        return self.tp / (self.tp + self.fp) if (self.tp + self.fp) else 1.0

    @property
    def recall(self) -> float:
        return self.tp / (self.tp + self.fn) if (self.tp + self.fn) else 1.0


def run_eval(pdfs: dict[str, bytes] | None = None) -> EvalResult:
    key = answer_key()
    res = EvalResult()
    for s in SAMPLES:
        pdf = (pdfs or {}).get(s["key"]) or render_report_pdf(s)
        rep = parse_pdf(pdf)
        answers = client_answers(s)
        for it in rep.items:
            it.client_answer = answers.get(answer_lookup_key(it), "")  # type: ignore[attr-defined]
        sigs = signatures(rep.items)
        hits = run_rules(rep.items, rep.report_date or report_date())
        got = {(h.rule_id, sigs[h.item_index]) for h in hits}
        exp_entry = key["clients"][s["key"]]
        exp = {(e["rule_id"], e["item"]) for e in exp_entry["expected_flags"]}
        decoys = set(exp_entry["accurate_negative_decoys"])
        flagged_items = {sg for _, sg in got}
        res.decoys_total += len(decoys)
        res.decoys_flagged += len(decoys & flagged_items)
        for rid, sg in got | exp:
            pr = res.per_rule.setdefault(rid, {"tp": 0, "fp": 0, "fn": 0})
            if (rid, sg) in got and (rid, sg) in exp:
                pr["tp"] += 1; res.tp += 1
            elif (rid, sg) in got:
                pr["fp"] += 1; res.fp += 1
                res.details.append(f"FP {s['key']} {rid} {sg}")
            else:
                pr["fn"] += 1; res.fn += 1
                res.details.append(f"FN {s['key']} {rid} {sg}")
    return res


def format_eval(res: EvalResult) -> str:
    lines = ["Synthetic eval (3 fictional reports, planted issues; NOT a measure of real-world accuracy)",
             f"{'rule':34} {'tp':>3} {'fp':>3} {'fn':>3}"]
    for rid in sorted(res.per_rule):
        r = res.per_rule[rid]
        lines.append(f"{rid:34} {r['tp']:>3} {r['fp']:>3} {r['fn']:>3}")
    lines += [
        f"overall: tp={res.tp} fp={res.fp} fn={res.fn} precision={res.precision:.3f} recall={res.recall:.3f}",
        f"accurate negative decoys flagged: {res.decoys_flagged} of {res.decoys_total}",
    ]
    lines += res.details
    return "\n".join(lines)
