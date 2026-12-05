"""Back up active customer storage and the local QAS DB consistently."""

import argparse
import gzip
import hashlib
import json
import os
import shutil
import sqlite3
from datetime import UTC, datetime
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", required=True, type=Path)
    base = parser.parse_args().base.resolve()
    folder = base / "backups" / datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    folder.mkdir(mode=0o700, parents=True)
    report = {}
    for name in ["customer", "qas"]:
        config = os.environ.get("CUSTOMER_POSTGRES_CONFIG")
        if name == "customer" and config:
            import psycopg
            from app.customer.migration import postgres_snapshot
            from app.customer.postgres import load_settings

            schema = os.environ.get("CUSTOMER_POSTGRES_SCHEMA", "escrow_customer")
            with psycopg.connect(
                **load_settings(config), autocommit=True, prepare_threshold=None
            ) as connection:
                snapshot = postgres_snapshot(connection, schema)
            compressed = folder / "customer-postgres.json.gz"
            with gzip.open(compressed, "wt", encoding="utf-8") as target:
                json.dump(snapshot, target, ensure_ascii=False)
            compressed.chmod(0o600)
            report[name] = {
                "engine": "postgresql",
                "schema": schema,
                "file": compressed.name,
                "sha256": hashlib.sha256(compressed.read_bytes()).hexdigest(),
                "snapshot": "repeatable-read, read-only",
                "table_rows": {
                    key: len(value["rows"]) for key, value in snapshot["tables"].items()
                },
            }
            continue
        source = base / "data" / f"{name}.sqlite3"
        if not source.is_file():
            raise FileNotFoundError(source)
        target = folder / source.name
        with (
            sqlite3.connect(f"file:{source}?mode=ro", uri=True) as src,
            sqlite3.connect(target) as dst,
        ):
            src.backup(dst)
            if dst.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise ValueError("SQLite backup integrity check failed")
        compressed = target.with_suffix(".sqlite3.gz")
        with target.open("rb") as src, gzip.open(compressed, "wb") as dst:
            shutil.copyfileobj(src, dst)
        target.unlink()  # Only remove the just-created uncompressed duplicate.
        report[name] = {
            "engine": "sqlite",
            "file": compressed.name,
            "sha256": hashlib.sha256(compressed.read_bytes()).hexdigest(),
            "integrity": "ok",
        }
    (folder / "manifest.json").write_text(json.dumps(report, indent=2) + "\n")
    print(
        json.dumps({"backup_directory": str(folder), "databases": report}), flush=True
    )


if __name__ == "__main__":
    main()
