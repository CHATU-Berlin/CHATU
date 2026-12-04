"""SQLite backend for regular dialog logs and per-experiment dialog logs."""

import os
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime

import pandas as pd

DB_FILENAME = "chat_logs.db"
DB_TIMEOUT = 15

DIALOG_COLUMNS = [
    "user_id", "timestamp", "date", "device", "bot", "language",
    "feedback", "feedback_type", "text", "buttons", "intent",
    "confidence", "bot_intent", "bot_confidence", "debug",
]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS dialog_logs (
    user_id TEXT NOT NULL,
    timestamp REAL NOT NULL,
    date TEXT NOT NULL,
    device TEXT,
    bot TEXT,
    language TEXT,
    feedback TEXT,
    feedback_type TEXT,
    text TEXT,
    buttons TEXT,
    intent TEXT,
    confidence REAL,
    bot_intent TEXT,
    bot_confidence REAL,
    debug INTEGER,
    {partition_column}
    PRIMARY KEY ({message_key})
);
CREATE INDEX IF NOT EXISTS idx_logs_date ON dialog_logs(date);
CREATE INDEX IF NOT EXISTS idx_logs_timestamp ON dialog_logs(timestamp);
CREATE INDEX IF NOT EXISTS idx_logs_feedback ON dialog_logs(feedback) WHERE feedback IS NOT NULL;
"""


def timestamp_to_date(timestamp):
    return datetime.fromtimestamp(float(timestamp)).strftime("%Y-%m-%d")


class LogDatabase:

    def __init__(self, parent_dir, *, experiment=False):
        os.makedirs(parent_dir, exist_ok=True)
        self.db_path = os.path.join(parent_dir, DB_FILENAME)
        self.columns = [*DIALOG_COLUMNS, "participant_id"] if experiment else DIALOG_COLUMNS
        schema = _SCHEMA.format(
            partition_column="participant_id TEXT NOT NULL," if experiment else "",
            message_key="participant_id, user_id, timestamp" if experiment else "user_id, timestamp",
        )
        with self._connect() as conn:
            self._enable_wal(conn)
            conn.executescript(schema)

    @staticmethod
    def _enable_wal(conn):
        # Switching a new database to WAL can return SQLITE_BUSY immediately
        # even with a busy timeout when another process is initializing it.
        deadline = time.monotonic() + DB_TIMEOUT
        while True:
            try:
                if conn.execute("PRAGMA journal_mode").fetchone()[0] != "wal":
                    conn.execute("PRAGMA journal_mode=WAL").fetchone()
                return
            except sqlite3.OperationalError as error:
                if "database is locked" not in str(error) or time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=DB_TIMEOUT)
        try:
            conn.execute("PRAGMA synchronous=NORMAL")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def normalize_row(self, row):
        """Maps a raw value dict onto the dialog_logs schema (missing -> None,
        empty strings / NaN -> None, buttons -> repr string, debug -> int)."""
        clean = {}
        for col in self.columns:
            value = row.get(col)
            if isinstance(value, float) and pd.isna(value):
                value = None
            if value == "" or value is None:
                clean[col] = None
                continue
            if col == "buttons" and not isinstance(value, str):
                value = str(value)
            if col == "debug":
                if isinstance(value, str):
                    value = value.strip().lower() in ("true", "1", "1.0")
                value = int(bool(value))
            if col in ("timestamp", "confidence", "bot_confidence"):
                try:
                    value = float(value)
                except (TypeError, ValueError):
                    value = None
            clean[col] = value
        if clean["date"] is None and clean["timestamp"] is not None:
            clean["date"] = timestamp_to_date(clean["timestamp"])
        return clean

    def insert_message(self, row):
        """Inserts a single dialog row (dict). Returns True if inserted."""
        return self.insert_rows([row]) == 1

    def insert_rows(self, rows):
        """Bulk-inserts dialog rows (iterable of dicts). Returns number inserted."""
        clean = [self.normalize_row(row) for row in rows]
        clean = [row for row in clean if row["user_id"] is not None and row["timestamp"] is not None]
        placeholders = ", ".join("?" for _ in self.columns)
        sql = f"INSERT OR IGNORE INTO dialog_logs ({', '.join(self.columns)}) VALUES ({placeholders})"
        with self._connect() as conn:
            cursor = conn.executemany(sql, [[row[c] for c in self.columns] for row in clean])
            return cursor.rowcount

    def update_message(self, user_id, timestamp, values, *, participant_id=None):
        """Updates columns of one message. Returns the updated row as a dict, or None."""
        columns = [col for col in values if col in DIALOG_COLUMNS]
        if not columns: return None
        assignments = ", ".join(f"{col} = ?" for col in columns)
        timestamp = float(timestamp)
        scope, params = self._user_scope(user_id, participant_id)
        update_sql = f"UPDATE dialog_logs SET {assignments} WHERE {scope} AND timestamp = ?"
        update_values = [values[col] for col in columns]
        with self._connect() as conn:
            cursor = conn.execute(update_sql, [*update_values, *params, timestamp])
            if cursor.rowcount == 0:
                # The historical CSV parser rounded some timestamps during migration.
                candidates = conn.execute(
                    f"SELECT timestamp FROM dialog_logs WHERE {scope} AND timestamp BETWEEN ? AND ? LIMIT 2",
                    (*params, timestamp - 0.000001, timestamp + 0.000001),
                ).fetchall()
                if len(candidates) != 1:
                    return None
                timestamp = candidates[0][0]
                conn.execute(update_sql, [*update_values, *params, timestamp])
            cursor = conn.execute(
                f"SELECT {', '.join(self.columns)} FROM dialog_logs WHERE {scope} AND timestamp = ?",
                (*params, timestamp),
            )
            row = cursor.fetchone()
        return dict(zip(self.columns, row)) if row is not None else None

    def get_latest_day_rows(self, user_id, *, participant_id=None):
        """Returns all rows of the user's most recent logging day, ordered by timestamp."""
        scope, params = self._user_scope(user_id, participant_id)
        return self.query_df(
            f"SELECT * FROM dialog_logs WHERE {scope} AND date = "
            f"(SELECT MAX(date) FROM dialog_logs WHERE {scope}) ORDER BY timestamp",
            (*params, *params),
        )

    def _user_scope(self, user_id, participant_id):
        if "participant_id" in self.columns:
            if participant_id is None:
                raise ValueError("Experiment messages require a participant ID")
            return "participant_id = ? AND user_id = ?", (participant_id, str(user_id))
        return "user_id = ?", (str(user_id),)

    def query_df(self, sql, params=()):
        with self._connect() as conn:
            return pd.read_sql_query(sql, conn, params=params)

    def max_timestamp(self):
        with self._connect() as conn:
            cursor = conn.execute("SELECT MAX(timestamp) FROM dialog_logs")
            return cursor.fetchone()[0]
