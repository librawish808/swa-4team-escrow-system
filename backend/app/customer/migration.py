"""Copy all customer records, verify exact content, and support consistent backups."""

import argparse
import gzip
import hashlib
import json
import sqlite3
from pathlib import Path

import psycopg
from psycopg import sql

from app.customer.postgres import TABLES, initialize_schema, load_settings, set_schema


def digest_table(table):
    rows = sorted(
        json.dumps(row, ensure_ascii=False, separators=(",", ":"))
        for row in table["rows"]
    )
    content = json.dumps(
        [table["columns"], rows], ensure_ascii=False, separators=(",", ":")
    )
    return hashlib.sha256(content.encode()).hexdigest()


def compare_snapshots(before, after):
    result = {}
    for name in TABLES:
        expected, actual = before["tables"][name], after["tables"][name]
        matches = digest_table(expected) == digest_table(actual)
        result[name] = {
            "rows": len(expected["rows"]),
            "target_rows": len(actual["rows"]),
            "content_matches": matches,
            "sha256": digest_table(expected),
        }
        if not matches:
            raise ValueError(f"Content comparison failed for {name}")
    return result


def sqlite_snapshot(path):
    path = Path(path).resolve(strict=True)
    result = {"format": 1, "tables": {}}
    with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as connection:
        connection.execute("BEGIN")
        if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("Source SQLite integrity check failed")
        for name in TABLES:
            if name in LEGACY_DEFAULT_TABLES and not connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
            ).fetchone():
                result["tables"][name] = dict(LEGACY_DEFAULT_TABLES[name])
                continue
            # Table names come only from the fixed application table list.
            cursor = connection.execute(f'SELECT * FROM "{name}"')
            result["tables"][name] = {
                "columns": [column[0] for column in cursor.description],
                "rows": [list(row) for row in cursor.fetchall()],
            }
    return result


def _postgres_tables(connection):
    result = {"format": 1, "tables": {}}
    for name in TABLES:
        cursor = connection.execute(
            sql.SQL("SELECT * FROM {}").format(sql.Identifier(name)), binary=True
        )
        result["tables"][name] = {
            "columns": [column.name for column in cursor.description],
            "rows": [list(row) for row in cursor.fetchall()],
        }
    return result


def postgres_snapshot(connection, schema):
    with connection.transaction():
        connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        connection.execute("SET LOCAL statement_timeout = '30s'")
        set_schema(connection, schema)
        return _postgres_tables(connection)


LEGACY_DEFAULT_TABLES = {
    "customer_returns": {
        "columns": ["transaction_id", "requested_at", "return_notice_published_at", "deadline", "hold_decided_at"], "rows": [],
    },
    "customer_return_receipts": {
        "columns": ["id", "transaction_id", "request_id", "waybill_no", "received_at", "status", "attempts", "next_check_at", "lease_token", "lease_until"], "rows": [],
    },
    "customer_auth_identities": {
        "columns": ["provider", "subject", "user_id", "created_at"],
        "rows": [],
    }
}


def restore_snapshot(connection, schema, snapshot):
    if snapshot.get("format") != 1 or not isinstance(snapshot.get("tables"), dict):
        raise ValueError("Unsupported customer snapshot format")
    raw_tables = snapshot["tables"]
    if set(raw_tables) - set(TABLES):
        raise ValueError("Unsupported customer snapshot format")
    tables = dict(raw_tables)
    for name, default_table in LEGACY_DEFAULT_TABLES.items():
        if name not in tables:
            tables[name] = {
                "columns": list(default_table["columns"]),
                "rows": list(default_table["rows"]),
            }
    if set(tables) != set(TABLES):
        raise ValueError("Unsupported customer snapshot format")
    normalized_snapshot = {**snapshot, "tables": tables}
    with connection.transaction():
        existing = connection.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema=%s AND table_type='BASE TABLE'",
            (schema,),
        ).fetchall()
        if {row[0] for row in existing} - set(TABLES):
            raise ValueError("Target schema contains unrelated tables")
        initialize_schema(connection, schema)
        set_schema(connection, schema)
        connection.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (schema,)
        )
        for name in TABLES:
            table = normalized_snapshot["tables"][name]
            target = connection.execute(
                sql.SQL("SELECT * FROM {} LIMIT 0").format(sql.Identifier(name))
            )
            if table["columns"] != [column.name for column in target.description]:
                raise ValueError(f"Column mismatch for {name}")
            if connection.execute(
                sql.SQL("SELECT EXISTS(SELECT 1 FROM {})").format(sql.Identifier(name))
            ).fetchone() != (False,):
                raise ValueError(
                    "Target must be empty; existing records were preserved"
                )
        for name in TABLES:
            table = normalized_snapshot["tables"][name]
            if table["rows"]:
                statement = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
                    sql.Identifier(name),
                    sql.SQL(",").join(map(sql.Identifier, table["columns"])),
                    sql.SQL(",").join(sql.Placeholder() for _ in table["columns"]),
                )
                with connection.cursor() as cursor:
                    cursor.executemany(statement, table["rows"])
        # Validate all content before committing. Any failure rolls back DDL and data.
        compare_snapshots(normalized_snapshot, _postgres_tables(connection))
    # Also validate a fresh, committed snapshot after the copy.
    return compare_snapshots(normalized_snapshot, postgres_snapshot(connection, schema))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--sqlite", type=Path)
    source.add_argument("--restore-backup", type=Path)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--schema", default="escrow_customer")
    parser.add_argument("--report", required=True, type=Path)
    args = parser.parse_args()
    if args.sqlite:
        snapshot = sqlite_snapshot(args.sqlite)
    else:
        with gzip.open(args.restore_backup, "rt", encoding="utf-8") as stream:
            snapshot = json.load(stream)
    with psycopg.connect(
        **load_settings(args.config), autocommit=True, prepare_threshold=None
    ) as connection:
        comparison = restore_snapshot(connection, args.schema, snapshot)
    report = {
        "engine": "postgresql",
        "schema": args.schema,
        "source_preserved": True,
        "all_content_matches": True,
        "tables": comparison,
    }
    args.report.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
