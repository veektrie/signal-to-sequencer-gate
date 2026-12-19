"""Signal to sequencer gate v2. Dummy data only.

Takes signal rows the way a Clay table would export them, applies suppression,
CRM status, cooldown, contactability, verification, ICP fit, seniority and
signal evidence gates, then scores survivors on fit plus decayed signal
strength, tiers them, routes them to a campaign, caps contacts per account,
and writes sequencer-ready, rejected, audit-log and summary outputs. Every
row, accepted or rejected, carries an explainable reason. Nothing reaches
Smartlead or Instantly unless it passes every gate.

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
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from signals import (SIGNAL_SPECS, canonical, parse_secondary_signals,
                     score_signal, secondary_bonus)

HERE = Path(__file__).parent
TODAY = date(2026, 12, 17)  # fixed dummy run date, so output is reproducible

ICP_INDUSTRIES = {"saas": 25, "fintech": 25, "payments": 23}
ICP_MIN_EMPLOYEES = 20
ICP_MAX_EMPLOYEES = 2000
CORE_SIZE = (50, 500)
SUPPORTED_REGIONS = {"amer": 5, "emea": 5, "apac": 3, "latam": 2}
COOLDOWN_DAYS = 90
MAX_CONTACTS_PER_DOMAIN = 2
DEFAULT_CONFIDENCE = 0.8

ROLE_BASED_PREFIXES = {"info", "hello", "sales", "support", "admin", "contact",
                       "team", "office", "marketing", "noreply", "no-reply"}
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

TITLE_RULES = [
    (("chief revenue officer", "cro", "chief executive", "ceo", "chief growth"), 10, "c_level"),
    (("vp", "vice president", "svp", "evp"), 10, "vp"),
    (("founder", "co-founder", "owner", "partner"), 9, "founder"),
    (("head of", "head,"), 8, "head"),
    (("director",), 7, "director"),
    (("principal", "lead"), 5, "lead"),
]
TITLE_EXCLUSIONS = ("assistant", "coordinator", "intern", "representative",
                    "sdr", "bdr", "specialist", "associate", "manager")


@dataclass
class GateConfig:
    run_date: date = TODAY
    max_contacts_per_domain: int = MAX_CONTACTS_PER_DOMAIN
    cooldown_days: int = COOLDOWN_DAYS


@dataclass
class Decision:
    row: dict
    accepted: bool = False
    reason: str = ""
    gate_trace: list = field(default_factory=list)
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
    text = f" {norm(title)} "
    if any(term in text for term in TITLE_EXCLUSIONS):
        if not any(term in text for term in (" vp ", "vice president", "chief", "head of")):
            return 0, ""
    for terms, points, label in TITLE_RULES:
        for term in terms:
            if term in ("vp", "cro", "ceo", "svp", "evp"):
                if re.search(rf"\b{term}\b", text):
                    return points, label
            elif term in text:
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


def tier_for(priority: float, signal_points: float) -> str:
    """Tier 1 needs both priority and a live signal. Fit alone is not urgency."""
    if priority >= 75 and signal_points >= 18:
        return "tier_1"
    if priority >= 55:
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


def load_suppression(rows, run_date: date):
    """Normalise suppression to {(scope, value): reason}, honouring expiry.
    Supports scoped v2 (scope,value,reason,expires_on) and legacy domain,reason.
    Expired suppression no longer blocks. Bad expiry fails closed."""
    suppression, expired = {}, []
    for row in rows:
        if "scope" in row and "value" in row:
            scope, value = norm(row["scope"]), norm(row["value"])
        else:
            scope, value = "domain", norm(row.get("domain"))
        if not value:
            continue
        expires = (row.get("expires_on") or "").strip()
        if expires:
            try:
                if date.fromisoformat(expires) < run_date:
                    expired.append(value)
                    continue
            except ValueError:
                pass
        suppression[(scope, value)] = row.get("reason", "suppressed")
    return suppression, expired


def suppression_hit(row, suppression):
    for scope, value in [("email", norm(row.get("email"))),
                         ("domain", norm(row.get("domain"))),
                         ("company", norm(row.get("company")))]:
        if value and (scope, value) in suppression:
            return scope, suppression[(scope, value)]
    return None


def evaluate_row(row, suppression, config: GateConfig) -> Decision:
    d = Decision(row=row)
    run_date = config.run_date

    def fail(name, reason):
        d.gate_trace.append(f"{name}:fail")
        d.reason = reason
        return d

    def passed(name):
        d.gate_trace.append(f"{name}:pass")

    hit = suppression_hit(row, suppression)
    if hit:
        return fail("suppression", f"suppressed {hit[0]}: {hit[1]}")
    passed("suppression")

    crm_status = norm(row.get("crm_status")) or "prospect"
    if crm_status in ("customer", "open_opportunity", "churned_recent"):
        return fail("crm_status", f"CRM status blocks cold outbound: {crm_status}")
    passed("crm_status")

    if norm(row.get("opt_out")) in ("true", "yes", "1"):
        return fail("opt_out", "contact opted out")
    last_seq = (row.get("last_sequenced_days_ago") or "").strip()
    if last_seq:
        try:
            days = int(last_seq)
        except ValueError:
            return fail("cooldown", "last sequenced value invalid, fail closed")
        if days < config.cooldown_days:
            return fail("cooldown", f"sequenced {days} days ago, cooldown is {config.cooldown_days}")
    passed("cooldown")

    email = norm(row.get("email"))
    if not email:
        return fail("contactability", "missing email")
    if not EMAIL_RE.match(email):
        return fail("contactability", f"email malformed: {email}")
    local, _, email_domain = email.partition("@")
    if local in ROLE_BASED_PREFIXES:
        return fail("contactability", f"role-based inbox, not a person: {email}")
    domain = norm(row.get("domain"))
    if domain and not (email_domain == domain or email_domain.endswith("." + domain)):
        return fail("contactability",
                    f"email domain {email_domain} does not match company domain {domain}")
    passed("contactability")

    status = norm(row.get("email_status"))
    if status != "verified":
        return fail("verification", f"email not verified: status is {status or 'missing'}")
    passed("verification")

    if norm(row.get("industry")) not in ICP_INDUSTRIES:
        return fail("icp_industry", f"outside ICP industry: {row.get('industry')}")
    passed("icp_industry")

    employees = parse_employee_count(row.get("employee_count"))
    if employees is None:
        return fail("icp_size", "employee count missing or not a number, fail closed")
    if employees < ICP_MIN_EMPLOYEES:
        return fail("icp_size", f"below ICP size floor: {employees} employees")
    if employees > ICP_MAX_EMPLOYEES:
        return fail("icp_size", f"above ICP size ceiling: {employees} employees, enterprise motion")
    passed("icp_size")

    if norm(row.get("region")) not in SUPPORTED_REGIONS:
        return fail("region", f"region not in supported motion: {row.get('region') or 'missing'}")
    passed("region")

    title_points, seniority = classify_title(row.get("title", ""))
    if title_points == 0:
        return fail("seniority", f"title below decision-maker bar: {row.get('title')}")
    d.seniority = seniority
    passed("seniority")

    signal_type = norm(row.get("signal_type"))
    if signal_type not in SIGNAL_SPECS:
        return fail("signal", f"unknown signal type: {row.get('signal_type') or 'missing'}")
    detail = (row.get("signal_detail") or "").strip()
    if not detail:
        return fail("signal", "missing signal evidence detail, hook would be generic")
    try:
        signal_date = date.fromisoformat((row.get("signal_date") or "").strip())
    except ValueError:
        return fail("signal", "signal date missing or invalid, fail closed")
    age = (run_date - signal_date).days
    if age < 0:
        return fail("signal", f"signal date in the future: {signal_date.isoformat()}")
    conf_raw = (row.get("signal_confidence") or "").strip()
    if conf_raw:
        try:
            confidence = float(conf_raw)
        except ValueError:
            return fail("signal", "signal confidence invalid, fail closed")
        if not 0.0 <= confidence <= 1.0:
            return fail("signal", f"signal confidence out of range: {confidence}")
    else:
        confidence = DEFAULT_CONFIDENCE
    if confidence < 0.5:
        return fail("signal", f"signal confidence too low to personalise on: {confidence:.2f}")
    if canonical(signal_type) == "intent_surge":
        try:
            intent_score = int((row.get("intent_score") or "").strip())
        except ValueError:
            return fail("signal", "intent signal missing intent score, fail closed")
        if intent_score < 70:
            return fail("signal", f"intent score {intent_score} below surge threshold 70")
    scored = score_signal(signal_type, signal_date, run_date, confidence)
    if scored.expired:
        spec = SIGNAL_SPECS[signal_type]
        return fail("signal", f"signal stale: {canonical(signal_type)} is {age} days old, limit is {spec.max_age_days}")
    secondary, error = parse_secondary_signals(row.get("secondary_signals", ""))
    if error:
        return fail("signal", error)
    bonus, bonus_notes = secondary_bonus(secondary, run_date)
    passed("signal")

    fit, fit_detail = fit_breakdown(row, employees, title_points)
    signal_points = round(min(scored.points + bonus, 45.0), 1)
    priority = round(min(fit + signal_points, 100.0), 1)
    d.fit_score, d.signal_score, d.priority_score = fit, signal_points, priority
    d.signal_type, d.signal_age_days = canonical(signal_type), age
    d.tier = tier_for(priority, signal_points)
    d.campaign_route, d.copy_depth, d.channel_plan = ROUTING[d.tier]
    d.why_now = SIGNAL_SPECS[signal_type].why_now
    d.hook = SIGNAL_SPECS[signal_type].hook_template.format(detail=detail)
    bonus_text = f" + secondary bonus {bonus:g} ({bonus_notes})" if bonus else ""
    d.score_breakdown = (f"{fit_detail}; signal {signal_points:g} = "
                         f"{scored.explanation}{bonus_text}; priority {priority:g}")
    d.accepted = True
    d.reason = f"accepted {d.tier}: priority {priority:g}, {d.why_now}"
    return d


def gate(rows, suppression_input, config: GateConfig = None):
    """Return (accepted, rejected, decisions). Ranking before dedupe and
    account capping is deliberate: strongest signal wins, not first exported."""
    config = config or GateConfig()
    if isinstance(suppression_input, dict) and suppression_input and \
            all(isinstance(k, tuple) for k in suppression_input):
        suppression = suppression_input
    elif isinstance(suppression_input, dict):
        suppression = {("domain", norm(k)): v for k, v in suppression_input.items()}
    else:
        suppression, _ = load_suppression(suppression_input, config.run_date)

    decisions = [evaluate_row(row, suppression, config) for row in rows]
    candidates = [d for d in decisions if d.accepted]
    candidates.sort(key=lambda d: (-d.priority_score, norm(d.row.get("email"))))

    seen_emails, domain_counts = {}, Counter()
    for d in candidates:
        email, domain = norm(d.row.get("email")), norm(d.row.get("domain"))
        if email in seen_emails:
            kept = seen_emails[email]
            d.accepted = False
            d.gate_trace.append("dedupe:fail")
            d.reason = (f"duplicate email, kept higher-priority row {kept.row.get('row_id')} "
                        f"(priority {kept.priority_score:g} over {d.priority_score:g})")
            continue
        d.gate_trace.append("dedupe:pass")
        if domain_counts[domain] >= config.max_contacts_per_domain:
            d.accepted = False
            d.gate_trace.append("account_cap:fail")
            d.reason = (f"account contact cap: {config.max_contacts_per_domain} "
                        f"contacts already accepted for {domain}")
            continue
        d.gate_trace.append("account_cap:pass")
        seen_emails[email] = d
        domain_counts[domain] += 1

    accepted = [accepted_row(d) for d in candidates if d.accepted]
    rejected = [{**d.row, "reject_reason": d.reason} for d in decisions if not d.accepted]
    return accepted, rejected, decisions


def accepted_row(d: Decision) -> dict:
    row = d.row
    return {
        "email": norm(row.get("email")), "first_name": row.get("first_name", ""),
        "last_name": row.get("last_name", ""), "company_name": row.get("company", ""),
        "title": row.get("title", ""), "seniority": d.seniority, "tier": d.tier,
        "fit_score": d.fit_score, "signal_score": d.signal_score,
        "priority_score": d.priority_score, "signal_type": d.signal_type,
        "signal_date": row.get("signal_date", ""), "signal_age_days": d.signal_age_days,
        "campaign_route": d.campaign_route, "copy_depth": d.copy_depth,
        "channel_plan": d.channel_plan, "custom_first_line_hook": d.hook,
        "why_now": d.why_now, "score_breakdown": d.score_breakdown,
    }


def audit_records(decisions, run_id: str):
    return [{
        "run_id": run_id, "row_id": d.row.get("row_id", ""),
        "email": norm(d.row.get("email")), "company": d.row.get("company", ""),
        "domain": norm(d.row.get("domain")),
        "decision": "accepted" if d.accepted else "rejected",
        "tier": d.tier if d.accepted else "", "fit_score": d.fit_score,
        "signal_score": d.signal_score, "priority_score": d.priority_score,
        "reason": d.reason, "gate_trace": ">".join(d.gate_trace),
        "score_breakdown": d.score_breakdown,
    } for d in decisions]


def summarise(rows, accepted, rejected, decisions, run_id, run_date):
    reject_reasons = Counter()
    for d in decisions:
        if not d.accepted:
            failed = [t.split(":")[0] for t in d.gate_trace if t.endswith(":fail")]
            reject_reasons[failed[-1] if failed else "unknown"] += 1
    return {
        "run_id": run_id, "run_date": run_date.isoformat(), "dummy_data_only": True,
        "rows_in": len(rows), "accepted": len(accepted), "rejected": len(rejected),
        "acceptance_rate": round(len(accepted) / len(rows), 3) if rows else 0,
        "tiers": dict(Counter(r["tier"] for r in accepted)),
        "accepted_signal_mix": dict(Counter(r["signal_type"] for r in accepted)),
        "campaign_routes": dict(Counter(r["campaign_route"] for r in accepted)),
        "rejections_by_gate": dict(reject_reasons),
    }


def load_csv(path):
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def to_csv(rows, fieldnames):
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=fieldnames, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


def run_id_for(rows, suppression_rows, run_date):
    payload = json.dumps({"rows": rows, "suppression": suppression_rows,
                          "run_date": run_date.isoformat()}, sort_keys=True)
    return "run-" + hashlib.sha256(payload.encode()).hexdigest()[:12]


def main(argv=None):
    parser = argparse.ArgumentParser(description="Signal to sequencer gate, dummy data only.")
    parser.add_argument("--input", default=str(HERE / "dummy_signals.csv"))
    parser.add_argument("--suppression", default=str(HERE / "dummy_suppression.csv"))
    parser.add_argument("--out-dir", default=str(HERE))
    parser.add_argument("--run-date", default=TODAY.isoformat())
    parser.add_argument("--max-per-domain", type=int, default=MAX_CONTACTS_PER_DOMAIN)
    args = parser.parse_args(argv)

    run_date = date.fromisoformat(args.run_date)
    config = GateConfig(run_date=run_date, max_contacts_per_domain=args.max_per_domain)
    rows, suppression_rows = load_csv(args.input), load_csv(args.suppression)
    suppression, expired = load_suppression(suppression_rows, run_date)
    accepted, rejected, decisions = gate(rows, suppression, config)
    run_id = run_id_for(rows, suppression_rows, run_date)
    audit = audit_records(decisions, run_id)
    summary = summarise(rows, accepted, rejected, decisions, run_id, run_date)
    out_dir = Path(args.out_dir)

    accepted_fields = ["email", "first_name", "last_name", "company_name", "title",
                       "seniority", "tier", "fit_score", "signal_score", "priority_score",
                       "signal_type", "signal_date", "signal_age_days", "campaign_route",
                       "copy_depth", "channel_plan", "custom_first_line_hook", "why_now",
                       "score_breakdown"]
    (out_dir / "sequencer_ready.csv").write_text(to_csv(accepted, accepted_fields), encoding="utf-8")
    (out_dir / "rejected.csv").write_text(
        to_csv(rejected, ["row_id", "email", "company", "domain", "reject_reason"]), encoding="utf-8")
    (out_dir / "audit_log.csv").write_text(to_csv(audit, [
        "run_id", "row_id", "email", "company", "domain", "decision", "tier",
        "fit_score", "signal_score", "priority_score", "reason", "gate_trace",
        "score_breakdown"]), encoding="utf-8")
    (out_dir / "run_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")

    print("Signal to sequencer gate v2, dummy data only. No real people, companies or sends.\n")
    print(f"Run {run_id} on {run_date.isoformat()}  Rows in: {len(rows)}  "
          f"Accepted: {len(accepted)}  Rejected: {len(rejected)}")
    if expired:
        print(f"Expired suppressions ignored: {', '.join(sorted(expired))}")
    print("\nAccepted, priority order (sequencer_ready.csv):")
    for r in accepted:
        print(f"- {r['email']}  {r['company_name']}  {r['tier']}  priority "
              f"{r['priority_score']:g} (fit {r['fit_score']:g} + signal "
              f"{r['signal_score']:g})  {r['signal_type']}  -> {r['campaign_route']}")
    print("\nRejected, every row with a reason (rejected.csv, full trace in audit_log.csv):")
    for d in decisions:
        if not d.accepted:
            print(f"- {d.row.get('row_id')} {d.row.get('company')}: {d.reason}")
    print(f"\nSummary: {json.dumps(summary)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
