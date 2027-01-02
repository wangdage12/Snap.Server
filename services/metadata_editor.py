import hashlib
import json
import re
import sqlite3
import zlib
from contextlib import contextmanager
from datetime import datetime, timezone
from itertools import combinations
from time import time
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

from services.json_merge import encode, merge, parse, same
from services.workspace_common import Conflict, checked_path

SCHEMA = """
CREATE TABLE IF NOT EXISTS state (
    id INTEGER PRIMARY KEY CHECK(id=1), source TEXT, revision INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS blobs (hash TEXT PRIMARY KEY, content BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS files (path TEXT PRIMARY KEY, hash TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS changes (
    id INTEGER PRIMARY KEY, path TEXT NOT NULL, author_id TEXT NOT NULL, author TEXT NOT NULL,
    created TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
    original TEXT, submitted TEXT, base TEXT, proposal TEXT, conflicts TEXT NOT NULL DEFAULT '[]',
    reviewer TEXT, reviewed TEXT, comment TEXT, final TEXT,
    description TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS pending_files ON changes(status, path);
CREATE TABLE IF NOT EXISTS overlaps (
    first_id INTEGER NOT NULL, second_id INTEGER NOT NULL, fields TEXT NOT NULL,
    PRIMARY KEY(first_id, second_id)
);
"""
MAX_JSON = 64 * 1024 * 1024
EXPORT_SECONDS = 24 * 60 * 60
EXPORT_TOKEN = re.compile(r"\d{10}-[0-9a-f]{32}")


def now():
    return datetime.now(timezone.utc).isoformat()


def metadata_path(path):
    checked_path(path, "Genshin/")
    if not path.lower().endswith(".json"):
        raise ValueError("请选择 Genshin 下的 JSON 文件")
    return path


def store(db, raw):
    digest = hashlib.sha256(raw).hexdigest()
    if not db.execute("SELECT 1 FROM blobs WHERE hash=?", (digest,)).fetchone():
        db.execute("INSERT INTO blobs VALUES (?, ?)", (digest, zlib.compress(raw, 1)))
    return digest


def save_text(db, text):
    if text is None:
        return None
    if not isinstance(text, str) or len(text.encode()) > MAX_JSON:
        raise ValueError("请提供不超过 64 MiB 的 JSON 文本")
    parsed = parse(text)
    encode(parsed).encode()  # Reject unpaired surrogates.
    return store(db, text.encode())


def read_text(db, digest):
    if digest is None:
        return None
    row = db.execute("SELECT content FROM blobs WHERE hash=?", (digest,)).fetchone()
    return zlib.decompress(row[0]).decode("utf-8-sig")


def file_hash(db, path):
    row = db.execute("SELECT hash FROM files WHERE path=?", (path,)).fetchone()
    return row[0] if row else None


def check_new_path(db, path):
    # An entry must also be extractable by the Windows client.
    target = path.casefold()
    for (existing,) in db.execute("SELECT path FROM files"):
        name = existing.casefold()
        if name == target or name.startswith(target + "/") or target.startswith(name + "/"):
            raise Conflict("文件与已有路径重名或目录冲突")


def require_base(body, current):
    if body.get("base", False) != current:
        raise Conflict("基准已变化，请刷新并重新对比后再提交")


def update_overlaps(db, path, added=None):
    # Only recalculate pairs affected by a submission or a change of baseline.
    rows = db.execute("SELECT id,author_id,base,proposal FROM changes WHERE path=? AND status='pending'",
                      (path,)).fetchall()
    if added is None:
        db.execute("DELETE FROM overlaps WHERE first_id IN (SELECT id FROM changes WHERE path=?)", (path,))
    if len(rows) < 2:
        return
    base = parse(read_text(db, rows[0]["base"]))
    values = {}
    for first, second in combinations(rows, 2):
        if added is not None and added not in (first["id"], second["id"]):
            continue
        if first["author_id"] == second["author_id"]:
            continue
        for row in (first, second):
            if row["id"] not in values:
                values[row["id"]] = parse(read_text(db, row["proposal"]))
        conflicts = []
        merge(base, values[first["id"]], values[second["id"]], conflicts)
        if conflicts:
            db.execute("INSERT INTO overlaps VALUES(?,?,?)",
                       (first["id"], second["id"], json.dumps(conflicts)))


