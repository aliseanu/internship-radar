"""Thin helpers around psycopg connections."""

from collections.abc import Iterator
from contextlib import contextmanager

import psycopg
from psycopg.rows import DictRow, dict_row

from radar.settings import get_settings


@contextmanager
def connect(url: str | None = None) -> Iterator[psycopg.Connection[DictRow]]:
    """Open a connection that returns rows as dicts.

    The caller controls transactions with ``conn.transaction()``; leaving the context closes the
    connection (and commits a still-open implicit transaction).
    """
    with psycopg.connect(url or get_settings().database_url, row_factory=dict_row) as conn:
        yield conn
