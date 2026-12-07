"""Decision model: weighted fit score per option, from the brief's priorities."""

from __future__ import annotations

import re

from .geo import haversine_km
from .models import Option, TripBrief

CATEGORY_SHARE = {"lodging": 0.40, "activities": 0.25, "food": 0.20, "transport": 0.15}
ACCESS_TRIGGERS = ("wheelchair", "accessib", "mobility", "stroller", "stairs")
ACCESS_NEGATIVE = ("not accessible", "inaccessible", "stairs only", "no elevator", "no lift")
ACCESS_POSITIVE = ("step-free", "accessible", "elevator", "lift", "ramp", "roll-in")
WORD_RE = re.compile(r"[^\W\d_]{3,}")


def _norm(word: str) -> str:
    return word[:-1] if word.endswith("s") else word


def _tokens(text: str) -> set[str]:
    return {_norm(w) for w in WORD_RE.findall(text.lower())}


def _budget_factor(option: Option, brief: TripBrief) -> float:
    price = option.price_usd
    amount = brief.budget.amount
    if price is None or amount is None:
        return 0.5
    days = brief.days
    if not days:
        return 0.5
    travellers = max(1, len(brief.travelers))
    per_person = amount if brief.budget.scope == "per_person" else amount / travellers
    allowance = per_person / days * CATEGORY_SHARE.get(option.category, 0.25)
    if allowance <= 0:
        return 1.0 if price <= 0 else 0.0
    ratio = price / allowance
    return 1.0 if ratio <= 1 else max(0.0, 2 - ratio)


def _interest_factor(option: Option, brief: TripBrief) -> float:
    interests = [i for i in brief.interests if i and i.strip()]
    if not interests:
        return 0.5
    text = " ".join([option.name, option.description, *option.tags])
    available = _tokens(text)
    matched = 0
    for interest in interests:
        words = _tokens(interest)
        if words and words <= available:
            matched += 1
    return matched / len(interests)


def _needs_accessibility(brief: TripBrief) -> bool:
    texts = list(brief.constraints) + [t.notes for t in brief.travelers]
    joined = " ".join(texts).lower()
    return any(trigger in joined for trigger in ACCESS_TRIGGERS)


def _accessibility_factor(option: Option) -> float:
    value = (option.accessibility.value or "").lower()
    if not value:
        return 0.3
    if any(neg in value for neg in ACCESS_NEGATIVE):
        return 0.0
    if any(pos in value for pos in ACCESS_POSITIVE):
        return 1.0 if option.accessibility.status == "confirmed" else 0.7
    return 0.3


def _proximity_factor(option: Option, others: list[Option]) -> float:
    if option.lat is None or option.lng is None:
        return 0.5
    points = [o for o in others if o.lat is not None and o.lng is not None]
    if not points:
        return 0.5
    clat = sum(o.lat for o in points) / len(points)
    clng = sum(o.lng for o in points) / len(points)
    km = haversine_km(option.lat, option.lng, clat, clng)
    return 1 / (1 + km / 5)


def _score(option: Option, brief: TripBrief, others: list[Option]) -> tuple[float, dict[str, float]]:
    factors: dict[str, float] = {
        "budget": _budget_factor(option, brief),
        "interests": _interest_factor(option, brief),
        "proximity": _proximity_factor(option, others),
    }
    if _needs_accessibility(brief):
        factors["accessibility"] = _accessibility_factor(option)

    raw = {
        "budget": brief.priorities.budget,
        "interests": brief.priorities.interests,
        "accessibility": brief.priorities.accessibility,
        "proximity": brief.priorities.proximity,
    }
    weights = {f: raw[f] for f in factors}
    total = sum(weights.values())
    if total <= 0:
        weights = {f: 1 / len(factors) for f in factors}
    else:
        weights = {f: w / total for f, w in weights.items()}

    breakdown = {f: round(100 * weights[f] * factors[f], 2) for f in factors}
    score = round(sum(breakdown.values()), 1)
    return score, breakdown


def fit_score(option: Option, brief: TripBrief) -> tuple[float, dict[str, float]]:
    return _score(option, brief, [])


def score_options(options: list[Option], brief: TripBrief) -> list[Option]:
    out: list[Option] = []
    for i, option in enumerate(options):
        city = option.city.strip().lower()
        others = [
            o for j, o in enumerate(options)
            if j != i and o.city.strip().lower() == city
        ]
        score, breakdown = _score(option, brief, others)
        out.append(option.model_copy(update={"fit_score": score, "fit_breakdown": breakdown}))
    return out
