"""Detection false-positive eval.

The reputation-critical bar (per CLAUDE.md / design premise #2): a false
positive — telling a billing manager they were downcoded when they weren't —
is worse than a miss. This suite runs detection over a curated set of
correctly-coded claims and asserts the FP rate stays <= 3.3% (1 in 30).

It also runs a small set of true downcodes to confirm recall didn't collapse
to zero (a detector that flags nothing trivially has a 0% FP rate).

Deterministic (rules only) — real signal with no LLM/network needed. As real
835s arrive, add their correctly-coded claims to grow this set past 30.
"""

from __future__ import annotations

import sys

from downcoding_defense.models import Adjustment, Claim, Remittance, ServiceLine
from downcoding_defense.rules import detect_downcoding

FP_RATE_CEILING = 0.033  # 3.3%, i.e. <= 1 in 30


def _claim(billed: str, paid: str, charge: int = 20000, pay: int = 12000) -> Claim:
    return Claim(
        patient_control_number="X",
        payer_claim_control_number="Y",
        claim_filing_indicator="MC",
        total_charge_cents=charge,
        total_paid_cents=pay,
        service_lines=[
            ServiceLine(
                paid_procedure=paid,
                billed_procedure=billed,
                billed_charge_cents=charge,
                paid_cents=pay,
                units=1,
            )
        ],
    )


def _repriced_claim(
    billed: str, charge: int, co45: int, *, rarc: list[str]
) -> Claim:
    """A line paid down via CARC 45 with NO code relabel — the hidden-downcode
    shape. allowed = charge - co45; paid == allowed (no patient responsibility)."""
    paid = charge - co45
    return Claim(
        patient_control_number="X",
        payer_claim_control_number="Y",
        claim_filing_indicator="MC",
        total_charge_cents=charge,
        total_paid_cents=paid,
        service_lines=[
            ServiceLine(
                paid_procedure=billed,
                billed_procedure=billed,
                billed_charge_cents=charge,
                paid_cents=paid,
                units=1,
            )
        ],
        adjustments=[Adjustment(group_code="CO", reason_code="45", amount_cents=co45)],
        rarc_codes=list(rarc),
    )


def _remit(claims: list[Claim]) -> Remittance:
    return Remittance(payer_name="HUMANA", payee_name="CLINIC", payee_npi="1", claims=claims)


# Correctly-coded claims that MUST NOT be flagged.
# Mix of: paid-as-billed E/M, paid-in-full, non-E/M codes, and legitimate
# changes that are not downcodes (upcodes, cross-family swaps).
_CLEAN: list[Claim] = [
    _claim("99213", "99213"),  # established, paid as billed
    _claim("99214", "99214"),  # established L4, paid as billed
    _claim("99215", "99215"),  # established L5, paid as billed
    _claim("99203", "99203"),  # new L3, paid as billed
    _claim("99204", "99204"),  # new L4, paid as billed
    _claim("99205", "99205"),  # new L5, paid as billed
    _claim("99212", "99212"),
    _claim("99211", "99211"),
    _claim("99202", "99202"),
    _claim("36415", "36415"),  # venipuncture, paid as billed
    _claim("80053", "80053"),  # metabolic panel, paid as billed
    _claim("93000", "93000"),  # EKG, paid as billed
    _claim("20610", "20610"),  # joint injection, paid as billed
    _claim("99213", "99214"),  # UPcode (paid higher) — not a downcode
    _claim("99203", "99204"),  # UPcode new patient — not a downcode
    _claim("36415", "80053"),  # cross-family swap, non-E/M — not flagged in v0.1
    _claim("93000", "93010"),  # EKG variant swap, non-E/M — not flagged in v0.1
    # Repriced-without-relabel negatives (em_repriced_downcode_v1 must stay silent):
    _repriced_claim("99214", 20000, 10800, rarc=[]),  # dollars look low BUT no RARC
    _repriced_claim("99214", 25000, 10000, rarc=["N56"]),  # RARC but allowed=$150, not one level down
    _repriced_claim("99214", 14000, 1000, rarc=["N56"]),  # RARC but allowed=$130 ~ billed level (not reduced)
]

# True downcodes — recall sanity (these SHOULD all be flagged).
_DOWNCODES: list[Claim] = [
    _claim("99214", "99213"),  # established L4 -> L3
    _claim("99215", "99214"),  # established L5 -> L4
    _claim("99215", "99213"),  # established L5 -> L3
    _claim("99204", "99203"),  # new L4 -> L3
    _claim("99205", "99203"),  # new L5 -> L3
    # Repriced without relabel: RARC + allowed ~ one level down -> must flag.
    _repriced_claim("99214", 20000, 10800, rarc=["N56"]),  # allowed $92 ~ 99213
    _repriced_claim("99204", 30000, 18200, rarc=["N56"]),  # allowed $118 ~ 99203
]


def main() -> int:
    clean = detect_downcoding(_remit(_CLEAN))
    false_positives = len(clean)
    fp_rate = false_positives / len(_CLEAN)

    downcodes = detect_downcoding(_remit(_DOWNCODES))
    recall = len(downcodes) / len(_DOWNCODES)

    print("DETECTION FP EVAL")
    print(f"  clean claims:     {len(_CLEAN)}")
    print(f"  false positives:  {false_positives}")
    print(f"  FP rate:          {fp_rate:.1%}  (ceiling {FP_RATE_CEILING:.1%})")
    print(f"  true downcodes:   {len(_DOWNCODES)}")
    print(f"  recall:           {recall:.0%}")
    if false_positives:
        for d in clean:
            print(f"  FALSE POSITIVE -> {d.billed_procedure}->{d.paid_procedure} {d.rule_id}")

    ok = fp_rate <= FP_RATE_CEILING and recall >= 0.9
    print("  RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
