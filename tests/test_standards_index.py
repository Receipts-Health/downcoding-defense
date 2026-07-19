"""Structural integrity of the curated CMS/AMA citation index.

Letters may cite ONLY entries in this index (zero free-form retrieval), so a
malformed, empty, or mis-keyed entry is a direct hallucination/credibility risk.
These tests assert the index is well-formed without asserting exact legal prose
(that belongs to source verification + evals/letter_quality.py).
"""

import re

from downcoding_defense import standards_index
from downcoding_defense.standards_index import (
    Citation,
    citations_for_em_downcode,
    get,
    valid_token,
)

_INDEX = standards_index._INDEX


def test_every_entry_is_keyed_by_its_own_token():
    for key, citation in _INDEX.items():
        assert citation.token == key, f"{key} keyed under a different token"


def test_no_required_field_is_blank():
    for citation in _INDEX.values():
        for field in ("token", "authority", "title", "reference", "relevance"):
            value = getattr(citation, field)
            assert isinstance(value, str) and value.strip(), (
                f"{citation.token}.{field} is empty"
            )


def test_authority_is_a_known_standards_body():
    for citation in _INDEX.values():
        assert citation.authority in {"AMA", "CMS"}, (
            f"{citation.token} has unexpected authority {citation.authority!r}"
        )


def test_references_look_like_real_citations():
    # CFR entries must name a part/section; CMS manual entries a Pub. number;
    # the AMA CPT entry must name CPT. This catches dead/placeholder refs.
    for citation in _INDEX.values():
        ref = citation.reference
        if "C.F.R." in ref:
            assert re.search(r"Sec\.\s*\d", ref), f"{citation.token}: CFR ref missing section"
        elif citation.authority == "CMS":
            assert "Pub." in ref, f"{citation.token}: CMS ref missing Pub. number"
        else:
            assert "CPT" in ref, f"{citation.token}: AMA ref missing CPT"


def test_tokens_are_unique():
    tokens = [c.token for c in _INDEX.values()]
    assert len(tokens) == len(set(tokens))


def test_get_and_valid_token_round_trip():
    for token, citation in _INDEX.items():
        assert valid_token(token)
        assert get(token) is citation
    assert not valid_token("not_a_real_token")
    assert get("not_a_real_token") is None


def test_em_downcode_citations_are_all_in_the_index_and_ordered_without_dupes():
    selected = citations_for_em_downcode()
    assert selected, "E/M downcode appeal must cite at least one standard"
    assert all(isinstance(c, Citation) for c in selected)
    assert all(valid_token(c.token) for c in selected)
    tokens = [c.token for c in selected]
    assert len(tokens) == len(set(tokens)), "duplicate citation in the E/M set"
    # The AMA E/M guideline anchors the argument, so it must lead.
    assert tokens[0] == "em_cpt_2021"
