"""Conversation history in SQLite (one file in %APPDATA%/LinguaFlow).

Schema:
  sessions(id INTEGER PK, started REAL unix-ts, mode TEXT)
  lines(id INTEGER PK, session_id INT, ts REAL unix-ts, source TEXT, speaker TEXT,
        src_lang TEXT, dst_lang TEXT, original TEXT, translated TEXT, notes TEXT)
"""
from __future__ import annotations

import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path


class History:
    def __init__(self, path: Path):
        self._lock = threading.Lock()
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS sessions(id INTEGER PRIMARY KEY, started REAL, mode TEXT);
            CREATE TABLE IF NOT EXISTS lines(id INTEGER PRIMARY KEY, session_id INT, ts REAL,
                source TEXT, speaker TEXT, src_lang TEXT, dst_lang TEXT,
                original TEXT, translated TEXT, notes TEXT);
            CREATE INDEX IF NOT EXISTS ix_lines_session ON lines(session_id);
        """)
        self.session_id: int | None = None

    def start_session(self, mode: str) -> int:
        with self._lock:
            cur = self.db.execute("INSERT INTO sessions(started, mode) VALUES(?,?)", (time.time(), mode))
            self.db.commit()
            self.session_id = cur.lastrowid
            return self.session_id

    def add(self, t) -> None:
        if self.session_id is None:
            return
        with self._lock:
            self.db.execute(
                "INSERT INTO lines(session_id, ts, source, speaker, src_lang, dst_lang, original, translated, notes)"
                " VALUES(?,?,?,?,?,?,?,?,?)",
                (self.session_id, t.ts, t.source, t.speaker, t.src_lang, t.dst_lang, t.original,
                 t.translated, t.notes))
            self.db.commit()

    def sessions(self, query: str = "") -> list[tuple]:
        """[(id, started, mode, n_lines, preview)] newest first; filtered by text."""
        with self._lock:
            if query:
                q = f"%{query}%"
                rows = self.db.execute(
                    "SELECT s.id, s.started, s.mode, COUNT(l.id), MAX(l.translated) FROM sessions s "
                    "JOIN lines l ON l.session_id=s.id WHERE l.original LIKE ? OR l.translated LIKE ? "
                    "GROUP BY s.id ORDER BY s.started DESC LIMIT 300", (q, q)).fetchall()
            else:
                rows = self.db.execute(
                    "SELECT s.id, s.started, s.mode, COUNT(l.id), "
                    "(SELECT translated FROM lines WHERE session_id=s.id ORDER BY id LIMIT 1) "
                    "FROM sessions s JOIN lines l ON l.session_id=s.id "
                    "GROUP BY s.id ORDER BY s.started DESC LIMIT 300").fetchall()
        return rows

    def lines(self, session_id: int) -> list[tuple]:
        with self._lock:
            return self.db.execute(
                "SELECT ts, source, speaker, src_lang, dst_lang, original, translated, notes "
                "FROM lines WHERE session_id=? ORDER BY id", (session_id,)).fetchall()

    def delete_session(self, session_id: int):
        with self._lock:
            self.db.execute("DELETE FROM lines WHERE session_id=?", (session_id,))
            self.db.execute("DELETE FROM sessions WHERE id=?", (session_id,))
            self.db.commit()

    def export_markdown(self, session_id: int, path: str):
        rows = self.lines(session_id)
        out = [f"# LinguaFlow — сессия {session_id}\n"]
        for ts, source, speaker, sl, dl, orig, tr, notes in rows:
            who = speaker or ("Вы" if source == "mic" else "Собеседник")
            out.append(f"**{datetime.fromtimestamp(ts):%H:%M:%S} · {who}** ({sl}→{dl})  \n"
                       f"> {orig}  \n{tr}" + (f"  \n_💡 {notes}_" if notes else "") + "\n")
        Path(path).write_text("\n".join(out), "utf-8")
