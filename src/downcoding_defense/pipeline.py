# SPDX-License-Identifier: AGPL-3.0-only

"""Detection pipeline composition.

  raw 835
    -> parse_835            (T7)
    -> deidentify           (T8)  PHI split off here; nothing below sees it
    -> detect_downcoding    (T8)  deterministic rules
    -> classify_edge_cases  (T9)  LLM, only on what rules left alone
    -> generate_letter      (T10) per downcode
    -> AnalysisResult

The worker (T12) calls analyze(), persists letters to get tracking IDs, then
calls pdf.build_packet_html() with those URLs. analyze() owns no DB or I/O, so
it is fully testable in mock mode.

benchmark_rows are de-identified aggregates ready for the benchmark schema —
they carry payer + CPT pair + counts only. The worker still calls
assert_no_identifying_fields() before insert as a second guard.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Callable, Final, Optional

from downcoding_defense.deidentify import DeidentifiedClaim, deidentify
from downcoding_defense.letter_generator import GeneratedLetter, generate_letter
from downcoding_defense.llm_classifier import classify_edge_cases
from downcoding_defense.models import Downcode
from downcoding_defense.parse_835 import parse_835
from downcoding_defense.rules import detect_downcoding

# Cost circuit breaker. Each downcode costs one Opus letter-generation call
# (letter_generator.generate_letter), so spend scales with letter count. A
# pathological or abusive 835 (tens of thousands of claims) could otherwise run
# up an unbounded Vertex bill silently. Above the ceiling we fail loud so the
# run dead-letters and alarms — matching the purge-job posture (failures must
# alarm) — for a human to triage or upsell, rather than quietly spending.
#
# The effective ceiling is per-engagement: the worker passes the clinic's plan
# ceiling (plans.letter_ceiling_for). MAX_LETTERS_PER_RUN is the fallback used
# when analyze() is called without a plan (tests, evals, direct calls) — a
# generous default that only trips on runaway files. Tune via env.
MAX_LETTERS_PER_RUN: Final = int(os.getenv("MAX_LETTERS_PER_RUN", "500"))

# Progress callback: (stage, done, total). `stage` is a coarse phase key the run
# page maps to plain language; done/total are only meaningful during "drafting"
# (the slow per-letter phase) where they drive a determinate bar. The callback is
# best-effort and synchronous — analyze() runs in a worker thread, so the worker
# marshals these onto its event loop. Carries no PHI (counts and a phase only).
ProgressFn = Callable[[str, int, int], None]

STAGE_PARSING: Final = "parsing"
STAGE_DETECTING: Final = "detecting"
STAGE_DRAFTING: Final = "drafting"


def _noop_progress(stage: str, done: int, total: int) -> None:
    pass


class LetterBudgetExceeded(Exception):
    """A single run would generate more letters than MAX_LETTERS_PER_RUN.

    This is a human-review / upsell signal, not a transient failure: the
    remittance is unusually large and should be priced/approved before we
    spend on it. It propagates out of analyze() so the worker dead-letters
    and alarms instead of generating thousands of letters.
    """


@dataclass(frozen=True)
class BenchmarkRow:
    payer_name: str
    billed_cpt: str
    paid_cpt: str
    claim_count: int
    downcode_count: int
    total_recoverable_cents: int


@dataclass
class AnalysisResult:
    payer_name: str
    payee_name: str
    payee_npi: str | None
    claims_parsed: int
    downcodes: list[Downcode]
    letters: list[GeneratedLetter]
    benchmark_rows: list[BenchmarkRow] = field(default_factory=list)

    @property
    def total_recoverable_cents(self) -> int:
        return sum(d.recoverable_estimate_cents for d in self.downcodes)


def _classifier_downcodes(
    deid_by_id: dict[str, DeidentifiedClaim],
    flagged: set[str],
    payer_name: str,
) -> list[Downcode]:
    verdicts = classify_edge_cases(list(deid_by_id.values()), flagged)
    out: list[Downcode] = []
    for v in verdicts:
        claim = deid_by_id.get(v.claim_surrogate_id)
        if claim is None or v.line_index >= len(claim.service_lines):
            continue
        line = claim.service_lines[v.line_index]
        out.append(
            Downcode(
                claim_surrogate_id=v.claim_surrogate_id,
                payer_name=payer_name,
                billed_procedure=v.billed_procedure,
                paid_procedure=v.paid_procedure,
                billed_charge_cents=line.billed_charge_cents,
                paid_cents=line.paid_cents,
                recoverable_estimate_cents=max(
                    0, line.billed_charge_cents - line.paid_cents
                ),
                confidence_bp=v.confidence_bp,
                rule_id="classifier_v1",
                rationale=v.rationale,
            )
        )
    return out


def _benchmark_rows(
    payer_name: str, claims_parsed: int, downcodes: list[Downcode]
) -> list[BenchmarkRow]:
    by_pair: dict[tuple[str, str], list[Downcode]] = {}
    for d in downcodes:
        by_pair.setdefault((d.billed_procedure, d.paid_procedure), []).append(d)
    return [
        BenchmarkRow(
            payer_name=payer_name,
            billed_cpt=billed,
            paid_cpt=paid,
            claim_count=claims_parsed,
            downcode_count=len(group),
            total_recoverable_cents=sum(d.recoverable_estimate_cents for d in group),
        )
        for (billed, paid), group in sorted(by_pair.items())
    ]


def analyze(
    raw: bytes | str,
    *,
    max_letters: int | None = None,
    on_progress: Optional[ProgressFn] = None,
) -> AnalysisResult:
    progress = on_progress or _noop_progress

    progress(STAGE_PARSING, 0, 0)
    remittance = parse_835(raw)
    deid, identifiers = deidentify(remittance)
    deid_by_id = {c.surrogate_id: c for c in deid}

    progress(STAGE_DETECTING, 0, 0)
    rule_downcodes = detect_downcoding(remittance)
    flagged = {d.claim_surrogate_id for d in rule_downcodes}

    extra = _classifier_downcodes(deid_by_id, flagged, remittance.payer_name)
    downcodes = rule_downcodes + extra

    ceiling = MAX_LETTERS_PER_RUN if max_letters is None else max_letters
    if len(downcodes) > ceiling:
        raise LetterBudgetExceeded(
            f"run would generate {len(downcodes)} letters, exceeding the "
            f"ceiling of {ceiling}; flag for review/upsell before processing "
            "this remittance"
        )

    # The slow phase: one Opus call per downcode. Report after each so the run
    # page can show "Drafting appeal N of M" against a real denominator.
    total = len(downcodes)
    progress(STAGE_DRAFTING, 0, total)
    letters: list[GeneratedLetter] = []
    for i, d in enumerate(downcodes):
        letters.append(generate_letter(d, identifiers[d.claim_surrogate_id]))
        progress(STAGE_DRAFTING, i + 1, total)

    return AnalysisResult(
        payer_name=remittance.payer_name,
        payee_name=remittance.payee_name,
        payee_npi=remittance.payee_npi,
        claims_parsed=len(remittance.claims),
        downcodes=downcodes,
        letters=letters,
        benchmark_rows=_benchmark_rows(
            remittance.payer_name, len(remittance.claims), downcodes
        ),
    )
