"""Deterministic synthetic dataset generator. Synthetic data only.

Generates a Clay-style signal export at operating scale: thousands of rows
across about a thousand fictional accounts, with author-chosen plausible
distributions and deliberately injected defects (suppressed accounts,
opt-outs, stale signals, unverified emails, duplicate contacts, conflicting
duplicate records and more).

Two outputs matter:
- data/synthetic_signals.csv and data/synthetic_suppression.csv: what the
  gate reads.
- data/synthetic_truth.csv: the defect tags known at generation time. The
  gate never reads this file. It exists so defect recovery can be measured
  honestly: recovery of defects we injected tests the code, it does not
  prove real-world accuracy, because the same author wrote the rules and
  the data.

Same seed, same files, byte for byte. All companies, people and emails are
fictional and every email uses the .invalid TLD.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import math
import random
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).parent
RUN_DATE = date(2026, 12, 17)
DEFAULT_SEED = 20261217
DEFAULT_ROWS = 2400

FIRST = ["Amara", "Ben", "Chidi", "Dana", "Eli", "Faye", "Gus", "Hana", "Ike",
         "Jade", "Kofi", "Lena", "Milo", "Nora", "Owen", "Pia", "Quinn",
         "Ruth", "Sam", "Tara", "Umar", "Vera", "Wren", "Xan", "Yara", "Zed",
         "Ada", "Bola", "Cory", "Dele", "Efe", "Funmi", "Gbenga", "Halima",
         "Ife", "Jide", "Kemi", "Lanre", "Mide", "Ngozi", "Olumide", "Peju"]
COMPANY_A = ["North", "Blue", "Bright", "Swift", "Clear", "Prime", "Nova",
             "Peak", "Loop", "Grid", "Wave", "Forge", "Atlas", "Vertex",
             "Harbor", "Summit", "Cedar", "Onyx", "Quartz", "Signal"]
COMPANY_B = ["pay", "stack", "lane", "port", "bridge", "ledger", "flow",
             "metric", "pipeline", "orbit", "vault", "route", "scale",
             "reach", "climb", "shift", "works", "labs", "base", "path"]

INDUSTRIES = [("SaaS", 0.42), ("Fintech", 0.28), ("Payments", 0.14),
              ("Retail", 0.06), ("Healthcare", 0.05), ("Logistics", 0.05)]
REGIONS = [("AMER", 0.44), ("EMEA", 0.34), ("APAC", 0.13), ("LATAM", 0.05),
           ("Oceania", 0.04)]
CRM_STATUSES = [("prospect", 0.86), ("customer", 0.05),
                ("open_opportunity", 0.05), ("churned_recent", 0.04)]
TITLES_ELIGIBLE = ["VP Sales", "VP Growth", "VP Marketing", "VP Revenue",
                   "Head of Growth", "Head of Sales", "Head of RevOps",
                   "Head of Marketing", "Director of Sales",
                   "Director of Growth", "Director of Revenue",
                   "Director of Marketing", "Chief Revenue Officer",
                   "Founder", "Co-founder", "Head of Demand Generation",
                   "SVP Sales", "Director, International Sales"]
TITLES_EXCLUDED = ["Sales Development Manager", "SDR", "Sales Representative",
                   "Marketing Manager", "HR Director", "People Director",
                   "Assistant to the VP Sales", "Growth Specialist",
                   "Sales Coordinator", "Finance Director"]
SIGNALS = [("funding", 0.20, 45, 90), ("leadership_change", 0.16, 60, 90),
           ("hiring_sales", 0.22, 30, 60), ("intent_surge", 0.14, 14, 30),
           ("expansion", 0.10, 60, 90), ("tech_change", 0.10, 45, 90),
           ("product_launch", 0.08, 30, 60)]
SIGNAL_DETAILS = {
    "funding": ["Series A announcement", "Series B announcement",
                "growth round announcement", "seed extension announcement"],
    "leadership_change": ["new VP Sales appointment",
                          "new Head of Growth appointment",
                          "new CRO appointment", "new VP Revenue appointment"],
    "hiring_sales": ["four open SDR roles on the careers page",
                     "three AE roles and two SDR roles open",
                     "SDR team expansion posted this month"],
    "intent_surge": ["sustained research activity on outbound tooling topics",
                     "research activity on sequencing and enrichment tools"],
    "expansion": ["launch into two new European markets",
                  "new enterprise segment launch",
                  "regional expansion announcement"],
    "tech_change": ["migration from a legacy CRM to HubSpot",
                    "adoption of a new enrichment and sequencing stack",
                    "CRM consolidation project announced"],
    "product_launch": ["new cross-border payout product launch",
                       "new platform tier launch",
                       "new integration marketplace launch"],
}
EMAIL_STATUSES = [("verified", 0.78), ("risky", 0.08), ("catch_all", 0.06),
                  ("unverified", 0.08)]


def weighted(rng, pairs):
    roll, cumulative = rng.random(), 0.0
    for value, weight in pairs:
        cumulative += weight
        if roll <= cumulative:
            return value
    return pairs[-1][0]


def employee_count(rng):
    """Lognormal-ish size distribution, median about 220, long right tail.
    About 15 percent of exports carry a Clay-style range instead of a count."""
    value = int(math.exp(rng.gauss(math.log(220), 0.95)))
    value = max(4, min(value, 9000))
    if rng.random() < 0.15:
        bands = [(11, 50), (51, 200), (201, 500), (501, 1000),
                 (1001, 5000), (5001, 10000)]
        for low, high in bands:
            if low <= value <= high:
                return f"{low}-{high}", value
    return str(value), value


def signal_age(rng, half_life, max_age):
    """Exponential age distribution with a stale tail past hard expiry."""
    age = int(rng.expovariate(1.0 / (half_life * 0.9)))
    return min(age, max_age + 45)


def generate(seed=DEFAULT_SEED, target_rows=DEFAULT_ROWS, run_date=RUN_DATE):
    rng = random.Random(seed)
    accounts = []
    rows = []
    account_index = 0
    while len(rows) < target_rows:
        account_index += 1
        name = (f"{rng.choice(COMPANY_A)}{rng.choice(COMPANY_B)}"
                f"{account_index} Demo")
        domain = (name.replace(" Demo", "").lower() + ".invalid")
        count_text, count_value = employee_count(rng)
        account = {
            "company": name, "domain": domain,
            "industry": weighted(rng, INDUSTRIES),
            "employee_count": count_text, "employee_value": count_value,
            "region": weighted(rng, REGIONS),
            "crm_status": weighted(rng, CRM_STATUSES),
        }
        accounts.append(account)
        contacts = weighted(rng, [(1, 0.38), (2, 0.30), (3, 0.18),
                                  (4, 0.09), (5, 0.05)])
        for contact_no in range(contacts):
            if len(rows) >= target_rows:
                break
            first = rng.choice(FIRST)
            email = f"{first.lower()}{contact_no}@{domain}"
            title = (rng.choice(TITLES_ELIGIBLE) if rng.random() < 0.78
                     else rng.choice(TITLES_EXCLUDED))
            sig_type = weighted(rng, [(s, w) for s, w, _, _ in SIGNALS])
            spec = next(s for s in SIGNALS if s[0] == sig_type)
            age = signal_age(rng, spec[2], spec[3])
            confidence = max(0.25, min(0.99, rng.gauss(0.80, 0.16)))
            secondary = ""
            if rng.random() < 0.30:
                others = [s[0] for s in SIGNALS if s[0] != sig_type]
                parts = []
                for other in rng.sample(others, rng.choice([1, 1, 2])):
                    other_spec = next(s for s in SIGNALS if s[0] == other)
                    other_age = signal_age(rng, other_spec[2], other_spec[3])
                    other_conf = max(0.3, min(0.99, rng.gauss(0.8, 0.12)))
                    parts.append(
                        f"{other}:{(run_date - timedelta(days=other_age)).isoformat()}"
                        f":{other_conf:.2f}")
                secondary = ";".join(parts)
            row = {
                "row_id": f"G{len(rows) + 1:05d}",
                "first_name": first, "last_name": "Demo", "email": email,
                "company": name, "domain": domain, "title": title,
                "industry": account["industry"],
                "employee_count": account["employee_count"],
                "region": account["region"],
                "signal_type": sig_type,
                "signal_date": (run_date - timedelta(days=age)).isoformat(),
                "signal_detail": rng.choice(SIGNAL_DETAILS[sig_type]),
                "signal_confidence": f"{confidence:.2f}",
                "secondary_signals": secondary,
                "intent_score": (str(int(max(5, min(99, rng.gauss(74, 16)))))
                                 if sig_type == "intent_surge" else ""),
                "email_status": weighted(rng, EMAIL_STATUSES),
                "crm_status": account["crm_status"],
                "opt_out": "true" if rng.random() < 0.03 else "false",
                "last_sequenced_days_ago": ("" if rng.random() < 0.55
                                            else str(rng.randint(3, 240))),
                "_employee_value": account["employee_value"],
                "_signal_age": age, "_signal_max_age": spec[3],
            }
            rows.append(row)

    # Duplicate contacts: same email, different signal, sometimes conflicting
    # opt-out or CRM status. This is the export-disagrees-with-itself case.
    duplicates = int(target_rows * 0.06)
    for i in range(duplicates):
        source = dict(rng.choice(rows[:target_rows - duplicates]))
        sig_type = rng.choice([s[0] for s in SIGNALS])
        spec = next(s for s in SIGNALS if s[0] == sig_type)
        age = signal_age(rng, spec[2], spec[3])
        source.update({
            "row_id": f"G{target_rows - duplicates + i + 1:05d}",
            "signal_type": sig_type,
            "signal_date": (run_date - timedelta(days=age)).isoformat(),
            "signal_detail": rng.choice(SIGNAL_DETAILS[sig_type]),
            "signal_confidence": f"{max(0.3, min(0.99, rng.gauss(0.82, 0.12))):.2f}",
            "intent_score": (str(int(max(5, min(99, rng.gauss(74, 16)))))
                             if sig_type == "intent_surge" else ""),
            "_signal_age": age, "_signal_max_age": spec[3],
        })
        if rng.random() < 0.25:
            source["opt_out"] = "true" if source["opt_out"] == "false" else "false"
        rows[target_rows - duplicates + i] = source

    # Edge-case injections, each labelled in the truth file.
    edge_kinds = ["missing_email", "role_inbox", "domain_mismatch",
                  "missing_detail", "future_signal", "bad_employee_count",
                  "unknown_signal", "missing_domain", "blank_confidence"]
    edge_rows = rng.sample(rows, int(target_rows * 0.04))
    edge_labels = {}
    for i, row in enumerate(edge_rows):
        kind = edge_kinds[i % len(edge_kinds)]
        edge_labels[row["row_id"]] = kind
        if kind == "missing_email":
            row["email"] = ""
        elif kind == "role_inbox":
            row["email"] = f"info@{row['domain']}"
        elif kind == "domain_mismatch":
            row["email"] = f"person@other{row['row_id'].lower()}.invalid"
        elif kind == "missing_detail":
            row["signal_detail"] = ""
        elif kind == "future_signal":
            row["signal_date"] = (run_date + timedelta(days=9)).isoformat()
        elif kind == "bad_employee_count":
            row["employee_count"] = "unknown"
        elif kind == "unknown_signal":
            row["signal_type"] = "website_visit"
        elif kind == "missing_domain":
            row["domain"] = ""
        elif kind == "blank_confidence":
            row["signal_confidence"] = ""

    # Suppression list: scoped, dated, some expired, opt-outs permanent.
    suppression = []
    suppressed_domains = set()
    rng.shuffle(accounts)
    for account in accounts[:130]:
        reason = rng.choice(["existing customer", "direct competitor",
                             "open opportunity", "partner account"])
        expires = ""
        if rng.random() < 0.25:
            expires = (run_date - timedelta(days=rng.randint(5, 120))).isoformat()
        suppression.append({"scope": "domain", "value": account["domain"],
                            "reason": reason, "expires_on": expires})
        if not expires:
            suppressed_domains.add(account["domain"])
    email_rows = [r for r in rows if r["email"]]
    for row in rng.sample(email_rows, 60):
        suppression.append({"scope": "email", "value": row["email"],
                            "reason": "contact opted out",
                            # Deliberate data error: opt-outs must not expire.
                            "expires_on": (run_date - timedelta(days=30)).isoformat()
                            if rng.random() < 0.3 else ""})
    for account in accounts[130:150]:
        suppression.append({"scope": "company", "value": account["company"],
                            "reason": "direct competitor", "expires_on": ""})
        suppressed_domains.add(account["domain"])
    suppressed_emails = {s["value"] for s in suppression if s["scope"] == "email"}

    # Truth labels: defect tags known at generation time. The gate never
    # reads these. A row can carry several tags.
    email_counts = Counter(r["email"] for r in rows if r["email"])
    truth = []
    for row in rows:
        tags = []
        if row["domain"] in suppressed_domains or row["email"] in suppressed_emails:
            tags.append("suppressed")
        if row["crm_status"] in ("customer", "open_opportunity", "churned_recent"):
            tags.append("crm_blocked")
        if row["opt_out"] == "true":
            tags.append("opt_out")
        if row["last_sequenced_days_ago"] and \
                int(row["last_sequenced_days_ago"]) < 90:
            tags.append("cooldown")
        if row["email_status"] != "verified":
            tags.append("unverified_email")
        if row["industry"] not in ("SaaS", "Fintech", "Payments"):
            tags.append("off_icp_industry")
        parsed_count = row["employee_count"]
        if "-" in parsed_count and parsed_count.replace("-", "").isdigit():
            lo, hi = parsed_count.split("-")
            parsed_count = (int(lo) + int(hi)) // 2
        elif parsed_count.isdigit():
            parsed_count = int(parsed_count)
        else:
            parsed_count = None
        if parsed_count is not None and (parsed_count < 20 or parsed_count > 2000):
            tags.append("off_icp_size")
        if row["region"] == "Oceania":
            tags.append("unsupported_region")
        if row["title"] in TITLES_EXCLUDED:
            tags.append("below_seniority_bar")
        if row["_signal_age"] > row["_signal_max_age"]:
            tags.append("stale_signal")
        if row["signal_confidence"] and float(row["signal_confidence"]) < 0.5:
            tags.append("low_confidence_signal")
        if row["signal_type"] == "intent_surge" and row["intent_score"] and \
                int(row["intent_score"]) < 70:
            tags.append("weak_intent")
        if row["email"] and email_counts[row["email"]] > 1:
            tags.append("duplicate_email")
        if row["row_id"] in edge_labels and \
                edge_labels[row["row_id"]] != "blank_confidence":
            tags.append("edge_" + edge_labels[row["row_id"]])
        truth.append({"row_id": row["row_id"], "email": row["email"],
                      "defect_tags": ";".join(tags),
                      "data_label": "synthetic_truth_gate_never_reads_this"})

    for row in rows:
        for key in list(row):
            if key.startswith("_"):
                del row[key]
    manifest = {
        "data_label": "synthetic_illustrative_not_client_results",
        "seed": seed, "run_date": run_date.isoformat(),
        "signal_rows": len(rows), "accounts": len(accounts),
        "suppression_rows": len(suppression),
        "distributions": {
            "industry": dict(Counter(r["industry"] for r in rows)),
            "region": dict(Counter(r["region"] for r in rows)),
            "signal_type": dict(Counter(r["signal_type"] for r in rows)),
            "email_status": dict(Counter(r["email_status"] for r in rows)),
            "crm_status": dict(Counter(r["crm_status"] for r in rows)),
        },
        "defect_tag_counts": dict(Counter(
            tag for t in truth for tag in t["defect_tags"].split(";") if tag)),
        "note": ("Author-chosen plausible distributions, not sourced market "
                 "data. Acceptance rates on this data are set by the "
                 "generator's defect rates, not a benchmark."),
    }
    return rows, suppression, truth, manifest


def to_csv(rows, fieldnames):
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=fieldnames, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


SIGNAL_FIELDS = ["row_id", "first_name", "last_name", "email", "company",
                 "domain", "title", "industry", "employee_count", "region",
                 "signal_type", "signal_date", "signal_detail",
                 "signal_confidence", "secondary_signals", "intent_score",
                 "email_status", "crm_status", "opt_out",
                 "last_sequenced_days_ago"]


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Generate the deterministic synthetic dataset.")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--rows", type=int, default=DEFAULT_ROWS)
    parser.add_argument("--out-dir", default=str(HERE / "data"))
    args = parser.parse_args(argv)
    rows, suppression, truth, manifest = generate(args.seed, args.rows)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "synthetic_signals.csv").write_text(
        to_csv(rows, SIGNAL_FIELDS), encoding="utf-8")
    (out_dir / "synthetic_suppression.csv").write_text(to_csv(
        suppression, ["scope", "value", "reason", "expires_on"]),
        encoding="utf-8")
    (out_dir / "synthetic_truth.csv").write_text(to_csv(
        truth, ["row_id", "email", "defect_tags", "data_label"]),
        encoding="utf-8")
    (out_dir / "dataset_manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Synthetic dataset: {len(rows)} signal rows, "
          f"{manifest['accounts']} accounts, {len(suppression)} suppression "
          f"rows, seed {args.seed}. Written to {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
