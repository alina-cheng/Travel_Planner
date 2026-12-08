import pytest

from backend.app.agents.viability import minimum_age


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Minimum age 18. Student discount available.", 18),
        ("Minimum age 18, student discount available", 18),
        ("Free for under 5s; ages 12 and over only", 12),
        ("Discount for seniors 65 and over", None),
        ("Free for ages 65 and over", None),
        ("Reduced price for over 60", None),
        ("Min. age 14", 14),
        ("12+", 12),
        ("All ages welcome", None),
        (None, None),
    ],
)
def test_minimum_age_clause_scoped(text, expected):
    assert minimum_age(text) == expected
