"""Manifest-driven 835 corpus.

Walks fixtures/corpus/manifest.json — a labeled set of real-shaped 835 files —
and asserts, per file, that parsing and detection match the label. Then rolls the
whole set up into the reputation-critical aggregate: false-positive rate and
recall.

This is the growable benchmark. New 835 shapes arrive as a .txt + a manifest
entry; this test picks them up with no code change. See fixtures/corpus/README.md.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from downcoding_defense.parse_835 import ParseError, parse_835
from downcoding_defense.rules import detect_downcoding

FIXTURES = Path(__file__).parent / "fixtures"
MANIFEST = FIXTURES / "corpus" / "manifest.json"

# Reputation-critical bar (CLAUDE.md, design premise #2): a false positive is
# worse than a miss. Mirrors evals/detection_fp.py.
FP_RATE_CEILING = 0.033  # <= 1 in 30


def _load_cases() -> list[dict[str, Any]]:
    data = json.loads(MANIFEST.read_text())
    return list(data["cases"])


CASES = _load_cases()


def _downcode_pairs(rem_path: Path) -> list[tuple[str, str, int]]:
    """(billed, paid, confidence_bp) for every downcode detected in a file."""
    rem = parse_835(rem_path.read_text())
    return [
        (dc.billed_procedure, dc.paid_procedure, dc.confidence_bp)
        for dc in detect_downcoding(rem)
    ]


@pytest.mark.parametrize("case", CASES, ids=[c["file"] for c in CASES])
def test_corpus_case(case: dict[str, Any]) -> None:
    path = FIXTURES / case["file"]
    assert path.exists(), f"corpus file missing: {case['file']}"

    parse = case["parse"]

    if not parse.get("ok", True):
        with pytest.raises(ParseError, match=parse.get("error", "")):
            parse_835(path.read_text())
        return

    rem = parse_835(path.read_text())
    if "payer" in parse:
        assert rem.payer_name == parse["payer"], case["file"]
    if "payee" in parse:
        assert rem.payee_name == parse["payee"], case["file"]
    if "claims" in parse:
        assert len(rem.claims) == parse["claims"], case["file"]

    found = detect_downcoding(rem)
    got = sorted((dc.billed_procedure, dc.paid_procedure) for dc in found)
    want = sorted(
        (dc["billed"], dc["paid"]) for dc in case.get("expected_downcodes", [])
    )
    assert got == want, f"{case['file']}: detected {got}, expected {want}"

    # Confidence bands, matched by (billed, paid).
    by_pair = {(dc.billed_procedure, dc.paid_procedure): dc for dc in found}
    for expected in case.get("expected_downcodes", []):
        dc = by_pair[(expected["billed"], expected["paid"])]
        if "min_confidence_bp" in expected:
            assert dc.confidence_bp >= expected["min_confidence_bp"], case["file"]
        if "max_confidence_bp" in expected:
            assert dc.confidence_bp <= expected["max_confidence_bp"], case["file"]


def test_corpus_aggregate_fp_and_recall() -> None:
    """Roll the whole corpus into one FP-rate / recall number.

    A claim is a false positive if detection flags it but the manifest labels it
    clean; a miss if the manifest labels it a downcode and detection finds none.
    """
    false_positives = 0
    clean_claims = 0
    labeled_downcodes = 0
    recalled = 0

    for case in CASES:
        if not case["parse"].get("ok", True):
            continue
        # known_gap cases are downcodes v0.1 cannot yet distinguish from benign
        # adjustments (no code change in the wire data). They're asserted at the
        # per-file level but excluded here so we neither claim FP credit nor book
        # a recall miss for a boundary we've documented as out of v0.1's reach.
        if case.get("known_gap"):
            continue
        path = FIXTURES / case["file"]
        rem = parse_835(path.read_text())
        found = detect_downcoding(rem)
        flagged_pairs = {(dc.billed_procedure, dc.paid_procedure) for dc in found}
        expected_pairs = {
            (dc["billed"], dc["paid"]) for dc in case.get("expected_downcodes", [])
        }

        # False positives: flagged but not labeled as expected.
        false_positives += len(flagged_pairs - expected_pairs)

        # Recall over labeled downcodes.
        labeled_downcodes += len(expected_pairs)
        recalled += len(expected_pairs & flagged_pairs)

        # Clean-claim denominator: claims with no expected downcode.
        clean_claims += max(0, len(rem.claims) - len(expected_pairs))

    fp_rate = false_positives / clean_claims if clean_claims else 0.0
    recall = recalled / labeled_downcodes if labeled_downcodes else 1.0

    assert fp_rate <= FP_RATE_CEILING, (
        f"corpus FP rate {fp_rate:.1%} exceeds ceiling {FP_RATE_CEILING:.1%} "
        f"({false_positives} false positives over {clean_claims} clean claims)"
    )
    assert recall >= 0.9, f"corpus recall {recall:.0%} below 90%"
