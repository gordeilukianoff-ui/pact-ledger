-- Each row carries both postings. A transfer cannot lose one leg.
CREATE TABLE IF NOT EXISTS transfer (
    id INTEGER PRIMARY KEY CHECK (id > 0),
    request_key TEXT NOT NULL UNIQUE CHECK (length(request_key) BETWEEN 1 AND 128),
    period TEXT NOT NULL CHECK (
        instr(period, char(0)) = 0 AND period GLOB '[1-9][0-9][0-9][0-9]-[01][0-9]'
        AND substr(period, 6) BETWEEN '01' AND '12'
    ),
    source TEXT NOT NULL CHECK (length(source) BETWEEN 1 AND 64),
    destination TEXT NOT NULL CHECK (length(destination) BETWEEN 1 AND 64),
    cents INTEGER NOT NULL CHECK (cents > 0),
    reversal_of INTEGER UNIQUE REFERENCES transfer(id),
    CHECK (source <> destination)
) STRICT, WITHOUT ROWID;

CREATE INDEX IF NOT EXISTS transfer_period ON transfer(period);

CREATE TABLE IF NOT EXISTS period_close (
    through TEXT PRIMARY KEY CHECK (
        instr(through, char(0)) = 0 AND through GLOB '[1-9][0-9][0-9][0-9]-[01][0-9]'
        AND substr(through, 6) BETWEEN '01' AND '12'
    )
) STRICT, WITHOUT ROWID;

CREATE TRIGGER IF NOT EXISTS guard_insert BEFORE INSERT ON transfer
BEGIN
    -- Explicit checks also stop INSERT OR REPLACE when recursive triggers are off.
    SELECT RAISE(ABORT, 'existing transfer') WHERE
        EXISTS (SELECT 1 FROM transfer WHERE id = NEW.id)
        OR EXISTS (SELECT 1 FROM transfer WHERE request_key = NEW.request_key)
        OR EXISTS (SELECT 1 FROM transfer WHERE reversal_of = NEW.reversal_of);

    SELECT RAISE(ABORT, 'closed period') WHERE
        NEW.period <= (SELECT max(through) FROM period_close);

    SELECT RAISE(ABORT, 'invalid reversal') WHERE
        NEW.reversal_of IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM transfer
            WHERE id = NEW.reversal_of AND reversal_of IS NULL
              AND period <= NEW.period AND cents = NEW.cents
              AND source = NEW.destination AND destination = NEW.source
        );
END;

CREATE TRIGGER IF NOT EXISTS advance_only BEFORE INSERT ON period_close
WHEN NEW.through <= (SELECT max(through) FROM period_close)
BEGIN SELECT RAISE(ABORT, 'close must advance'); END;

CREATE TRIGGER IF NOT EXISTS no_transfer_update BEFORE UPDATE ON transfer
BEGIN SELECT RAISE(ABORT, 'immutable transfer'); END;
CREATE TRIGGER IF NOT EXISTS no_transfer_delete BEFORE DELETE ON transfer
BEGIN SELECT RAISE(ABORT, 'immutable transfer'); END;
CREATE TRIGGER IF NOT EXISTS no_close_update BEFORE UPDATE ON period_close
BEGIN SELECT RAISE(ABORT, 'immutable close'); END;
CREATE TRIGGER IF NOT EXISTS no_close_delete BEFORE DELETE ON period_close
BEGIN SELECT RAISE(ABORT, 'immutable close'); END;
