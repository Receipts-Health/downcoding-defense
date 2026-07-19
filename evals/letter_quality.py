"""Letter-quality eval.

The bar (per CLAUDE.md): zero hallucinated citations. This suite generates a
letter for each curated downcode and checks:
  - every citation expands from the curated index (no invented references)
  - no leftover [CIT:] tokens or {{PHI}} placeholders
  - the billed and paid codes both appear
  - the patient identity was templated in

Runs in mock mode (proves the machinery + guards offline) and against live
Vertex when MOCK_EXTERNAL is unset + GCP creds are present (real prose quality).
As real downcoded claims arrive, add them here to grow toward the 20-case bar.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass

from downcoding_defense import llm
from downcoding_defense.deidentify import ClaimIdentifiers
from downcoding_defense.letter_generator import generate_letter
from downcoding_defense.models import Downcode


@dataclass(frozen=True)
class Case:
    name: str
    billed: str
    paid: str
    charge: int
    paid_amt: int


_CASES: list[Case] = [
    Case("established L4->L3", "99214", "99213", 20000, 12000),
    Case("established L5->L4", "99215", "99214", 28000, 18000),
    Case("established L5->L3", "99215", "99213", 28000, 12000),
    Case("new L4->L3", "99204", "99203", 30000, 18000),
    Case("new L5->L3", "99205", "99203", 36000, 18000),
    Case("established L3->L2", "99213", "99212", 12000, 8000),
    Case("new L5->L4", "99205", "99204", 36000, 26000),
    Case("established L4->L2", "99214", "99212", 20000, 8000),
    # Repriced without relabel (em_repriced_downcode_v1): payer paid the 99213
    # level but left the billed code 99214. The letter must read like any other
    # downcode appeal — billed high, paid low — with zero hallucinated figures.
    Case("repriced no-relabel L4~L3", "99214", "99213", 20000, 9200),
]

_IDS = ClaimIdentifiers(
    patient_name="JOHN DOE",
    member_id="MEMBER123",
    patient_control_number="PAT123",
    payer_claim_control_number="CLM123",
    service_dates=["20260501"],
)


def _check(case: Case) -> list[str]:
    downcode = Downcode(
        claim_surrogate_id="claim-1",
        payer_name="HUMANA",
        billed_procedure=case.billed,
        paid_procedure=case.paid,
        billed_charge_cents=case.charge,
        paid_cents=case.paid_amt,
        recoverable_estimate_cents=case.charge - case.paid_amt,
        confidence_bp=9000,
        rule_id="em_same_family_downcode_v1",
        rationale="eval",
    )
    letter = generate_letter(downcode, _IDS)
    failures: list[str] = []
    if "[CIT:" in letter.html:
        failures.append("unexpanded citation token")
    if "{{" in letter.html or "}}" in letter.html:
        failures.append("unresolved PHI placeholder")
    if not letter.citations_used:
        failures.append("no citations cited")
    if case.billed not in letter.html:
        failures.append(f"billed code {case.billed} missing")
    if case.paid not in letter.html:
        failures.append(f"paid code {case.paid} missing")
    if "JOHN DOE" not in letter.html:
        failures.append("patient identity not templated")
    return failures


def main() -> int:
    mode = "MOCK" if llm.is_mock() else "LIVE (Vertex)"
    print(f"LETTER QUALITY EVAL  [{mode}]")
    passed = 0
    for case in _CASES:
        failures = _check(case)
        status = "PASS" if not failures else "FAIL: " + "; ".join(failures)
        print(f"  {case.name:<22} {status}")
        if not failures:
            passed += 1
    print(f"  {passed}/{len(_CASES)} passed")
    ok = passed == len(_CASES)
    print("  RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
