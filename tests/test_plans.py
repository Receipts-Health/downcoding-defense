"""Plan-tier letter ceilings."""

from downcoding_defense.plans import letter_ceiling_for


def test_known_plans_have_ascending_ceilings() -> None:
    starter = letter_ceiling_for("starter")
    group = letter_ceiling_for("group")
    enterprise = letter_ceiling_for("enterprise")
    assert starter < group < enterprise


def test_unknown_plan_falls_back_to_smallest() -> None:
    # Fail safe: bad data gets the tightest ceiling, never unbounded.
    assert letter_ceiling_for("platinum") == letter_ceiling_for("starter")


def test_missing_plan_falls_back_to_smallest() -> None:
    assert letter_ceiling_for(None) == letter_ceiling_for("starter")
