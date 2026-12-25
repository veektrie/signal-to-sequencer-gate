"""Signal to sequencer gate v3. Synthetic data only.

Takes signal rows the way a Clay table would export them, applies suppression,
CRM status, cooldown, contactability, verification, ICP fit, seniority and
signal evidence gates, then scores survivors on fit plus decayed signal
strength, tiers them, routes them to a campaign, caps contacts per account,
and writes sequencer-ready, rejected, audit-log and summary outputs. Every
row, accepted or rejected, carries an explainable reason. Nothing reaches
Smartlead or Instantly unless it passes every gate.

Design choices a reviewer should check:
- Fail closed. Unknown CRM status, unknown opt-out value, missing domain,
  bad dates and bad counts all reject. A gate that fails open is a mailing
  list with extra steps.
- Blocks carry across rows. If any row for a contact says opt-out, or any
  row for an account says customer, every row for that contact or account
  is blocked. Exports disagree with themselves; the safest row wins.
- Shadow evaluation. The decision reason is the first failed gate, but all
  failed gates are recorded, so rejection counts do not depend on gate
  order and the commercial cost model does not misattribute exposure.
- Suppression is checked against the email, the company domain, the email
  domain and its parent domains, and the company name. A blank domain field
  cannot bypass a domain suppression.

Standard library only. No API calls, no real people or companies. All dummy
emails use the .invalid TLD so nothing here can be sent by accident.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from signals import (SIGNAL_SPECS, canonical, parse_secondary_signals,
                     score_signal, secondary_bonus)

HERE = Path(__file__).parent
VERSION = "3.0.0"
TODAY = date(2026, 12, 17)  # fixed dummy run date, so output is reproducible
DATA_LABEL = "synthetic_illustrative_not_client_results"

ICP_INDUSTRIES = {"saas": 25, "fintech": 25, "payments": 23}
ICP_MIN_EMPLOYEES = 20
ICP_MAX_EMPLOYEES = 2000
CORE_SIZE = (50, 500)
SUPPORTED_REGIONS = {"amer": 5, "emea": 5, "apac": 3, "latam": 2}
COOLDOWN_DAYS = 90
MAX_CONTACTS_PER_DOMAIN = 2
DEFAULT_CONFIDENCE = 0.8

REQUIRED_COLUMNS = ["row_id", "email", "company", "domain", "title",
                    "industry", "employee_count", "region", "signal_type",
                    "signal_date", "signal_detail", "email_status",
                    "crm_status", "opt_out"]
OPTIONAL_COLUMNS = ["first_name", "last_name", "signal_confidence",
                    "secondary_signals", "intent_score",
                    "last_sequenced_days_ago"]

ROLE_BASED_PREFIXES = {"info", "hello", "sales", "support", "admin", "contact",
                       "team", "office", "marketing", "noreply", "no-reply"}
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

CRM_BLOCKED = {"customer", "open_opportunity", "churned_recent"}
CRM_KNOWN = CRM_BLOCKED | {"prospect", "churned", "partner", "competitor",
                           "closed_lost", "unqualified"}
OPT_OUT_TRUE = {"true", "yes", "1", "y", "unsubscribed", "opted_out", "opt_out"}
OPT_OUT_FALSE = {"false", "no", "0", "n", ""}
EMAIL_STATUSES = {"verified", "risky", "catch_all", "unverified", "invalid",
                  "unknown", ""}

# Title taxonomy. Word boundaries matter: "international" contains "intern"
# and "partnerships" contains "partner", and neither should decide a send.
TITLE_RULES = [
    (r"chief revenue officer|\bcro\b|chief executive|\bceo\b|chief growth", 10, "c_level"),
    (r"\bvp\b|vice president|\bsvp\b|\bevp\b", 10, "vp"),
    (r"\bfounder\b|\bco-founder\b|\bowner\b|\bpartner\b", 9, "founder"),
    (r"\bhead of\b|\bhead,", 8, "head"),
    (r"\bdirector\b", 7, "director"),
    (r"\bprincipal\b|\blead\b", 5, "lead"),
]
# Hard exclusions: these titles never sequence, whatever else the title says.
# "Assistant to the VP Sales" is not a VP.
TITLE_HARD_EXCLUSIONS = (r"\bassistant\b|\bcoordinator\b|\bintern\b|"
                         r"\brepresentative\b|\bsdr\b|\bbdr\b")
TITLE_SOFT_EXCLUSIONS = r"\bspecialist\b|\bassociate\b|\bmanager\b"
# Wrong-function senior titles. An HR Director is senior and still the wrong
# buyer for a revenue outbound motion, unless the title also names revenue.
TITLE_WRONG_FUNCTION = (r"\bhr\b|human resources|\bpeople\b|\bfinance\b|"
                        r"\blegal\b|\bengineering\b|\bsupport\b|\brecruiting\b")
TITLE_REVENUE_FUNCTION = (r"sales|revenue|growth|marketing|demand|pipeline|"
                          r"business development|go.to.market|\bgtm\b|commercial")


@dataclass
class GateConfig:
    run_date: date = TODAY
    max_contacts_per_domain: int = MAX_CONTACTS_PER_DOMAIN
    cooldown_days: int = COOLDOWN_DAYS
    confidence_floor: float = 0.5
    intent_threshold: int = 70
    tier1_priority: float = 75.0
    tier1_signal_min: float = 18.0
    tier2_priority: float = 55.0
    tier2_signal_min: float = 8.0
    allow_catch_all: bool = False

    def __post_init__(self):
        if self.max_contacts_per_domain < 1:
            raise ValueError("max_contacts_per_domain must be at least 1")
        if self.cooldown_days < 0:
            raise ValueError("cooldown_days cannot be negative")
        if not 0.0 <= self.confidence_floor <= 1.0:
            raise ValueError("confidence_floor must be between 0 and 1")
        if not 0 <= self.intent_threshold <= 100:
            raise ValueError("intent_threshold must be between 0 and 100")
        if not 0 <= self.tier2_priority <= self.tier1_priority <= 100:
            raise ValueError("tier priorities must satisfy 0 <= tier2 <= tier1 <= 100")
        if self.tier1_signal_min < 0 or self.tier2_signal_min < 0:
            raise ValueError("tier signal minimums cannot be negative")

    def as_dict(self):
        return {"run_date": self.run_date.isoformat(),
                "max_contacts_per_domain": self.max_contacts_per_domain,
                "cooldown_days": self.cooldown_days,
                "confidence_floor": self.confidence_floor,
                "intent_threshold": self.intent_threshold,
                "tier1_priority": self.tier1_priority,
                "tier1_signal_min": self.tier1_signal_min,
                "tier2_priority": self.tier2_priority,
                "tier2_signal_min": self.tier2_signal_min,
                "allow_catch_all": self.allow_catch_all}


@dataclass
class Decision:
    row: dict
    accepted: bool = False
    reason: str = ""
    gate_trace: list = field(default_factory=list)
    all_failures: list = field(default_factory=list)  # shadow evaluation
    fit_score: float = 0.0
    signal_score: float = 0.0
    priority_score: float = 0.0
    tier: str = ""
    score_breakdown: str = ""
    why_now: str = ""
    hook: str = ""
    campaign_route: str = ""
    copy_depth: str = ""
    channel_plan: str = ""
    seniority: str = ""
    signal_type: str = ""
    signal_age_days: object = ""


def norm(value) -> str:
    return (value or "").strip().lower()


def norm_enum(value) -> str:
    """Normalise enum-ish fields: 'Open Opportunity' and 'open-opportunity'
    both become 'open_opportunity', so spelling variants cannot fail open."""
    return re.sub(r"[\s\-]+", "_", norm(value))


def parse_employee_count(raw):
    """Accept '120' and Clay-style ranges '51-200' (midpoint). None if bad."""
    text = (raw or "").strip().replace(",", "")
    if not text:
        return None
    m = re.fullmatch(r"(\d+)\s*[-]\s*(\d+)", text)
    if m:
        low, high = int(m.group(1)), int(m.group(2))
        return (low + high) // 2 if high >= low else None
    try:
        value = int(float(text)) if "." in text else int(text)
    except ValueError:
        return None
    return value if value > 0 else None


def classify_title(title: str):
    text = norm(title)
    if not text:
        return 0, ""
    if re.search(TITLE_HARD_EXCLUSIONS, text):
        return 0, ""
    if re.search(TITLE_WRONG_FUNCTION, text) and not re.search(
            TITLE_REVENUE_FUNCTION, text):
        return 0, ""
    senior = any(re.search(pattern, text) for pattern, _, _ in TITLE_RULES[:4])
    if re.search(TITLE_SOFT_EXCLUSIONS, text) and not senior:
        return 0, ""
    for pattern, points, label in TITLE_RULES:
        if re.search(pattern, text):
            return points, label
    return 0, ""


def fit_breakdown(row, employees: int, title_points: int):
    industry_points = ICP_INDUSTRIES[norm(row.get("industry"))]
    if CORE_SIZE[0] <= employees <= CORE_SIZE[1]:
        size_points, size_label = 15, "core 50-500 band"
    elif employees <= 1000:
        size_points, size_label = 10, "adjacent size band"
    else:
        size_points, size_label = 5, "upper size band, longer cycle"
    region = norm(row.get("region"))
    region_points = SUPPORTED_REGIONS.get(region, 0)
    total = industry_points + size_points + region_points + title_points
    detail = (f"fit {total:g} = industry {industry_points:g} + size "
              f"{size_points:g} ({size_label}, {employees} employees) + "
              f"region {region_points:g} ({region or 'unknown'}) + "
              f"seniority {title_points:g}")
    return float(total), detail


def tier_for(priority: float, signal_points: float,
             config: GateConfig = None) -> str:
    """Tier 1 needs priority and a live signal. Tier 2 needs a signal floor
    too, because maximum fit alone (55) would otherwise reach tier 2 with
    almost no reason to talk now. Fit is eligibility, signal is urgency."""
    config = config or GateConfig()
    if priority >= config.tier1_priority and signal_points >= config.tier1_signal_min:
        return "tier_1"
    if priority >= config.tier2_priority and signal_points >= config.tier2_signal_min:
        return "tier_2"
    return "tier_3"


ROUTING = {
    "tier_1": ("signal_tier1_multichannel", "deep_personalisation",
               "email + LinkedIn touch, manual review before send"),
    "tier_2": ("signal_tier2_email", "signal_hook_plus_segment_proof",
               "email sequence, hook checked against signal detail"),
    "tier_3": ("signal_tier3_nurture", "segment_copy_only",
               "email nurture, no deep personalisation spend"),
}


SUPPRESSION_SCOPES = {"email", "domain", "company"}
PERMANENT_REASON = re.compile(r"opt(ed)?[ -]?out|unsubscri|do not (email|contact)",
                              re.IGNORECASE)


def load_suppression(rows, run_date: date):
    """Normalise suppression to {(scope, value): reason}, honouring expiry.

    Supports scoped (scope,value,reason,expires_on) and legacy (domain,reason).
    Expired suppression no longer blocks, except opt-outs, which are
    permanent: an opt-out with an expiry date is a data error, not a
    permission. Unknown scopes raise, because a suppression row that can
    never match is worse than a loud failure. Bad expiry fails closed."""
    suppression, expired = {}, []
    for row in rows:
        if "scope" in row and "value" in row:
            scope, value = norm(row["scope"]), norm(row["value"])
        else:
            scope, value = "domain", norm(row.get("domain"))
        if not value:
            continue
        if scope not in SUPPRESSION_SCOPES:
            raise ValueError(
                f"unknown suppression scope {scope!r} for value {value!r}: "
                f"expected one of {sorted(SUPPRESSION_SCOPES)}")
        reason = row.get("reason", "suppressed")
        expires = (row.get("expires_on") or "").strip()
        if expires and not PERMANENT_REASON.search(reason or ""):
            try:
                if date.fromisoformat(expires) < run_date:
                    expired.append(value)
                    continue
            except ValueError:
                pass  # bad expiry fails closed: suppression still blocks
        suppression[(scope, value)] = reason
    return suppression, expired


def parent_domains(domain: str):
    """mail.existingco.invalid -> [mail.existingco.invalid, existingco.invalid]"""
    parts = [p for p in norm(domain).split(".") if p]
    return [".".join(parts[i:]) for i in range(max(len(parts) - 1, 1))]


def suppression_hit(row, suppression):
    """Check every identity the row carries, not just the domain field.
    A blank domain field or a mail subdomain must not bypass suppression."""
    email = norm(row.get("email"))
    email_domain = email.partition("@")[2] if "@" in email else ""
    candidates = [("email", email)]
    for domain in {norm(row.get("domain")), email_domain}:
        for parent in parent_domains(domain) if domain else []:
            candidates.append(("domain", parent))
    candidates.append(("company", norm(row.get("company"))))
    for scope, value in candidates:
        if value and (scope, value) in suppression:
            return scope, suppression[(scope, value)]
    return None


def account_key(row) -> str:
    """Account identity for caps and cross-row blocks: company domain if
    present, else the email domain. Blank domains must not share one cap."""
    domain = norm(row.get("domain"))
    if domain:
        return domain
    email = norm(row.get("email"))
    return email.partition("@")[2] if "@" in email else ""


def cross_row_blocks(rows):
    """Aggregate blocks across duplicate and sibling rows before evaluating.

    Returns (opted_out_emails, blocked_accounts, recent_emails) mapping to
    the row_id that carried the block, so the reason can cite its source."""
    opted_out, blocked_accounts, recent = {}, {}, {}
    for row in rows:
        email = norm(row.get("email"))
        if email and norm_enum(row.get("opt_out")) in OPT_OUT_TRUE:
            opted_out.setdefault(email, row.get("row_id", ""))
        if norm_enum(row.get("crm_status")) in CRM_BLOCKED:
            key = account_key(row)
            if key:
                blocked_accounts.setdefault(
                    key, (norm_enum(row.get("crm_status")),
                          row.get("row_id", "")))
        last_seq = (row.get("last_sequenced_days_ago") or "").strip()
        if email and last_seq:
            try:
                days = int(last_seq)
            except ValueError:
                continue
            if email not in recent or days < recent[email][0]:
                recent[email] = (days, row.get("row_id", ""))
    return opted_out, blocked_accounts, recent


def evaluate_row(row, suppression, config: GateConfig, blocks=None) -> Decision:
    """Shadow evaluation: every gate runs, all failures are recorded, the
    first failure is the decision reason. Gate order is the judgement for
    the reason a human reads; the full failure list is what the cost model
    and data-quality report use."""
    d = Decision(row=row)
    run_date = config.run_date
    opted_out, blocked_accounts, recent = blocks or ({}, {}, {})
    failures = []

    def check(name, failure_reason=None):
        if failure_reason:
            failures.append((name, failure_reason))
            d.gate_trace.append(f"{name}:fail")
        else:
            d.gate_trace.append(f"{name}:pass")
        return failure_reason is None

    hit = suppression_hit(row, suppression)
    check("suppression", f"suppressed {hit[0]}: {hit[1]}" if hit else None)

    crm_status = norm_enum(row.get("crm_status")) or "prospect"
    account = account_key(row)
    if crm_status not in CRM_KNOWN:
        check("crm_status",
              f"unknown CRM status {row.get('crm_status')!r}, fail closed")
    elif crm_status in CRM_BLOCKED:
        check("crm_status", f"CRM status blocks cold outbound: {crm_status}")
    elif account in blocked_accounts:
        status, source = blocked_accounts[account]
        check("crm_status",
              f"account blocked by sibling row {source}: CRM status {status}")
    else:
        check("crm_status")

    email = norm(row.get("email"))
    opt_out = norm_enum(row.get("opt_out"))
    if opt_out not in OPT_OUT_TRUE | OPT_OUT_FALSE:
        check("opt_out", f"unknown opt-out value {row.get('opt_out')!r}, fail closed")
    elif opt_out in OPT_OUT_TRUE:
        check("opt_out", "contact opted out")
    elif email in opted_out:
        check("opt_out",
              f"contact opted out on duplicate row {opted_out[email]}")
    else:
        check("opt_out")

    last_seq = (row.get("last_sequenced_days_ago") or "").strip()
    cooldown_reason = None
    if last_seq:
        try:
            days = int(last_seq)
            if days < 0:
                cooldown_reason = "last sequenced value negative, fail closed"
            elif days < config.cooldown_days:
                cooldown_reason = (f"sequenced {days} days ago, "
                                   f"cooldown is {config.cooldown_days}")
        except ValueError:
            cooldown_reason = "last sequenced value invalid, fail closed"
    if cooldown_reason is None and email in recent:
        days, source = recent[email]
        if days < config.cooldown_days:
            cooldown_reason = (f"sequenced {days} days ago on duplicate row "
                               f"{source}, cooldown is {config.cooldown_days}")
    check("cooldown", cooldown_reason)

    domain = norm(row.get("domain"))
    if not email:
        check("contactability", "missing email")
    elif not EMAIL_RE.match(email):
        check("contactability", f"email malformed: {email}")
    elif email.partition("@")[0] in ROLE_BASED_PREFIXES:
        check("contactability", f"role-based inbox, not a person: {email}")
    elif not domain:
        check("contactability", "missing company domain, fail closed")
    elif not (email.partition("@")[2] == domain
              or email.partition("@")[2].endswith("." + domain)):
        check("contactability",
              f"email domain {email.partition('@')[2]} does not match "
              f"company domain {domain}")
    else:
        check("contactability")

    status = norm_enum(row.get("email_status"))
    if status == "verified" or (config.allow_catch_all and status == "catch_all"):
        check("verification")
    elif status not in EMAIL_STATUSES:
        check("verification", f"unknown email status {row.get('email_status')!r}, fail closed")
    else:
        check("verification",
              f"email not verified: status is {status or 'missing'}")

    industry_ok = norm(row.get("industry")) in ICP_INDUSTRIES
    check("icp_industry", None if industry_ok else
          f"outside ICP industry: {row.get('industry')}")

    employees = parse_employee_count(row.get("employee_count"))
    if employees is None:
        check("icp_size", "employee count missing or not a number, fail closed")
    elif employees < ICP_MIN_EMPLOYEES:
        check("icp_size", f"below ICP size floor: {employees} employees")
    elif employees > ICP_MAX_EMPLOYEES:
        check("icp_size",
              f"above ICP size ceiling: {employees} employees, enterprise motion")
    else:
        check("icp_size")

    region_ok = norm(row.get("region")) in SUPPORTED_REGIONS
    check("region", None if region_ok else
          f"region not in supported motion: {row.get('region') or 'missing'}")

    title_points, seniority = classify_title(row.get("title", ""))
    check("seniority", None if title_points else
          f"title below decision-maker bar: {row.get('title')}")
    d.seniority = seniority

    signal_type = norm(row.get("signal_type"))
    signal_reason = None
    scored = bonus = None
    bonus_notes = ""
    age = None
    detail = (row.get("signal_detail") or "").strip()
    if signal_type not in SIGNAL_SPECS:
        signal_reason = f"unknown signal type: {row.get('signal_type') or 'missing'}"
    elif not detail:
        signal_reason = "missing signal evidence detail, hook would be generic"
    else:
        try:
            signal_date = date.fromisoformat((row.get("signal_date") or "").strip())
        except ValueError:
            signal_date = None
            signal_reason = "signal date missing or invalid, fail closed"
        if signal_date is not None:
            age = (run_date - signal_date).days
            conf_raw = (row.get("signal_confidence") or "").strip()
            confidence = None
            if conf_raw:
                try:
                    confidence = float(conf_raw)
                except ValueError:
                    signal_reason = "signal confidence invalid, fail closed"
                if confidence is not None and not 0.0 <= confidence <= 1.0:
                    signal_reason = f"signal confidence out of range: {confidence}"
                    confidence = None
            else:
                confidence = DEFAULT_CONFIDENCE
                d.row = {**row, "_confidence_defaulted": "true"}
            if signal_reason is None and age < 0:
                signal_reason = f"signal date in the future: {signal_date.isoformat()}"
            if signal_reason is None and confidence < config.confidence_floor:
                signal_reason = (f"signal confidence too low to personalise on: "
                                 f"{confidence:.2f} (floor {config.confidence_floor:g})")
            if signal_reason is None and canonical(signal_type) == "intent_surge":
                try:
                    intent_score = int((row.get("intent_score") or "").strip())
                except ValueError:
                    signal_reason = "intent signal missing intent score, fail closed"
                else:
                    if not 0 <= intent_score <= 100:
                        signal_reason = f"intent score out of range: {intent_score}"
                    elif intent_score < config.intent_threshold:
                        signal_reason = (f"intent score {intent_score} below surge "
                                         f"threshold {config.intent_threshold}")
            if signal_reason is None:
                scored = score_signal(signal_type, signal_date, run_date, confidence)
                if scored.expired:
                    spec = SIGNAL_SPECS[signal_type]
                    signal_reason = (f"signal stale: {canonical(signal_type)} is "
                                     f"{age} days old, limit is {spec.max_age_days}")
                    scored = None
            if signal_reason is None:
                secondary, error = parse_secondary_signals(
                    row.get("secondary_signals", ""))
                if error:
                    signal_reason = error
                else:
                    bonus, bonus_notes = secondary_bonus(
                        secondary, run_date, primary_type=signal_type,
                        confidence_floor=config.confidence_floor)
    check("signal", signal_reason)

    d.all_failures = failures
    if failures:
        d.reason = failures[0][1]
        return d

    fit, fit_detail = fit_breakdown(row, employees, title_points)
    signal_points = round(min(scored.points + bonus, 45.0), 1)
    priority = round(min(fit + signal_points, 100.0), 1)
    d.fit_score, d.signal_score, d.priority_score = fit, signal_points, priority
    d.signal_type, d.signal_age_days = canonical(signal_type), age
    d.tier = tier_for(priority, signal_points, config)
    d.campaign_route, d.copy_depth, d.channel_plan = ROUTING[d.tier]
    d.why_now = SIGNAL_SPECS[signal_type].why_now
    # Tier 3 is segment copy only, so it does not export a personalised hook
    # it will never use. The hook stays available in the audit reason trail
    # via why_now, not as a sequencer variable pretending at personalisation.
    d.hook = ("" if d.tier == "tier_3" else
              SIGNAL_SPECS[signal_type].hook_template.format(detail=detail))
    bonus_text = f" + secondary bonus {bonus:g} ({bonus_notes})" if bonus else ""
    defaulted = " (confidence defaulted, not supplied)" if \
        d.row.get("_confidence_defaulted") else ""
    d.score_breakdown = (f"{fit_detail}; signal {signal_points:g} = "
                         f"{scored.explanation}{bonus_text}{defaulted}; "
                         f"priority {priority:g}")
    d.accepted = True
    d.reason = f"accepted {d.tier}: priority {priority:g}, {d.why_now}"
    return d


def validate_schema(rows):
    """File-level and row-level schema checks. Missing required columns are
    a file-level failure the caller should stop on; duplicate row_ids are
    quarantined per row. Returns (missing_columns, duplicate_row_ids,
    extra_columns)."""
    if not rows:
        return list(REQUIRED_COLUMNS), [], []
    columns = set()
    for row in rows:
        columns.update(k for k in row if k)
    missing = [c for c in REQUIRED_COLUMNS if c not in columns]
    extra = sorted(columns - set(REQUIRED_COLUMNS) - set(OPTIONAL_COLUMNS)
                   - {"_confidence_defaulted"})
    seen, duplicates = set(), []
    for row in rows:
        row_id = (row.get("row_id") or "").strip()
        if row_id and row_id in seen:
            duplicates.append(row_id)
        seen.add(row_id)
    return missing, duplicates, extra


def data_quality(rows, decisions):
    """Missingness, duplicates and conflicts: the report that tells an
    operator whether the export or the market is the problem."""
    fields = REQUIRED_COLUMNS + OPTIONAL_COLUMNS
    missing = {f: sum(1 for r in rows if not (r.get(f) or "").strip())
               for f in fields}
    emails = Counter(norm(r.get("email")) for r in rows if norm(r.get("email")))
    by_email = defaultdict(list)
    for r in rows:
        if norm(r.get("email")):
            by_email[norm(r.get("email"))].append(r)
    conflicts = 0
    for group in by_email.values():
        if len(group) > 1:
            opt_values = {norm_enum(r.get("opt_out")) in OPT_OUT_TRUE
                          for r in group}
            crm_values = {norm_enum(r.get("crm_status")) for r in group}
            if len(opt_values) > 1 or len(crm_values) > 1:
                conflicts += 1
    return {
        "missing_by_field": {k: v for k, v in missing.items() if v},
        "duplicate_emails": sum(1 for c in emails.values() if c > 1),
        "duplicate_email_rows": sum(c - 1 for c in emails.values() if c > 1),
        "conflicting_duplicate_contacts": conflicts,
        "confidence_defaulted_rows": sum(
            1 for d in decisions if d.row.get("_confidence_defaulted")),
        "rows_with_multiple_failures": sum(
            1 for d in decisions if len(d.all_failures) > 1),
    }


def gate(rows, suppression_input, config: GateConfig = None):
    """Return (accepted, rejected, decisions). Ranking before dedupe and
    account capping is deliberate: strongest signal wins, not first exported.
    Input order never changes the outcome: ties break on email then row_id."""
    config = config or GateConfig()
    if isinstance(suppression_input, dict) and suppression_input and \
            all(isinstance(k, tuple) for k in suppression_input):
        suppression = suppression_input
    elif isinstance(suppression_input, dict):
        suppression = {("domain", norm(k)): v
                       for k, v in suppression_input.items()}
    else:
        suppression, _ = load_suppression(suppression_input, config.run_date)

    blocks = cross_row_blocks(rows)
    _, duplicate_ids, _ = validate_schema(rows)
    duplicate_set = set(duplicate_ids)
    seen_ids = set()
    decisions = []
    for row in rows:
        d = evaluate_row(row, suppression, config, blocks)
        row_id = (row.get("row_id") or "").strip()
        if row_id in duplicate_set and row_id in seen_ids and d.accepted:
            d.accepted = False
            d.gate_trace.append("schema:fail")
            d.all_failures.append(
                ("schema", f"duplicate row_id {row_id}, quarantined"))
            d.reason = f"duplicate row_id {row_id}, quarantined"
        seen_ids.add(row_id)
        decisions.append(d)

    candidates = [d for d in decisions if d.accepted]
    candidates.sort(key=lambda d: (-d.priority_score, norm(d.row.get("email")),
                                   d.row.get("row_id", "")))

    seen_emails, domain_counts = {}, Counter()
    for d in candidates:
        email, account = norm(d.row.get("email")), account_key(d.row)
        if email in seen_emails:
            kept = seen_emails[email]
            d.accepted = False
            d.gate_trace.append("dedupe:fail")
            d.reason = (f"duplicate email, kept higher-priority row "
                        f"{kept.row.get('row_id')} (priority "
                        f"{kept.priority_score:g} over {d.priority_score:g})")
            d.all_failures.append(("dedupe", d.reason))
            continue
        d.gate_trace.append("dedupe:pass")
        if domain_counts[account] >= config.max_contacts_per_domain:
            d.accepted = False
            d.gate_trace.append("account_cap:fail")
            d.reason = (f"account contact cap: {config.max_contacts_per_domain} "
                        f"contacts already accepted for {account}")
            d.all_failures.append(("account_cap", d.reason))
            continue
        d.gate_trace.append("account_cap:pass")
        seen_emails[email] = d
        domain_counts[account] += 1

    accepted = [accepted_row(d) for d in candidates if d.accepted]
    rejected = [{**{k: v for k, v in d.row.items()
                    if not k.startswith("_")},
                 "reject_reason": d.reason,
                 "all_failed_gates": ";".join(g for g, _ in d.all_failures),
                 "data_label": DATA_LABEL}
                for d in decisions if not d.accepted]
    return accepted, rejected, decisions


def accepted_row(d: Decision) -> dict:
    row = d.row
    return {
        "row_id": row.get("row_id", ""),
        "email": norm(row.get("email")), "first_name": row.get("first_name", ""),
        "last_name": row.get("last_name", ""), "company_name": row.get("company", ""),
        "domain": account_key(row),
        "title": row.get("title", ""), "seniority": d.seniority, "tier": d.tier,
        "fit_score": d.fit_score, "signal_score": d.signal_score,
        "priority_score": d.priority_score, "signal_type": d.signal_type,
        "signal_date": row.get("signal_date", ""), "signal_age_days": d.signal_age_days,
        "campaign_route": d.campaign_route, "copy_depth": d.copy_depth,
        "channel_plan": d.channel_plan, "custom_first_line_hook": d.hook,
        "why_now": d.why_now, "score_breakdown": d.score_breakdown,
        "data_label": DATA_LABEL,
    }


def audit_records(decisions, run_id: str):
    return [{
        "run_id": run_id, "row_id": d.row.get("row_id", ""),
        "email": norm(d.row.get("email")), "company": d.row.get("company", ""),
        "domain": account_key(d.row),
        "decision": "accepted" if d.accepted else "rejected",
        "tier": d.tier if d.accepted else "", "fit_score": d.fit_score,
        "signal_score": d.signal_score, "priority_score": d.priority_score,
        "reason": d.reason, "gate_trace": ">".join(d.gate_trace),
        "all_failed_gates": ";".join(g for g, _ in d.all_failures),
        "score_breakdown": d.score_breakdown, "data_label": DATA_LABEL,
    } for d in decisions]


def summarise(rows, accepted, rejected, decisions, run_id, run_date,
              config: GateConfig = None):
    config = config or GateConfig(run_date=run_date)
    first_failure = Counter()
    all_failures = Counter()
    for d in decisions:
        if not d.accepted and d.all_failures:
            first_failure[d.all_failures[0][0]] += 1
        for gate_name, _ in d.all_failures:
            all_failures[gate_name] += 1
    accounts_accepted = len({r["domain"] for r in accepted})
    return {
        "run_id": run_id, "run_date": run_date.isoformat(),
        "gate_version": VERSION, "dummy_data_only": True,
        "data_label": DATA_LABEL,
        "config": config.as_dict(),
        "rows_in": len(rows), "accepted": len(accepted),
        "rejected": len(rejected),
        "acceptance_rate": round(len(accepted) / len(rows), 3) if rows else 0,
        "accounts_accepted": accounts_accepted,
        "contacts_per_accepted_account": round(
            len(accepted) / accounts_accepted, 2) if accounts_accepted else 0,
        "tiers": dict(Counter(r["tier"] for r in accepted)),
        "accepted_signal_mix": dict(Counter(r["signal_type"] for r in accepted)),
        "campaign_routes": dict(Counter(r["campaign_route"] for r in accepted)),
        "rejections_by_gate_first_failure": dict(first_failure),
        "failures_by_gate_shadow": dict(all_failures),
        "data_quality": data_quality(rows, decisions),
    }


def load_csv(path):
    with open(path, newline="", encoding="utf-8") as fh:
        rows = []
        for raw in csv.DictReader(fh):
            row = {}
            for key, value in raw.items():
                if key is None:
                    # Extra columns beyond the header: keep, do not crash.
                    row["_extra_columns"] = ";".join(value or [])
                else:
                    row[key] = value if value is not None else ""
            rows.append(row)
        return rows


def _csv_safe(value):
    """Neutralise spreadsheet formula injection in exported text."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def to_csv(rows, fieldnames):
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=fieldnames, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({k: _csv_safe(v) for k, v in row.items()})
    return out.getvalue()


