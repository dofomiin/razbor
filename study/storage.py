import json
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

class Repository:
    def __init__(self, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.path = str(path)
        self.guard = threading.Lock()
        self.locks = {}
        with self.connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS sessions (identity TEXT PRIMARY KEY, payload TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS updates (id INTEGER PRIMARY KEY, payload TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        # No in-flight job survives process termination. Restore stable state on restart.
        with self.connect() as db:
            for identity, payload in db.execute("SELECT identity,payload FROM sessions").fetchall():
                state = json.loads(payload)
                if state.get("status") == "PROCESSING":
                    state["status"] = state.pop("previous_status", "WAITING_MATERIAL")
                    db.execute("UPDATE sessions SET payload=? WHERE identity=?", (json.dumps(state, ensure_ascii=False), identity))

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=30)
        try:
            with db:
                yield db
        finally:
            db.close()

    def lock(self, identity):
        with self.guard:
            return self.locks.setdefault(identity, threading.RLock())

    def get(self, identity):
        with self.connect() as db:
            row = db.execute("SELECT payload FROM sessions WHERE identity=?", (identity,)).fetchone()
        return json.loads(row[0]) if row else None

    def put(self, identity, state):
        with self.connect() as db:
            db.execute("INSERT INTO sessions VALUES (?,?) ON CONFLICT(identity) DO UPDATE SET payload=excluded.payload", (identity, json.dumps(state, ensure_ascii=False)))

    def get_update(self, uid):
        with self.connect() as db:
            row = db.execute("SELECT payload FROM updates WHERE id=?", (uid,)).fetchone()
        return json.loads(row[0]) if row else None

    def put_update(self, uid, payload):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO updates VALUES (?,?)", (uid, json.dumps(payload, ensure_ascii=False)))
            db.execute("DELETE FROM updates WHERE id < ?", (uid - 10000,))

    def meta(self, key, value=None):
        with self.connect() as db:
            if value is not None:
                db.execute("INSERT OR REPLACE INTO metadata VALUES (?,?)", (key, str(value)))
                return value
            row = db.execute("SELECT value FROM metadata WHERE key=?", (key,)).fetchone()
            return row[0] if row else None
