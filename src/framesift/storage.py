"""SQLite library kept outside every photo folder. Source photos are never write targets."""

from __future__ import annotations

import json
import os
import sqlite3
import sys
from collections.abc import Iterable
from contextlib import contextmanager
from pathlib import Path

from platformdirs import user_data_path

try:
    import orjson
except ImportError:  # optional accelerator; the standard parser gives the same values
    orjson = None


def _loads(text: str):
    """Parse stored JSON, about twice as fast with orjson for large libraries.

    orjson rejects NaN and Infinity, which json.dumps may write, so such rows fall
    back to the standard parser. orjson would read integers beyond 64 bits as
    floats; stored records never hold such values (EXIF fields are kept as text,
    measurements and counts are bounded).
    """
    if orjson is not None:
        try:
            return orjson.loads(text)
        except orjson.JSONDecodeError:
            pass
    return json.loads(text)


def inside(path: Path, root: Path) -> bool:
    path, root = path.resolve(), root.resolve()
    if path.is_relative_to(root):
        return True
    if sys.platform != "darwin":
        return False
    # The usual macOS volume ignores case and Unicode normalisation, and resolve() keeps
    # whatever spelling it was given. Compare the folders themselves so another spelling
    # of the photo folder cannot get past the read-only guard.
    try:
        target = root.stat()
    except OSError:
        return False
    for folder in (path, *path.parents):
        try:
            if os.path.samestat(folder.stat(), target):
                return True
        except OSError:
            continue  # not created yet; its parents still decide
    return False


def new_folder(parent: Path, name: str) -> Path:
    """The first free name in ``parent``, so every export gets a folder of its own."""
    folder, number = parent / name, 1
    while folder.exists() or folder.is_symlink():
        number += 1
        folder = parent / f"{name} ({number})"
    return folder


def data_directory() -> Path:
    override = os.environ.get("FRAMESIFT_DATA_DIR")
    return Path(override).resolve() if override else user_data_path("FrameSift", "FrameSift").resolve()


def validate_separation(root: Path, directory: Path):
    if inside(directory, root) or inside(root, directory):
        raise ValueError("所选范围包含软件数据目录，或位于数据目录内。请选择照片文件夹，以隔离原图与缓存。")


# One row per asset, joined with its rating and manual subject override.
_RECORD_COLUMNS = (
    "a.record, a.mark, a.note, a.dismissed, COALESCE(r.rating, 0), s.value, tags.value, j.value "
    "FROM assets a LEFT JOIN ratings r ON r.id = a.id "
    "LEFT JOIN settings s ON s.key = 'subject_override:' || a.id "
    "LEFT JOIN settings tags ON tags.key = 'tags:' || a.id "
    "LEFT JOIN settings j ON j.key = 'judgement:' || a.id"
)


def _row_record(row) -> dict:
    record, mark, note, dismissed, rating, override, tags, judgement = row
    value = _loads(record)
    value.update(
        mark=mark,
        note=note,
        dismissed=_loads(dismissed),
        rating=int(rating),
        tags=_loads(tags) if tags else "",
        subject_override=_loads(override) if override is not None else None,
        judgement=_loads(judgement) if judgement is not None else {},
    )
    return value


