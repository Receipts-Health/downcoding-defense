# SPDX-License-Identifier: AGPL-3.0-only

"""Edge-case downcoding classifier (claude-haiku via Vertex).

The rules engine handles the unambiguous case (same-family E/M downcode). This
classifier looks at the *remaining* procedure changes the rules left alone —
cross-family swaps, unusual repricing — and asks the model whether they look
like downcoding worth appealing.

It only ever runs on claims that rules did NOT flag, so it adds coverage
without contradicting the deterministic path. It stays conservative: anything
below a confidence floor is dropped, because a false positive is reputation
damage.

Operates on de-identified claims only. In mock mode it returns no additions,
so the offline pipeline yields exactly the rule-based downcodes.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from downcoding_defense import llm
from downcoding_defense.deidentify import DeidentifiedClaim

# Confidence floor (basis points) for surfacing a classifier-found downcode.
CLASSIFIER_THRESHOLD_BP = 7500

_SYSTEM = """You are a medical-coding auditor reviewing Medicare Advantage 835 \
remittance lines for downcoding. You are given de-identified service lines where \
the payer adjudicated a different procedure code than was billed. For each, decide \
whether it is likely downcoding (payer reduced the service level/value without \
medical justification) that a provider could appeal.

Return ONLY JSON: {"verdicts":[{"surrogate_id":"...","line_index":0,\
"is_downcode":true,"confidence_bp":8200,"rationale":"..."}]}. confidence_bp is \
0-10000. Be conservative: when unsure, set is_downcode false. Never invent codes."""


@dataclass(frozen=True)
class ClassifierVerdict:
    claim_surrogate_id: str
    line_index: int
    billed_procedure: str
    paid_procedure: str
    confidence_bp: int
    rationale: str


def _candidate_lines(
    claims: list[DeidentifiedClaim],
    already_flagged: set[str],
) -> list[tuple[str, int, str, str]]:
    """(surrogate_id, line_index, billed, paid) for procedure-changed lines on
    claims the rules did not already flag."""
    out: list[tuple[str, int, str, str]] = []
    for claim in claims:
        if claim.surrogate_id in already_flagged:
            continue
        for idx, line in enumerate(claim.service_lines):
            if line.billed_procedure != line.paid_procedure:
                out.append(
                    (claim.surrogate_id, idx, line.billed_procedure, line.paid_procedure)
                )
    return out


def classify_edge_cases(
    claims: list[DeidentifiedClaim],
    already_flagged: set[str],
) -> list[ClassifierVerdict]:
    candidates = _candidate_lines(claims, already_flagged)
    if not candidates:
        return []

    user = json.dumps(
        {
            "lines": [
                {
                    "surrogate_id": sid,
                    "line_index": idx,
                    "billed_procedure": billed,
                    "paid_procedure": paid,
                }
                for (sid, idx, billed, paid) in candidates
            ]
        }
    )

    raw = llm.call(
        system=_SYSTEM,
        user=user,
        model=llm.MODEL_HAIKU,
        max_tokens=1024,
        # Conservative mock: no additional downcodes beyond the rules.
        mock='{"verdicts":[]}',
    )

    try:
        parsed = json.loads(raw)
        verdicts_raw = parsed.get("verdicts", [])
    except (json.JSONDecodeError, AttributeError):
        return []

    by_key = {(sid, idx): (billed, paid) for (sid, idx, billed, paid) in candidates}
    verdicts: list[ClassifierVerdict] = []
    for v in verdicts_raw:
        if not v.get("is_downcode"):
            continue
        conf = int(v.get("confidence_bp", 0))
        if conf < CLASSIFIER_THRESHOLD_BP:
            continue
        key = (v.get("surrogate_id"), int(v.get("line_index", -1)))
        if key not in by_key:
            continue
        billed, paid = by_key[key]
        verdicts.append(
            ClassifierVerdict(
                claim_surrogate_id=key[0],
                line_index=key[1],
                billed_procedure=billed,
                paid_procedure=paid,
                confidence_bp=conf,
                rationale=str(v.get("rationale", "")),
            )
        )
    return verdicts
