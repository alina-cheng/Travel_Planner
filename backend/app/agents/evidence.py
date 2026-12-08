"""Deterministic evidence checks: code, not the model, decides whether a fact is confirmed, reported,
estimated or unverified.

A fact is backed when the agent gives a verbatim quote from a page it actually opened, with that page's
URL, and the quote supports the value. ``confirmed`` needs an official source or a second, independent
page that agrees; one non-official page gives ``reported``.
"""

from __future__ import annotations

import math
import re
import unicodedata
from urllib.parse import urlsplit

from ..agent.hooks import SourceLedger, enforce_sources
from ..models import Claim, Option

CLAIM_FIELDS = ("price", "hours", "age_restriction", "accessibility", "address", "duration")

MIN_QUOTE_CHARS = 12
MIN_QUOTE_WORDS = 2

_QUOTES = {
    "\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201b": "'", "\u2032": "'",
    "\u201c": '"', "\u201d": '"', "\u201e": '"', "\u201f": '"', "\u2033": '"',
}
_DASHES = {"\u2013": "-", "\u2014": "-", "\u2010": "-", "\u2011": "-", "\u2212": "-"}
_SPECIAL = {**_QUOTES, **_DASHES}

_NUMBER_RE = re.compile(r"(\d{1,2}):(\d{2})|(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?")
_WORD_RE = re.compile(r"[^\W\d_]{4,}")

SECOND_LEVEL = {"co", "com", "go", "gov", "gob", "gouv", "ac", "or", "ne", "org", "net", "edu"}
GOV_SECOND_LEVEL = {"gov", "go", "gob", "gouv", "govt"}
AGGREGATORS = {
    "tripadvisor", "booking", "agoda", "expedia", "hotels", "hostelworld", "airbnb", "klook", "viator",
    "getyourguide", "yelp", "google", "facebook", "instagram", "tiktok", "youtube", "wikipedia", "reddit",
    "timeout", "lonelyplanet", "trip", "kayak", "skyscanner", "trivago", "twitter", "x", "pinterest",
    "fodors", "wikitravel", "wikivoyage", "foursquare", "opentable", "tabelog", "rome2rio",
}


# ------------------------------------------------------------------ text helpers


def normalize_text(s: str | None) -> str:
    text = unicodedata.normalize("NFKC", s or "").lower()
    text = "".join(_SPECIAL.get(ch, ch) for ch in text)
    return " ".join(text.split())


def numbers_in(s: str | None) -> list[str]:
    out: list[str] = []
    for m in _NUMBER_RE.finditer(s or ""):
        if m.group(1) is not None:
            out.append(f"{int(m.group(1))}:{m.group(2)}")
        else:
            out.append(m.group(3).replace(",", "") + (m.group(4) or ""))
    return out


def _host(url: str | None) -> str:
    try:
        host = (urlsplit((url or "").strip()).hostname or "").lower()
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host


def registrable_domain(url: str | None) -> str:
    host = _host(url)
    labels = [p for p in host.split(".") if p]
    if len(labels) <= 2:
        return ".".join(labels)
    if len(labels[-1]) == 2 and labels[-2] in SECOND_LEVEL:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


def short_name(name: str | None) -> str:
    text = re.sub(r"\([^)]*\)", " ", name or "")
    text = " ".join(text.split())
    cut = len(text)
    for sep in (" - ", " \u2013 ", ",", " and ", " & "):
        idx = text.lower().find(sep)
        if idx != -1:
            cut = min(cut, idx)
    return text[:cut].strip()


def names_place(text: str | None, option: Option) -> bool:
    haystack = normalize_text(text)
    short = normalize_text(short_name(option.name))
    words = _WORD_RE.findall(short)
    if not words:
        return bool(short) and short in haystack
    need = max(1, math.ceil(len(words) / 2))
    return sum(1 for w in words if w in haystack) >= need


# ------------------------------------------------------------------ source quality


def _is_government(url: str | None) -> bool:
    labels = [p for p in _host(url).split(".") if p]
    if len(labels) < 2:
        return False
    return labels[-1] == "gov" or labels[-2] in GOV_SECOND_LEVEL


