"""Signal taxonomy, decay and explainable scoring. Dummy data only.

The point of this module is judgement, not volume. A funding round, a new
VP Sales, a hiring spike and a website intent surge are not interchangeable
reasons to talk now. Each signal has a strength, a half-life, a hard expiry,
and copy guidance. Scores decay with age and scale with source confidence,
so a fresh, well-sourced trigger outranks a stale rumour on the same account.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class SignalSpec:
    name: str
    base_points: float        # contribution before decay and confidence, max 45
    half_life_days: float     # days for the signal value to halve
    max_age_days: int         # hard expiry, after this it is not a reason to talk
    why_now: str              # operator framing used in explainability output
    hook_template: str        # personalisation hook, filled from signal_detail


SIGNAL_SPECS = {
    "funding": SignalSpec(
        "funding", 40, 45, 90,
        "New capital usually means new headcount targets and budget to hit them.",
        "Saw the {detail}. Teams at that stage usually feel pipeline pressure first."),
    "leadership_change": SignalSpec(
        "leadership_change", 38, 60, 90,
        "A new revenue leader rebuilds the stack and the playbook in the first quarter.",
        "Saw {detail}. New leaders usually audit the outbound system before scaling it."),
    "intent_surge": SignalSpec(
        "intent_surge", 36, 14, 30,
        "Third-party intent decays fast. It is a this-week signal, not a this-quarter one.",
        "Noticed {detail}. That usually means the team is actively comparing options."),
    "hiring_sales": SignalSpec(
        "hiring_sales", 34, 30, 60,
        "Hiring sellers before pipeline exists is how quota capacity gets stranded.",
        "Saw {detail}. Hiring ahead of pipeline is where outbound systems get tested."),
    "hiring_sdr": SignalSpec(  # legacy alias kept so older Clay exports still parse
        "hiring_sdr", 34, 30, 60,
        "Hiring SDRs before pipeline exists is how quota capacity gets stranded.",
        "Saw {detail}. Hiring ahead of pipeline is where outbound systems get tested."),
    "expansion": SignalSpec(
        "expansion", 26, 60, 90,
        "A new market or segment needs a new account list, not a copy of the old one.",
        "Saw {detail}. New segments usually need their own ICP and signal logic."),
    "tech_change": SignalSpec(
        "tech_change", 22, 45, 90,
        "A stack change opens a window while workflows are being rewired anyway.",
        "Saw {detail}. Stack changes are when routing and enrichment rules get rebuilt."),
    "technographic": SignalSpec(  # legacy alias for tech_change
        "technographic", 22, 45, 90,
        "A stack change opens a window while workflows are being rewired anyway.",
        "Saw {detail}. Stack changes are when routing and enrichment rules get rebuilt."),
    "product_launch": SignalSpec(
        "product_launch", 24, 30, 60,
        "A launch creates a new buyer and a new message that outbound has to carry.",
        "Saw {detail}. Launches usually expose whether the account list matches the new buyer."),
}

# Canonical names collapse aliases for reporting, so signal mix is not split
# across two labels for the same trigger.
CANONICAL = {"hiring_sdr": "hiring_sales", "technographic": "tech_change"}


def canonical(signal_type: str) -> str:
    key = (signal_type or "").strip().lower()
    return CANONICAL.get(key, key)


def decay_multiplier(age_days: int, half_life_days: float) -> float:
    """Exponential decay: 1.0 today, 0.5 at one half-life, 0.25 at two."""
    if age_days <= 0:
        return 1.0
    return math.pow(0.5, age_days / half_life_days)


@dataclass
class SignalScore:
    signal_type: str
    age_days: int
    confidence: float
    decay: float
    points: float
    expired: bool
    explanation: str


def score_signal(signal_type: str, signal_date: date, run_date: date,
                 confidence: float) -> SignalScore:
    """Score one signal with decay and confidence. Caller validates inputs."""
    key = (signal_type or "").strip().lower()
    spec = SIGNAL_SPECS[key]
    age = (run_date - signal_date).days
    decay = decay_multiplier(age, spec.half_life_days)
    points = round(spec.base_points * decay * confidence, 1)
    expired = age > spec.max_age_days
    explanation = (
        f"{canonical(key)} base {spec.base_points:g} x decay {decay:.2f} "
        f"({age}d old, half-life {spec.half_life_days:g}d) x confidence "
        f"{confidence:.2f} = {points:g}"
    )
    return SignalScore(canonical(key), age, confidence, round(decay, 3),
                       points, expired, explanation)


def parse_secondary_signals(raw: str):
    """Parse 'type:YYYY-MM-DD:confidence;type:YYYY-MM-DD:confidence'.

    Returns (list of (type, date, confidence), error or None). Secondary
    signals corroborate the primary trigger. They add a capped bonus, they
    never rescue an expired or unknown primary signal.
    """
    parsed = []
    text = (raw or "").strip()
    if not text:
        return parsed, None
    for chunk in text.split(";"):
        chunk = chunk.strip()
        if not chunk:
            continue
        parts = [p.strip() for p in chunk.split(":")]
        if len(parts) != 3:
            return [], f"secondary signal malformed: {chunk}"
        sig_type, sig_date, sig_conf = parts
        if sig_type.lower() not in SIGNAL_SPECS:
            return [], f"secondary signal unknown type: {sig_type}"
        try:
            parsed_date = date.fromisoformat(sig_date)
            parsed_conf = float(sig_conf)
        except ValueError:
            return [], f"secondary signal bad date or confidence: {chunk}"
        if not 0.0 <= parsed_conf <= 1.0:
            return [], f"secondary signal confidence out of range: {chunk}"
        parsed.append((sig_type.lower(), parsed_date, parsed_conf))
    return parsed, None


SECONDARY_BONUS_CAP = 8.0


def secondary_bonus(secondary, run_date: date, primary_type: str = "",
                    confidence_floor: float = 0.5):
    """Capped corroboration bonus. Expired secondary signals add nothing.
    A copy of the primary signal is not corroboration, and a secondary
    signal below the confidence floor is a rumour, not evidence. Each
    canonical signal type corroborates at most once."""
    total = 0.0
    notes = []
    seen = {canonical(primary_type)} if primary_type else set()
    for sig_type, sig_date, sig_conf in secondary:
        scored = score_signal(sig_type, sig_date, run_date, sig_conf)
        if scored.signal_type in seen:
            notes.append(f"{scored.signal_type} duplicates primary or another "
                         f"secondary, no bonus")
            continue
        seen.add(scored.signal_type)
        if sig_conf < confidence_floor:
            notes.append(f"{scored.signal_type} below confidence floor, no bonus")
            continue
        if scored.expired or scored.age_days < 0:
            notes.append(f"{scored.signal_type} expired, no bonus")
            continue
        # Corroboration is worth a quarter of a standalone signal, capped.
        contribution = scored.points * 0.25
        total += contribution
        notes.append(f"{scored.signal_type} +{contribution:.1f}")
    bonus = round(min(total, SECONDARY_BONUS_CAP), 1)
    return bonus, "; ".join(notes)
