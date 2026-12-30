"""PostgreSQL connection helpers shared by the application."""
from __future__ import annotations

import os
from contextlib import contextmanager
from typing import Generator, Iterator, overload

import psycopg
from psycopg import Cursor


class DatabaseRow:
    """Row supporting both named lookup and the positional access used by scripts."""

    __slots__ = ("_columns", "_values", "_indexes")

    def __init__(self, columns: tuple[str, ...], values: tuple[object, ...]) -> None:
        self._columns = columns
        self._values = values
        self._indexes = dict(zip(columns, range(len(columns))))

    @overload
    def __getitem__(self, key: str) -> object: ...

    @overload
    def __getitem__(self, key: int) -> object: ...

    def __getitem__(self, key: str | int) -> object:
        if isinstance(key, int):
            return self._values[key]
        return self._values[self._indexes[key]]

    def __iter__(self) -> Iterator[object]:
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)

    def keys(self) -> tuple[str, ...]:
        return self._columns

    def get(self, key: str, default: object = None) -> object:
        index = self._indexes.get(key)
        return default if index is None else self._values[index]


def _row_factory(cursor: Cursor[DatabaseRow]):
    if cursor.description is None:
        return tuple
    columns = tuple(column.name for column in cursor.description)
    return lambda values: DatabaseRow(columns, values)


class QmarkCursor(Cursor[DatabaseRow]):
    """Allow existing parameterized SQL to move to psycopg's %s markers."""

    def execute(self, query, params=None, *, prepare=None):
        if isinstance(query, str) and "?" in query:
            query = query.replace("%", "%%").replace("?", "%s")
        return super().execute(query, params, prepare=prepare)


def resolve_database_url(database_url: str | None = None) -> str:
    url = database_url or os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError(
            "DATABASE_URL is required. Set it to a PostgreSQL connection URL."
        )
    if not url.startswith(("postgresql://", "postgres://")):
        raise ValueError(
            "Database paths are no longer supported; DATABASE_URL must use PostgreSQL."
        )
    return url


@contextmanager
def db_connection(database_url: str | None = None) -> Generator[psycopg.Connection, None, None]:
    """Open a PostgreSQL connection; commit on success and roll back on error."""
    with psycopg.connect(
        resolve_database_url(database_url),
        row_factory=_row_factory,
        cursor_factory=QmarkCursor,
    ) as conn:
        yield conn


def execute_script(conn: psycopg.Connection, script: str) -> None:
    """Execute a simple SQL script containing DDL statements separated by semicolons."""
    import re

    without_comments = re.sub(r"--.*?$", "", script, flags=re.MULTILINE)
    for statement in without_comments.split(";"):
        if statement.strip():
            conn.execute(statement)
