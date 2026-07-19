# SPDX-License-Identifier: AGPL-3.0-only

"""De-identification at the parse boundary.

NOTHING with PHI may cross into an LLM call. This module splits each parsed
claim into:

  - DeidentifiedClaim: procedure codes, amounts, CARC codes, payer. Safe to
    send to Vertex/Claude. Keyed by an opaque surrogate id ("claim-1").
  - ClaimIdentifiers: patient name, member id, control numbers, service dates.
    Kept LOCAL, keyed by the same surrogate id, and templated back into the
    finished letter after the model returns.

The surrogate id ordering matches `rules.detect_downcoding`, so a Downcode's
claim_surrogate_id maps back to both the de-identified claim and its
identifiers.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from downcoding_defense.models import Remittance


@dataclass(frozen=True)
class DeidentifiedServiceLine:
    paid_procedure: str
    billed_procedure: str
    billed_charge_cents: int
    paid_cents: int
    units: int


@dataclass(frozen=True)
class DeidentifiedClaim:
    surrogate_id: str
    payer_name: str
    claim_filing_indicator: str
    service_lines: list[DeidentifiedServiceLine]
    carc_codes: list[str]
    # RARC remark codes (e.g. "N56"). Standardized payer remark codes, not PHI —
    # safe to carry across the de-identification boundary to the LLM.
    rarc_codes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ClaimIdentifiers:
    """Local-only PHI. Never serialized to an LLM."""

    patient_name: str | None
    member_id: str | None
    patient_control_number: str
    payer_claim_control_number: str
    service_dates: list[str] = field(default_factory=list)


def surrogate_id(index: int) -> str:
    return f"claim-{index + 1}"


def deidentify(
    remittance: Remittance,
) -> tuple[list[DeidentifiedClaim], dict[str, ClaimIdentifiers]]:
    deidentified: list[DeidentifiedClaim] = []
    identifiers: dict[str, ClaimIdentifiers] = {}

    for i, claim in enumerate(remittance.claims):
        sid = surrogate_id(i)

        deidentified.append(
            DeidentifiedClaim(
                surrogate_id=sid,
                payer_name=remittance.payer_name,
                claim_filing_indicator=claim.claim_filing_indicator,
                service_lines=[
                    DeidentifiedServiceLine(
                        paid_procedure=line.paid_procedure,
                        billed_procedure=line.billed_procedure,
                        billed_charge_cents=line.billed_charge_cents,
                        paid_cents=line.paid_cents,
                        units=line.units,
                    )
                    for line in claim.service_lines
                ],
                carc_codes=[a.reason_code for a in claim.adjustments],
                rarc_codes=list(claim.rarc_codes),
            )
        )

        identifiers[sid] = ClaimIdentifiers(
            patient_name=claim.patient_name,
            member_id=claim.member_id,
            patient_control_number=claim.patient_control_number,
            payer_claim_control_number=claim.payer_claim_control_number,
            service_dates=[
                line.service_date for line in claim.service_lines if line.service_date
            ],
        )

    return deidentified, identifiers