def rebase(db, path, current):
    rows = db.execute("SELECT * FROM changes WHERE status='pending' AND path=?", (path,)).fetchall()
    if not rows:
        return
    latest = parse(read_text(db, current))
    for change in rows:
        conflicts = []
        value = merge(parse(read_text(db, change["original"])),
                      parse(read_text(db, change["submitted"])), latest, conflicts)
        text = encode(value)
        proposal = store(db, text.encode()) if text is not None else None
        db.execute("UPDATE changes SET base=?, proposal=?, conflicts=? WHERE id=?",
                   (current, proposal, json.dumps(conflicts), change["id"]))
    update_overlaps(db, path)


class MetadataEditor:
    """Independent, transactional snapshots. Only read published archives, never write them."""
    def __init__(self, metadata):
        self.metadata = metadata
        self.root = metadata.data_dir / "editor"
        self.root.mkdir(parents=True, exist_ok=True)
        self.exports = self.root / "exports"
        self.exports.mkdir(exist_ok=True)

    def latest(self):
        publication, _ = self.metadata.latest()
        return publication["sha256"] if publication else None

    @contextmanager
    def transaction(self, write=False):
        db = sqlite3.connect(self.root / "editor.sqlite", timeout=30)
        db.row_factory = sqlite3.Row
        try:
            db.executescript(SCHEMA)
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            if db.execute("PRAGMA user_version").fetchone()[0] < 2:
                # Recheck after acquiring the write lock in case another worker migrated first.
                db.rollback()
                db.execute("BEGIN IMMEDIATE")
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if version < 1:
                    if db.execute("INSERT OR IGNORE INTO state VALUES(1,NULL,0)").rowcount:
                        source = self.latest()
                        if source:
                            self._import(db, source)
                    else:
                        self._rebase_pending(db)
                if version < 2:
                    if not any(row["name"] == "description" for row in db.execute("PRAGMA table_info(changes)")):
                        db.execute("ALTER TABLE changes ADD COLUMN description TEXT NOT NULL DEFAULT ''")
                    db.execute("PRAGMA user_version=2")
            yield db
            db.commit()
        finally:
            db.close()

    def _import(self, db, source):
        db.execute("DELETE FROM files")
        with ZipFile(self.metadata.archive_path(source)) as archive:
            for entry in archive.infolist():
                if entry.is_dir():
                    continue
                path = checked_path(entry.filename, "Genshin/")
                digest = store(db, archive.read(entry))
                db.execute("INSERT INTO files VALUES(?,?)", (path, digest))
        if not db.execute("SELECT 1 FROM files").fetchone():
            raise ValueError("元数据包为空")
        self._rebase_pending(db)
        db.execute("UPDATE state SET source=?, revision=revision+1", (source,))

    @staticmethod
    def _rebase_pending(db):
        for row in db.execute("SELECT DISTINCT path FROM changes WHERE status='pending'").fetchall():
            rebase(db, row["path"], file_hash(db, row["path"]))

    def overwrite(self, body):
        with self.transaction(True) as db:
            state = db.execute("SELECT * FROM state").fetchone()
            source = self.latest()
            if not source or source == state["source"]:
                raise Conflict("暂无新的同步版本")
            if source != body.get("source") or body.get("revision") != state["revision"]:
                raise Conflict("同步版本或编辑区已变化，请刷新后确认")
            self._import(db, source)

    def index(self):
        with self.transaction() as db:
            state = dict(db.execute("SELECT source,revision FROM state").fetchone())
            files = [row[0] for row in db.execute("SELECT path FROM files WHERE lower(path) LIKE '%.json' ORDER BY path")]
            changes = {}
            for row in db.execute("SELECT * FROM changes ORDER BY id DESC"):
                change = dict(row)
                change["conflicts"] = json.loads(row["conflicts"])
                change["peers"] = {}
                changes[row["id"]] = change
            for a, b, fields in db.execute("SELECT * FROM overlaps"):
                changes[a]["peers"][b] = changes[b]["peers"][a] = json.loads(fields)
            return dict(**state, latest=self.latest(), files=files, changes=list(changes.values()))

    def document(self, path):
        with self.transaction() as db:
            digest = file_hash(db, metadata_path(path))
            return dict(base=digest, text=read_text(db, digest))

    def detail(self, change_id, peer_id=None):
        with self.transaction() as db:
            row = db.execute("SELECT * FROM changes WHERE id=?", (change_id,)).fetchone()
            if not row:
                raise ValueError("变更不存在")
            result = dict(row)
            result["conflicts"] = json.loads(row["conflicts"])
            result["texts"] = {key: read_text(db, row[key])
                               for key in ("original", "submitted", "base", "proposal", "final")}
            if peer_id is not None:
                peer = db.execute("SELECT * FROM changes WHERE id=? AND path=? AND status='pending'",
                                  (peer_id, row["path"])).fetchone()
                if not peer or row["status"] != "pending":
                    raise Conflict("待审变更已变化")
                result["texts"]["peer"] = read_text(db, peer["proposal"])
                result["peerDescription"] = peer["description"]
            return result

    def submit(self, body, user_id, author):
        path = metadata_path(body.get("path"))
        if "text" not in body:
            raise ValueError("缺少文件内容")
        description = body.get("description", "")
        if not isinstance(description, str) or len(description) > 4000:
            raise ValueError("变更描述须为不超过 4000 字的文本")
        with self.transaction(True) as db:
            base = file_hash(db, path)
            require_base(body, base)
            if base is None:
                check_new_path(db, path)
            submitted = save_text(db, body["text"])
            if same(parse(read_text(db, base)), parse(body["text"])):
                raise ValueError("没有可提交的改动")
            change_id = db.execute("""INSERT INTO changes
                (path,author_id,author,created,original,submitted,base,proposal,description)
                VALUES(?,?,?,?,?,?,?,?,?)""",
                (path, user_id, author, now(), base, submitted, base, submitted, description.strip())).lastrowid
            update_overlaps(db, path, change_id)
            return change_id

    def review(self, change_id, body, reviewer):
        status = body.get("status")
        comment = body.get("comment", "")
        if status not in ("approved", "rejected") or not isinstance(comment, str) or len(comment) > 4000:
            raise ValueError("请选择审核结果，意见限 4000 字")
        with self.transaction(True) as db:
            change = db.execute("SELECT * FROM changes WHERE id=? AND status='pending'", (change_id,)).fetchone()
            if not change:
                raise Conflict("该变更已处理或不存在")
            path = change["path"]
            current = file_hash(db, path)
            require_base(body, current)
            final = current
            if status == "approved":
                if "text" not in body:
                    raise ValueError("请提供最终版本")
                if change["conflicts"] != "[]" and body.get("resolved") is not True:
                    raise Conflict("请确认已处理与基准的冲突")
                final = save_text(db, body["text"])
                if final is None:
                    db.execute("DELETE FROM files WHERE path=?", (path,))
                else:
                    if current is None:
                        check_new_path(db, path)
                    db.execute("INSERT OR REPLACE INTO files VALUES(?,?)", (path, final))
                db.execute("UPDATE state SET revision=revision+1")
            db.execute("""UPDATE changes SET status=?, reviewer=?, reviewed=?, comment=?, final=?
                          WHERE id=?""", (status, reviewer, now(), comment, final, change_id))
            db.execute("DELETE FROM overlaps WHERE first_id=? OR second_id=?", (change_id, change_id))
            if final != current:
                rebase(db, path, final)

    def cleanup(self):
        current = time()
        for path in self.exports.glob("*.zip"):
            try:
                expired = EXPORT_TOKEN.fullmatch(path.stem) and int(path.stem[:10]) <= current
                if expired or path.stat().st_mtime <= current - EXPORT_SECONDS:
                    path.unlink(missing_ok=True)
            except (FileNotFoundError, PermissionError):
                pass  # Concurrent cleanup or still streaming on Windows.

    def export(self, revision=None):
        stage = self.exports / (uuid4().hex + ".tmp")
        try:
            with self.transaction() as db, ZipFile(stage, "w", ZIP_DEFLATED, compresslevel=1) as archive:
                if revision is not None and db.execute("SELECT revision FROM state").fetchone()[0] != revision:
                    raise Conflict("编辑区已变化，请刷新后重新打包")
                # Blobs are immutable. Pin only the manifest, then release the read
                # transaction so compression does not block concurrent approvals.
                files = db.execute("SELECT path,hash FROM files ORDER BY path").fetchall()
                db.commit()
                for path, digest in files:
                    content = db.execute("SELECT content FROM blobs WHERE hash=?", (digest,)).fetchone()[0]
                    archive.writestr(path, zlib.decompress(content))
            expires = int(time()) + EXPORT_SECONDS
            token = f"{expires}-{uuid4().hex}"
            stage.replace(self.exports / f"{token}.zip")
            return dict(token=token, expires=expires)
        finally:
            stage.unlink(missing_ok=True)
