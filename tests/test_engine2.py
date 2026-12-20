"""V2 engine regression tests. Enable the million-order check with SENTINEL_LARGE=1."""
import os
from time import perf_counter
import unittest
from unittest.mock import patch
import engine


class EngineV2(unittest.TestCase):
    customers = "customer_id,region\nA,East\n"
    header = "order_id,customer_id,amount_cents\n"

    def test_ambiguous_keys_are_held(self):
        for rows in ("1,A,100\n1 ,A,100", "é,A,100\ne\u0301,A,100", "NULL,A,100",
                     "1,nUlL,100", "1, ,0", " padded,A,100"):
            with self.subTest(rows=rows):
                result, output = engine.inspect_batch(self.header + rows, self.customers)
                self.assertIsNone(output)
                self.assertIsNone(result["preview"])
                self.assertTrue(result["before"]["samples"])

    def test_conflicts_show_samples_for_unused_dimension(self):
        for extra in ("C,East\nC,West", "C,West ", "C, NULL", "NULL,West", "C,NuLL", "C,e\u0301"):
            with self.subTest(extra=extra):
                result, output = engine.inspect_batch(self.header + "1,A,1", self.customers+extra)
                self.assertIsNone(output)
                self.assertIsNone(result["preview"])
                self.assertEqual(result["before"]["samples"][0]["customer_id"], extra.split(",")[0])

    def test_currency_specific_messages(self):
        for code,symbol in engine.SYMBOLS.items():
            with self.subTest(code=code):
                result = engine.investigate(*engine.demo("spike"),currency=code)
                self.assertIn(symbol+"2M",result["cause"])
                self.assertIn(symbol+"2M",result["before"]["samples"][0]["issue"])
        with self.assertRaisesRegex(ValueError, "USD"):
            engine.inspect_batch(*engine.demo("clean"),currency="XYZ")

    def test_negative_sales_explicitly_rejected(self):
        with self.assertRaisesRegex(ValueError,"returns and refunds"):
            engine.inspect_batch(self.header+"1,A,-450",self.customers)

    def test_safe_repairs_do_not_release_before_approval(self):
        for scenario in ("whitespace", "schema", "duplicate"):
            with self.subTest(scenario=scenario):
                dataset = engine.demo(scenario)
                result, output = engine.inspect_batch(*dataset,currency="GBP")
                self.assertIsNone(output)
                self.assertEqual(result,engine.investigate(*dataset,currency="GBP"))
                report,rows = engine.replay(*dataset,currency="GBP")
                self.assertEqual(report,result["preview"])
                self.assertEqual(rows,engine.publish(*engine.demo("clean"),currency="GBP"))

    def test_limits_on_rows_and_encoded_bytes(self):
        with patch.object(engine, "LIMIT", 2):
            with self.assertRaisesRegex(ValueError, "exceeds 2"):
                engine.inspect_batch(self.header + "1,A,0\n2,A,0\n3,A,0",self.customers)
        fancy = self.header + "é,A,0"
        with patch.object(engine, "MAX_BYTES", len(fancy)):
            with self.assertRaisesRegex(ValueError, "100 MiB"):
                engine.inspect_batch(fancy,self.customers)

    def test_alias_reordered_fields(self):
        facts, alias = engine._parse("total_cents,customer_id,order_id\n111,C,D", engine.ORDERS)
        self.assertTrue(alias)
        self.assertEqual(facts,[["D","C",111]])

    def test_large_integer_held_before_dashboard(self):
        with self.assertRaisesRegex(ValueError, "exact integer"):
            engine.investigate(self.header+"1,A,9999999999\n"*1000,
                               "customer_id,region\n"+"A,West\n"*1000)

    @unittest.skipUnless(os.environ.get("SENTINEL_LARGE")=="1","optional 1M row benchmark")
    def test_one_million(self):
        facts = self.header + "".join(f"{i},A,100\n" for i in range(1_000_000))
        start = perf_counter()
        result,rows = engine.inspect_batch(facts,self.customers)
        seconds = perf_counter()-start
        self.assertEqual(rows.count("\n"),1_000_001)
        self.assertEqual(result["before"]["joined_cents"],100_000_000)
        print(f"One million synthetic orders, single customer, engine with CSV output: {seconds:.2f}s")
