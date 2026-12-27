# pact-ledger

A payment commits in December. The caller times out, the month closes, and the
same request arrives in January. Should the ledger reject it?

A retry with the original key and payload returns the December transfer ID.
A new request for December fails. If the amount was wrong, a reversal in
January cancels the effect without changing the December report.

This standalone example uses Python and a local SQLite file. All examples use
synthetic accounts and a single currency.

## Try the failure case

Use Python 3.11+ with SQLite 3.37+ for strict tables. Run from the repository root.

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from ledger import Ledger

with TemporaryDirectory() as tmp:
    book = Ledger(Path(tmp) / "journal.db")
    args = ("batch-7", "2025-12", "cash", "clearing", 3400)
    item = book.post(*args)
    book.close_through("2025-12")
    assert book.post(*args) == item

    book.reverse("cancel-7", "2026-01", item)
    assert book.balances("2025-12") == {"cash": -3400, "clearing": 3400}
    assert book.balances("2026-01") == {"cash": 0, "clearing": 0}
```

## Where the rules live

- [ledger.py](ledger.py) opens a fresh connection per operation. A writer runs
  `BEGIN IMMEDIATE` before reading a request key. Identical retries return
  before any insert. Reusing the key with a changed amount, account, month or
  reversal reference raises `KeyConflict`.
- [schema.sql](schema.sql) stores both legs of a transfer in one row. A single
  positive amount in cents debits the source and credits the destination.
  SQL triggers block edits, deletions and inserts into closed months.
  Closing through a month also closes gaps with no activity.
- A reversal references one original transfer. A unique constraint and an insert
  trigger enforce full cancellation once, with the accounts swapped and the
  original amount intact. Partial reversals and chains of reversals are excluded.
- Reports use one read query and accumulate into Python integers. Two legal
  amounts of 2⁶² cents would overflow a signed 64-bit SQL sum.

## Reproduce the checks

```sh
python3 -B -m unittest -v
python3 -B stress.py
```

On Python 3.11.9 and SQLite 3.51.0, all 13 tests passed. The stress run repeated
four [race tests](test_ledger.py) on fresh files for 50 rounds, with 200 passes.
A barrier releases the threads together. Each operation uses its own connection.

| Contending requests | Required outcome |
| --- | --- |
| Eight identical submissions | One ID and one movement |
| Same key, different amounts | One commit and one key conflict |
| Close and post in the same month | Post included before close or rejected after close |
| Two cancellations of one transfer | One reversal and zero net movement |

The close test accepts either serial order. Repeating it cannot guarantee that
the scheduler exercised both orders.

## Limits

SQLite admits one writer at a time. Contention beyond the ten-second busy
timeout can raise `sqlite3.OperationalError`. Retry the original request with
the same key. A PostgreSQL port would need explicit coordination between closing
and posting because different transactions could write different rows.

The file is a trust boundary. A user who can change the schema can drop its
triggers. This example omits authentication, overdraft policy and external
payment delivery. A reversal and a replacement are separate commits.
