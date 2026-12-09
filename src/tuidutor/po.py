"""Leitura, edição e gravação de arquivos PO do GNU gettext.

O módulo concentra toda a manipulação de ``.po`` para que a interface não
precise conhecer os detalhes do ``polib``. As chaves estáveis das entradas são
usadas pelo banco SQLite para guardar tags, avaliações e notas.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import stat
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import polib

FUZZY_FLAG = "fuzzy"

_PLURAL_RE = re.compile(r"nplurals\s*=\s*(\d+)")
_LANG_RE = re.compile(r"^[A-Za-z]{2,3}(?:[_-][A-Za-z]{2,4})?$")

STATE_TRANSLATED = "translated"
STATE_FUZZY = "fuzzy"
STATE_UNTRANSLATED = "untranslated"


def entry_key(entry: polib.POEntry) -> str:
    """Gera uma chave estável a partir de contexto + singular + plural."""
    raw = "\x04".join(
        (
            entry.msgctxt or "",
            entry.msgid,
            entry.msgid_plural or "",
        )
    )
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def plural_count(po: polib.POFile) -> int:
    """Descobre ``nplurals`` pelo cabeçalho, com fallback para as entradas."""
    match = _PLURAL_RE.search(str(po.metadata.get("Plural-Forms", "")))
    if match:
        return max(1, int(match.group(1)))
    found = [len(entry.msgstr_plural) for entry in po if entry.msgid_plural]
    return max([2, *found]) if found else 2


def normalize_language(value: str) -> str | None:
    """Normaliza ``pt_BR``/``pt-BR`` para o código base usado pela API."""
    candidate = value.strip().replace("-", "_").split("_")[0].split(".")[0]
    if not candidate or not _LANG_RE.match(candidate):
        return None
    return candidate.lower()


def guess_target_language(po: polib.POFile, path: Path) -> str | None:
    """Tenta inferir o idioma de destino pelo cabeçalho ou pelo nome."""
    header = normalize_language(str(po.metadata.get("Language", "") or ""))
    if header:
        return header
    stem = path.stem
    if _LANG_RE.match(stem):
        return normalize_language(stem)
    return None


def source_texts(entry: polib.POEntry, nplurals: int = 2) -> list[str]:
    """Textos de origem por forma plural (a primeira é sempre o msgid)."""
    if not entry.msgid_plural:
        return [entry.msgid]
    forms = max(1, nplurals, len(entry.msgstr_plural))
    return [entry.msgid, *([entry.msgid_plural] * (forms - 1))]


def translation_values(entry: polib.POEntry, nplurals: int = 2) -> list[str]:
    """Traduções por forma plural, preenchendo formas ausentes com ``""``."""
    if not entry.msgid_plural:
        return [entry.msgstr]
    forms = max(1, nplurals, len(entry.msgstr_plural))
    values: list[str] = []
    for index in range(forms):
        value = entry.msgstr_plural.get(index)
        if value is None:
            value = entry.msgstr_plural.get(str(index), "")
        values.append(value)
    return values


def is_translated(entry: polib.POEntry, nplurals: int = 2) -> bool:
    values = translation_values(entry, nplurals)
    return bool(values) and all(value.strip() for value in values)


def entry_state(entry: polib.POEntry, nplurals: int = 2) -> str:
    if FUZZY_FLAG in entry.flags:
        return STATE_FUZZY
    if is_translated(entry, nplurals):
        return STATE_TRANSLATED
    return STATE_UNTRANSLATED


@dataclass(slots=True)
class PoStats:
    total: int = 0
    translated: int = 0
    fuzzy: int = 0
    untranslated: int = 0

    @property
    def progress(self) -> float:
        if not self.total:
            return 0.0
        return self.translated / self.total * 100


@dataclass(slots=True)
class SaveResult:
    path: Path
    backup: Path | None


class PoDocument:
    """Documento PO carregado em memória, com controle de alterações."""

    def __init__(self, path: Path, po: polib.POFile) -> None:
        self.path = path
        self.po = po
        self.entries: list[polib.POEntry] = list(po)
        self.plural_count = plural_count(po)
        self.dirty = False

    @classmethod
    def load(cls, path: str | Path) -> PoDocument:
        resolved = Path(path).expanduser().resolve()
        if not resolved.is_file():
            raise FileNotFoundError(f"Arquivo não encontrado: {resolved}")
        po = polib.pofile(str(resolved))
        return cls(resolved, po)

    # ------------------------------------------------------------------
    # Entradas
    # ------------------------------------------------------------------
    def entry_at(self, index: int) -> polib.POEntry:
        return self.entries[index]

    def row_key(self, index: int) -> str:
        return f"{entry_key(self.entries[index])}-{index}"

    def index_for_row_key(self, row_key: str) -> int | None:
        try:
            index = int(row_key.rsplit("-", 1)[1])
        except (ValueError, IndexError):
            return None
        if 0 <= index < len(self.entries) and self.row_key(index) == row_key:
            return index
        return None

    def set_translations(self, index: int, values: Sequence[str]) -> bool:
        """Atualiza as traduções; devolve ``True`` se algo mudou."""
        entry = self.entries[index]
        current = translation_values(entry, self.plural_count)
        if list(values) == current:
            return False
        if entry.msgid_plural:
            entry.msgstr = ""
            entry.msgstr_plural = {
                position: value for position, value in enumerate(values)
            }
        else:
            entry.msgstr = values[0] if values else ""
        self.dirty = True
        return True

    def clear_translation(self, index: int) -> bool:
        entry = self.entries[index]
        return self.set_translations(
            index, ["" for _ in translation_values(entry, self.plural_count)]
        )

    def set_fuzzy(self, index: int, enabled: bool) -> bool:
        entry = self.entries[index]
        has_flag = FUZZY_FLAG in entry.flags
        if enabled == has_flag:
            return False
        if enabled:
            entry.flags.append(FUZZY_FLAG)
        else:
            entry.flags = [flag for flag in entry.flags if flag != FUZZY_FLAG]
        self.dirty = True
        return True

    def stats(self) -> PoStats:
        counts = Counter(
            entry_state(entry, self.plural_count) for entry in self.entries
        )
        return PoStats(
            total=len(self.entries),
            translated=counts[STATE_TRANSLATED],
            fuzzy=counts[STATE_FUZZY],
            untranslated=counts[STATE_UNTRANSLATED],
        )

    # ------------------------------------------------------------------
    # Persistência
    # ------------------------------------------------------------------
    def save(self, *, backup: bool = True) -> SaveResult:
        """Grava de forma atômica, opcionalmente criando um backup."""
        backup_path: Path | None = None
        if backup and self.path.exists():
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            candidate = self.path.with_name(f"{self.path.name}.{stamp}.bak")
            counter = 1
            while candidate.exists():
                candidate = self.path.with_name(
                    f"{self.path.name}.{stamp}-{counter}.bak"
                )
                counter += 1
            shutil.copy2(self.path, candidate)
            backup_path = candidate

        mode = self.path.stat().st_mode if self.path.exists() else None
        temporary = self.path.with_name(f".{self.path.name}.tmp")
        try:
            self.po.save(str(temporary))
            os.replace(temporary, self.path)
            if mode is not None:
                os.chmod(self.path, stat.S_IMODE(mode))
        finally:
            temporary.unlink(missing_ok=True)
        self.dirty = False
        self.plural_count = plural_count(self.po)
        return SaveResult(path=self.path, backup=backup_path)
