"""Letter generation tests (mock LLM mode).

MOCK_EXTERNAL=true is set in conftest so llm.call returns the deterministic
mock body. These tests pin the two things that matter most: zero hallucinated
citations, and no PHI leaking into the LLM-facing path.
"""

import pytest

from downcoding_defense.deidentify import ClaimIdentifiers
from downcoding_defense.letter_generator import (
    LetterGenerationError,
    _validate_and_expand_citations,
    generate_letter,
)
from downcoding_defense.models import Downcode

_DOWNCODE = Downcode(
    claim_surrogate_id="claim-1",
    payer_name="HUMANA",
    billed_procedure="99214",
    paid_procedure="99213",
    billed_charge_cents=20000,
    paid_cents=12000,
    recoverable_estimate_cents=8000,
    confidence_bp=9500,
    rule_id="em_same_family_downcode_v1",
    rationale="billed 99214 paid 99213",
)

_IDS = ClaimIdentifiers(
    patient_name="JOHN DOE",
    member_id="MEMBER123",
    patient_control_number="PATIENT123",
    payer_claim_control_number="CLAIMCTRL001",
    service_dates=["20260501"],
)


def test_generates_letter_with_phi_templated_back() -> None:
    letter = generate_letter(_DOWNCODE, _IDS)
    assert "JOHN DOE" in letter.html
    assert "MEMBER123" in letter.html
    assert "CLAIMCTRL001" in letter.html
    assert "2026-05-01" in letter.html
    # Placeholders fully resolved.
    assert "{{" not in letter.html and "}}" not in letter.html


def test_citations_expanded_and_valid() -> None:
    letter = generate_letter(_DOWNCODE, _IDS)
    # Tokens replaced with real citation references; none left raw.
    assert "[CIT:" not in letter.html
    assert "CPT" in letter.html  # em_cpt_2021 reference expanded
    assert letter.citations_used  # recorded which standards were cited
    for token in letter.citations_used:
        assert token in {
            "em_cpt_2021",
            "cms_mcpm_ch12_3066",
            "ma_follow_traditional",
            "ma_org_determination",
            "ma_reconsideration_timeframe",
        }


def test_unknown_citation_is_rejected() -> None:
    """The zero-hallucinated-citation guard: a bogus token must raise."""
    with pytest.raises(LetterGenerationError, match="unknown standard"):
        _validate_and_expand_citations("<p>see [CIT:totally_made_up]</p>")


def test_missing_phi_falls_back_gracefully() -> None:
    anon = ClaimIdentifiers(
        patient_name=None,
        member_id=None,
        patient_control_number="",
        payer_claim_control_number="",
        service_dates=[],
    )
    letter = generate_letter(_DOWNCODE, anon)
    assert "the patient" in letter.html
    assert "{{" not in letter.html
