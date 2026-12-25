import unittest
from datetime import date

from commercial import (defect_recovery, exposure_by_gate, load_assumptions,
                        mailbox_queue, personalisation_plan, sensitivity)
from gate import GateConfig, gate, load_csv, HERE

ASSUMPTIONS = load_assumptions()


def row(**overrides):
    base = {
        "row_id": "T01", "first_name": "Test", "last_name": "Demo",
        "email": "test@exampleco.invalid", "company": "ExampleCo Demo",
        "domain": "exampleco.invalid", "title": "Head of Growth",
        "industry": "SaaS", "employee_count": "120", "region": "EMEA",
        "signal_type": "hiring_sales", "signal_date": "2026-12-10",
        "signal_detail": "four open SDR roles", "signal_confidence": "0.9",
        "secondary_signals": "", "intent_score": "",
        "email_status": "verified", "crm_status": "prospect",
        "opt_out": "false", "last_sequenced_days_ago": "",
    }
    base.update(overrides)
    return base


class CommercialTests(unittest.TestCase):
    def test_exposure_counts_each_row_once_at_first_failure(self):
        rows = [row(row_id="T01", email_status="risky", industry="Retail"),
                row(row_id="T02", email="b@exampleco.invalid",
                    opt_out="true")]
        _, _, decisions = gate(rows, {})
        table, totals = exposure_by_gate(decisions, ASSUMPTIONS)
        self.assertEqual(sum(v["rows_blocked"] for v in table.values()), 2)
        self.assertLess(totals["low"], totals["base"])
        self.assertLess(totals["base"], totals["high"])

    def test_personalisation_plan_downgrades_overflow_by_name(self):
        accepted = [{"tier": "tier_1", "email": f"p{i}@x.invalid"}
                    for i in range(30)]
        plan = personalisation_plan(accepted, ASSUMPTIONS)
        self.assertEqual(plan["tier1_within_one_day_capacity"], 20)
        self.assertEqual(plan["tier1_downgraded_when_capacity_runs_out"], 10)
        self.assertEqual(len(plan["downgraded_examples"]), 5)
        self.assertGreater(plan["everything_deep_hours"], 0)

    def test_mailbox_queue_flags_signals_expiring_while_queued(self):
        accepted = [{"email": f"p{i}@x.invalid", "tier": "tier_2",
                     "signal_type": "intent_surge",
                     "signal_date": "2026-11-20"} for i in range(400)]
        queue = mailbox_queue(accepted, ASSUMPTIONS, date(2026, 12, 17))
        self.assertEqual(queue["capacity_per_day"], 360)
        self.assertEqual(queue["days_to_clear"], 2)
        # Intent expires 2026-12-20, day 2 sends 2026-12-18: none expire.
        self.assertEqual(queue["signals_expiring_in_queue"], 0)
        stale = [dict(r, signal_date="2026-11-17") for r in accepted]
        queue = mailbox_queue(stale, ASSUMPTIONS, date(2026, 12, 17))
        self.assertEqual(queue["signals_expiring_in_queue"], 40)

    def test_sensitivity_prices_false_rejections(self):
        rows = load_csv(HERE / "data" / "synthetic_signals.csv")[:400]
        supp = load_csv(HERE / "data" / "synthetic_suppression.csv")
        results = sensitivity(rows, supp, GateConfig(), ASSUMPTIONS)
        by_name = {r["variant"]: r for r in results}
        self.assertIn("base", by_name)
        strict = by_name["cooldown_180d"]
        self.assertLessEqual(strict["accepted"], by_name["base"]["accepted"])
        if strict["sendable_vs_base"] < 0:
            self.assertGreater(strict["false_rejection_cost_base_usd"], 0)
        loose = by_name["allow_catch_all"]
        self.assertGreaterEqual(loose["accepted"],
                                by_name["base"]["accepted"])
        self.assertTrue(all(r["data_label"].startswith("synthetic")
                            for r in results))

    def test_defect_recovery_on_committed_dataset(self):
        rows = load_csv(HERE / "data" / "synthetic_signals.csv")
        supp = load_csv(HERE / "data" / "synthetic_suppression.csv")
        truth = load_csv(HERE / "data" / "synthetic_truth.csv")
        _, _, decisions = gate(rows, supp)
        recovery = defect_recovery(decisions, truth)
        # Hard blocks must never leak: suppressed, opt-out, CRM-blocked and
        # unverified rows are blocked at 100 percent on injected defects.
        for tag in ("suppressed", "opt_out", "crm_blocked",
                    "unverified_email", "stale_signal"):
            self.assertEqual(
                recovery["per_defect_tag"][tag]["blocked_rate"], 1.0, tag)
        self.assertGreater(recovery["clean_acceptance_rate"], 0.8)


if __name__ == "__main__":
    unittest.main()
