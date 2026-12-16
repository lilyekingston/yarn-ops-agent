"""Database connection and schema setup."""

import os
from pathlib import Path

import psycopg
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SQL_DIR = PROJECT_ROOT / "sql"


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
    """Run every .sql file in sql/ in order (001, 002, ...). Safe to rerun."""
    with get_connection() as conn:
        for sql_file in sorted(SQL_DIR.glob("*.sql")):
            conn.execute(sql_file.read_text())
            print(f"Applied {sql_file.name}")


if __name__ == "__main__":
    init_schema()
    print("Schema ready.")