def _is_aggregator(domain: str) -> bool:
    return domain.split(".")[0] in AGGREGATORS if domain else True


def source_quality(url: str | None, option: Option, ledger: SourceLedger) -> str:
    if _is_government(url):
        return "official"
    site = registrable_domain(option.website) if option.website else ""
    if site and site == registrable_domain(url) and not _is_aggregator(site):
        for page in ledger.fetched_urls():
            if registrable_domain(page) == site and names_place(ledger.page_text(page), option):
                return "official"
    return "third_party"


# ------------------------------------------------------------------ claim checks


def _supported(value: str, evidence: str) -> bool:
    """Does the (already normalised) evidence text support the value? Numbers first, else key words."""
    wanted = numbers_in(normalize_text(value))
    if wanted:
        have = set(numbers_in(evidence))
        return all(n in have for n in wanted)
    norm_value = normalize_text(value)
    words = _WORD_RE.findall(norm_value)
    if not words:
        return bool(norm_value) and norm_value in evidence
    need = max(1, math.ceil(len(words) / 2))
    return sum(1 for w in words if w in evidence) >= need


def _quote_failure(claim: Claim, ledger: SourceLedger) -> str | None:
    """Why the quote does not back the value, or None when it does."""
    url = claim.source_url or ""
    if not ledger.fetched(url):
        return "the page was never opened"
    quote = normalize_text(claim.quote)
    if len(quote) < MIN_QUOTE_CHARS or len(quote.split()) < MIN_QUOTE_WORDS:
        return "quote too short to be evidence"
    if quote not in normalize_text(ledger.page_text(url)):
        return "quote not found on the page"
    if not _supported(claim.value or "", quote):
        return "value not stated in the quote"
    return None


MAX_RUN_WORDS = 60
MAX_QUOTE_CHARS = 300
CONTEXT_WORDS = 10
_SENTENCE_END = (".", "!", "?", "\u3002")


def _ends_sentence(token: str) -> bool:
    return token.endswith(_SENTENCE_END)


def repair_quote(claim: Claim, page_text: str | None) -> str | None:
    """Find the page passage a reworded quote was meant to copy; None when nothing on the page qualifies.

    The passage is the shortest run of consecutive page words (at most 60 words and 300 characters) that
    supports the value by the usual rule (``_supported``) and contains a majority of the quote's key words
    (or every number in the quote when it has no key words). It is widened to its sentence, or, when that is
    over 300 characters, to up to 10 words of context on each side. The result is page text, so it passes the
    exact-quote check."""
    tokens = (page_text or "").split()
    value = normalize_text(claim.value)
    quote = normalize_text(claim.quote)
    if not tokens or not value or not quote:
        return None
    quote_words = set(_WORD_RE.findall(quote))
    quote_numbers = set(numbers_in(quote))
    if not quote_words and not quote_numbers:
        return None
    need_words = len(quote_words) // 2 + 1 if quote_words else 0
    value_numbers = set(numbers_in(value))

    norm = [normalize_text(t) for t in tokens]
    token_words = [set(_WORD_RE.findall(n)) for n in norm]
    token_numbers = [set(numbers_in(n)) for n in norm]

    best: tuple[int, int] | None = None
    for start in range(len(tokens)):
        have_words: set[str] = set()
        have_numbers: set[str] = set()
        chars = -1
        for end in range(start, min(len(tokens), start + MAX_RUN_WORDS)):
            if best is not None and end - start + 1 >= best[1] - best[0]:
                break  # cannot beat the shortest run found so far
            chars += len(tokens[end]) + 1
            if chars > MAX_QUOTE_CHARS:
                break
            have_words |= token_words[end]
            have_numbers |= token_numbers[end]
            if not value_numbers <= have_numbers:
                continue
            if quote_words:
                if len(quote_words & have_words) < need_words:
                    continue
            elif not quote_numbers <= have_numbers:
                continue
            if _supported(value, " ".join(norm[start:end + 1])):
                best = (start, end + 1)
                break
    if best is None:
        return None

    left, right = best
    sentence_left = left
    while sentence_left > 0 and not _ends_sentence(tokens[sentence_left - 1]):
        sentence_left -= 1
    sentence_right = right
    while sentence_right < len(tokens) and not _ends_sentence(tokens[sentence_right - 1]):
        sentence_right += 1
    sentence = " ".join(tokens[sentence_left:sentence_right])
    if len(sentence) <= MAX_QUOTE_CHARS:
        return sentence
    lo, hi = left, right
    while True:
        grown = False
        if lo > sentence_left and len(" ".join(tokens[lo - 1:hi])) <= MAX_QUOTE_CHARS and left - lo < CONTEXT_WORDS:
            lo -= 1
            grown = True
        if hi < sentence_right and len(" ".join(tokens[lo:hi + 1])) <= MAX_QUOTE_CHARS and hi - right < CONTEXT_WORDS:
            hi += 1
            grown = True
        if not grown:
            break
    return " ".join(tokens[lo:hi])


