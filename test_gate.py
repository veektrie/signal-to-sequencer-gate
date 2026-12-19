import unittest

from gate import gate, load_csv, HERE

SUPPRESSION = {"existingco.invalid": "existing customer", "optoutco.invalid": "opted out"}


def row(**overrides):
    base = {
        "row_id": "T01", "first_name": "Test", "last_name": "Demo",
        "email": "test@exampleco.invalid", "company": "ExampleCo Demo",
        "domain": "exampleco.invalid", "title": "Head of Growth",
        "industry": "SaaS", "employee_count": "120", "region": "EMEA",
        "signal_type": "hiring_sdr", "signal_date": "2026-12-10",
        "email_status": "verified",
    }
    base.update(overrides)
    return base


class GateTests(unittest.TestCase):
    def test_fit_row_accepted_tier_1(self):
        accepted, rejected = gate([row()], SUPPRESSION)
        self.assertEqual(len(accepted), 1)
        self.assertEqual(accepted[0]["tier"], "tier_1")
        self.assertEqual(rejected, [])

    def test_suppression_beats_strong_signal(self):
        accepted, rejected = gate([row(domain="existingco.invalid", email="a@existingco.invalid",
                                       signal_type="funding")], SUPPRESSION)
        self.assertEqual(accepted, [])
        self.assertIn("suppressed domain: existing customer", rejected[0]["reject_reason"])

    def test_optout_suppressed(self):
        _, rejected = gate([row(domain="optoutco.invalid", email="a@optoutco.invalid")], SUPPRESSION)
        self.assertIn("opted out", rejected[0]["reject_reason"])

    def test_duplicate_email_second_row_rejected(self):
        accepted, rejected = gate([row(), row(row_id="T02", signal_type="funding")], SUPPRESSION)
        self.assertEqual(len(accepted), 1)
        self.assertIn("duplicate email", rejected[0]["reject_reason"])

    def test_missing_email_rejected(self):
        _, rejected = gate([row(email="")], SUPPRESSION)
        self.assertIn("missing email", rejected[0]["reject_reason"])

    def test_risky_email_never_reaches_sequencer(self):
        accepted, rejected = gate([row(email_status="risky")], SUPPRESSION)
        self.assertEqual(accepted, [])
        self.assertIn("email not verified", rejected[0]["reject_reason"])

    def test_unverified_pattern_guess_rejected(self):
        _, rejected = gate([row(email_status="unverified")], SUPPRESSION)
        self.assertIn("unverified", rejected[0]["reject_reason"])

    def test_outside_icp_industry_rejected(self):
        _, rejected = gate([row(industry="Retail")], SUPPRESSION)
        self.assertIn("outside ICP industry", rejected[0]["reject_reason"])

    def test_below_size_floor_rejected(self):
        _, rejected = gate([row(employee_count="6")], SUPPRESSION)
        self.assertIn("below ICP size floor", rejected[0]["reject_reason"])

    def test_above_size_ceiling_rejected(self):
        _, rejected = gate([row(employee_count="5200")], SUPPRESSION)
        self.assertIn("above ICP size ceiling", rejected[0]["reject_reason"])

    def test_junior_title_rejected(self):
        _, rejected = gate([row(title="Sales Representative")], SUPPRESSION)
        self.assertIn("below decision-maker bar", rejected[0]["reject_reason"])

    def test_stale_signal_rejected(self):
        _, rejected = gate([row(signal_date="2026-08-01")], SUPPRESSION)
        self.assertIn("signal stale", rejected[0]["reject_reason"])

    def test_bad_employee_count_fails_closed(self):
        _, rejected = gate([row(employee_count="")], SUPPRESSION)
        self.assertIn("fail closed", rejected[0]["reject_reason"])

    def test_every_rejected_row_has_reason_and_output_sorted(self):
        rows = load_csv(HERE / "dummy_signals.csv")
        suppression = {r["domain"]: r["reason"] for r in load_csv(HERE / "dummy_suppression.csv")}
        accepted, rejected = gate(rows, suppression)
        self.assertEqual(len(accepted) + len(rejected), len(rows))
        self.assertTrue(all(r["reject_reason"] for r in rejected))
        scores = [r["fit_score"] for r in accepted]
        self.assertEqual(scores, sorted(scores, reverse=True))


if __name__ == "__main__":
    unittest.main()