class Store:
    """Each worker opens its own connection. No source file is ever a write target.

    Writes commit immediately unless they run inside ``batch()``, which groups many
    rows into one transaction (one disk sync instead of one per photo).
    """

    def __init__(self, directory: Path | None = None, source_root: Path | None = None):
        self.directory = (directory or data_directory()).resolve()
        if source_root is not None:
            validate_separation(source_root, self.directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.thumbnails = self.directory / "thumbnails"
        self.thumbnails.mkdir(exist_ok=True)
        self.db = sqlite3.connect(self.directory / "library.sqlite3", timeout=30)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self._batch_depth = 0
        self._roots: dict[Path, str] = {}
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS assets (
                id TEXT PRIMARY KEY, root TEXT NOT NULL, fingerprint TEXT NOT NULL,
                record TEXT NOT NULL, mark TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '',
                dismissed TEXT NOT NULL DEFAULT '[]'
            );
            CREATE INDEX IF NOT EXISTS assets_root ON assets(root);
            CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS roots (path TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS ratings (id TEXT PRIMARY KEY, rating INTEGER NOT NULL
                CHECK(rating BETWEEN 0 AND 5));
            CREATE TABLE IF NOT EXISTS root_assets (root TEXT NOT NULL, id TEXT NOT NULL,
                PRIMARY KEY(root,id));
        """)
        if not self.db.execute("SELECT 1 FROM settings WHERE key='membership_schema'").fetchone():
            self.db.execute("INSERT OR IGNORE INTO root_assets(root,id) SELECT root,id FROM assets")
            self.db.execute("INSERT INTO settings VALUES ('membership_schema','1')")
        self.db.commit()

    def close(self):
        self.db.close()

    def _commit(self):
        if not self._batch_depth:
            self.db.commit()

    @contextmanager
    def batch(self):
        """Group writes into one transaction; committed even if the block is cancelled."""
        self._batch_depth += 1
        try:
            yield self
        finally:
            self._batch_depth -= 1
            if not self._batch_depth:
                self.db.commit()

    def _root(self, root: Path) -> str:
        """The folder's stored name. Remembered from the start of a scan, as every photo asks for it."""
        return self._roots.get(root) or str(root.resolve())

    def register_root(self, root: Path):
        root = root.resolve(strict=True)
        validate_separation(root, self.directory)
        self.db.execute("INSERT OR IGNORE INTO roots VALUES (?)", (str(root),))
        self._commit()

    def begin_scan(self, root: Path):
        self._roots = {root: str(root.resolve())}
        self.db.execute("DELETE FROM root_assets WHERE root=?", (self._root(root),))
        self._commit()

    def associate(self, root: Path, identity: str):
        self.db.execute(
            "INSERT OR IGNORE INTO root_assets(root,id) VALUES (?,?)", (self._root(root), identity)
        )
        self._commit()

    def assert_export_safe(self, target: Path):
        target = target.resolve()
        for (root,) in self.db.execute("SELECT path FROM roots"):
            if inside(target, Path(root)):
                raise ValueError("为保护原目录，请将清单导出到照片文件夹之外。")
        if inside(target, self.directory):
            raise ValueError("请勿覆盖软件数据库或缓存；请选择其他导出目录。")
        if target.exists():
            raise ValueError("目标文件已存在，请使用新文件名，避免覆盖任何文件。")

    def cached(self, identity: str, fingerprint: str) -> dict | None:
        row = self.db.execute(
            f"SELECT {_RECORD_COLUMNS} WHERE a.id=? AND a.fingerprint=?", (identity, fingerprint)
        ).fetchone()
        if not row:
            return None
        result = _row_record(row)
        if result.get("error") or not Path(result.get("thumbnail", "")).is_file():
            return None
        return result

    def fingerprints(self, root: Path) -> dict[str, str]:
        return dict(self.db.execute(
            "SELECT a.id, a.fingerprint FROM assets a JOIN root_assets m ON a.id=m.id WHERE m.root=?",
            (str(root.resolve()),),
        ))

    def save(self, root: Path, fingerprint: str, record: dict):
        data = {
            k: v
            for k, v in record.items()
            if k not in {"mark", "note", "dismissed", "rating", "subject_override", "tags", "judgement"}
            and not k.startswith("_")  # view-time context such as the burst intent
        }
        self.db.execute(
            """
            INSERT INTO assets(id,root,fingerprint,record) VALUES(?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET root=excluded.root,
                fingerprint=excluded.fingerprint, record=excluded.record
        """,
            (record["id"], self._root(root), fingerprint, json.dumps(data, ensure_ascii=False)),
        )
        self.db.execute(
            "INSERT OR IGNORE INTO root_assets(root,id) VALUES (?,?)", (self._root(root), record["id"])
        )
        row = self.db.execute(f"SELECT {_RECORD_COLUMNS} WHERE a.id=?", (record["id"],)).fetchone()
        stored = _row_record(row)
        for key in ("mark", "note", "dismissed", "rating", "subject_override", "tags", "judgement"):
            record[key] = stored[key]
        self._commit()

    def records(self, root: Path) -> list[dict]:
        rows = self.db.execute(
            f"SELECT {_RECORD_COLUMNS} JOIN root_assets m ON a.id=m.id WHERE m.root=?",
            (str(root.resolve()),),
        )
        return sorted((_row_record(row) for row in rows), key=lambda v: v["primary"].casefold())

    def sample(self, root: Path, limit: int) -> tuple[int, list[dict]]:
        """How many photos the folder has, and a few of them. IDs are hashes, so the first ones
        in ID order are a random choice; reading the whole library would take seconds."""
        key = str(root.resolve())
        (count,) = self.db.execute("SELECT COUNT(*) FROM root_assets WHERE root=?", (key,)).fetchone()
        rows = self.db.execute(
            f"SELECT {_RECORD_COLUMNS} JOIN root_assets m ON a.id=m.id WHERE m.root=? ORDER BY m.id LIMIT ?",
            (key, limit),
        )
        return count, [_row_record(row) for row in rows]

    def annotate(self, identity: str, mark: str, note: str, dismissed: list[str]):
        self.annotate_many([(identity, mark, note, dismissed)])

    def annotate_many(self, values: Iterable[tuple[str, str, str, list[str]]]):
        self.db.executemany(
            "UPDATE assets SET mark=?,note=?,dismissed=? WHERE id=?",
            [(mark, note, json.dumps(dismissed), identity) for identity, mark, note, dismissed in values],
        )
        self._commit()

    def get_setting(self, key: str, default=None):
        row = self.db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def get_rating(self, identity: str) -> int:
        row = self.db.execute("SELECT rating FROM ratings WHERE id=?", (identity,)).fetchone()
        return row[0] if row else 0

    def save_subject(self, identity: str, subject: dict):
        self.save_fields(identity, {"subject": subject})

    def save_fields(self, identity: str, fields: dict):
        """Replace top-level fields of a stored record (subject, grouping features) in place."""
        row = self.db.execute("SELECT record FROM assets WHERE id=?", (identity,)).fetchone()
        if row:
            record = json.loads(row[0])
            record.update(fields)
            self.db.execute(
                "UPDATE assets SET record=? WHERE id=?", (json.dumps(record, ensure_ascii=False), identity)
            )
            self._commit()

    def set_judgement(self, identity: str, value: dict | None):
        """Photographer's entries for the dual-track judgement (see judging.entries and legacy); kept across rescans."""
        if value:
            self.set_setting(f"judgement:{identity}", value)
        else:
            self.db.execute("DELETE FROM settings WHERE key=?", (f"judgement:{identity}",))
            self._commit()

    def override_subject(self, identity: str, value: dict | None):
        self.set_setting(f"subject_override:{identity}", value)

    def rate(self, identity: str, rating: int):
        self.rate_many([identity], rating)

    def rate_many(self, identities: Iterable[str], rating: int):
        if type(rating) is not int or not 0 <= rating <= 5:
            raise ValueError("评分必须为0–5的整数。")
        self.db.executemany("INSERT OR REPLACE INTO ratings VALUES (?,?)", [(i, rating) for i in identities])
        self._commit()

    def set_setting(self, key: str, value):
        self.db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, json.dumps(value)))
        self._commit()
