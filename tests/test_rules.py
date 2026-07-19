from pathlib import Path

from downcoding_defense.deidentify import deidentify
from downcoding_defense.parse_835 import parse_835
from downcoding_defense.rules import detect_downcoding

FIXTURES = Path(__file__).parent / "fixtures"


def _load(name: str) -> str:
    return (FIXTURES / name).read_text()


def test_flags_em_downcode() -> None:
    rem = parse_835(_load("sample_835_downcode.txt"))
    found = detect_downcoding(rem)
    assert len(found) == 1
    dc = found[0]
    assert dc.billed_procedure == "99214"
    assert dc.paid_procedure == "99213"
    assert dc.claim_surrogate_id == "claim-1"
    assert dc.recoverable_estimate_cents == 8000  # 20000 - 12000
    # CARC 45 corroboration bumps confidence above the base 9000.
    assert dc.confidence_bp == 9500


def test_does_not_flag_clean_claim() -> None:
    """False-positive guard: the correctly-paid 99213 must not be flagged."""
    rem = parse_835(_load("sample_835_downcode.txt"))
    found = detect_downcoding(rem)
    flagged_claims = {dc.claim_surrogate_id for dc in found}
    assert "claim-2" not in flagged_claims


def test_clean_only_file_yields_zero() -> None:
    """A fully correctly-coded remittance produces no downcodes (FP rate guard)."""
    rem = parse_835(_load("sample_835_clean.txt"))
    assert detect_downcoding(rem) == []


def test_surrogate_ids_align_with_deidentify() -> None:
    rem = parse_835(_load("sample_835_downcode.txt"))
    deid, identifiers = deidentify(rem)
    found = detect_downcoding(rem)
    dc = found[0]
    # The Downcode's surrogate id maps back to a de-identified claim and its
    # (local-only) identifiers.
    assert any(c.surrogate_id == dc.claim_surrogate_id for c in deid)
    assert identifiers[dc.claim_surrogate_id].patient_name == "JOHN DOE"


def test_deidentified_claims_carry_no_phi() -> None:
    rem = parse_835(_load("sample_835_downcode.txt"))
    deid, _ = deidentify(rem)
    # The de-identified payload (what would go to an LLM) must not contain
    # patient name, member id, or control numbers anywhere in its repr.
    blob = repr(deid)
    for phi in ("JOHN", "DOE", "MEMBER123", "PATIENT123", "CLAIMCTRL001"):
        assert phi not in blob
