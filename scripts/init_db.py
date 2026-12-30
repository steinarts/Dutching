"""Ensure the PostgreSQL schema exists (used by container startup)."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Allow importing project-level modules when called as a script
sys.path.insert(0, str(Path(__file__).parent.parent))

from db import db_connection, init_db

parser = argparse.ArgumentParser(description="Initialize the PostgreSQL schema")
parser.add_argument("--database-url", default=None, help="PostgreSQL URL (default: DATABASE_URL)")
args = parser.parse_args()

with db_connection(args.database_url) as conn:
    init_db(conn)
print(f"[init_db] PostgreSQL schema ready at {args.database_url or 'DATABASE_URL'}")
