"""Scoring for candidate questions. Every weight is visible here and listed in the Settings sheet."""
import math
import re

WEIGHTS = {"ai": 45, "engagement": 25, "recency": 10, "fit": 20}
QUESTION_START = re.compile(r"^(how|what|which|should|does|do|is|are|can|why|where|when|could|would|who|any)\b", re.I)
REVIEW_REQUEST = re.compile(r"\b(review|rate|roast|feedback|critic\w*|ruthless|wrong with|suggestions?)\b", re.I)


def has_term(text, terms):
    text = text.lower()
    return any(re.search(r"(?<!\w)" + re.escape(t.lower()) + r"(?:s)?(?!\w)", text) for t in terms)


def classify(title):
    if REVIEW_REQUEST.search(title):
        return "Review request"
    if "?" in title or QUESTION_START.match(title.strip()):
        return "Question"
    return "Discussion"


def is_relevant(title, community, settings, cited=False, strict=False):
    """Cited pages came from topic prompts, so they count as relevant unless they match a noise term."""
    if community in settings.get("exclude_communities", []):
        return False
    if has_term(title, settings["noise_terms"]):
        return False
    if cited or community in settings.get("relevant_communities", []):
        return True
    if strict:  # untargeted sources such as Lemmy: "resume" alone also means "continue"
        return has_term(title, settings["strict_relevance_terms"]) or bool(
            re.search(r"\b(my|your|a|the|his|her)\s+resumes?\b", title, re.I))
    return has_term(title, settings["relevance_terms"])


def market_signals(text, settings):
    signals = []
    if has_term(text, settings["gcc_terms"]):
        signals.append("Gulf")
    if has_term(text, settings["uk_terms"]):
        signals.append("UK")
    return signals


def score(row, settings):
    """Return (total, parts). row needs: ai_mentions, ai_volume, comments, age_days, title, community, signals."""
    parts = {}
    mentions, volume = row.get("ai_mentions") or 0, row.get("ai_volume") or 0
    parts["ai"] = 0 if not mentions else (
        10 + 15 * min(1, math.log10(1 + mentions) / 1.5) + 20 * min(1, math.log10(1 + volume) / 4.5))
    comments = row.get("comments")
    parts["engagement"] = 8 if comments is None else 25 * min(1, math.log10(1 + comments) / 2.5)
    age = row.get("age_days")
    parts["recency"] = 4 if age is None else 10 if age <= 90 else 6 if age <= 365 else 2
    fit = 10 if has_term(row["title"], settings["relevance_terms"]) or row.get("community") in settings.get("relevant_communities", []) else 0
    fit += 5 if row.get("signals") or row.get("cited_in") else 0
    fit += 5 if has_term(row["title"], settings["intent_terms"]) else 0
    parts["fit"] = fit
    return round(sum(parts.values()), 1), {k: round(v, 1) for k, v in parts.items()}
