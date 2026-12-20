import unittest
from asof import snapshot


class AsOf(unittest.TestCase):
    header = "customer_id,region,valid_from,valid_to\n"

    def test_unsorted_and_exclusive_end(self):
        history = self.header + (
            "B,East,2023-01-01,\n"
            'A,"South, West",2024-02-29,\n'
            "A,North,2023-05-01,2024-02-29\n")
        self.assertEqual(snapshot(history, "2024-02-28"),
                         "customer_id,region\nA,North\nB,East\n")
        self.assertEqual(snapshot(history, "2024-02-29"),
                         'customer_id,region\nA,"South, West"\nB,East\n')

    def test_no_coverage(self):
        for day in ("2023-12-31", "2024-02-01"):
            with self.assertRaisesRegex(ValueError,"no coverage"):
                snapshot(self.header+"A,East,2024-01-01,2024-02-01",day)

    def test_conflicting_or_gapped_history_even_after_snapshot(self):
        first = "A,East,2023-01-01,"
        for end, issue in (("2024-01-01","gap"),("2025-01-01","overlap"),("","overlap")):
            with self.assertRaisesRegex(ValueError, issue):
                snapshot(self.header+first+end+"\nA,West,2024-02-01,", "2023-09-20")

    def test_malformed_dates_keys_and_intervals(self):
        for row in ("NULL,X,2023-01-01,", "A, Y,2023-01-01,", "=A,X,2023-01-01,",
                    "A,X,2023-02-29,", "A,X,20230101,", "A,X,2023-01-01,2023-01-01",
                    "A,X,2023-01-01,2022-01-01", "A,X,2023-01-01, ", "A,X,2023-01-01"):
            with self.subTest(row=row), self.assertRaises(ValueError):
                snapshot(self.header+row, "2024-01-01")
        with self.assertRaisesRegex(ValueError, "Business date"):
            snapshot(self.header+"A,X,2020-01-01,", "2026-02-29")
