"""Commercial decision layer. Synthetic data, illustrative assumptions.

The gate answers "may this row be sequenced, and how urgently". This module
answers the questions a CEO or hiring manager asks next:

- What did the gate stop, and what is that exposure worth under explicit
  low, base and high assumptions? (Modelled exposure avoided, not savings.)
- Where does scarce personalisation time go, and who gets downgraded when
  research capacity runs out?
- Can the mailbox pool actually send the accepted list before the signals
  expire in the queue?
- What happens if a threshold moves: volume, workload, modelled exposure,
  and the cost of being too strict priced alongside the cost of bad sends?

Every cost and capacity number comes from assumptions.json and is labelled
illustrative. Nothing here is a client result, benchmark or forecast.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

from gate import (DATA_LABEL, GateConfig, gate, load_csv, load_suppression,
                  summarise)
from signals import SIGNAL_SPECS, canonical

HERE = Path(__file__).parent
LABEL_LINE = ("Synthetic data. Costs, capacities and distributions are "
              "illustrative inputs chosen by the author. Outputs show how "
              "the decision logic behaves. They are not client results, "
              "benchmarks or forecasts.")


def load_assumptions(path=None):
    path = Path(path) if path else HERE / "assumptions.json"
    return json.loads(path.read_text(encoding="utf-8"))


def exposure_by_gate(decisions, assumptions):
    """Modelled exposure avoided, by first-failure gate.

    First failure only, so a row blocked three ways is counted once, at the
    gate a human would read first. Shadow failures are reported separately
    in the run summary and are not double-counted here."""
    costs = assumptions["cost_per_bad_send_usd"]
    counts = Counter(d.all_failures[0][0] for d in decisions
                     if not d.accepted and d.all_failures)
    table = {}
    for gate_name, count in counts.most_common():
        unit = costs.get(gate_name, {"low": 0, "base": 0, "high": 0,
                                     "kind": "unpriced"})
        table[gate_name] = {
            "rows_blocked": count, "kind": unit.get("kind", ""),
            "low": count * unit["low"], "base": count * unit["base"],
            "high": count * unit["high"],
        }
    totals = {level: sum(v[level] for v in table.values())
              for level in ("low", "base", "high")}
    return table, totals


def personalisation_plan(accepted, assumptions):
    """Allocate scarce research minutes by tier, in priority order.

    Tier 1 gets deep personalisation until the daily research budget runs
    out. Overflow tier 1 rows are downgraded to tier 2 copy depth, named,
    not silently dropped. Compares against personalising everything deeply,
    which is what an ungated list implicitly asks for."""
    minutes = assumptions["personalisation_minutes"]
    capacity = assumptions["research_capacity_minutes_per_day"]
    hourly = assumptions["loaded_rep_cost_per_hour_usd"]
    planned = sum(minutes[r["tier"]] for r in accepted)
    everything_deep = minutes["tier_1"] * len(accepted)
    tier1 = [r for r in accepted if r["tier"] == "tier_1"]
    budget_rows = int(capacity // minutes["tier_1"]) if minutes["tier_1"] else 0
    downgraded = tier1[budget_rows:]
    return {
        "accepted": len(accepted),
        "planned_minutes": round(planned, 1),
        "planned_hours": round(planned / 60, 1),
        "planned_cost_usd": round(planned / 60 * hourly),
        "everything_deep_minutes": round(everything_deep, 1),
        "everything_deep_hours": round(everything_deep / 60, 1),
        "research_capacity_minutes_per_day": capacity,
        "tier1_rows": len(tier1),
        "tier1_within_one_day_capacity": min(len(tier1), budget_rows),
        "tier1_downgraded_when_capacity_runs_out": len(downgraded),
        "tier1_days_at_capacity": round(
            len(tier1) * minutes["tier_1"] / capacity, 1) if capacity else None,
        "downgraded_examples": [r["email"] for r in downgraded[:5]],
    }


def mailbox_queue(accepted, assumptions, run_date):
    """Assign accepted rows to send days under a mailbox capacity cap and
    report signals that expire while queued. Capacity is a planning input,
    not a provider limit. Priority order means the most urgent signals send
    first, which is exactly why the queue must be priority-sorted."""
    per_day = (assumptions["mailboxes"]
               * assumptions["sends_per_mailbox_per_day"])
    queue = []
    expired_in_queue = []
    for index, row in enumerate(accepted):
        send_day = index // per_day if per_day else 0
        send_date = run_date + timedelta(days=send_day)
        spec = SIGNAL_SPECS[row["signal_type"]]
        signal_date = date.fromisoformat(row["signal_date"])
        expiry_date = signal_date + timedelta(days=spec.max_age_days)
        entry = {"email": row["email"], "tier": row["tier"],
                 "signal_type": row["signal_type"],
                 "send_day": send_day + 1, "send_date": send_date.isoformat(),
                 "signal_expiry_date": expiry_date.isoformat(),
                 "expires_in_queue": send_date > expiry_date}
        queue.append(entry)
        if entry["expires_in_queue"]:
            expired_in_queue.append(entry)
    return {
        "mailboxes": assumptions["mailboxes"],
        "sends_per_mailbox_per_day": assumptions["sends_per_mailbox_per_day"],
        "capacity_per_day": per_day,
        "days_to_clear": (queue[-1]["send_day"] if queue else 0),
        "signals_expiring_in_queue": len(expired_in_queue),
        "expiring_examples": expired_in_queue[:5],
        "queue": queue,
    }


def sensitivity(rows, suppression_rows, base_config, assumptions):
    """Vary one threshold at a time. Each row reports volume, tier mix,
    personalisation workload, modelled exposure avoided at base assumptions
    and sendable contacts lost versus the base config, priced at the
    what-if value per sendable contact. A threshold that only looks good
    because false rejections are free is not a good threshold."""
    variants = [
        ("base", {}),
        ("confidence_floor_0.40", {"confidence_floor": 0.40}),
        ("confidence_floor_0.60", {"confidence_floor": 0.60}),
        ("confidence_floor_0.70", {"confidence_floor": 0.70}),
        ("cooldown_30d", {"cooldown_days": 30}),
        ("cooldown_180d", {"cooldown_days": 180}),
        ("account_cap_1", {"max_contacts_per_domain": 1}),
        ("account_cap_3", {"max_contacts_per_domain": 3}),
        ("account_cap_5", {"max_contacts_per_domain": 5}),
        ("tier1_priority_65", {"tier1_priority": 65.0}),
        ("tier1_priority_85", {"tier1_priority": 85.0}),
        ("allow_catch_all", {"allow_catch_all": True}),
    ]
    suppression, _ = load_suppression(suppression_rows, base_config.run_date)
    results = []
    base_accepted = None
    for name, overrides in variants:
        config = GateConfig(**{**base_config.as_dict(),
                               "run_date": base_config.run_date, **overrides})
        accepted, rejected, decisions = gate(rows, suppression, config)
        _, totals = exposure_by_gate(decisions, assumptions)
        plan = personalisation_plan(accepted, assumptions)
        if base_accepted is None:
            base_accepted = len(accepted)
        lost = base_accepted - len(accepted)
        value = assumptions["value_per_sendable_contact_usd"]["base"]
        results.append({
            "variant": name, "accepted": len(accepted),
            "rejected": len(rejected),
            "tier_1": sum(1 for r in accepted if r["tier"] == "tier_1"),
            "tier_2": sum(1 for r in accepted if r["tier"] == "tier_2"),
            "tier_3": sum(1 for r in accepted if r["tier"] == "tier_3"),
            "accounts": len({r["domain"] for r in accepted}),
            "personalisation_hours": plan["planned_hours"],
            "modelled_exposure_avoided_base_usd": totals["base"],
            "sendable_vs_base": -lost,
            "false_rejection_cost_base_usd": max(lost, 0) * value,
            "data_label": DATA_LABEL,
        })
    return results


def defect_recovery(decisions, truth_rows):
    """Recovery of injected defects. The gate never reads the truth file.
    High recovery tests the code against its own rules; it does not prove
    real-world accuracy, and the report says so wherever it prints this."""
    by_id = {d.row.get("row_id"): d for d in decisions}
    per_tag = {}
    clean_total = clean_accepted = 0
    for truth in truth_rows:
        decision = by_id.get(truth["row_id"])
        if decision is None:
            continue
        tags = [t for t in truth["defect_tags"].split(";") if t]
        if not tags:
            clean_total += 1
            clean_accepted += 1 if decision.accepted else 0
        for tag in tags:
            entry = per_tag.setdefault(tag, {"rows": 0, "blocked": 0})
            entry["rows"] += 1
            entry["blocked"] += 0 if decision.accepted else 1
    for entry in per_tag.values():
        entry["blocked_rate"] = round(entry["blocked"] / entry["rows"], 3) \
            if entry["rows"] else None
    return {
        "data_label": DATA_LABEL,
        "note": ("Recovery of defects injected by the same author who wrote "
                 "the gate rules. This tests the code, not real-world "
                 "accuracy."),
        "per_defect_tag": dict(sorted(per_tag.items())),
        "clean_rows": clean_total,
        "clean_rows_accepted": clean_accepted,
        "clean_acceptance_rate": round(clean_accepted / clean_total, 3)
        if clean_total else None,
    }


def ceo_numbers(summary, exposure_totals, plan, queue):
    """The five numbers for the top of the report."""
    return {
        "sendable_contacts": summary["accepted"],
        "sendable_accounts": summary["accounts_accepted"],
        "rows_blocked": summary["rejected"],
        "blocked_share": round(summary["rejected"] / summary["rows_in"], 3)
        if summary["rows_in"] else 0,
        "modelled_exposure_avoided_usd_range": [
            exposure_totals["low"], exposure_totals["high"]],
        "modelled_exposure_avoided_base_usd": exposure_totals["base"],
        "personalisation_hours_planned": plan["planned_hours"],
        "personalisation_hours_if_everything_deep":
            plan["everything_deep_hours"],
        "days_to_clear_mailbox_queue": queue["days_to_clear"],
        "signals_expiring_in_queue": queue["signals_expiring_in_queue"],
    }


def build_report(summary, exposure, totals, plan, queue, sens, recovery,
                 manifest=None):
    ceo = ceo_numbers(summary, totals, plan, queue)
    lines = [
        "# Commercial report: signal to sequencer gate at scale",
        "",
        f"> {LABEL_LINE}",
        "",
        "## The five numbers",
        "",
        f"1. Sendable: {ceo['sendable_contacts']} contacts at "
        f"{ceo['sendable_accounts']} accounts, from {summary['rows_in']} "
        f"synthetic signal rows.",
        f"2. Blocked: {ceo['rows_blocked']} rows "
        f"({ceo['blocked_share']:.0%} of the export) stopped before a "
        f"sequencer, each with a named gate and reason.",
        f"3. Modelled exposure avoided: ${totals['low']:,} to "
        f"${totals['high']:,} (base ${totals['base']:,}) under the "
        f"illustrative assumptions in assumptions.json. A range, not savings.",
        f"4. Personalisation: {plan['planned_hours']} planned hours by tier "
        f"versus {plan['everything_deep_hours']} hours if every accepted "
        f"row got deep personalisation.",
        f"5. Capacity: {queue['days_to_clear']} days to clear the accepted "
        f"list through {queue['mailboxes']} mailboxes at "
        f"{queue['sends_per_mailbox_per_day']} sends per mailbox per day "
        f"(planning input, not a provider limit); "
        f"{queue['signals_expiring_in_queue']} signals expire while queued.",
        "",
        "## What the gate stopped, priced by kind of loss",
        "",
        "First-failure gate only, so no row is counted twice. Off-ICP waste "
        "and mailing an opt-out are different kinds of loss and are priced "
        "differently on purpose.",
        "",
        "| Gate | Rows blocked | Kind of loss | Low | Base | High |",
        "|---|---:|---|---:|---:|---:|",
    ]
    for gate_name, entry in exposure.items():
        lines.append(
            f"| {gate_name} | {entry['rows_blocked']} | {entry['kind']} | "
            f"${entry['low']:,} | ${entry['base']:,} | ${entry['high']:,} |")
    lines += [
        f"| **Total modelled exposure avoided** | **{summary['rejected']}** "
        f"| | **${totals['low']:,}** | **${totals['base']:,}** | "
        f"**${totals['high']:,}** |",
        "",
        "## Personalisation capacity",
        "",
        f"Tier 1 is {plan['tier1_rows']} rows. At "
        f"{plan['research_capacity_minutes_per_day']} research minutes per "
        f"day, deep personalisation for all of tier 1 takes "
        f"{plan['tier1_days_at_capacity']} days, and "
        f"{plan['tier1_downgraded_when_capacity_runs_out']} tier 1 rows "
        f"overflow one day of capacity and are downgraded to tier 2 copy "
        f"depth in priority order, named in the plan output, not dropped. "
        f"The decision this forces: add research capacity, raise the tier 1 "
        f"bar, or accept shallower copy on the overflow. The gate makes the "
        f"trade-off visible; it does not make it go away.",
        "",
        f"Research is the bottleneck, not sending: tier 1 personalisation "
        f"needs {plan['tier1_days_at_capacity']} days at capacity while the "
        f"mailbox queue below clears in {queue['days_to_clear']} days. "
        f"Under these assumptions the honest options are to raise the tier 1 "
        f"bar (see tier1_priority_85 in the sensitivity table), staff more "
        f"research time, or downgrade the overflow on purpose. Pretending "
        f"all {plan['tier1_rows']} rows get deep personalisation this week "
        f"is how quality quietly dies.",
        "",
        "## Mailbox queue and signal expiry",
        "",
        f"Accepted rows send in priority order at "
        f"{queue['capacity_per_day']} per day and clear in "
        f"{queue['days_to_clear']} days. "
        f"{queue['signals_expiring_in_queue']} accepted signals pass their "
        f"hard expiry before their queue day. Those rows were sendable when "
        f"gated and stale when sent, which is a capacity problem wearing a "
        f"list-quality costume. Options: more mailboxes, a tighter tier 3, "
        f"or re-gating the tail before it sends.",
        "",
        "## Threshold sensitivity",
        "",
        "One threshold moves at a time. Sendable contacts lost versus base "
        "are priced at the what-if value per sendable contact, so being too "
        "strict has a cost in the same table as bad sends.",
        "",
        "| Variant | Accepted | Tier 1 | Accounts | Personalisation hours "
        "| Exposure avoided (base) | Sendable vs base | False-rejection "
        "cost (base) |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in sens:
        lines.append(
            f"| {row['variant']} | {row['accepted']} | {row['tier_1']} | "
            f"{row['accounts']} | {row['personalisation_hours']} | "
            f"${row['modelled_exposure_avoided_base_usd']:,} | "
            f"{row['sendable_vs_base']:+d} | "
            f"${row['false_rejection_cost_base_usd']:,} |")
    lines += [
        "",
        "Reading the table: loosening the confidence floor or allowing "
        "catch-all buys volume with modelled exposure. Tightening cooldown "
        "or the account cap protects accounts and costs sendable contacts. "
        "The base settings are preferred under these assumptions, not "
        "optimal in any absolute sense. Evidence that would change the "
        "choice: positive reply rate and meetings by tier and signal type, "
        "bounce and complaint rate by verification status, and reply rate "
        "by days since last sequence. Until that evidence exists, thresholds "
        "are judgement with the price tag showing.",
        "",
    ]
    if recovery:
        lines += [
            "## Defect recovery (code test, not accuracy)",
            "",
            "The generator injected known defects and kept the labels in a "
            "file the gate never reads. Recovery below tests the code "
            "against its own rules. The same author wrote both, so this is "
            "not real-world accuracy and must not be quoted as such.",
            "",
            "| Injected defect | Rows | Blocked | Blocked rate |",
            "|---|---:|---:|---:|",
        ]
        for tag, entry in recovery["per_defect_tag"].items():
            lines.append(f"| {tag} | {entry['rows']} | {entry['blocked']} | "
                         f"{entry['blocked_rate']:.0%} |")
        lines += [
            "",
            "Duplicate-email rows block below 100 percent by design: one "
            "copy of each duplicated contact is kept, the rest are deduped. "
            "Every hard block (suppressed, opt-out, CRM-blocked, unverified, "
            "stale) must read 100 percent or the gate has a leak.",
            "",
            f"Rows with no injected defect: {recovery['clean_rows']}, of "
            f"which {recovery['clean_rows_accepted']} accepted "
            f"({recovery['clean_acceptance_rate']:.0%}). The rest were "
            f"stopped by the account cap, dedupe or a threshold, which is "
            f"the false-rejection side of the trade-off.",
            "",
        ]
    if manifest:
        lines += [
            "## Data",
            "",
            f"{manifest['signal_rows']} synthetic signal rows across "
            f"{manifest['accounts']} fictional accounts, "
            f"{manifest['suppression_rows']} suppression rows, seed "
            f"{manifest['seed']}. Distributions are author-chosen and "
            f"plausible, not sourced. Acceptance rate on this data is set "
            f"by the generator's defect rates, not a market benchmark. "
            f"See data/DATA_CARD.md.",
            "",
        ]
    lines += [
        "## What this does not prove",
        "",
        "Reply lift, deliverability gains, meetings or revenue. Those need "
        "live sends against a control, which this artefact deliberately "
        "does not do. What it demonstrates is the decision layer: who may "
        "be sequenced, in what order, with what copy depth, under what "
        "capacity, and what each threshold choice costs under stated "
        "assumptions.",
        "",
    ]
    return "\n".join(lines)


def to_csv(rows, fieldnames):
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=fieldnames, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Commercial report for the synthetic scale run.")
    parser.add_argument("--input", default=str(HERE / "data" / "synthetic_signals.csv"))
    parser.add_argument("--suppression",
                        default=str(HERE / "data" / "synthetic_suppression.csv"))
    parser.add_argument("--truth", default=str(HERE / "data" / "synthetic_truth.csv"))
    parser.add_argument("--manifest",
                        default=str(HERE / "data" / "dataset_manifest.json"))
    parser.add_argument("--assumptions", default=str(HERE / "assumptions.json"))
    parser.add_argument("--out-dir", default=str(HERE / "results"))
    parser.add_argument("--run-date", default="2026-12-17")
    args = parser.parse_args(argv)

    run_date = date.fromisoformat(args.run_date)
    config = GateConfig(run_date=run_date)
    rows, suppression_rows = load_csv(args.input), load_csv(args.suppression)
    suppression, _ = load_suppression(suppression_rows, run_date)
    accepted, rejected, decisions = gate(rows, suppression, config)
    from gate import run_id_for
    run_id = run_id_for(rows, suppression_rows, run_date, config)
    summary = summarise(rows, accepted, rejected, decisions, run_id,
                        run_date, config)
    assumptions = load_assumptions(args.assumptions)
    exposure, totals = exposure_by_gate(decisions, assumptions)
    plan = personalisation_plan(accepted, assumptions)
    queue = mailbox_queue(accepted, assumptions, run_date)
    sens = sensitivity(rows, suppression_rows, config, assumptions)
    recovery = None
    if Path(args.truth).exists():
        recovery = defect_recovery(decisions, load_csv(args.truth))
    manifest = None
    if Path(args.manifest).exists():
        manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    scale_summary = {
        "data_label": DATA_LABEL, "label": LABEL_LINE, "run_id": run_id,
        "summary": summary,
        "ceo_numbers": ceo_numbers(summary, totals, plan, queue),
        "exposure_by_gate": exposure, "exposure_totals": totals,
        "personalisation_plan": plan,
        "mailbox_queue": {k: v for k, v in queue.items() if k != "queue"},
        "defect_recovery": recovery,
    }
    (out_dir / "scale_run_summary.json").write_text(
        json.dumps(scale_summary, indent=2) + "\n", encoding="utf-8")
    (out_dir / "threshold_sensitivity.csv").write_text(to_csv(sens, [
        "variant", "accepted", "rejected", "tier_1", "tier_2", "tier_3",
        "accounts", "personalisation_hours",
        "modelled_exposure_avoided_base_usd", "sendable_vs_base",
        "false_rejection_cost_base_usd", "data_label"]), encoding="utf-8")
    (out_dir / "commercial_report.md").write_text(
        build_report(summary, exposure, totals, plan, queue, sens, recovery,
                     manifest), encoding="utf-8")
    print(f"Scale run {run_id}: {len(rows)} rows in, {len(accepted)} accepted "
          f"at {summary['accounts_accepted']} accounts, {len(rejected)} "
          f"blocked. Modelled exposure avoided base ${totals['base']:,} "
          f"(range ${totals['low']:,}-${totals['high']:,}, illustrative). "
          f"Report in {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
