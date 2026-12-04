"""Migrates historical dialog logs into SQLite.

Regular daily CSV logs go into the regular `chat_logs.db`. Each experiment's
participant databases (or daily CSVs where no participant DB exists) go into
one `chat_logs.db` in the experiment directory.

Idempotent: existing destination rows and source files are preserved.

Usage:
    python scripts/migrate_logs_to_db.py [base_dir ...]
    python scripts/migrate_logs_to_db.py --since YYYY-MM-DD [base_dir ...]
    python scripts/migrate_logs_to_db.py --experiment-dir experiment/logging/<experiment>
    (without paths, migrates logging/ and experiments under experiment/logging/)
"""

import argparse
import csv
import os
import re
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import pandas as pd

csv.field_size_limit(sys.maxsize)  # some rows contain very large button/text fields

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from modules.log_db import DB_FILENAME, DIALOG_COLUMNS, LogDatabase

YEAR_RE = re.compile(r"^\d{4}$")
BATCH_SIZE = 50000

# header variants seen in old files
COLUMN_RENAMES = {"actor": "bot"}

# format of files that lost their header (old global-log append bug)
HEADERLESS_COLUMNS = ["date", "id", "timestamp", "device", "bot", "language", "feedback", "feedback_type",
                      "text", "buttons", "intent", "confidence", "bot_intent", "bot_confidence", "debug"]


def is_year_dir(name):
    """4 digits is not enough: experiment participant folders can be 4-digit too."""
    return bool(YEAR_RE.match(name)) and 2000 <= int(name) <= 2099


def find_log_parent_dirs(base_dirs):
    """Finds every directory that directly contains YYYY/ subdirectories."""
    parents = set()
    for base in base_dirs:
        if not os.path.isdir(base): continue
        for current, dirs, _files in os.walk(base):
            year_dirs = [d for d in dirs if is_year_dir(d)]
            if year_dirs:
                parents.add(current)
                dirs[:] = [d for d in dirs if d not in year_dirs]  # don't descend into the year trees
    return sorted(parents)


def iter_daily_files(parent_dir, since_date=None):
    """Yields (date, user_id, file_path) for every daily per-user CSV.

    If since_date (YYYY-MM-DD) is set, only files on or after that date are yielded.
    """
    for year in sorted(os.listdir(parent_dir)):
        if not is_year_dir(year): continue
        year_path = os.path.join(parent_dir, year)
        if not os.path.isdir(year_path): continue
        for month in sorted(os.listdir(year_path)):
            month_path = os.path.join(year_path, month)
            if month.startswith(".") or not os.path.isdir(month_path): continue
            for day in sorted(os.listdir(month_path)):
                day_path = os.path.join(month_path, day)
                if day.startswith(".") or not os.path.isdir(day_path): continue
                date = f"{year}-{month}-{day}"
                if since_date is not None and date < since_date:
                    continue
                for filename in sorted(os.listdir(day_path)):
                    if not filename.endswith(".csv"): continue
                    yield date, filename[:-4], os.path.join(day_path, filename)


def read_rows(date, user_id, file_path):
    """Reads one daily CSV and returns normalized row dicts."""
    with open(file_path, "r", encoding="utf-8", errors="replace") as f:
        has_header = "timestamp" in f.readline()
    if has_header:
        df = pd.read_csv(file_path, engine="python", on_bad_lines="warn", index_col=False)
    else:
        df = pd.read_csv(file_path, engine="python", on_bad_lines="warn", index_col=False,
                         header=None, names=HEADERLESS_COLUMNS)
        df = df.drop(columns=["date", "id"])
    df = df.rename(columns=COLUMN_RENAMES)
    df = df.loc[:, ~df.columns.str.startswith("Unnamed")]
    if "timestamp" not in df.columns:
        return [], len(df)
    df["timestamp"] = pd.to_numeric(df["timestamp"], errors="coerce")
    invalid = int(df["timestamp"].isna().sum())
    df = df[df["timestamp"].notna()]
    rows = df.to_dict("records")
    for row in rows:
        row["user_id"] = user_id
        row["date"] = date
    return rows, invalid


