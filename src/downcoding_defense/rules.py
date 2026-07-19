# SPDX-License-Identifier: AGPL-3.0-only

"""Rule-based downcoding downcoding_defense.

Reads like a specification, not regex golf. v0.1 targets the wedge: E/M office
visit downcoding, where the payer adjudicates a lower-level visit code than the
provider billed and documented.

Conservative by design. A false positive — telling a billing manager they were
downcoded when they weren't — is reputation damage. So v0.1 only flags the
unambiguous case: a same-family E/M code paid at a strictly lower level than
billed. Procedure swaps outside the E/M families are left for a later, separately
evaluated rule rather than guessed at here.

The canonical 835 fingerprint: SVC06 (billed procedure) present and different
from SVC01 (paid procedure). CAS*CO*45 (charge exceeds fee schedule) corroborates.
"""

from __future__ import annotations

from dataclasses import dataclass

from downcoding_defense import mpfs, rarc_index
from downcoding_defense.deidentify import surrogate_id
from downcoding_defense.models import Downcode, Remittance

# Minimum confidence (basis points) to surface a downcode at all.
DOWNCODE_THRESHOLD_BP = 7000


@dataclass(frozen=True)
class EMCode:
    family: str
    level: int


# E/M office/outpatient visit codes. Level is the visit complexity (1 low - 5 high).
# A downcode is a same-family code paid at a strictly lower level than billed.
_EM_CODES: dict[str, EMCode] = {
    # New patient office visits
    "99201": EMCode("em_new", 1),
    "99202": EMCode("em_new", 2),
    "99203": EMCode("em_new", 3),
    "99204": EMCode("em_new", 4),
    "99205": EMCode("em_new", 5),
    # Established patient office visits
    "99211": EMCode("em_established", 1),
    "99212": EMCode("em_established", 2),
    "99213": EMCode("em_established", 3),
    "99214": EMCode("em_established", 4),
    "99215": EMCode("em_established", 5),
}

# CARC 45: "Charge exceeds fee schedule/maximum allowable" — the reason code
# payers attach when they reprice a claim downward.
_CORROBORATING_CARC = "45"

# Reverse lookup: (family, level) -> code, for finding "one E/M level lower".
_EM_BY_FAMILY_LEVEL: dict[tuple[str, int], str] = {
    (c.family, c.level): code for code, c in _EM_CODES.items()
}


def _one_level_lower(code: str) -> str | None:
    """The same-family E/M code one level below `code`, or None at the floor."""
    em = _EM_CODES.get(code)
    if em is None or em.level <= 1:
        return None
    return _EM_BY_FAMILY_LEVEL.get((em.family, em.level - 1))


# ── Repriced-downcode rule (em_repriced_downcode_v1) ──────────────────────────
# The hidden case: the payer pays the lower-level rate but does NOT relabel the
# code (SVC01 == billed). The only on-wire tells are CARC 45 + an MOA/MIA remark.
# This is byte-for-byte ambiguous with a benign fee-schedule write-off, so the
# RARC (a curated level-reduction remark) is the MANDATORY primary signal and the
# fee schedule only confirms the drop is ~one level. Conservative by construction:
# a false positive here is reputation damage.
REPRICED_DOWNCODE_CONFIDENCE_BP = 8000
# Reconstructed allowed must sit within +/-15% of the lower level's fee-schedule
# amount, AND clearly below the billed level's (<= 90%). Ratios are locality- and
# plan-%-stable, so national amounts are enough (see mpfs.py).
_REPRICED_RATIO_TOLERANCE = 0.15
_REPRICED_MAX_RATIO_TO_BILLED = 0.90


