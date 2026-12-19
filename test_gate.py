import unittest
from datetime import date

from gate import (GateConfig, audit_records, classify_title, gate, load_csv,
                  load_suppression, parse_employee_count, summarise, HERE)
from signals import decay_multiplier, parse_secondary_signals, score_signal

SUPPRESSION = {"existingco.invalid": "existing customer"}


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


def reason(rows, suppression=SUPPRESSION, config=None):
    _, rejected, _ = gate(rows, suppression, config)
    return rejected[0]["reject_reason"]


class GateTests(unittest.TestCase):
    def test_fit_row_accepted_tier_1(self):
        accepted, rejected, _ = gate([row()], SUPPRESSION)
        self.assertEqual(len(accepted), 1)
        self.assertEqual(accepted[0]["tier"], "tier_1")
        self.assertEqual(rejected, [])

    def test_suppression_beats_strong_signal(self):
        accepted, rejected, _ = gate([row(domain="existingco.invalid",
            email="a@existingco.invalid", signal_type="funding",
            signal_detail="Series B announcement")], SUPPRESSION)
        self.assertEqual(accepted, [])
        self.assertIn("suppressed domain: existing customer", rejected[0]["reject_reason"])

    def test_scoped_suppression_email_and_company(self):
        supp = [{"scope": "email", "value": "test@exampleco.invalid",
                 "reason": "contact opted out", "expires_on": ""}]
        self.assertIn("suppressed email", reason([row()], supp))
        supp = [{"scope": "company", "value": "ExampleCo Demo",
                 "reason": "direct competitor", "expires_on": ""}]
        self.assertIn("suppressed company", reason([row()], supp))

    def test_expired_suppression_no_longer_blocks(self):
        supp = [{"scope": "domain", "value": "exampleco.invalid",
                 "reason": "open opportunity", "expires_on": "2026-11-30"}]
        accepted, _, _ = gate([row()], supp)
        self.assertEqual(len(accepted), 1)

    def test_bad_suppression_expiry_fails_closed(self):
        supp = [{"scope": "domain", "value": "exampleco.invalid",
                 "reason": "open opportunity", "expires_on": "not-a-date"}]
        self.assertIn("suppressed domain", reason([row()], supp))

    def test_customer_and_open_opportunity_blocked(self):
        self.assertIn("customer", reason([row(crm_status="customer")]))
        self.assertIn("open_opportunity", reason([row(crm_status="open_opportunity")]))

    def test_opt_out_and_cooldown_blocked(self):
        self.assertIn("opted out", reason([row(opt_out="true")]))
        self.assertIn("cooldown is 90", reason([row(last_sequenced_days_ago="21")]))
        accepted, _, _ = gate([row(last_sequenced_days_ago="120")], SUPPRESSION)
        self.assertEqual(len(accepted), 1)

    def test_duplicate_keeps_higher_priority_not_first(self):
        weak = row(row_id="T01")
        strong = row(row_id="T02", signal_type="funding", signal_date="2026-12-12",
                     signal_detail="Series A announcement", signal_confidence="0.95")
        accepted, rejected, _ = gate([weak, strong], SUPPRESSION)
        self.assertEqual(len(accepted), 1)
        self.assertEqual(accepted[0]["signal_type"], "funding")
        self.assertIn("kept higher-priority row T02", rejected[0]["reject_reason"])

    def test_account_contact_cap(self):
        rows = [row(row_id=f"T0{i}", email=f"p{i}@exampleco.invalid",
                    signal_date=f"2026-12-1{i}") for i in range(1, 4)]
        accepted, rejected, _ = gate(rows, SUPPRESSION)
        self.assertEqual(len(accepted), 2)
        self.assertIn("account contact cap", rejected[0]["reject_reason"])

    def test_missing_malformed_role_and_mismatch_email(self):
        self.assertIn("missing email", reason([row(email="")]))
        self.assertIn("malformed", reason([row(email="not-an-email")]))
        self.assertIn("role-based", reason([row(email="info@exampleco.invalid")]))
        self.assertIn("does not match", reason([row(email="a@other.invalid")]))

    def test_subdomain_email_allowed(self):
        accepted, _, _ = gate([row(email="a@mail.exampleco.invalid")], SUPPRESSION)
        self.assertEqual(len(accepted), 1)

    def test_risky_catchall_unverified_never_sequence(self):
        for status in ("risky", "catch_all", "unverified", ""):
            self.assertIn("email not verified", reason([row(email_status=status)]))

    def test_icp_industry_size_region(self):
        self.assertIn("outside ICP industry", reason([row(industry="Retail")]))
        self.assertIn("below ICP size floor", reason([row(employee_count="6")]))
        self.assertIn("above ICP size ceiling", reason([row(employee_count="5200")]))
        self.assertIn("region not in supported", reason([row(region="Oceania")]))

    def test_employee_range_parsed_and_bad_count_fails_closed(self):
        self.assertEqual(parse_employee_count("51-200"), 125)
        self.assertIsNone(parse_employee_count(""))
        self.assertIsNone(parse_employee_count("unknown"))
        accepted, _, _ = gate([row(employee_count="51-200")], SUPPRESSION)
        self.assertEqual(len(accepted), 1)
        self.assertIn("fail closed", reason([row(employee_count="")]))

    def test_title_taxonomy(self):
        self.assertEqual(classify_title("VP Sales")[1], "vp")
        self.assertEqual(classify_title("CRO")[1], "c_level")
        self.assertEqual(classify_title("Head of RevOps")[1], "head")
        self.assertEqual(classify_title("Sales Development Manager"), (0, ""))
        self.assertEqual(classify_title("Sales Representative"), (0, ""))
        self.assertIn("below decision-maker bar",
                      reason([row(title="Sales Development Manager")]))

    def test_signal_taxonomy_all_types_accepted(self):
        cases = [
            ("funding", {"signal_detail": "Series B announcement"}),
            ("leadership_change", {"signal_detail": "new VP Sales appointment"}),
            ("hiring_sales", {}),
            ("expansion", {"signal_detail": "new market launch"}),
            ("tech_change", {"signal_detail": "CRM migration to HubSpot"}),
            ("product_launch", {"signal_detail": "new product launch"}),
            ("intent_surge", {"signal_detail": "intent research surge",
                              "intent_score": "86", "signal_date": "2026-12-14"}),
        ]
        for sig, extra in cases:
            accepted, rejected, _ = gate([row(signal_type=sig, **extra)], SUPPRESSION)
            self.assertEqual(len(accepted), 1, f"{sig}: {rejected}")
            self.assertEqual(accepted[0]["signal_type"], sig)

    def test_legacy_signal_aliases_canonicalised(self):
        accepted, _, _ = gate([row(signal_type="hiring_sdr")], SUPPRESSION)
        self.assertEqual(accepted[0]["signal_type"], "hiring_sales")
        accepted, _, _ = gate([row(signal_type="technographic",
            signal_detail="new CRM adopted")], SUPPRESSION)
        self.assertEqual(accepted[0]["signal_type"], "tech_change")

    def test_unknown_missing_detail_future_and_low_confidence(self):
        self.assertIn("unknown signal type", reason([row(signal_type="website_visit")]))
        self.assertIn("missing signal evidence", reason([row(signal_detail="")]))
        self.assertIn("in the future", reason([row(signal_date="2026-12-25")]))
        self.assertIn("confidence too low", reason([row(signal_confidence="0.35")]))
        self.assertIn("out of range", reason([row(signal_confidence="1.5")]))
        self.assertIn("fail closed", reason([row(signal_date="not-a-date")]))

    def test_intent_threshold_and_expiry(self):
        self.assertIn("below surge threshold", reason([row(
            signal_type="intent_surge", signal_detail="light research",
            intent_score="42", signal_date="2026-12-15")]))
        self.assertIn("missing intent score", reason([row(
            signal_type="intent_surge", signal_detail="research surge",
            signal_date="2026-12-15")]))
        # Intent expires at 30 days even though funding would still be live.
        self.assertIn("signal stale", reason([row(
            signal_type="intent_surge", signal_detail="research surge",
            intent_score="91", signal_date="2026-11-01")]))

    def test_decay_halves_at_half_life(self):
        self.assertAlmostEqual(decay_multiplier(0, 30), 1.0)
        self.assertAlmostEqual(decay_multiplier(30, 30), 0.5)
        self.assertAlmostEqual(decay_multiplier(60, 30), 0.25)

    def test_fresh_signal_outscores_stale_same_signal(self):
        fresh = score_signal("hiring_sales", date(2026, 12, 16), date(2026, 12, 17), 0.9)
        stale = score_signal("hiring_sales", date(2026, 10, 20), date(2026, 12, 17), 0.9)
        self.assertGreater(fresh.points, stale.points)

    def test_confidence_scales_signal_score(self):
        high = score_signal("funding", date(2026, 12, 16), date(2026, 12, 17), 0.95)
        low = score_signal("funding", date(2026, 12, 16), date(2026, 12, 17), 0.55)
        self.assertGreater(high.points, low.points)

    def test_secondary_signals_bonus_capped_and_validated(self):
        accepted, _, _ = gate([row(
            secondary_signals="funding:2026-12-15:0.95;leadership_change:2026-12-14:0.95")],
            SUPPRESSION)
        self.assertIn("secondary bonus", accepted[0]["score_breakdown"])
        self.assertLessEqual(accepted[0]["signal_score"], 45)
        self.assertIn("malformed", reason([row(secondary_signals="funding")]))
        self.assertIn("unknown type", reason([row(
            secondary_signals="website_visit:2026-12-10:0.9")]))

    def test_expired_secondary_adds_no_bonus(self):
        parsed, error = parse_secondary_signals("intent_surge:2026-10-01:0.9")
        self.assertIsNone(error)
        accepted, _, _ = gate([row(
            secondary_signals="intent_surge:2026-10-01:0.9")], SUPPRESSION)
        self.assertNotIn("secondary bonus", accepted[0]["score_breakdown"])

    def test_explainability_fields_present(self):
        accepted, _, _ = gate([row()], SUPPRESSION)
        a = accepted[0]
        for field_name in ("score_breakdown", "why_now", "custom_first_line_hook",
                           "campaign_route", "copy_depth", "channel_plan"):
            self.assertTrue(a[field_name], field_name)
        self.assertIn("four open SDR roles", a["custom_first_line_hook"])
        self.assertIn("fit", a["score_breakdown"])
        self.assertIn("decay", a["score_breakdown"])

    def test_tier_routing(self):
        accepted, _, _ = gate([row()], SUPPRESSION)
        self.assertEqual(accepted[0]["campaign_route"], "signal_tier1_multichannel")
        weak = row(title="Director of Sales", employee_count="1800", region="APAC",
                   signal_type="tech_change", signal_date="2026-10-08",
                   signal_detail="CRM migration last quarter", signal_confidence="0.6")
        accepted, _, _ = gate([weak], SUPPRESSION)
        self.assertEqual(accepted[0]["tier"], "tier_3")
        self.assertEqual(accepted[0]["campaign_route"], "signal_tier3_nurture")

    def test_audit_log_covers_every_row_with_trace(self):
        rows = [row(), row(row_id="T02", email="b@exampleco.invalid",
                           email_status="risky")]
        _, _, decisions = gate(rows, SUPPRESSION)
        audit = audit_records(decisions, "run-test")
        self.assertEqual(len(audit), 2)
        self.assertEqual({a["decision"] for a in audit}, {"accepted", "rejected"})
        self.assertTrue(all(a["gate_trace"] and a["reason"] for a in audit))
        self.assertIn("verification:fail", audit[1]["gate_trace"])

    def test_summary_counts(self):
        rows = load_csv(HERE / "dummy_signals.csv")
        supp_rows = load_csv(HERE / "dummy_suppression.csv")
        suppression, _ = load_suppression(supp_rows, date(2026, 12, 17))
        accepted, rejected, decisions = gate(rows, suppression)
        summary = summarise(rows, accepted, rejected, decisions,
                            "run-test", date(2026, 12, 17))
        self.assertEqual(summary["rows_in"], len(rows))
        self.assertEqual(summary["accepted"] + summary["rejected"], len(rows))
        self.assertEqual(set(summary["tiers"]), {"tier_1", "tier_2", "tier_3"})
        self.assertTrue(summary["dummy_data_only"])

    def test_dummy_dataset_end_to_end(self):
        rows = load_csv(HERE / "dummy_signals.csv")
        supp_rows = load_csv(HERE / "dummy_suppression.csv")
        suppression, expired = load_suppression(supp_rows, date(2026, 12, 17))
        accepted, rejected, _ = gate(rows, suppression)
        self.assertEqual(len(accepted) + len(rejected), len(rows))
        self.assertTrue(all(r["reject_reason"] for r in rejected))
        scores = [r["priority_score"] for r in accepted]
        self.assertEqual(scores, sorted(scores, reverse=True))
        self.assertIn("returnco.invalid", expired)
        mix = {r["signal_type"] for r in accepted}
        self.assertTrue({"funding", "leadership_change", "hiring_sales",
                         "intent_surge", "expansion", "tech_change",
                         "product_launch"} <= mix)

    def test_config_run_date_and_cap(self):
        config = GateConfig(run_date=date(2027, 3, 1), max_contacts_per_domain=1)
        # By Feb the December hiring signal is stale.
        self.assertIn("signal stale", reason([row()], SUPPRESSION, config))


if __name__ == "__main__":
    unittest.main()
