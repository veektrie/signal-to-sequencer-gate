"""Signal to sequencer gate. Dummy data only.

Takes signal rows the way a Clay table would export them, applies ICP fit,
tiering, suppression, dedupe and an email verification gate, and writes a
sequencer-ready CSV plus a rejected CSV where every row carries a reason.
Nothing reaches Smartlead or Instantly unless it passes every gate.
Standard library only. No API calls, no real people or companies.
"""
import csv
import io
import sys
from datetime import date
from pathlib import Path

HERE = Path(__file__).parent
TODAY = date(2026, 12, 17)  # fixed dummy run date, so output is reproducible
SIGNAL_MAX_AGE_DAYS = 45

ICP_INDUSTRIES = {"saas", "fintech"}
ICP_MIN_EMPLOYEES = 20
ICP_MAX_EMPLOYEES = 2000
SENIOR_TITLE_TERMS = ("head", "vp", "vice president", "director", "chief", "founder", "owner")

# Signal strength points for tiering. A strong signal on a fit account is tier 1.
SIGNAL_POINTS = {
    "funding": 30,
    "leadership_change": 30,
    "hiring_sdr": 25,
    "expansion": 15,
    "technographic": 10,
}


def tier_for(row, score):
    if score >= 75:
        return "tier_1"
    if score >= 55:
        return "tier_2"
    return "tier_3"


def score_row(row):
    """Fit plus signal score, 0 to 100. Only called after hard gates pass."""
    score = 40  # ICP industry and size band already proven by the gates
    score += SIGNAL_POINTS.get(row["signal_type"].strip().lower(), 0)
    employees = int(row["employee_count"])
    if 50 <= employees <= 500:
        score += 20  # core mid-market band
    elif employees <= 1000:
        score += 10
    title = row["title"].lower()
    if any(term in title for term in ("vp", "chief", "head")):
        score += 10
    return min(score, 100)


def gate(rows, suppression):
    """Return (accepted, rejected). Every rejected row gets a plain reason."""
    accepted, rejected = [], []
    seen_emails = set()

    def reject(row, reason):
        rejected.append({**row, "reject_reason": reason})

    for row in rows:
        email = row["email"].strip().lower()
        domain = row["domain"].strip().lower()

        # Gate 1: suppression wins over everything, including a strong signal.
        if domain in suppression:
            reject(row, f"suppressed domain: {suppression[domain]}")
            continue
        # Gate 2: dedupe by email. First row wins, later rows merge away.
        if email and email in seen_emails:
            reject(row, "duplicate email, first row kept")
            continue
        if email:
            seen_emails.add(email)
        # Gate 3: contactability. No email, no sequence.
        if not email:
            reject(row, "missing email")
            continue
        # Gate 4: verification. Risky and unverified never reach a sequencer.
        if row["email_status"].strip().lower() != "verified":
            reject(row, f"email not verified: status is {row['email_status']}")
            continue
        # Gate 5: ICP industry.
        if row["industry"].strip().lower() not in ICP_INDUSTRIES:
            reject(row, f"outside ICP industry: {row['industry']}")
            continue
        # Gate 6: ICP size band.
        try:
            employees = int(row["employee_count"])
        except ValueError:
            reject(row, "employee count missing or not a number, fail closed")
            continue
        if employees < ICP_MIN_EMPLOYEES:
            reject(row, f"below ICP size floor: {employees} employees")
            continue
        if employees > ICP_MAX_EMPLOYEES:
            reject(row, f"above ICP size ceiling: {employees} employees, enterprise motion")
            continue
        # Gate 7: seniority. Sequencer copy is written for decision-makers.
        if not any(term in row["title"].lower() for term in SENIOR_TITLE_TERMS):
            reject(row, f"title below decision-maker bar: {row['title']}")
            continue
        # Gate 8: signal freshness. A stale signal is not a reason to talk now.
        try:
            signal_date = date.fromisoformat(row["signal_date"].strip())
        except ValueError:
            reject(row, "signal date missing or invalid, fail closed")
            continue
        age = (TODAY - signal_date).days
        if age < 0 or age > SIGNAL_MAX_AGE_DAYS:
            reject(row, f"signal stale: {age} days old, limit is {SIGNAL_MAX_AGE_DAYS}")
            continue

        score = score_row(row)
        accepted.append({
            "email": email,
            "first_name": row["first_name"],
            "last_name": row["last_name"],
            "company_name": row["company"],
            "title": row["title"],
            "tier": tier_for(row, score),
            "fit_score": score,
            "signal_type": row["signal_type"],
            "signal_date": row["signal_date"],
            "custom_first_line_hook": f"Saw {row['company']} signal: {row['signal_type'].replace('_', ' ')} on {row['signal_date']}.",
        })
    # Tier 1 first, so a sequencer import starts with the strongest accounts.
    accepted.sort(key=lambda r: (-r["fit_score"], r["email"]))
    return accepted, rejected


def load_csv(path):
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def to_csv(rows, fieldnames):
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=fieldnames, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


def main():
    rows = load_csv(HERE / "dummy_signals.csv")
    suppression = {r["domain"].lower(): r["reason"] for r in load_csv(HERE / "dummy_suppression.csv")}
    accepted, rejected = gate(rows, suppression)

    accepted_fields = ["email", "first_name", "last_name", "company_name", "title",
                       "tier", "fit_score", "signal_type", "signal_date", "custom_first_line_hook"]
    rejected_fields = ["row_id", "email", "company", "domain", "reject_reason"]
    (HERE / "sequencer_ready.csv").write_text(to_csv(accepted, accepted_fields), encoding="utf-8")
    (HERE / "rejected.csv").write_text(to_csv(rejected, rejected_fields), encoding="utf-8")

    print("Signal to sequencer gate, dummy data only. No real people, companies or sends.\n")
    print(f"Rows in: {len(rows)}  Accepted: {len(accepted)}  Rejected: {len(rejected)}\n")
    print("Accepted, tier 1 first (sequencer_ready.csv):")
    for r in accepted:
        print(f"- {r['email']}  {r['company_name']}  {r['tier']}  score {r['fit_score']}  {r['signal_type']}")
    print("\nRejected, every row with a reason (rejected.csv):")
    for r in rejected:
        print(f"- {r['row_id']} {r['company']}: {r['reject_reason']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
