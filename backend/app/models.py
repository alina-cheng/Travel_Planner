"""Pydantic data contracts shared by the whole backend."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

Status = Literal["confirmed", "reported", "estimated", "unverified"]
Category = Literal["lodging", "activities", "food", "transport"]


class Claim(BaseModel):
    value: str | None = None
    status: Status = "unverified"
    source_url: str | None = None
    quote: str | None = None  # verbatim text from the page
    basis: str | None = None  # why an estimate is reasonable
    source_quality: Literal["official", "third_party"] | None = None  # set by code
    corroborated_by: list[str] = Field(default_factory=list)  # independent pages that agree (checked by code)


class TravelInfo(BaseModel):
    from_option_id: str
    from_name: str
    minutes: int
    km: float
    mode: Literal["walking", "driving"]
    source: Literal["osrm", "haversine"]
    status: Literal["estimated"] = "estimated"


class Advisory(BaseModel):
    country: str
    topic: Literal["entry", "health", "weather", "holidays", "safety", "customs", "booking", "money", "transport", "other"] = "other"
    title: str
    severity: Literal["info", "warning", "blocker"] = "info"
    detail: Claim = Field(default_factory=Claim)
    gaps: list[str] = Field(default_factory=list)  # why the detail could not be backed by evidence


class Option(BaseModel):
    id: str
    city: str
    category: Category
    name: str
    description: str = ""
    website: str | None = None
    tags: list[str] = Field(default_factory=list)
    price: Claim = Field(default_factory=Claim)
    price_usd: float | None = None
    price_unit: str = ""
    hours: Claim = Field(default_factory=Claim)
    open_hours: dict[str, list[str]] | None = None
    age_restriction: Claim = Field(default_factory=Claim)
    accessibility: Claim = Field(default_factory=Claim)
    address: Claim = Field(default_factory=Claim)
    lat: float | None = None
    lng: float | None = None
    est_duration_min: int | None = None
    duration: Claim = Field(default_factory=Claim)
    transport_notes: str = ""
    sources: list[str] = Field(default_factory=list)
    fit_score: float | None = None
    fit_breakdown: dict[str, float] = Field(default_factory=dict)
    gaps: list[str] = Field(default_factory=list)
    viable: bool | None = None
    viability: list[str] = Field(default_factory=list)
    travel_from_lodging: TravelInfo | None = None
    departures: list[str] = Field(default_factory=list)  # researched departure times "HH:MM" (transport)


class Traveler(BaseModel):
    age: int | None = None
    notes: str = ""


class Stop(BaseModel):
    city: str
    country: str = ""
    nights: int | None = None
    lat: float | None = None
    lng: float | None = None


class Budget(BaseModel):
    amount: float | None = None
    currency: str = "USD"
    scope: Literal["per_person", "total"] = "total"
    excludes: str = ""


class Priorities(BaseModel):
    budget: float = Field(default=0.5, ge=0, le=1)
    interests: float = Field(default=0.5, ge=0, le=1)
    accessibility: float = Field(default=0.5, ge=0, le=1)
    proximity: float = Field(default=0.5, ge=0, le=1)


class Conflict(BaseModel):
    issue: str
    severity: Literal["info", "warning", "blocker"]
    suggestion: str = ""


class InterviewQuestion(BaseModel):
    id: str
    question: str
    why: str = ""
    choices: list[str] = Field(default_factory=list)
    allow_free_text: bool = True


class Answer(BaseModel):
    question_id: str
    answer: str


class TripBrief(BaseModel):
    travelers: list[Traveler] = Field(default_factory=list)
    origin: str = ""
    stops: list[Stop] = Field(default_factory=list)
    start_date: date | None = None
    end_date: date | None = None
    budget: Budget = Field(default_factory=Budget)
    interests: list[str] = Field(default_factory=list)
    constraints: list[str] = Field(default_factory=list)
    priorities: Priorities = Field(default_factory=Priorities)
    conflicts: list[Conflict] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)
    day_start: str | None = None  # "HH:MM": when the traveller starts the day
    day_end: str | None = None  # "HH:MM": back at the lodging by
    max_transit_min_per_day: int | None = None
    pace: Literal["relaxed", "moderate", "packed"] | None = None

    @field_validator("pace", mode="before")
    @classmethod
    def _pace_words(cls, value):
        if isinstance(value, str):
            word = value.strip().lower()
            return {"balanced": "moderate", "medium": "moderate", "normal": "moderate", "": None}.get(word, word)
        return value

    @property
    def days(self) -> int | None:
        if self.start_date is None or self.end_date is None:
            return None
        return (self.end_date - self.start_date).days + 1


class ItineraryItem(BaseModel):
    id: str
    option_id: str
    day: date
    start: datetime
    end: datetime
    travel_from_prev_min: int | None = None
    locked: bool = False
    note: str = ""
    timing: Literal["researched", "estimated", "placeholder", "user"] = "estimated"
    timing_notes: list[str] = Field(default_factory=list)


class Unscheduled(BaseModel):
    option_id: str
    reason: str


class CheckIssue(BaseModel):
    item_id: str | None = None
    kind: Literal[
        "overlap", "closed", "travel", "overload", "outside_trip",
        "day_window", "transit_limit", "age", "access", "over_budget",
    ]
    message: str


class Trip(BaseModel):
    id: str
    created_at: datetime = Field(default_factory=datetime.now)
    title: str = ""
    form: dict = Field(default_factory=dict)
    brief: TripBrief = Field(default_factory=TripBrief)
    questions: list[InterviewQuestion] = Field(default_factory=list)
    answers: list[Answer] = Field(default_factory=list)
    options: list[Option] = Field(default_factory=list)
    saved: list[str] = Field(default_factory=list)
    itinerary: list[ItineraryItem] = Field(default_factory=list)
    issues: list[CheckIssue] = Field(default_factory=list)
    hidden: list[str] = Field(default_factory=list)
    essentials: list[Advisory] = Field(default_factory=list)
    unscheduled: list[Unscheduled] = Field(default_factory=list)