def detect_downcoding(remittance: Remittance) -> list[Downcode]:
    downcodes: list[Downcode] = []

    for i, claim in enumerate(remittance.claims):
        sid = surrogate_id(i)
        for line in claim.service_lines:
            if not line.procedure_changed:
                continue

            billed = _EM_CODES.get(line.billed_procedure)
            paid = _EM_CODES.get(line.paid_procedure)

            # Both must be E/M, same family, paid strictly lower than billed.
            if billed is None or paid is None:
                continue
            if billed.family != paid.family:
                continue
            if paid.level >= billed.level:
                continue

            confidence = 9000
            rationale = (
                f"E/M visit billed {line.billed_procedure} (level {billed.level}) "
                f"adjudicated as {line.paid_procedure} (level {paid.level})"
            )
            if claim.has_carc(_CORROBORATING_CARC):
                confidence = min(9900, confidence + 500)
                rationale += "; payer applied CARC 45 (charge exceeds fee schedule)"

            if confidence < DOWNCODE_THRESHOLD_BP:
                continue

            downcodes.append(
                Downcode(
                    claim_surrogate_id=sid,
                    payer_name=remittance.payer_name,
                    billed_procedure=line.billed_procedure,
                    paid_procedure=line.paid_procedure,
                    billed_charge_cents=line.billed_charge_cents,
                    paid_cents=line.paid_cents,
                    # Conservative upper bound; refine with the CMS fee schedule later.
                    recoverable_estimate_cents=max(
                        0, line.billed_charge_cents - line.paid_cents
                    ),
                    confidence_bp=confidence,
                    rule_id="em_same_family_downcode_v1",
                    rationale=rationale,
                )
            )

    downcodes.extend(_detect_repriced_downcodes(remittance))
    return downcodes


def _detect_repriced_downcodes(remittance: Remittance) -> list[Downcode]:
    """em_repriced_downcode_v1: a lower-level payment with no code relabel.

    Fires only when ALL hold: a single E/M office service line, no code change,
    CARC 45 present, a curated level-reduction RARC on the claim, and the payer's
    reconstructed allowed amount (charge minus CARC 45) lands within tolerance of
    exactly one E/M level down. Single-line only, because the parser attaches CAS
    at the claim level — on a multi-line claim we could misattribute the CARC 45.
    """
    out: list[Downcode] = []
    for i, claim in enumerate(remittance.claims):
        if len(claim.service_lines) != 1:
            continue
        line = claim.service_lines[0]
        if line.procedure_changed:
            continue  # a relabel is em_same_family_downcode_v1's job

        if line.billed_procedure not in _EM_CODES:
            continue
        lower_code = _one_level_lower(line.billed_procedure)
        if lower_code is None:
            continue

        co45 = claim.carc_amount_cents("CO", _CORROBORATING_CARC)
        if co45 <= 0 or line.paid_cents >= line.billed_charge_cents:
            continue

        # SIGNAL A — mandatory: a curated level-reduction remark code.
        rarc = rarc_index.any_level_reduction(claim.rarc_codes)
        if rarc is None:
            continue

        # SIGNAL B — magnitude: reconstructed allowed ~ one level down.
        national_billed = mpfs.allowed(line.billed_procedure)
        national_lower = mpfs.allowed(lower_code)
        if national_billed is None or national_lower is None:
            continue
        allowed_observed = line.billed_charge_cents - co45
        if allowed_observed <= 0:
            continue
        ratio_to_lower = allowed_observed / national_lower
        ratio_to_billed = allowed_observed / national_billed
        if abs(ratio_to_lower - 1.0) > _REPRICED_RATIO_TOLERANCE:
            continue
        if ratio_to_billed > _REPRICED_MAX_RATIO_TO_BILLED:
            continue

        out.append(
            Downcode(
                claim_surrogate_id=surrogate_id(i),
                payer_name=remittance.payer_name,
                billed_procedure=line.billed_procedure,
                # The payer left SVC01 as billed; paid_procedure is the level they
                # effectively paid, so the letter reads like any other downcode.
                paid_procedure=lower_code,
                billed_charge_cents=line.billed_charge_cents,
                paid_cents=line.paid_cents,
                recoverable_estimate_cents=max(0, national_billed - line.paid_cents),
                confidence_bp=REPRICED_DOWNCODE_CONFIDENCE_BP,
                rule_id="em_repriced_downcode_v1",
                rationale=(
                    f"E/M billed {line.billed_procedure} paid without relabel at a "
                    f"level consistent with {lower_code}: the payer's allowed amount "
                    f"${allowed_observed / 100:,.2f} (charge minus CARC 45) matches "
                    f"the {lower_code} fee-schedule level, and remark {rarc} "
                    f"indicates a reduced level of service"
                ),
            )
        )
    return out
