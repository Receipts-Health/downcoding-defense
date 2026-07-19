"""Edge-case classifier tests (mock mode = no additions)."""

from downcoding_defense.deidentify import DeidentifiedClaim, DeidentifiedServiceLine
from downcoding_defense.llm_classifier import classify_edge_cases


def _claim(sid: str, billed: str, paid: str) -> DeidentifiedClaim:
    return DeidentifiedClaim(
        surrogate_id=sid,
        payer_name="HUMANA",
        claim_filing_indicator="MC",
        service_lines=[
            DeidentifiedServiceLine(
                paid_procedure=paid,
                billed_procedure=billed,
                billed_charge_cents=30000,
                paid_cents=20000,
                units=1,
            )
        ],
        carc_codes=["45"],
    )


def test_mock_classifier_returns_no_additions() -> None:
    # A cross-family procedure swap the rules would NOT flag.
    claims = [_claim("claim-1", "20610", "20600")]
    verdicts = classify_edge_cases(claims, already_flagged=set())
    assert verdicts == []


def test_classifier_skips_already_flagged_claims() -> None:
    claims = [_claim("claim-1", "99214", "99213")]
    verdicts = classify_edge_cases(claims, already_flagged={"claim-1"})
    assert verdicts == []


def test_classifier_ignores_unchanged_lines() -> None:
    claims = [_claim("claim-1", "99213", "99213")]  # no change
    verdicts = classify_edge_cases(claims, already_flagged=set())
    assert verdicts == []
