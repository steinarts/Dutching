"""Back up and import SQLite application databases into PostgreSQL."""
from __future__ import annotations

import argparse
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import psycopg
from psycopg import sql

sys.path.insert(0, str(Path(__file__).parent.parent))

from db import db_connection, init_db


_IMPORT_ORDER = (
    "events",
    "fd_matches",
    "markets",
    "selections",
    "findings",
    "finding_strategies",
    "nt_event_result_link",
    "odds_history",
    "model_predictions",
    "value_bets",
    "nt_results",
    "nt_live_id_cache",
    "poisson_fits",
    "poisson_match_fingerprint",
    "match_fingerprint",
)
_IDENTITY_TABLES = (
    "findings",
    "finding_strategies",
    "odds_history",
    "model_predictions",
    "value_bets",
)
_BATCH_SIZE = 1000


def _backup_database(source: Path, backup_dir: Path | None, timestamp: str) -> Path:
    directory = backup_dir or source.parent
    directory.mkdir(parents=True, exist_ok=True)
    backup = directory / f"{source.name}.pre-postgres-{timestamp}.bak"
    source_uri = f"{source.resolve().as_uri()}?mode=ro"
    with closing(sqlite3.connect(source_uri, uri=True)) as source_conn:
        with closing(sqlite3.connect(backup)) as backup_conn:
            source_conn.backup(backup_conn)
    return backup


def _source_tables(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master "
        "WHERE type = 'table' AND name != 'sqlite_sequence'"
    ).fetchall()
    discovered = {row[0] for row in rows}
    unknown = discovered.difference(_IMPORT_ORDER)
    if unknown:
        raise ValueError(
            "SQLite database contains tables not represented in PostgreSQL: "
            + ", ".join(sorted(unknown))
        )
    return [table for table in _IMPORT_ORDER if table in discovered]


def _target_tables(conn: psycopg.Connection) -> set[str]:
    rows = conn.execute(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema = current_schema() AND table_type = 'BASE TABLE'"
    )
    return {row[0] for row in rows}


def _target_columns(conn: psycopg.Connection, table: str) -> set[str]:
    rows = conn.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = current_schema() AND table_name = ?",
        (table,),
    )
    return {row[0] for row in rows}


def _target_table_for_source(table: str, columns: set[str]) -> str:
    if table == "match_fingerprint" and "heatmap_blob" in columns:
        return "poisson_match_fingerprint"
    return table


def _mapped_source_tables(source_path: Path) -> set[str]:
    source_uri = f"{source_path.resolve().as_uri()}?mode=ro"
    with closing(sqlite3.connect(source_uri, uri=True)) as source:
        tables = _source_tables(source)
        mapped = set()
        for table in tables:
            escaped = table.replace('"', '""')
            columns = {
                row[1] for row in source.execute(f'PRAGMA table_info("{escaped}")')
            }
            mapped.add(_target_table_for_source(table, columns))
        return mapped


def _ensure_target_empty(conn: psycopg.Connection, tables: set[str]) -> None:
    populated = []
    for table in sorted(tables):
        exists = conn.execute(
            sql.SQL("SELECT EXISTS (SELECT 1 FROM {} LIMIT 1)").format(
                sql.Identifier(table)
            )
        ).fetchone()[0]
        if exists:
            populated.append(table)
    if populated:
        raise RuntimeError(
            "Refusing to import into non-empty PostgreSQL tables: "
            + ", ".join(populated)
        )


def _reset_identity_sequences(conn: psycopg.Connection) -> None:
    for table in _IDENTITY_TABLES:
        conn.execute(
            sql.SQL(
                "SELECT setval(pg_get_serial_sequence({}, 'id'), "
                "COALESCE(MAX(id), 1), COUNT(*) > 0) FROM {}"
            ).format(sql.Literal(table), sql.Identifier(table))
        )


