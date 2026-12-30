"""Local JSON records with atomic compare-and-swap across service workers."""
import json
import sqlite3
import stat
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from itertools import islice
from pathlib import Path

_SAMPLE_ARCHIVES = {name: "legacy-sample:" + name for name in ("paper", "retrospectives", "pool_links")}


class Conflict(ValueError):
    pass


def now():
    return datetime.now(timezone.utc).isoformat()


def _visible(kind, row):
    """Keep legacy test rows on disk without showing or reusing them in the workbench."""
    if kind in _SAMPLE_ARCHIVES.values():
        return False
    if not isinstance(row, dict):
        return True
    if kind == "paper":
        return row.get("source") != "synthetic"
    if kind == "lab":
        preview = row.get("preview")
        config = preview.get("config") if isinstance(preview, dict) else None
        return not isinstance(config, dict) or config.get("source") != "sample"
    if kind == "pool_links":
        return not row.get("synthetic")
    if kind == "retrospectives":
        performance = row.get("performance")
        return not isinstance(performance, dict) or not performance.get("synthetic")
    return True


def _sample_collision(conn, kind, key, new):
    """Only these identities can genuinely recur after retiring the sample feeds."""
    if kind not in _SAMPLE_ARCHIVES or not _visible(kind, new):
        return False
    row = conn.execute("SELECT body FROM records WHERE kind=? AND id=?", (kind, key)).fetchone()
    if not row:
        return False
    old = json.loads(row[0])
    if _visible(kind, old):
        return False
    if kind == "paper":
        return (new.get("source") is None and new.get("as_of") is None
                and all(new.get(k) and old.get(k, new[k]) == new[k] for k in ("symbol", "strategy_id")))
    if kind == "retrospectives":
        return (old["performance"]["synthetic"] is True and "thesis_id" in new
                and old.get("thesis_id", new["thesis_id"]) == new["thesis_id"])
    return (old.get("synthetic") is True and new.get("synthetic") is False
            and old.get("kind") == new.get("kind") == "paper"
            and all(new.get(k) and old.get(k) == new[k] for k in ("entry_id", "target_id")))


def _database(root):
    path = root / "data/lab.sqlite3"
    if path.parent.is_symlink():
        raise ValueError("不允许链接数据库")
    # SQLite can open these files implicitly, including for recovery and read-only access.
    for suffix in ("", "-journal", "-wal", "-shm"):
        try:
            info = path.with_name(path.name + suffix).lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("数据库及其辅助文件须为普通文件，不允许软链接或硬链接")
    return path


