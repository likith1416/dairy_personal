"""SQLite persistence helpers for the personal diary."""

import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path


PROJECT_DIR = Path(__file__).resolve().parent
DATABASE_PATH = Path(
    os.environ.get("DATABASE_PATH", str(PROJECT_DIR / "personal_diary.db"))
).expanduser()


@contextmanager
def get_connection():
    """Yield a configured SQLite connection and always close it."""
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DATABASE_PATH, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 10000")
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def init_db():
    """Create tables and add the user ownership column without dropping data."""
    with get_connection() as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                full_name TEXT NOT NULL,
                email TEXT NOT NULL COLLATE NOCASE UNIQUE,
                password_hash TEXT NOT NULL,
                created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS diary_entries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                date DATE NOT NULL,
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                user_id INTEGER REFERENCES users(id) ON DELETE CASCADE
            )
            """
        )
        columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(diary_entries)")
        }
        if "user_id" not in columns:
            connection.execute(
                "ALTER TABLE diary_entries ADD COLUMN user_id "
                "INTEGER REFERENCES users(id) ON DELETE CASCADE"
            )
        users = connection.execute(
            "SELECT id FROM users ORDER BY id LIMIT 2"
        ).fetchall()
        if len(users) == 1:
            connection.execute(
                "UPDATE diary_entries SET user_id = ? WHERE user_id IS NULL",
                (users[0]["id"],),
            )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_diary_entries_user_date "
            "ON diary_entries(user_id, date, created_at)"
        )


def seed_demo_entries():
    """Insert demonstration entries once; the first user will claim these rows."""
    samples = [
        (
            "My First Day",
            "Today I started using my personal digital diary to record my thoughts and daily experiences.",
        ),
        (
            "Learning Something New",
            "Today I learned new concepts about cloud computing, Flask, and database management.",
        ),
        (
            "My Future Goals",
            "I want to improve my technical skills, develop innovative projects, and achieve my career goals.",
        ),
    ]
    with get_connection() as connection:
        count = connection.execute(
            "SELECT COUNT(*) FROM diary_entries"
        ).fetchone()[0]
        if count:
            return False
        connection.executemany(
            "INSERT INTO diary_entries (date, title, description) VALUES "
            "(date('now'), ?, ?)",
            samples,
        )
    return True
