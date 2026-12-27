"""Repeat the four concurrency tests on fresh files, without measuring throughput."""

import sqlite3
import sys
import unittest

from test_ledger import JournalTests


def main(rounds: int) -> None:
    names = [
        name for name in unittest.defaultTestLoader.getTestCaseNames(JournalTests)
        if name.startswith(("test_concurrent_", "test_two_keys_"))
    ]
    suite = unittest.TestSuite(JournalTests(name) for _ in range(rounds) for name in names)
    result = unittest.TextTestRunner(verbosity=0, failfast=True).run(suite)
    if not result.wasSuccessful():
        raise SystemExit(1)
    print(f"Python {sys.version.split()[0]}, SQLite {sqlite3.sqlite_version}")
    print(f"{rounds} rounds × {len(names)} races = {result.testsRun} passing checks")


if __name__ == "__main__":
    main(50)
