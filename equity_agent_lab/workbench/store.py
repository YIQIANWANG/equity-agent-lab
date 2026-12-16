"""Local JSON records with atomic compare-and-swap across service workers."""
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path


class Conflict(ValueError):
    pass


def now():
    return datetime.now(timezone.utc).isoformat()


class Store:
    def __init__(self, root):
        self.root = Path(root)
        directory = self.root / "data"
        directory.mkdir(mode=0o700, exist_ok=True)
        self.path = directory / "lab.sqlite3"
        if directory.is_symlink() or self.path.is_symlink():
            raise ValueError("不允许链接数据库")
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS records(
                kind TEXT, id TEXT, rev INTEGER, updated TEXT, body TEXT,
                PRIMARY KEY(kind,id))""")

    def find(self, kind, key):
        with closing(sqlite3.connect(self.path)) as conn:
            row = conn.execute("SELECT body FROM records WHERE kind=? AND id=?", (kind, key)).fetchone()
            return json.loads(row[0]) if row else None

    def get(self, kind, key):
        record = self.find(kind, key)
        if record is None:
            raise ValueError("找不到记录")
        return record

    def all(self, kind, *, limit=-1):
        with closing(sqlite3.connect(self.path)) as conn:
            rows = conn.execute("SELECT body FROM records WHERE kind=? ORDER BY updated DESC,id LIMIT ?",
                                (kind, limit))
            return [json.loads(row[0]) for row in rows]

    def snapshot(self, *kinds, skipped=None):
        """Read one SQLite snapshot. Only an explicit partial reader may skip damaged rows."""
        snapshot = {kind: [] for kind in kinds}
        placeholders = ",".join("?" for _ in kinds)
        with closing(sqlite3.connect(self.path)) as conn:
            rows = conn.execute(f"SELECT kind,id,rev,updated,body FROM records WHERE kind IN ({placeholders})",
                                kinds)
            for kind, key, rev, stamp, payload in rows:
                try:
                    row = json.loads(payload)
                    if not isinstance(row, dict) or (row.get("id"), row.get("rev"), row.get("updated")) != (key, rev, stamp):
                        raise ValueError("记录编号、版本或时间不一致")
                except (ValueError, TypeError, RecursionError):
                    if skipped is None:
                        raise
                    skipped.add((kind, key))
                    continue
                snapshot[kind].append(row)
        return snapshot

    def put(self, kind, key, body, rev=0):
        """A body factory may validate related records under the same write lock."""
        with closing(sqlite3.connect(self.path)) as conn, conn:
            if callable(body):
                conn.execute("BEGIN IMMEDIATE")
            stamp = now()
            values = body(stamp) if callable(body) else body
            record = dict(values, id=key, rev=rev + 1, updated=stamp)
            payload = json.dumps(record, ensure_ascii=False, allow_nan=False)
            if rev:
                result = conn.execute("""UPDATE records SET rev=rev+1,updated=?,body=?
                    WHERE kind=? AND id=? AND rev=?""", (record["updated"], payload, kind, key, rev))
            else:
                result = conn.execute("INSERT OR IGNORE INTO records VALUES(?,?,1,?,?)",
                                      (kind, key, record["updated"], payload))
            if result.rowcount != 1:
                raise Conflict("记录已存在或已更新，请刷新后重试")
        return record
