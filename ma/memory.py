"""SQLite memory: facts, notes, todos, reminders, conversation log."""
from __future__ import annotations

import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS facts(
  id INTEGER PRIMARY KEY, key TEXT UNIQUE, value TEXT, created REAL);
CREATE TABLE IF NOT EXISTS notes(
  id INTEGER PRIMARY KEY, text TEXT, created REAL);
CREATE TABLE IF NOT EXISTS todos(
  id INTEGER PRIMARY KEY, text TEXT, done INTEGER DEFAULT 0, created REAL);
CREATE TABLE IF NOT EXISTS reminders(
  id INTEGER PRIMARY KEY, text TEXT, due REAL, fired INTEGER DEFAULT 0, created REAL);
CREATE TABLE IF NOT EXISTS conversation(
  id INTEGER PRIMARY KEY, role TEXT, text TEXT, created REAL);
"""


@dataclass
class Reminder:
    id: int
    text: str
    due: float


class Memory:
    """Thread-safe SQLite store. One connection, one lock — simple and smooth."""

    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # -- facts ---------------------------------------------------------
    def remember(self, key: str, value: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO facts(key,value,created) VALUES(?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key.lower().strip(), value.strip(), time.time()))
            self._conn.commit()

    def recall(self, key: str) -> str | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM facts WHERE key=?", (key.lower().strip(),)).fetchone()
        return row["value"] if row else None

    def all_facts(self) -> list[tuple[str, str]]:
        with self._lock:
            rows = self._conn.execute("SELECT key,value FROM facts ORDER BY id").fetchall()
        return [(r["key"], r["value"]) for r in rows]

    def forget(self, key: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM facts WHERE key=?", (key.lower().strip(),))
            self._conn.commit()
            return cur.rowcount > 0

    def search_facts(self, query: str) -> list[tuple[str, str]]:
        q = f"%{query.lower()}%"
        with self._lock:
            rows = self._conn.execute(
                "SELECT key,value FROM facts WHERE lower(key) LIKE ? OR lower(value) LIKE ?",
                (q, q)).fetchall()
        return [(r["key"], r["value"]) for r in rows]

    # -- notes / todos ---------------------------------------------------
    def add_note(self, text: str) -> int:
        with self._lock:
            cur = self._conn.execute("INSERT INTO notes(text,created) VALUES(?,?)",
                                     (text, time.time()))
            self._conn.commit()
            return int(cur.lastrowid)

    def notes(self, limit: int = 20) -> list[str]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT text FROM notes ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [r["text"] for r in rows]

    def add_todo(self, text: str) -> int:
        with self._lock:
            cur = self._conn.execute("INSERT INTO todos(text,created) VALUES(?,?)",
                                     (text, time.time()))
            self._conn.commit()
            return int(cur.lastrowid)

    def todos(self, include_done: bool = False) -> list[tuple[int, str, bool]]:
        sql = "SELECT id,text,done FROM todos"
        if not include_done:
            sql += " WHERE done=0"
        sql += " ORDER BY id"
        with self._lock:
            rows = self._conn.execute(sql).fetchall()
        return [(r["id"], r["text"], bool(r["done"])) for r in rows]

    def complete_todo(self, todo_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("UPDATE todos SET done=1 WHERE id=? AND done=0",
                                     (todo_id,))
            self._conn.commit()
            return cur.rowcount > 0

    # -- reminders -------------------------------------------------------
    def add_reminder(self, text: str, due: float) -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO reminders(text,due,created) VALUES(?,?,?)",
                (text, due, time.time()))
            self._conn.commit()
            return int(cur.lastrowid)

    def pending_reminders(self) -> list[Reminder]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id,text,due FROM reminders WHERE fired=0 ORDER BY due").fetchall()
        return [Reminder(r["id"], r["text"], r["due"]) for r in rows]

    def due_reminders(self, now: float | None = None) -> list[Reminder]:
        now = time.time() if now is None else now
        with self._lock:
            rows = self._conn.execute(
                "SELECT id,text,due FROM reminders WHERE fired=0 AND due<=? ORDER BY due",
                (now,)).fetchall()
            if rows:
                self._conn.execute(
                    "UPDATE reminders SET fired=1 WHERE fired=0 AND due<=?", (now,))
                self._conn.commit()
        return [Reminder(r["id"], r["text"], r["due"]) for r in rows]

    def clear_all(self) -> None:
        with self._lock:
            for table in ("facts", "notes", "todos", "reminders"):
                self._conn.execute(f"DELETE FROM {table}")
            self._conn.commit()

    # -- conversation ------------------------------------------------------
    def log(self, role: str, text: str) -> None:
        with self._lock:
            self._conn.execute("INSERT INTO conversation(role,text,created) VALUES(?,?,?)",
                               (role, text, time.time()))
            self._conn.commit()

    def recent(self, limit: int = 12) -> list[tuple[str, str]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT role,text FROM conversation ORDER BY id DESC LIMIT ?",
                (limit,)).fetchall()
        return [(r["role"], r["text"]) for r in reversed(rows)]
