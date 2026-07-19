"""em_repriced_downcode_v1 — repriced downcode with no code relabel.

Covers the new rule and its reference modules (mpfs, rarc_index). The headline
case is the ★critical false-positive guard: dollars that look one level low must
NOT flag without a level-reduction RARC, because that shape is identical to a
benign fee-schedule write-off.
"""

from __future__ import annotations

from downcoding_defense import mpfs, rarc_index
from downcoding_defense.models import Adjustment, Claim, Remittance, ServiceLine
from downcoding_defense.rules import detect_downcoding


def _repriced_claim(
    billed: str,
    charge: int,
    co45: int,
    *,
    rarc: list[str],
    extra_lines: int = 0,
    other_group: str = "CO",
) -> Claim:
    paid = charge - co45
    lines = [
        ServiceLine(
            paid_procedure=billed,
            billed_procedure=billed,
            billed_charge_cents=charge,
            paid_cents=paid,
            units=1,
        )
    ]
    for _ in range(extra_lines):
        lines.append(
            ServiceLine(
                paid_procedure="36415",
                billed_procedure="36415",
                billed_charge_cents=5000,
                paid_cents=3000,
                units=1,
            )
        )
    return Claim(
        patient_control_number="P",
        payer_claim_control_number="C",
        claim_filing_indicator="MC",
        total_charge_cents=charge,
        total_paid_cents=paid,
        service_lines=lines,
        adjustments=[Adjustment(group_code=other_group, reason_code="45", amount_cents=co45)],
        rarc_codes=list(rarc),
    )


def _detect(claim: Claim) -> list:
    return detect_downcoding(Remittance("AETNA", "CLINIC", "1", [claim]))


# ── mpfs.py ──────────────────────────────────────────────────────────────────

def test_mpfs_prices_em_codes_and_ratios_hold() -> None:
    assert mpfs.allowed("99214") == 13300
    assert mpfs.allowed("99213") == 9400
    # The rule depends on ratios: a 99214 paid near the 99213 amount is the signal.
    assert mpfs.allowed("99213") < mpfs.allowed("99214") < mpfs.allowed("99215")
    assert mpfs.allowed("36415") is None  # non-E/M not priced here
    assert mpfs.allowed("99201") is None  # deleted code intentionally absent


def test_mpfs_data_version_present() -> None:
    # Guards against a silent stale-data edit: the version string must be set.
    assert mpfs.DATA_VERSION.startswith("2025-")


# ── rarc_index.py ────────────────────────────────────────────────────────────

def test_rarc_index_level_reduction() -> None:
    assert rarc_index.is_level_reduction("N56") is True
    assert rarc_index.is_level_reduction("MA28") is False  # benign remark
    assert rarc_index.any_level_reduction(["MA28", "N56"]) == "N56"
    assert rarc_index.any_level_reduction(["MA28"]) is None


# ── the rule ─────────────────────────────────────────────────────────────────

def test_fires_on_repriced_with_rarc_and_matching_dollars() -> None:
    # 99214 charged $200, $108 written off via CO-45 -> allowed $92 ~ 99213 level.
    found = _detect(_repriced_claim("99214", 20000, 10800, rarc=["N56"]))
    assert len(found) == 1
    dc = found[0]
    assert dc.rule_id == "em_repriced_downcode_v1"
    assert dc.billed_procedure == "99214"
    assert dc.paid_procedure == "99213"  # the level effectively paid
    assert dc.confidence_bp == 8000
    # Recoverable = national 99214 allowed ($133) minus what was paid ($92).
    assert dc.recoverable_estimate_cents == 13300 - 9200


def test_critical_no_rarc_does_not_fire() -> None:
    """★ The false-positive guard: identical dollars, no level-reduction RARC."""
    assert _detect(_repriced_claim("99214", 20000, 10800, rarc=[])) == []
    # A benign remark that is not in the level-reduction index also must not fire.
    assert _detect(_repriced_claim("99214", 20000, 10800, rarc=["MA28"])) == []


def test_dollars_far_from_one_level_down_does_not_fire() -> None:
    # Allowed $150 — above the 99213 level — even with the RARC: not a one-level drop.
    assert _detect(_repriced_claim("99214", 25000, 10000, rarc=["N56"])) == []
    # Allowed $130 — basically the billed 99214 level: paid correctly, RARC noise.
    assert _detect(_repriced_claim("99214", 14000, 1000, rarc=["N56"])) == []


def test_no_co45_does_not_fire() -> None:
    claim = _repriced_claim("99214", 20000, 10800, rarc=["N56"], other_group="OA")
    # CARC 45 must be a contractual (CO) obligation; OA-45 is not the repricing tell.
    assert _detect(claim) == []


def test_multi_line_claim_is_skipped() -> None:
    # CAS is parsed at the claim level, so a multi-line claim could misattribute
    # the CO-45 amount; the rule conservatively skips it.
    assert _detect(_repriced_claim("99214", 20000, 10800, rarc=["N56"], extra_lines=1)) == []


def test_non_em_billed_code_is_skipped() -> None:
    assert _detect(_repriced_claim("36415", 20000, 10800, rarc=["N56"])) == []


def test_level_two_floor_is_skipped() -> None:
    # 99212 -> 99211 exists, but 99202 has no priced lower (99201 deleted): skip.
    assert _detect(_repriced_claim("99202", 7700, 3000, rarc=["N56"])) == []
