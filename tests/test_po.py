from __future__ import annotations

from pathlib import Path

import polib

from tuidutor.po import (
    STATE_FUZZY,
    STATE_TRANSLATED,
    STATE_UNTRANSLATED,
    PoDocument,
    entry_key,
    entry_state,
    guess_target_language,
    is_translated,
    normalize_language,
    plural_count,
    source_texts,
    translation_values,
)


def test_load_and_stats(po_path: Path) -> None:
    doc = PoDocument.load(po_path)
    assert doc.plural_count == 2
    assert len(doc.entries) == 5
    stats = doc.stats()
    assert stats.total == 5
    assert stats.translated == 2
    assert stats.fuzzy == 1
    assert stats.untranslated == 2
    assert not doc.dirty
    assert stats.progress == 40.0


def test_entry_keys_are_stable_and_respect_context(po_path: Path) -> None:
    doc = PoDocument.load(po_path)
    keys = [entry_key(entry) for entry in doc.entries]
    assert len(set(keys)) == len(keys)
    assert doc.row_key(0) == f"{keys[0]}-0"
    assert doc.index_for_row_key(doc.row_key(3)) == 3
    assert doc.index_for_row_key("nao-existe") is None

    entry = polib.POEntry(msgid="Save")
    with_context = polib.POEntry(msgctxt="menu", msgid="Save")
    with_plural = polib.POEntry(msgid="Save", msgid_plural="Saves")
    assert len({entry_key(entry), entry_key(with_context), entry_key(with_plural)}) == 3


def test_plural_helpers(po_path: Path) -> None:
    doc = PoDocument.load(po_path)
    plural_entry = doc.entries[2]
    assert source_texts(plural_entry, doc.plural_count) == ["File", "Files"]
    assert translation_values(plural_entry, doc.plural_count) == [
        "Arquivo",
        "Arquivos",
    ]
    assert is_translated(plural_entry, doc.plural_count)
    assert entry_state(plural_entry, doc.plural_count) == STATE_TRANSLATED
    assert entry_state(doc.entries[0], doc.plural_count) == STATE_TRANSLATED
    assert entry_state(doc.entries[1], doc.plural_count) == STATE_UNTRANSLATED
    assert entry_state(doc.entries[3], doc.plural_count) == STATE_FUZZY


def test_edit_plural_and_save_backup(po_path: Path, tmp_path: Path) -> None:
    doc = PoDocument.load(po_path)
    assert doc.set_translations(2, ["Um arquivo", "Vários arquivos"])
    assert doc.dirty
    assert not doc.set_translations(2, ["Um arquivo", "Vários arquivos"])

    result = doc.save(backup=True)
    assert result.path == po_path
    assert result.backup is not None and result.backup.exists()
    assert not doc.dirty
    assert not (po_path.parent / f".{po_path.name}.tmp").exists()

    reloaded = PoDocument.load(po_path)
    assert translation_values(reloaded.entries[2]) == [
        "Um arquivo",
        "Vários arquivos",
    ]


def test_clear_translation_and_fuzzy(po_path: Path) -> None:
    doc = PoDocument.load(po_path)
    assert doc.clear_translation(0)
    assert doc.entries[0].msgstr == ""
    assert doc.set_fuzzy(0, True)
    assert "fuzzy" in doc.entries[0].flags
    assert doc.set_fuzzy(0, False)
    assert "fuzzy" not in doc.entries[0].flags
    assert not doc.set_fuzzy(0, False)


def test_language_detection(po_path: Path) -> None:
    doc = PoDocument.load(po_path)
    assert guess_target_language(doc.po, po_path) == "pt"
    assert normalize_language("pt-BR") == "pt"
    assert normalize_language("EN_us.UTF-8") == "en"
    assert normalize_language("mensagens") is None

    po = polib.POFile()
    po.metadata = {}
    assert plural_count(po) == 2
    other = polib.POFile()
    other.metadata = {"Plural-Forms": "nplurals=3; plural=(n%10==1 ? 0 : 1);"}
    assert plural_count(other) == 3
