"""Verify that the configured PostgreSQL database accepts a simple query."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from db import db_connection

with db_connection() as conn:
    conn.execute("SELECT 1")
