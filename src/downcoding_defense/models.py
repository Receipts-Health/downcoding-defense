# SPDX-License-Identifier: AGPL-3.0-only

"""Typed data structures for the detection pipeline.

  835 file ─parse_835─▶ Remittance ─deidentify─▶ DeidentifiedClaim (→ LLM)
                            │                          + IdentifierMap (local only)
                            └──────rules──────▶ Downcode[]

Money is always integer cents. 835 amounts are dollars (e.g. "200" = $200.00);
parse_835 converts at the boundary so nothing downstream juggles floats.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Adjustment:
    """A CAS adjustment line. group_code e.g. 'CO' (contractual obligation),
    reason_code is the CARC (e.g. '45' = charge exceeds fee schedule)."""

    group_code: str
    reason_code: str
    amount_cents: int


@dataclass
class ServiceLine:
    """One SVC service-payment line.

    paid_procedure is what the payer adjudicated (SVC01). billed_procedure is
    what the provider submitted (SVC06) when the payer changed it; when the
    payer left it alone, billed_procedure == paid_procedure.
    """

    paid_procedure: str
    billed_procedure: str
    billed_charge_cents: int
    paid_cents: int
    units: int
    service_date: str | None = None  # PHI — stripped before any LLM call

    @property
    def procedure_changed(self) -> bool:
        return self.billed_procedure != self.paid_procedure


@dataclass
class Claim:
    """One CLP claim-payment loop."""

    patient_control_number: str  # PHI
    payer_claim_control_number: str  # PHI
    claim_filing_indicator: str
    total_charge_cents: int
    total_paid_cents: int
    patient_name: str | None = None  # PHI
    member_id: str | None = None  # PHI
    service_lines: list[ServiceLine] = field(default_factory=list)
    adjustments: list[Adjustment] = field(default_factory=list)
    # RARC (Remark codes) from claim-level MOA/MIA segments. Not PHI — they are
    # standardized payer remark codes (e.g. "N56"). Used by the repriced-downcode
    # rule as the primary signal that the payer reduced the level of service.
    rarc_codes: list[str] = field(default_factory=list)

    def has_carc(self, reason_code: str) -> bool:
        return any(a.reason_code == reason_code for a in self.adjustments)

    def carc_amount_cents(self, group_code: str, reason_code: str) -> int:
        """Total adjustment for a (group, reason) pair, e.g. CO/45. 835 splits a
        single repricing across multiple CAS triplets, so sum them."""
        return sum(
            a.amount_cents
            for a in self.adjustments
            if a.group_code == group_code and a.reason_code == reason_code
        )


@dataclass
class Remittance:
    """A parsed 835 file."""

    payer_name: str
    payee_name: str
    payee_npi: str | None
    claims: list[Claim] = field(default_factory=list)


# ── Detection output ──────────────────────────────────────────────────────


@dataclass(frozen=True)
class Downcode:
    """A detected downcode, keyed to a de-identified surrogate claim id.

    recoverable_estimate_cents is a conservative UPPER BOUND (billed charge
    minus amount paid). A fee-schedule-based estimate is a later refinement;
    flagging accuracy matters more than the dollar figure for v0.1.
    """

    claim_surrogate_id: str
    payer_name: str
    billed_procedure: str
    paid_procedure: str
    billed_charge_cents: int
    paid_cents: int
    recoverable_estimate_cents: int
    confidence_bp: int  # basis points, 0-10000
    rule_id: str
    rationale: str
