import hashlib
import unittest

from generate_dataset import generate
from gate import load_csv, HERE


def digest(rows):
    return hashlib.sha256(repr(rows).encode()).hexdigest()


class DatasetTests(unittest.TestCase):
    def test_same_seed_same_dataset(self):
        rows_a, supp_a, truth_a, _ = generate(seed=42, target_rows=300)
        rows_b, supp_b, truth_b, _ = generate(seed=42, target_rows=300)
        self.assertEqual(digest(rows_a), digest(rows_b))
        self.assertEqual(digest(supp_a), digest(supp_b))
        self.assertEqual(digest(truth_a), digest(truth_b))

    def test_different_seed_different_dataset(self):
        rows_a, _, _, _ = generate(seed=42, target_rows=300)
        rows_b, _, _, _ = generate(seed=43, target_rows=300)
        self.assertNotEqual(digest(rows_a), digest(rows_b))

    def test_committed_dataset_scale_and_labels(self):
        rows = load_csv(HERE / "data" / "synthetic_signals.csv")
        supp = load_csv(HERE / "data" / "synthetic_suppression.csv")
        truth = load_csv(HERE / "data" / "synthetic_truth.csv")
        self.assertEqual(len(rows), 2400)
        self.assertEqual(len(truth), 2400)
        self.assertGreaterEqual(len(supp), 200)
        self.assertTrue(all(
            not r["email"] or r["email"].endswith(".invalid") for r in rows))
        self.assertTrue(all(r["company"].endswith("Demo") for r in rows))
        self.assertEqual(len({r["row_id"] for r in rows}), 2400)

    def test_defects_are_actually_injected(self):
        _, _, truth, manifest = generate(seed=7, target_rows=600)
        counts = manifest["defect_tag_counts"]
        for tag in ("suppressed", "unverified_email", "stale_signal",
                    "duplicate_email", "below_seniority_bar"):
            self.assertGreater(counts.get(tag, 0), 0, tag)


if __name__ == "__main__":
    unittest.main()
