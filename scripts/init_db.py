"""Ensure the SQLite database file and schema exist (used by Docker startup)."""
from __future__ import annotations

import sys
from pathlib import Path

# Allow importing project-level modules when called as a script
sys.path.insert(0, str(Path(__file__).parent.parent))

from db import db_connection, init_db

path = sys.argv[1] if len(sys.argv) > 1 else "dutching.db"
with db_connection(path) as conn:
    init_db(conn)
print(f"[init_db] Database ready at {path}")
