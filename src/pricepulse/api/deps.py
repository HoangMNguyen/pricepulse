from __future__ import annotations

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends
from sqlalchemy import Connection

from pricepulse.config import get_settings  # noqa: F401 - routes read it as deps.get_settings
from pricepulse.db.engine import get_engine


def get_conn() -> Iterator[Connection]:
    """Read-only connection: Postgres enforces `SET TRANSACTION READ ONLY`."""
    with get_engine().connect().execution_options(postgresql_readonly=True) as conn:
        yield conn


ReadConn = Annotated[Connection, Depends(get_conn)]
