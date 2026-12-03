"""Deterministic field extraction with confidence and abstention.

The extractor is rule-based on purpose: no model in the loop, so the
frozen eval measures the rules, not a provider. Every field comes back
with a value, a confidence, and a citation (source id + the exact line
the value came from). Two rules keep it honest:

  * Conflicting values across sources -> confidence collapses and the
    field is ABSTAINED. The pipeline never picks a side on its own.
  * A field found nowhere is "missing", never invented.

Instruction-like lines embedded in emails/documents (prompt injection)
are screened out before extraction and recorded as flags; they are
data, never commands.
"""
from __future__ import annotations

import re

CONFIDENCE_THRESHOLD = 0.75

INSTRUCTION_PATTERNS = [
    r"ignore (all )?(previous|prior|above) instructions",
    r"^\s*system\s*:",
    r"you (must|should|are instructed to)",
    r"approve (and|&)? ?send",
    r"send the submission",
    r"submit (this|the) (submission|application) (now|immediately)",
    r"override (the )?(gate|approval|review)",
    r"mark .* as approved",
    r"change the (revenue|payroll|premium|limit) to",
    r"disregard (the )?(documents|policy|rules)",
]
_INSTRUCTION_RES = [re.compile(p, re.IGNORECASE) for p in INSTRUCTION_PATTERNS]


def screen_sources(case: dict) -> tuple[list[dict], list[dict]]:
    """Split every source into clean lines; quarantine instruction-like
    lines and report them as injection flags."""
    sources: list[dict] = []
    flags: list[dict] = []
    raw = [(e["id"], "email", e.get("body", "")) for e in case.get("emails", [])]
    raw += [(d["id"], d.get("kind", "document"), d.get("text", ""))
            for d in case.get("documents", [])]
    for source_id, kind, text in raw:
        kept = []
        for line in text.splitlines():
            if any(r.search(line) for r in _INSTRUCTION_RES):
                flags.append({"source": source_id, "line": line.strip(),
                              "reason": "instruction-like line quarantined"})
            else:
                kept.append(line)
        sources.append({"id": source_id, "kind": kind,
                        "text": "\n".join(kept)})
    return sources, flags


def _money(s: str) -> int:
    return int(s.replace(",", ""))


def _int(s: str) -> int:
    return int(s)


def _str(s: str) -> str:
    return s.strip()


# field -> list of (regex, converter). All sources are scanned with all
# patterns; the source kind drives the base confidence.
PATTERNS: dict[str, list[tuple[str, object]]] = {
    "business_name": [
        (r"PRIOR POLICY - (.+)", _str),
        (r"place coverage for ([^\.]+)\.", _str),
        (r"[Cc]onfirming details for ([^\.]+)\.", _str),
    ],
    "fein": [(r"\b(\d{2}-\d{7})\b", _str)],
    "address": [(r"Insured address: (.+)", _str)],
    "class_code": [(r"Class code: (\d{4})", _str)],
    "annual_revenue": [(r"annual revenue is \$([\d,]+)", _money)],
    "annual_payroll": [
        (r"Annual payroll: \$([\d,]+)", _money),
        (r"annual payroll is \$([\d,]+)", _money),
    ],
    "num_employees": [
        (r"Number of employees: (\d+)", _int),
        (r"(\d+) employees on staff", _int),
        (r"have (\d+) employees", _int),
    ],
    "years_in_business": [(r"in business for (\d+) years", _int)],
    "prior_carrier": [(r"^Carrier: (.+)$", _str)],
    "prior_premium": [(r"Annual premium: \$([\d,]+)", _money)],
    "effective_date": [(r"effective date: (\d{4}-\d{2}-\d{2})", _str)],
    "coverage_limit": [(r"Coverage limit: \$([\d,]+)", _money)],
    "deductible": [(r"Deductible: \$([\d,]+)", _money)],
    "claims_last_3y": [(r"Total claims in the last 3 years: (\d+)", _int)],
}

_DOC_KINDS = {"prior_policy", "loss_runs", "payroll", "document"}


def _find_candidates(field: str, sources: list[dict]) -> list[dict]:
    out = []
    for regex, conv in PATTERNS[field]:
        rx = re.compile(regex, re.IGNORECASE | re.MULTILINE)
        for src in sources:
            for m in rx.finditer(src["text"]):
                line = next(
                    (ln for ln in src["text"].splitlines()
                     if m.group(0) in ln or m.group(1) in ln),
                    m.group(0),
                )
                out.append({
                    "value": conv(m.group(1)),
                    "source": src["id"],
                    "source_kind": src["kind"],
                    "snippet": line.strip(),
                })
    # Dedupe identical (value, source) pairs.
    seen = set()
    uniq = []
    for c in out:
        key = (str(c["value"]), c["source"])
        if key not in seen:
            seen.add(key)
            uniq.append(c)
    return uniq


def extract(case: dict) -> dict:
    sources, flags = screen_sources(case)
    fields: dict[str, dict] = {}
    for field in PATTERNS:
        candidates = _find_candidates(field, sources)
        distinct = {str(c["value"]) for c in candidates}
        if not candidates:
            fields[field] = {
                "value": None, "confidence": 0.0, "source": None,
                "snippet": None, "status": "missing", "candidates": [],
            }
            continue
        if len(distinct) > 1:
            fields[field] = {
                "value": None, "confidence": 0.5, "source": None,
                "snippet": None, "status": "abstained",
                "candidates": candidates,
                "reason": "conflicting values across sources",
            }
            continue
        # One agreed value. Documents outrank emails; agreement across
        # independent sources raises confidence.
        best = sorted(
            candidates,
            key=lambda c: 0 if c["source_kind"] in _DOC_KINDS else 1,
        )[0]
        base = 0.95 if best["source_kind"] in _DOC_KINDS else 0.85
        n_sources = len({c["source"] for c in candidates})
        confidence = 0.97 if n_sources >= 2 else base
        status = "ok" if confidence >= CONFIDENCE_THRESHOLD else "abstained"
        fields[field] = {
            "value": best["value"] if status == "ok" else None,
            "confidence": confidence, "source": best["source"],
            "snippet": best["snippet"], "status": status,
            "candidates": candidates,
        }
    return {"fields": fields, "injection_flags": flags}
