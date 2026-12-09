from __future__ import annotations

from pathlib import Path

import polib
import pytest


@pytest.fixture
def po_path(tmp_path: Path) -> Path:
    po = polib.POFile()
    po.metadata = {
        "Project-Id-Version": "tuidutor-test 1.0",
        "Language": "pt_BR",
        "MIME-Version": "1.0",
        "Content-Type": "text/plain; charset=UTF-8",
        "Content-Transfer-Encoding": "8bit",
        "Plural-Forms": "nplurals=2; plural=(n > 1);",
    }
    po.append(
        polib.POEntry(
            msgid="Hello",
            msgstr="Olá",
            occurrences=[("main.py", "1")],
        )
    )
    po.append(polib.POEntry(msgid="Bye", msgstr=""))
    po.append(
        polib.POEntry(
            msgid="File",
            msgid_plural="Files",
            msgstr_plural={0: "Arquivo", 1: "Arquivos"},
        )
    )
    po.append(
        polib.POEntry(
            msgid="Fuzzy",
            msgstr="Talvez",
            flags=["fuzzy"],
            tcomment="Revisar tom",
        )
    )
    po.append(
        polib.POEntry(
            msgctxt="menu",
            msgid="Save",
            msgstr="",
            comment="Rótulo de menu",
        )
    )
    path = tmp_path / "pt_BR.po"
    po.save(str(path))
    return path