def run_id_for(rows, suppression_rows, run_date, config: GateConfig = None):
    """Hash inputs, full config and code version, so two runs that can
    produce different output never share an ID."""
    config = config or GateConfig(run_date=run_date)
    clean_rows = [{k: v for k, v in r.items() if not k.startswith("_")}
                  for r in rows]
    payload = json.dumps({"rows": clean_rows, "suppression": suppression_rows,
                          "config": config.as_dict(), "version": VERSION},
                         sort_keys=True, default=str)
    return "run-" + hashlib.sha256(payload.encode()).hexdigest()[:12]


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Signal to sequencer gate, synthetic data only.")
    parser.add_argument("--input", default=str(HERE / "dummy_signals.csv"))
    parser.add_argument("--suppression", default=str(HERE / "dummy_suppression.csv"))
    parser.add_argument("--out-dir", default=str(HERE))
    parser.add_argument("--run-date", default=TODAY.isoformat())
    parser.add_argument("--max-per-domain", type=int,
                        default=MAX_CONTACTS_PER_DOMAIN)
    parser.add_argument("--cooldown-days", type=int, default=COOLDOWN_DAYS)
    parser.add_argument("--confidence-floor", type=float, default=0.5)
    parser.add_argument("--tier1-priority", type=float, default=75.0)
    parser.add_argument("--allow-catch-all", action="store_true",
                        help="let catch-all addresses sequence (risk decision, "
                             "off by default)")
    args = parser.parse_args(argv)

    run_date = date.fromisoformat(args.run_date)
    config = GateConfig(run_date=run_date,
                        max_contacts_per_domain=args.max_per_domain,
                        cooldown_days=args.cooldown_days,
                        confidence_floor=args.confidence_floor,
                        tier1_priority=args.tier1_priority,
                        allow_catch_all=args.allow_catch_all)
    rows, suppression_rows = load_csv(args.input), load_csv(args.suppression)
    missing, duplicate_ids, extra = validate_schema(rows)
    if missing:
        print(f"Schema failure: input is missing required columns {missing}. "
              f"No output written.", file=sys.stderr)
        return 2
    try:
        suppression, expired = load_suppression(suppression_rows, run_date)
    except ValueError as exc:
        print(f"Suppression failure: {exc}. No output written.",
              file=sys.stderr)
        return 2
    accepted, rejected, decisions = gate(rows, suppression, config)
    run_id = run_id_for(rows, suppression_rows, run_date, config)
    for record in accepted:
        record["run_id"] = run_id
    audit = audit_records(decisions, run_id)
    summary = summarise(rows, accepted, rejected, decisions, run_id,
                        run_date, config)
    if duplicate_ids:
        summary["data_quality"]["duplicate_row_ids"] = duplicate_ids
    if extra:
        summary["data_quality"]["extra_columns"] = extra
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    accepted_fields = ["run_id", "row_id", "email", "first_name", "last_name",
                       "company_name", "domain", "title", "seniority", "tier",
                       "fit_score", "signal_score", "priority_score",
                       "signal_type", "signal_date", "signal_age_days",
                       "campaign_route", "copy_depth", "channel_plan",
                       "custom_first_line_hook", "why_now", "score_breakdown",
                       "data_label"]
    (out_dir / "sequencer_ready.csv").write_text(
        to_csv(accepted, accepted_fields), encoding="utf-8")
    (out_dir / "rejected.csv").write_text(to_csv(rejected, [
        "row_id", "email", "company", "domain", "reject_reason",
        "all_failed_gates", "data_label"]), encoding="utf-8")
    (out_dir / "audit_log.csv").write_text(to_csv(audit, [
        "run_id", "row_id", "email", "company", "domain", "decision", "tier",
        "fit_score", "signal_score", "priority_score", "reason", "gate_trace",
        "all_failed_gates", "score_breakdown", "data_label"]), encoding="utf-8")
    (out_dir / "run_summary.json").write_text(
        json.dumps(summary, indent=2) + "\n", encoding="utf-8")

    print(f"Signal to sequencer gate v{VERSION}, synthetic data only. "
          f"No real people, companies or sends.\n")
    print(f"Run {run_id} on {run_date.isoformat()}  Rows in: {len(rows)}  "
          f"Accepted: {len(accepted)}  Rejected: {len(rejected)}")
    if expired:
        print(f"Expired suppressions ignored: {', '.join(sorted(expired))}")
    print("\nAccepted, priority order (sequencer_ready.csv):")
    for r in accepted[:25]:
        print(f"- {r['email']}  {r['company_name']}  {r['tier']}  priority "
              f"{r['priority_score']:g} (fit {r['fit_score']:g} + signal "
              f"{r['signal_score']:g})  {r['signal_type']}  -> {r['campaign_route']}")
    if len(accepted) > 25:
        print(f"  ... and {len(accepted) - 25} more accepted rows in the CSV")
    rejected_decisions = [d for d in decisions if not d.accepted]
    print("\nRejected, every row with a reason (rejected.csv, full trace in audit_log.csv):")
    for d in rejected_decisions[:25]:
        print(f"- {d.row.get('row_id')} {d.row.get('company')}: {d.reason}")
    if len(rejected_decisions) > 25:
        print(f"  ... and {len(rejected_decisions) - 25} more rejected rows in the CSV")
    print(f"\nSummary: {json.dumps(summary)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
