"""Database connection and schema setup."""

import os
from pathlib import Path

import psycopg
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_FILE = PROJECT_ROOT / "sql" / "001_schema.sql"


def get_connection() -> psycopg.Connection:
    load_dotenv()
    return psycopg.connect(
        host=os.environ.get("POSTGRES_HOST", "localhost"),
        port=int(os.environ.get("POSTGRES_PORT", "5432")),
        user=os.environ["POSTGRES_USER"],
        password=os.environ["POSTGRES_PASSWORD"],
        dbname=os.environ["POSTGRES_DB"],
    )


def init_schema() -> None:
    """Create tables if they don't exist. Safe to run repeatedly."""
    with get_connection() as conn:
        conn.execute(SCHEMA_FILE.read_text())


if __name__ == "__main__":
    init_schema()
    print("Schema ready.")