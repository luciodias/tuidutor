"""Persistência auxiliar em SQLite: tags, avaliações, notas e cache."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

APP_DIR_NAME = "tuidutor"

DEFAULT_SETTINGS: dict[str, str] = {
    "lt_url": "http://localhost:5000",
    "lt_api_key": "",
    "source_lang": "auto",
    "target_lang": "pt",
    "batch_delay": "0.0",
    "fuzzy_after_mt": "1",
    "backup_on_save": "1",
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
    path        TEXT PRIMARY KEY,
    target_lang TEXT NOT NULL DEFAULT '',
    opened_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS entry_meta (
    file_path  TEXT NOT NULL,
    entry_key  TEXT NOT NULL,
    tags       TEXT NOT NULL DEFAULT '[]',
    rating     INTEGER NOT NULL DEFAULT 0,
    note       TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (file_path, entry_key)
);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS translation_cache (
    cache_key  TEXT PRIMARY KEY,
    provider   TEXT NOT NULL,
    source     TEXT NOT NULL,
    target     TEXT NOT NULL,
    text       TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_entry_meta_file
    ON entry_meta (file_path);
"""


def default_db_path() -> Path:
    """Caminho padrão seguindo XDG em Linux/Termux e similares."""
    base = os.environ.get("XDG_DATA_HOME")
    root = Path(base) if base else Path.home() / ".local" / "share"
    return root / APP_DIR_NAME / "tuidutor.sqlite3"


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")


@dataclass(slots=True)
class EntryMeta:
    tags: list[str] = field(default_factory=list)
    rating: int = 0
    note: str = ""

    @classmethod
    def from_row(cls, row: sqlite3.Row | None) -> EntryMeta:
        if row is None:
            return cls()
        try:
            tags = json.loads(row["tags"])
        except (TypeError, ValueError):
            tags = []
        if not isinstance(tags, list):
            tags = []
        return cls(
            tags=[str(tag) for tag in tags if str(tag).strip()],
            rating=max(0, min(5, int(row["rating"]))),
            note=str(row["note"] or ""),
        )


def normalize_tags(raw: str | Iterable[str]) -> list[str]:
    """Divide por vírgula, normaliza e remove duplicatas mantendo a ordem."""
    pieces = raw.replace(";", ",").split(",") if isinstance(raw, str) else list(raw)
    seen: set[str] = set()
    tags: list[str] = []
    for piece in pieces:
        tag = piece.strip().lstrip("#").strip()
        tag = " ".join(tag.split())
        if not tag:
            continue
        lowered = tag.casefold()
        if lowered in seen:
            continue
        seen.add(lowered)
        tags.append(tag)
    return tags