def _corroborators(claim: Claim, option: Option, ledger: SourceLedger) -> list[str]:
    kept: list[str] = []
    used = {registrable_domain(claim.source_url)}
    for url in claim.corroborated_by:
        domain = registrable_domain(url)
        if not url or domain in used or not ledger.fetched(url):
            continue
        text = ledger.page_text(url) or ""
        if not names_place(text, option):
            continue
        if not _supported(claim.value or "", normalize_text(text)):
            continue
        used.add(domain)
        kept.append(url)
    return kept


def verify_claim(name: str, claim: Claim, option: Option, ledger: SourceLedger) -> tuple[Claim, list[str]]:
    """Decide a claim's status from evidence. Returns the checked claim and the gaps it caused."""
    if not (claim.value or "").strip():
        return claim, []

    if claim.quote and claim.source_url:
        reason = _quote_failure(claim, ledger)
        if reason == "quote not found on the page":
            # The model often reorders or rewords a quote. Use the passage it was quoting, taken from the page.
            repaired = repair_quote(claim, ledger.page_text(claim.source_url))
            if repaired is not None:
                candidate = claim.model_copy(update={"quote": repaired})
                if _quote_failure(candidate, ledger) is None:
                    claim, reason = candidate, None
        if reason is not None:
            fixed = claim.model_copy(update={"status": "unverified", "source_quality": None, "corroborated_by": []})
            return fixed, [f"{name.replace('_', ' ')}: {reason}; shown as unverified"]
        quality = source_quality(claim.source_url, option, ledger)
        corroborated = _corroborators(claim, option, ledger)
        status = "confirmed" if quality == "official" or corroborated else "reported"
        return claim.model_copy(update={"status": status, "source_quality": quality, "corroborated_by": corroborated}), []

    cleared = {"source_quality": None, "corroborated_by": []}
    if claim.status == "estimated" and (claim.basis or "").strip():
        return claim.model_copy(update=cleared | {"status": "estimated"}), []
    # No quote and no stated basis: nothing backs this value.
    gaps: list[str] = []
    label = name.replace("_", " ")
    if claim.status == "estimated":
        gaps.append(f"{label}: estimate has no stated basis; shown as unverified")
    elif claim.status in {"confirmed", "reported"} or claim.quote:
        gaps.append(f"{label}: no quote from an opened page backs it; shown as unverified")
    return claim.model_copy(update=cleared | {"status": "unverified"}), gaps


def _add_gap(gaps: list[str], gap: str) -> None:
    if gap not in gaps:
        gaps.append(gap)


def verify_option(option: Option, ledger: SourceLedger) -> Option:
    fixed = enforce_sources(option, ledger)
    gaps = list(fixed.gaps)
    for name in CLAIM_FIELDS:
        claim: Claim = getattr(fixed, name)
        checked, new_gaps = verify_claim(name, claim, fixed, ledger)
        setattr(fixed, name, checked)
        label = name.replace("_", " ")
        for gap in new_gaps:
            # enforce_sources may already have explained why this claim is not confirmed
            if claim.status == "unverified" and any(g.startswith(f"{name}:") or g.startswith(f"{label}:") for g in gaps):
                continue
            _add_gap(gaps, gap)
    fixed.gaps = gaps
    return fixed
