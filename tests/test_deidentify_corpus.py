"""Corpus-wide de-identification guard.

The non-negotiable compliance invariant (CLAUDE.md): NOTHING with PHI may cross
into an LLM call. `deidentify()` splits each parsed claim into a DeidentifiedClaim
(safe to send to Vertex/Claude) and a local-only ClaimIdentifiers (PHI, templated
back after the model returns).

This walks every parseable file in the 835 corpus, pulls the actual PHI out of the
parsed remittance, and asserts none of it appears anywhere in the serialized
de-identified payload — while the real detection signal (procedure codes, CARC
codes, payer) is preserved. As the corpus grows, this coverage grows with it.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from downcoding_defense.deidentify import deidentify
from downcoding_defense.parse_835 import parse_835

FIXTURES = Path(__file__).parent / "fixtures"
MANIFEST = FIXTURES / "corpus" / "manifest.json"


def _parseable_cases() -> list[dict[str, Any]]:
    data = json.loads(MANIFEST.read_text())
    return [c for c in data["cases"] if c["parse"].get("ok", True)]


CASES = _parseable_cases()


def _phi_strings(rem: Any) -> set[str]:
    """Every PHI token that must not survive de-identification."""
    phi: set[str] = set()
    for claim in rem.claims:
        for value in (
            claim.patient_name,
            claim.member_id,
            claim.patient_control_number,
            claim.payer_claim_control_number,
        ):
            if value:
                phi.add(value)
                # Names are "FIRST LAST"; guard each token too.
                phi.update(value.split())
        for line in claim.service_lines:
            if line.service_date:
                phi.add(line.service_date)
    # Empty strings would trivially substring-match everything.
    return {p for p in phi if p}


@pytest.mark.parametrize("case", CASES, ids=[c["file"] for c in CASES])
def test_corpus_file_deidentifies_cleanly(case: dict[str, Any]) -> None:
    rem = parse_835((FIXTURES / case["file"]).read_text())
    deidentified, identifiers = deidentify(rem)

    # The de-identified payload is exactly what would be serialized to the LLM.
    blob = repr(deidentified)
    for phi in _phi_strings(rem):
        assert phi not in blob, f"{case['file']}: PHI {phi!r} leaked into de-identified payload"

    # The local-only identifier map carries the PHI (so it can be templated back),
    # one entry per claim, keyed by the same surrogate ids as the claims.
    assert len(deidentified) == len(rem.claims)
    assert len(identifiers) == len(rem.claims)
    assert {c.surrogate_id for c in deidentified} == set(identifiers)


@pytest.mark.parametrize("case", CASES, ids=[c["file"] for c in CASES])
def test_corpus_file_preserves_detection_signal(case: dict[str, Any]) -> None:
    """De-identification must strip PHI without gutting the signal the LLM needs."""
    rem = parse_835((FIXTURES / case["file"]).read_text())
    deidentified, _ = deidentify(rem)

    for original, deid in zip(rem.claims, deidentified):
        assert deid.payer_name == rem.payer_name
        assert deid.claim_filing_indicator == original.claim_filing_indicator
        assert len(deid.service_lines) == len(original.service_lines)
        for o_line, d_line in zip(original.service_lines, deid.service_lines):
            assert d_line.paid_procedure == o_line.paid_procedure
            assert d_line.billed_procedure == o_line.billed_procedure
            assert d_line.billed_charge_cents == o_line.billed_charge_cents
        assert deid.carc_codes == [a.reason_code for a in original.adjustments]


def test_corpus_exercises_real_phi() -> None:
    """Guard the guard: confirm the corpus actually contains PHI to strip, so the
    leak assertions above are not vacuously passing over empty inputs."""
    seen = set()
    for case in CASES:
        rem = parse_835((FIXTURES / case["file"]).read_text())
        seen |= _phi_strings(rem)
    # Names, member ids, control numbers, and service dates across the corpus.
    assert len(seen) > 50, f"corpus PHI surface unexpectedly small: {len(seen)} tokens"