class Store:
    def __init__(self, root):
        self.root = Path(root)
        self.path = _database(self.root)
        self.path.parent.mkdir(mode=0o700, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS records(
                kind TEXT, id TEXT, rev INTEGER, updated TEXT, body TEXT,
                PRIMARY KEY(kind,id))""")

    _tx = None

    @classmethod
    @contextmanager
    def read_only(cls, root):
        """One consistent snapshot, without creating a directory, database or schema."""
        path = _database(Path(root))
        if not path.exists():
            yield None
            return
        with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True)) as conn, conn:
            conn.execute("BEGIN")
            view = object.__new__(cls)
            view.root, view.path, view._tx = Path(root), path, conn
            yield view

    @contextmanager
    def connection(self):
        if self._tx is not None:
            yield self._tx
        else:
            with closing(sqlite3.connect(_database(self.root))) as conn, conn:
                yield conn

    @contextmanager
    def atomic(self, *, dry_run=False):
        """A separate view avoids sharing the transaction across concurrent requests."""
        if self._tx is not None:
            raise Conflict("事务已开启")
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            view = object.__new__(Store)
            view.root, view.path, view._tx = self.root, self.path, conn
            yield view
            if dry_run:
                conn.rollback()

    def sessions(self):
        # One indexed range probe per session in a single SQLite snapshot. An empty
        # in-memory stream after a restart is not evidence of an unused session.
        with self.connection() as conn:
            rows = conn.execute("""
                SELECT s.body, EXISTS(
                    SELECT 1 FROM records t WHERE t.kind='turns'
                    AND t.id>=s.id||'/' AND t.id<s.id||'0'
                ) FROM records s WHERE s.kind='sessions' ORDER BY s.updated DESC, s.id
            """)
            return [(json.loads(body), bool(sent)) for body, sent in rows]

    def session_turns(self, key):
        with self.connection() as conn:
            return [json.loads(row[0]) for row in conn.execute(
                "SELECT body FROM records WHERE kind='turns' AND id>=? AND id<? ORDER BY updated DESC",
                (key+"/", key+"0"))]

    def replaced_sample(self, kind, key):
        with self.connection() as conn:
            return conn.execute("SELECT 1 FROM records WHERE kind=? AND id=?",
                                (_SAMPLE_ARCHIVES[kind], key)).fetchone() is not None

    def find(self, kind, key):
        with self.connection() as conn:
            row = conn.execute("SELECT body FROM records WHERE kind=? AND id=?", (kind, key)).fetchone()
            if not row:
                return None
            result = json.loads(row[0])
            return result if _visible(kind, result) else None

    def get(self, kind, key):
        record = self.find(kind, key)
        if record is None:
            raise ValueError("找不到记录")
        return record

    def latest_turn(self, session_id):
        # The slash terminating the session prefix sorts immediately before 0.
        with self.connection() as conn:
            row = conn.execute("SELECT body FROM records WHERE kind='turns' AND id>=? AND id<? "
                               "ORDER BY updated DESC,id LIMIT 1", (session_id+"/", session_id+"0")).fetchone()
            return json.loads(row[0]) if row else None

    def all(self, kind, *, limit=-1):
        with self.connection() as conn:
            rows = conn.execute("SELECT body FROM records WHERE kind=? ORDER BY updated DESC,id", (kind,))
            parsed = (json.loads(row[0]) for row in rows)
            visible = (row for row in parsed if _visible(kind, row))
            return list(islice(visible, limit if limit >= 0 else None))

    def snapshot(self, *kinds, skipped=None):
        """Read one SQLite snapshot. Only an explicit partial reader may skip damaged rows."""
        snapshot = {kind: [] for kind in kinds}
        placeholders = ",".join("?" for _ in kinds)
        with self.connection() as conn:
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
                if _visible(kind, row):
                    snapshot[kind].append(row)
        return snapshot

    def erase(self, kind, key, rev):
        """Only erase an expected revision inside a transaction with its reference checks."""
        if self._tx is None:
            raise Conflict("缺少删除事务")
        # Also clear released overflow pages in the local database for large documents.
        self._tx.execute("PRAGMA secure_delete=ON")
        result = self._tx.execute("DELETE FROM records WHERE kind=? AND id=? AND rev=?",
                                  (kind, key, rev))
        if result.rowcount != 1:
            raise Conflict("记录已变化，请刷新后重试")

    def put(self, kind, key, body, rev=0):
        """A body factory may validate related records under the same write lock."""
        with self.connection() as conn:
            if callable(body) and self._tx is None:
                conn.execute("BEGIN IMMEDIATE")
            stamp = now()
            values = body(stamp) if callable(body) else body
            record = dict(values, id=key, rev=rev + 1, updated=stamp)
            payload = json.dumps(record, ensure_ascii=False, allow_nan=False)
            if rev:
                result = conn.execute("""UPDATE records SET rev=rev+1,updated=?,body=?
                    WHERE kind=? AND id=? AND rev=?""", (record["updated"], payload, kind, key, rev))
            else:
                insert = "INSERT OR IGNORE INTO records VALUES(?,?,1,?,?)"
                args = (kind, key, stamp, payload)
                result = conn.execute(insert, args)
                if not result.rowcount and _sample_collision(conn, kind, key, record):
                    # The attempted insert already holds the write lock. Preserve the exact
                    # old payload, revision and timestamp even if the caller catches a conflict.
                    conn.execute("SAVEPOINT retire_sample")
                    try:
                        moved = conn.execute("UPDATE OR IGNORE records SET kind=? WHERE kind=? AND id=?",
                                             (_SAMPLE_ARCHIVES[kind], kind, key))
                        if not moved.rowcount or not conn.execute(insert, args).rowcount:
                            raise Conflict("旧样本无法保留，已取消新建记录")
                    except BaseException:
                        conn.execute("ROLLBACK TO retire_sample")
                        raise
                    finally:
                        conn.execute("RELEASE retire_sample")
                    return record
            if result.rowcount != 1:
                raise Conflict("记录已存在或已更新，请刷新后重试")
        return record
