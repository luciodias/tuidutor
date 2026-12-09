from __future__ import annotations

from pathlib import Path

from tuidutor.db import Database, normalize_tags


def test_meta_roundtrip(tmp_path: Path) -> None:
    db = Database(tmp_path / "db.sqlite3")
    try:
        file_path = tmp_path / "pt_BR.po"
        meta = db.update_meta(
            file_path,
            "abc-0",
            tags=["UI", " revisar ", "ui", ""],
            rating=9,
            note="  conferir  ",
        )
        assert meta.tags == ["UI", "revisar"]
        assert meta.rating == 5
        assert meta.note == "conferir"

        fetched = db.get_meta(file_path, "abc-0")
        assert fetched == meta
        assert db.all_meta(file_path)["abc-0"].tags == ["UI", "revisar"]

        db.update_meta(file_path, "abc-0", note="nova nota")
        updated = db.get_meta(file_path, "abc-0")
        assert updated.tags == ["UI", "revisar"]
        assert updated.rating == 5
        assert updated.note == "nova nota"

        db.delete_meta(file_path, "abc-0")
        assert db.get_meta(file_path, "abc-0").tags == []
    finally:
        db.close()


def test_tag_counts_and_counts(tmp_path: Path) -> None:
    db = Database(tmp_path / "db.sqlite3")
    try:
        file_path = tmp_path / "x.po"
        db.update_meta(file_path, "a-0", tags=["ui", "revisar"], rating=2)
        db.update_meta(file_path, "b-1", tags=["ui"], rating=0)
        db.update_meta(file_path, "c-2", tags=[], rating=0)
        assert db.tag_counts(file_path) == [("ui", 2), ("revisar", 1)]
        assert db.counts(file_path) == {"total": 3, "tagged": 2, "rated": 1}
    finally:
        db.close()


def test_settings_and_recent(tmp_path: Path) -> None:
    db = Database(tmp_path / "db.sqlite3")
    try:
        assert db.get_setting("lt_url") == "http://localhost:5000"
        assert db.get_bool("fuzzy_after_mt", True) is True
        db.set_setting("lt_url", "http://outro:5000")
        assert db.get_setting("lt_url") == "http://outro:5000"

        db.record_file(tmp_path / "a.po", "pt")
        db.record_file(tmp_path / "b.po", "en")
        recent = db.recent_files(5)
        assert [Path(row["path"]).name for row in recent] == ["b.po", "a.po"]
        assert db.remembered_language(tmp_path / "a.po") == "pt"
        assert db.remembered_language(tmp_path / "nao.po") == ""
    finally:
        db.close()


def test_translation_cache(tmp_path: Path) -> None:
    db = Database(tmp_path / "db.sqlite3")
    try:
        assert db.get_cached_translation("Hello", "auto", "pt") is None
        db.cache_translation("Hello", "Olá", "auto", "pt")
        assert db.get_cached_translation("Hello", "auto", "pt") == "Olá"
        assert db.get_cached_translation("Hello", "auto", "en") is None
        db.cache_translation("Hello", "Hi", "auto", "en")
        assert db.get_cached_translation("Hello", "auto", "en") == "Hi"
        db.clear_translation_cache()
        assert db.get_cached_translation("Hello", "auto", "pt") is None
    finally:
        db.close()


def test_normalize_tags() -> None:
    assert normalize_tags("a, B ,a; #c") == ["a", "B", "c"]
    assert normalize_tags([]) == []
    assert normalize_tags("  UI   principal ") == ["UI principal"]