def migrate_parent_dir(parent_dir, since_date=None, *, db=None, participant_id=None):
    if db is None:
        db = LogDatabase(parent_dir)
    stats = {"files": 0, "source_rows": 0, "invalid_rows": 0, "inserted": 0, "failed_files": 0}
    batch = []

    def flush():
        if not batch: return
        stats["inserted"] += db.insert_rows(batch)
        batch.clear()

    for date, user_id, file_path in iter_daily_files(parent_dir, since_date=since_date):
        stats["files"] += 1
        try:
            rows, invalid = read_rows(date, user_id, file_path)
        except Exception as e:
            print(f"  ! failed to read {file_path}: {e}")
            stats["failed_files"] += 1
            continue
        stats["source_rows"] += len(rows)
        stats["invalid_rows"] += invalid
        if participant_id is not None:
            for row in rows:
                row["participant_id"] = participant_id
        batch.extend(rows)
        if len(batch) >= BATCH_SIZE: flush()
        if stats["files"] % 2000 == 0:
            print(f"  ... {stats['files']} files, {stats['source_rows']} rows so far")
    flush()

    summary = db.query_df(
        "SELECT COUNT(*) AS total, COUNT(DISTINCT user_id) AS users, MIN(date) AS first, MAX(date) AS last "
        "FROM dialog_logs").iloc[0]
    print(f"  files read:      {stats['files']} ({stats['failed_files']} failed)")
    print(f"  source rows:     {stats['source_rows']} ({stats['invalid_rows']} skipped: invalid timestamp)")
    print(f"  newly inserted:  {stats['inserted']} (rest were already in the db / duplicate timestamps)")
    print(f"  db total rows:   {summary['total']}, users: {summary['users']}, range: {summary['first']} .. {summary['last']}")
    print(f"  db file:         {db.db_path}")
    return stats


def migrate_experiment_dir(experiment_dir, since_date=None):
    """Copy legacy participant logs into the shared experiment database."""
    experiment_dir = Path(experiment_dir)
    if not experiment_dir.is_dir():
        raise NotADirectoryError(experiment_dir)
    participants = [
        directory for directory in sorted(experiment_dir.iterdir())
        if directory.is_dir() and (
            (directory / DB_FILENAME).is_file() or next(iter_daily_files(directory, since_date), None)
        )
    ]
    if not participants:
        return {"participants": 0, "inserted": 0, "failed_files": 0, "invalid_rows": 0}

    db = LogDatabase(experiment_dir, experiment=True)
    stats = {"participants": len(participants), "inserted": 0, "failed_files": 0, "invalid_rows": 0}
    for directory in participants:
        source_db = directory / DB_FILENAME
        if not source_db.is_file():
            csv_stats = migrate_parent_dir(directory, since_date, db=db, participant_id=directory.name)
            for key in ("inserted", "failed_files", "invalid_rows"):
                stats[key] += csv_stats[key]
            continue

        query = f"SELECT {', '.join(DIALOG_COLUMNS)} FROM dialog_logs"
        with closing(sqlite3.connect(source_db.resolve().as_uri() + "?mode=ro", uri=True)) as source:
            source.row_factory = sqlite3.Row
            cursor = source.execute(query + " WHERE date >= ?", (since_date,)) if since_date else source.execute(query)
            while batch := cursor.fetchmany(2_000):
                stats["inserted"] += db.insert_rows(
                    dict(row, participant_id=directory.name) for row in batch
                )
    return stats


def main():
    parser = argparse.ArgumentParser(description="Migrate historical dialog logs into SQLite.")
    parser.add_argument(
        "--since",
        metavar="YYYY-MM-DD",
        help="Only migrate logs on or after this date.",
    )
    parser.add_argument(
        "base_dirs",
        nargs="*",
        help="Base directories to scan for regular daily CSV logs.",
    )
    parser.add_argument(
        "--experiment-dir", action="append", type=Path, default=[],
        help="Path to one experiment directory. Repeat to migrate more experiments.",
    )
    args = parser.parse_args()

    base_dirs, experiment_dirs = args.base_dirs, args.experiment_dir
    if not base_dirs and not experiment_dirs:
        base_dirs = ["logging"]
        experiment_root = Path("experiment/logging")
        if experiment_root.is_dir():
            experiment_dirs = sorted(path for path in experiment_root.iterdir() if path.is_dir())
    for experiment_dir in experiment_dirs:
        if not experiment_dir.is_dir():
            parser.error(f"Experiment directory not found: {experiment_dir}")

    parent_dirs = find_log_parent_dirs(base_dirs)
    if not parent_dirs and not experiment_dirs:
        print("No log directories found.")
    failed = False
    for parent_dir in parent_dirs:
        print(f"\nMigrating {parent_dir} ...")
        stats = migrate_parent_dir(parent_dir, since_date=args.since)
        failed |= bool(stats["failed_files"] or stats["invalid_rows"])
    for experiment_dir in experiment_dirs:
        stats = migrate_experiment_dir(experiment_dir, since_date=args.since)
        print(f"{experiment_dir}: {stats['participants']} participant directories, {stats['inserted']} inserted, "
              f"{stats['failed_files']} failed files, {stats['invalid_rows']} invalid rows")
        failed |= bool(stats["failed_files"] or stats["invalid_rows"])
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
