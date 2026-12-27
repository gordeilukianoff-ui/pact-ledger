import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier

from ledger import KeyConflict, Ledger


def race(*calls):
    gate = Barrier(len(calls), timeout=10)

    def run(call):
        gate.wait()
        try:
            return call()
        except (KeyConflict, sqlite3.IntegrityError) as error:
            return type(error)

    with ThreadPoolExecutor(max_workers=len(calls)) as pool:
        return list(pool.map(run, calls))


class JournalTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "journal.db"
        self.book = Ledger(self.path)

    def post(self, key="sale", cents=3400):
        return self.book.post(key, "2025-12", "cash", "clearing", cents)

    def test_retry_after_close_and_restart(self):
        item = self.post()
        self.book.close_through("2025-12")
        self.book = Ledger(self.path)
        self.assertEqual(self.post(), item)
        with self.assertRaises(KeyConflict):
            self.post(cents=3401)
        with self.assertRaises(sqlite3.IntegrityError):
            self.post(key="another")

    def test_key_binds_every_field(self):
        item = self.post()
        for field, value in enumerate(["2026-01", "reserve", "reserve", 1]):
            args = ["2025-12", "cash", "clearing", 3400]
            args[field] = value
            with self.subTest(field=field), self.assertRaises(KeyConflict):
                self.book.post("sale", *args)
        self.book.reverse("cancel", "2026-01", item)
        with self.assertRaises(KeyConflict):
            self.book.post("cancel", "2026-01", "clearing", "cash", 3400)

    def test_reversal_cannot_change_a_closed_balance(self):
        item = self.post()
        before = self.book.balances("2025-12")
        self.book.close_through("2025-12")
        with self.assertRaises(sqlite3.IntegrityError):
            self.book.reverse("cancel", "2025-12", item)
        rid = self.book.reverse("cancel", "2026-01", item)
        self.book.close_through("2026-01")
        self.assertEqual(self.book.reverse("cancel", "2026-01", item), rid)
        self.assertEqual(before, {"cash": -3400, "clearing": 3400})
        self.assertEqual(self.book.balances("2025-12"), before)
        self.assertEqual(self.book.balances("2026-01"), {"cash": 0, "clearing": 0})

    def test_invalid_reversals(self):
        with self.assertRaises(LookupError):
            self.book.reverse("missing", "2026-01", 42)
        item = self.post()
        with self.assertRaises(sqlite3.IntegrityError):
            self.book.reverse("early", "2025-11", item)
        rid = self.book.reverse("cancel", "2025-12", item)
        for original in (item, rid):
            with self.assertRaises(sqlite3.IntegrityError):
                self.book.reverse("again", "2026-01", original)

    def test_close_covers_empty_months_and_never_moves_back(self):
        for month in ("2026-01", "2026-01", "2025-11"):
            self.book.close_through(month)
        with self.assertRaises(sqlite3.IntegrityError):
            self.post()
        self.book.post("next", "2026-02", "a", "b", 1)

    def test_no_coercion_of_amounts(self):
        for value in [0, -1, 2**63, True, 1.0, "42", None]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.post(cents=value)
        self.assertEqual(self.book.balances("2025-12"), {})

    def test_input_boundaries(self):
        for period in ["2026-00", "2026-13", "2026-1", "2026-01\0", "2026-0１"]:
            with self.assertRaises(ValueError):
                self.book.close_through(period)
        for key in ["", "a\0b", "x" * 129]:
            with self.assertRaises(ValueError):
                self.post(key)
        with self.assertRaises(sqlite3.IntegrityError):
            self.book.post("loop", "2025-12", "a", "a", 1)

    def test_balance_exceeds_signed_64_bits(self):
        for key in ("first", "second"):
            self.post(key, 2**62)
        self.assertEqual(self.book.balances("2025-12"), {"cash": -(2**63), "clearing": 2**63})

    def test_raw_sql_cannot_rewrite_history(self):
        self.post()
        self.book.close_through("2025-12")
        statements = [
            "DELETE FROM transfer",
            "UPDATE transfer SET cents = 1",
            "UPDATE period_close SET through = '2024-01'",
            "DELETE FROM period_close",
            "INSERT OR REPLACE INTO transfer VALUES (1,'fresh','2026-01','a','b',1,NULL)",
            "INSERT OR REPLACE INTO transfer VALUES (2,'sale','2026-01','a','b',1,NULL)",
            "INSERT INTO transfer VALUES (2,'fake','2026-01','clearing','cash',1,1)",
            "INSERT INTO transfer VALUES (2,'fake','2026-01','cash','clearing',3400,1)",
        ]
        with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
            for sql in statements:
                with self.subTest(sql=sql), self.assertRaises(sqlite3.IntegrityError):
                    db.execute(sql)

    def test_concurrent_same_key(self):
        ids = race(*([self.post] * 8))
        self.assertIs(type(ids[0]), int)
        self.assertEqual(len(set(ids)), 1)
        self.assertEqual(self.book.balances("2025-12")["cash"], -3400)

    def test_concurrent_changed_amount(self):
        results = race(self.post, lambda: self.post(cents=750))
        self.assertCountEqual(results, [1, KeyConflict])
        self.assertIn(self.book.balances("2025-12")["cash"], (-3400, -750))

    def test_concurrent_close_and_transfer(self):
        item, closed = race(self.post, lambda: self.book.close_through("2025-12"))
        self.assertIsNone(closed)
        self.assertIn(item, (1, sqlite3.IntegrityError))
        expected = {} if item is sqlite3.IntegrityError else {"cash": -3400, "clearing": 3400}
        self.assertEqual(self.book.balances("2025-12"), expected)
        with self.assertRaises(sqlite3.IntegrityError):
            self.post("late")

    def test_two_keys_cannot_reverse_the_same_post(self):
        item = self.post()
        results = race(
            lambda: self.book.reverse("one", "2026-01", item),
            lambda: self.book.reverse("two", "2026-01", item),
        )
        self.assertCountEqual(results, [2, sqlite3.IntegrityError])
        self.assertEqual(self.book.balances("2026-01")["cash"], 0)


if __name__ == "__main__":
    unittest.main()