def _import_source(
    source_path: Path,
    destination: psycopg.Connection,
    target_tables: set[str],
) -> dict[str, int]:
    source_uri = f"{source_path.resolve().as_uri()}?mode=ro"
    imported: dict[str, int] = {}
    with closing(sqlite3.connect(source_uri, uri=True)) as source:
        source.row_factory = sqlite3.Row
        tables = _source_tables(source)
        for source_table in tables:
            escaped = source_table.replace('"', '""')
            source_columns = {
                row["name"] for row in source.execute(
                    f'PRAGMA table_info("{escaped}")'
                )
            }
            target_table = _target_table_for_source(source_table, source_columns)
            if target_table not in target_tables:
                raise ValueError(
                    f"SQLite table {source_table!r} maps to missing PostgreSQL "
                    f"table {target_table!r}"
                )
            target_columns = _target_columns(destination, target_table)
            extra_columns = source_columns.difference(target_columns)
            if extra_columns:
                raise ValueError(
                    f"SQLite table {source_table!r} has unmapped columns: "
                    + ", ".join(sorted(extra_columns))
                )

            columns = [
                row["name"] for row in source.execute(
                    f'PRAGMA table_info("{escaped}")'
                )
            ]
            insert = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
                sql.Identifier(target_table),
                sql.SQL(", ").join(map(sql.Identifier, columns)),
                sql.SQL(", ").join(sql.Placeholder() for _ in columns),
            )
            quoted_source = source_table.replace('"', '""')
            rows = source.execute(f'SELECT * FROM "{quoted_source}"')
            count = 0
            cursor = destination.cursor()
            while batch := rows.fetchmany(_BATCH_SIZE):
                cursor.executemany(insert, [tuple(row) for row in batch])
                count += len(batch)
            imported[target_table] = imported.get(target_table, 0) + count
            print(f"[migrate] {source_path.name}:{source_table} -> {target_table}: {count} rows")
    return imported


def migrate(
    sources: list[Path],
    database_url: str | None,
    backup_dir: Path | None = None,
) -> dict[str, int]:
    resolved_sources = [source.resolve() for source in sources]
    missing = [source for source in resolved_sources if not source.is_file()]
    if missing:
        raise FileNotFoundError("SQLite source not found: " + ", ".join(map(str, missing)))

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    for source in resolved_sources:
        backup = _backup_database(source, backup_dir, timestamp)
        print(f"[migrate] Backup created: {backup}")

    with db_connection(database_url) as conn:
        init_db(conn)
        tables = _target_tables(conn)
        _ensure_target_empty(conn, tables)
        totals: dict[str, int] = {}
        seen_targets: set[str] = set()
        for source in resolved_sources:
            mapped_targets = _mapped_source_tables(source)
            overlap = seen_targets.intersection(mapped_targets)
            if overlap:
                raise ValueError(
                    "Multiple SQLite sources contain the same target tables: "
                    + ", ".join(sorted(overlap))
                )
            seen_targets.update(mapped_targets)
            for table, count in _import_source(source, conn, tables).items():
                totals[table] = totals.get(table, 0) + count
        _reset_identity_sequences(conn)

        for table, expected in sorted(totals.items()):
            actual = conn.execute(
                sql.SQL("SELECT COUNT(*) FROM {}").format(sql.Identifier(table))
            ).fetchone()[0]
            if actual != expected:
                raise RuntimeError(
                    f"Post-import count mismatch for {table}: "
                    f"expected {expected}, found {actual}"
                )
    return totals


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Back up SQLite files and import their data into PostgreSQL."
    )
    parser.add_argument(
        "--source",
        action="append",
        type=Path,
        required=True,
        metavar="SQLITE_FILE",
        help="SQLite database to import; repeat for dutching.db and poisson_fits.db",
    )
    parser.add_argument(
        "--database-url",
        help="PostgreSQL connection URL (default: DATABASE_URL)",
    )
    parser.add_argument(
        "--backup-dir",
        type=Path,
        help="Directory for automatic SQLite backups (default: next to each source)",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    migrate(args.source, args.database_url, args.backup_dir)
    print("[migrate] Import and row-count verification complete.")


if __name__ == "__main__":
    main()
