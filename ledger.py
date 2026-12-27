"""A single-currency transfer journal backed by SQLite."""

from contextlib import contextmanager
from pathlib import Path
import re
import sqlite3


class KeyConflict(ValueError):
    """The request key already belongs to a different operation."""


def _month(value: str) -> None:
    if not isinstance(value, str) or not re.fullmatch(r"[1-9][0-9]{3}-(0[1-9]|1[0-2])", value):
        raise ValueError("expected YYYY-MM, year 1000 through 9999")


def _label(value: str, limit: int) -> None:
    if not isinstance(value, str) or not 1 <= len(value) <= limit or "\0" in value:
        raise ValueError(f"expected a nonempty label of at most {limit} characters")


def _positive(value: int) -> None:
    if type(value) is not int or not 0 < value < 2**63:
        raise ValueError("expected a positive signed 64-bit integer")


class Ledger:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        with self._connect() as db:
            db.executescript(Path(__file__).with_name("schema.sql").read_text())

    @contextmanager
    def _connect(self):
        db = sqlite3.connect(self.path, isolation_level=None, timeout=10)
        try:
            db.execute("PRAGMA foreign_keys = ON")
            yield db
        finally:
            db.close()

    @contextmanager
    def _write(self):
        with self._connect() as db:
            # Reserve the writer slot before reading either the key or the cutoff.
            db.execute("BEGIN IMMEDIATE")
            with db:
                yield db

    def close_through(self, period: str) -> None:
        """Freeze every month up to and including period. Repeated closes are safe."""
        _month(period)
        with self._write() as db:
            cutoff, = db.execute("SELECT max(through) FROM period_close").fetchone()
            if cutoff is None or period > cutoff:
                db.execute("INSERT INTO period_close VALUES (?)", (period,))

    def post(self, key: str, period: str, source: str, destination: str, cents: int) -> int:
        _label(source, 64)
        _label(destination, 64)
        _positive(cents)
        with self._write() as db:
            return self._append(db, key, period, source, destination, cents, None)

    def reverse(self, key: str, period: str, original: int) -> int:
        """Cancel one original transfer in full, retaining its historical postings."""
        _positive(original)
        with self._write() as db:
            row = db.execute(
                "SELECT destination, source, cents FROM transfer WHERE id = ?", (original,)
            ).fetchone()
            if row is None:
                raise LookupError(original)
            return self._append(db, key, period, *row, original)

    @staticmethod
    def _append(db, key, period, source, destination, cents, original) -> int:
        _label(key, 128)
        _month(period)
        payload = (period, source, destination, cents, original)
        previous = db.execute(
            """SELECT id, period, source, destination, cents, reversal_of
               FROM transfer WHERE request_key = ?""",
            (key,),
        ).fetchone()
        if previous:
            if previous[1:] != payload:
                raise KeyConflict(key)
            # A retry can arrive after the month has closed.
            return previous[0]

        # BEGIN IMMEDIATE already excludes competing allocators.
        transfer_id = db.execute("SELECT coalesce(max(id), 0) + 1 FROM transfer").fetchone()[0]
        db.execute(
            """INSERT INTO transfer
               (id, request_key, period, source, destination, cents, reversal_of)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (transfer_id, key, *payload),
        )
        return transfer_id

    def balances(self, through: str) -> dict[str, int]:
        """Return cumulative signed movements, including accounts that net to zero."""
        _month(through)
        totals: dict[str, int] = {}
        with self._connect() as db:
            # Python integers keep totals exact even when SQL SUM would overflow.
            for src, dst, cents in db.execute(
                "SELECT source, destination, cents FROM transfer WHERE period <= ?", (through,)
            ):
                totals[src] = totals.get(src, 0) - cents
                totals[dst] = totals.get(dst, 0) + cents
        return totals