class Database:
    """Acesso ao SQLite. A conexão é protegida por um lock simples."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path).expanduser() if path is not None else default_db_path()
        if self.path != Path(":memory:"):
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            str(self.path), check_same_thread=False, timeout=10
        )
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.executescript(_SCHEMA)
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> Database:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    # ------------------------------------------------------------------
    # Arquivos recentes
    # ------------------------------------------------------------------
    def record_file(self, path: str | Path, target_lang: str = "") -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO files (path, target_lang, opened_at)
                VALUES (?, ?, ?)
                ON CONFLICT(path) DO UPDATE SET
                    target_lang = CASE
                        WHEN excluded.target_lang <> '' THEN excluded.target_lang
                        ELSE files.target_lang
                    END,
                    opened_at = excluded.opened_at
                """,
                (str(path), target_lang, utc_now()),
            )
            self._conn.commit()

    def recent_files(self, limit: int = 10) -> list[sqlite3.Row]:
        with self._lock:
            return list(
                self._conn.execute(
                    "SELECT path, target_lang, opened_at FROM files"
                    " ORDER BY opened_at DESC LIMIT ?",
                    (limit,),
                )
            )

    def remembered_language(self, path: str | Path) -> str:
        with self._lock:
            row = self._conn.execute(
                "SELECT target_lang FROM files WHERE path = ?", (str(path),)
            ).fetchone()
        return str(row["target_lang"]) if row else ""

    # ------------------------------------------------------------------
    # Metadados das entradas
    # ------------------------------------------------------------------
    def all_meta(self, file_path: str | Path) -> dict[str, EntryMeta]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT entry_key, tags, rating, note FROM entry_meta"
                " WHERE file_path = ?",
                (str(file_path),),
            ).fetchall()
        return {str(row["entry_key"]): EntryMeta.from_row(row) for row in rows}

    def get_meta(self, file_path: str | Path, key: str) -> EntryMeta:
        with self._lock:
            row = self._conn.execute(
                "SELECT tags, rating, note FROM entry_meta"
                " WHERE file_path = ? AND entry_key = ?",
                (str(file_path), key),
            ).fetchone()
        return EntryMeta.from_row(row)

    def update_meta(
        self,
        file_path: str | Path,
        key: str,
        *,
        tags: list[str] | None = None,
        rating: int | None = None,
        note: str | None = None,
    ) -> EntryMeta:
        current = self.get_meta(file_path, key)
        new_tags = current.tags if tags is None else normalize_tags(tags)
        new_rating = current.rating if rating is None else max(0, min(5, rating))
        new_note = current.note if note is None else note.strip()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO entry_meta
                    (file_path, entry_key, tags, rating, note, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(file_path, entry_key) DO UPDATE SET
                    tags = excluded.tags,
                    rating = excluded.rating,
                    note = excluded.note,
                    updated_at = excluded.updated_at
                """,
                (
                    str(file_path),
                    key,
                    json.dumps(new_tags, ensure_ascii=False),
                    new_rating,
                    new_note,
                    utc_now(),
                ),
            )
            self._conn.commit()
        return EntryMeta(tags=new_tags, rating=new_rating, note=new_note)

    def delete_meta(self, file_path: str | Path, key: str) -> None:
        with self._lock:
            self._conn.execute(
                "DELETE FROM entry_meta WHERE file_path = ? AND entry_key = ?",
                (str(file_path), key),
            )
            self._conn.commit()

    def tag_counts(self, file_path: str | Path) -> list[tuple[str, int]]:
        counter: Counter[str] = Counter()
        with self._lock:
            rows = self._conn.execute(
                "SELECT tags FROM entry_meta WHERE file_path = ?",
                (str(file_path),),
            ).fetchall()
        for row in rows:
            try:
                tags = json.loads(row["tags"])
            except (TypeError, ValueError):
                continue
            if isinstance(tags, list):
                counter.update(str(tag) for tag in tags)
        return sorted(counter.items(), key=lambda item: (-item[1], item[0].casefold()))

    # ------------------------------------------------------------------
    # Configurações
    # ------------------------------------------------------------------
    def get_setting(self, key: str, default: str | None = None) -> str:
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM settings WHERE key = ?", (key,)
            ).fetchone()
        if row is not None:
            return str(row["value"])
        if default is not None:
            return default
        return DEFAULT_SETTINGS.get(key, "")

    def get_bool(self, key: str, default: bool = False) -> bool:
        raw = self.get_setting(key, "1" if default else "0")
        return raw.strip().lower() in {"1", "true", "yes", "on", "sim"}

    def set_setting(self, key: str, value: str) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO settings (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, value),
            )
            self._conn.commit()

    # ------------------------------------------------------------------
    # Cache de traduções automáticas
    # ------------------------------------------------------------------
    @staticmethod
    def _cache_key(text: str, source: str, target: str, provider: str) -> str:
        raw = "\x1f".join((provider, source, target, text))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def get_cached_translation(
        self, text: str, source: str, target: str, provider: str = "libretranslate"
    ) -> str | None:
        key = self._cache_key(text, source, target, provider)
        with self._lock:
            row = self._conn.execute(
                "SELECT text FROM translation_cache WHERE cache_key = ?",
                (key,),
            ).fetchone()
        return str(row["text"]) if row else None

    def cache_translation(
        self,
        text: str,
        translated: str,
        source: str,
        target: str,
        provider: str = "libretranslate",
    ) -> None:
        key = self._cache_key(text, source, target, provider)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO translation_cache
                    (cache_key, provider, source, target, text, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    text = excluded.text,
                    created_at = excluded.created_at
                """,
                (key, provider, source, target, translated, utc_now()),
            )
            self._conn.commit()

    def clear_translation_cache(self) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM translation_cache")
            self._conn.commit()

    def counts(self, file_path: str | Path) -> dict[str, int]:
        """Contagem de entradas com tags e com avaliação para o arquivo."""
        with self._lock:
            row = self._conn.execute(
                """
                SELECT
                    COUNT(*) AS total,
                    SUM(CASE WHEN tags <> '[]' THEN 1 ELSE 0 END) AS tagged,
                    SUM(CASE WHEN rating > 0 THEN 1 ELSE 0 END) AS rated
                FROM entry_meta WHERE file_path = ?
                """,
                (str(file_path),),
            ).fetchone()
        data: dict[str, Any] = dict(row) if row is not None else {}
        return {
            "total": int(data.get("total") or 0),
            "tagged": int(data.get("tagged") or 0),
            "rated": int(data.get("rated") or 0),
        }
