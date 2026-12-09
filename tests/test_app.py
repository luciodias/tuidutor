from __future__ import annotations

import json
from pathlib import Path

from textual.widgets import DataTable, Input, Select, TextArea

from tuidutor.app import TuiDutorApp
from tuidutor.po import PoDocument


async def test_app_loads_edits_tags_and_saves(po_path: Path, tmp_path: Path) -> None:
    db_path = tmp_path / "meta.sqlite3"
    app = TuiDutorApp(path=po_path, db_path=db_path, check_connection=False)
    async with app.run_test(size=(150, 50)) as pilot:
        await pilot.pause()
        await pilot.pause()

        assert app.doc is not None
        table = app.query_one("#entries", DataTable)
        assert table.row_count == 5
        assert app.current_key is not None

        table.move_cursor(row=1)
        await pilot.pause()
        assert app.doc is not None
        assert app.current_key == app.doc.row_key(1)

        area = app.query_one(TextArea)
        area.text = "Adeus"
        assert app._commit_editor()
        assert app.doc.entries[1].msgstr == "Adeus"
        assert app.doc.dirty

        app.query_one("#tags-input", Input).value = "revisar, ui, revisar"
        app.query_one("#rating", Select).value = "4"
        app.query_one("#note-input", Input).value = "tom informal"
        app.apply_meta()

        assert app.current_key is not None
        meta = app.db.get_meta(po_path, app.current_key)
        assert meta.tags == ["revisar", "ui"]
        assert meta.rating == 4
        assert meta.note == "tom informal"
        assert app.tag_counts[0][0] in {"revisar", "ui"}

        assert app.save_file()
        assert not app.doc.dirty

    reloaded = PoDocument.load(po_path)
    assert reloaded.entries[1].msgstr == "Adeus"
    assert reloaded.entries[1].msgstr != ""


async def test_app_search_filter_and_fuzzy(po_path: Path, tmp_path: Path) -> None:
    app = TuiDutorApp(
        path=po_path,
        db_path=tmp_path / "meta.sqlite3",
        check_connection=False,
    )
    async with app.run_test(size=(150, 50)) as pilot:
        await pilot.pause()
        await pilot.pause()
        table = app.query_one("#entries", DataTable)
        assert app.doc is not None

        app.query_one("#search", Input).value = "Save"
        app._apply_search()
        assert table.row_count == 1

        app.query_one("#search", Input).value = ""
        app._apply_search()
        assert table.row_count == 5

        table.move_cursor(row=3)
        for _ in range(10):
            await pilot.pause()
            if app.current_key == app.doc.row_key(3):
                break
        assert app.current_key == app.doc.row_key(3)
        app.action_toggle_fuzzy()
        assert app.doc is not None
        assert "fuzzy" not in app.doc.entries[3].flags
        app.action_toggle_fuzzy()
        assert "fuzzy" in app.doc.entries[3].flags


async def test_app_translates_with_mock_libretranslate(
    po_path: Path, tmp_path: Path, monkeypatch
) -> None:
    import httpx

    import tuidutor.app as app_module
    from tuidutor.translate import LibreTranslateClient, TranslateConfig

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        value = payload["q"]
        if isinstance(value, list):
            return httpx.Response(
                200, json={"translatedText": [f"PT:{item}" for item in value]}
            )
        return httpx.Response(200, json={"translatedText": f"PT:{value}"})

    def factory(config: TranslateConfig) -> LibreTranslateClient:
        return LibreTranslateClient(config, transport=httpx.MockTransport(handler))

    monkeypatch.setattr(app_module, "LibreTranslateClient", factory)
    app = TuiDutorApp(
        path=po_path,
        db_path=tmp_path / "meta.sqlite3",
        check_connection=False,
    )
    async with app.run_test(size=(150, 50)) as pilot:
        await pilot.pause()
        await pilot.pause()
        assert app.doc is not None
        table = app.query_one("#entries", DataTable)
        table.move_cursor(row=1)
        await pilot.pause()

        app.action_translate_current()
        await app.workers.wait_for_complete()
        await pilot.pause()

        assert app.doc.entries[1].msgstr == "PT:Bye"
        assert "fuzzy" in app.doc.entries[1].flags
        assert app.db.get_cached_translation("Bye", "auto", "pt") == "PT:Bye"

        app.action_translate_pending()
        await app.workers.wait_for_complete()
        await pilot.pause()

        assert app.doc.entries[4].msgstr == "PT:Save"
        assert app.doc.stats().untranslated == 0


async def test_open_via_path_input(po_path: Path, tmp_path: Path) -> None:
    app = TuiDutorApp(
        db_path=tmp_path / "meta.sqlite3",
        check_connection=False,
    )
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        path_input = app.query_one("#path-input", Input)
        path_input.value = str(po_path)
        path_input.focus()
        await pilot.press("enter")
        await pilot.pause()
        await pilot.pause()
        assert app.doc is not None
        assert app.query_one("#entries", DataTable).row_count == 5
        assert str(app.doc.path) == str(po_path)


async def _wait_for_key(pilot, app: TuiDutorApp, key: str) -> None:
    for _ in range(20):
        await pilot.pause()
        if app.current_key == key:
            return
    assert app.current_key == key


async def test_next_pending_and_apply_and_next(po_path: Path, tmp_path: Path) -> None:
    app = TuiDutorApp(
        path=po_path,
        db_path=tmp_path / "meta.sqlite3",
        check_connection=False,
    )
    async with app.run_test(size=(150, 50)) as pilot:
        await pilot.pause()
        await pilot.pause()
        assert app.doc is not None
        table = app.query_one("#entries", DataTable)
        table.focus()
        await pilot.press("f8")
        await _wait_for_key(pilot, app, app.doc.row_key(1))

        app.query_one(TextArea).text = "Adeus"
        await pilot.press("ctrl+enter")
        await _wait_for_key(pilot, app, app.doc.row_key(3))

        assert app.doc.entries[1].msgstr == "Adeus"
        assert app.doc.entries[3].flags == ["fuzzy"]
        assert app.db.get_meta(po_path, app.doc.row_key(1)).rating == 0

        await pilot.press("f9")
        await _wait_for_key(pilot, app, app.doc.row_key(4))


async def test_translate_and_edit_focuses_editor(
    po_path: Path, tmp_path: Path, monkeypatch
) -> None:
    import httpx

    import tuidutor.app as app_module
    from tuidutor.translate import LibreTranslateClient, TranslateConfig

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        value = payload["q"]
        if isinstance(value, list):
            return httpx.Response(
                200, json={"translatedText": [f"PT:{item}" for item in value]}
            )
        return httpx.Response(200, json={"translatedText": f"PT:{value}"})

    def factory(config: TranslateConfig) -> LibreTranslateClient:
        return LibreTranslateClient(config, transport=httpx.MockTransport(handler))

    monkeypatch.setattr(app_module, "LibreTranslateClient", factory)
    app = TuiDutorApp(
        path=po_path,
        db_path=tmp_path / "meta.sqlite3",
        check_connection=False,
    )
    async with app.run_test(size=(150, 50)) as pilot:
        await pilot.pause()
        await pilot.pause()
        assert app.doc is not None
        table = app.query_one("#entries", DataTable)
        table.move_cursor(row=1)
        await _wait_for_key(pilot, app, app.doc.row_key(1))

        await pilot.press("f5")
        await app.workers.wait_for_complete()
        await pilot.pause()

        assert app.doc.entries[1].msgstr == "PT:Bye"
        assert isinstance(app.focused, TextArea)


async def test_aswd_flow_and_typing_in_editor(po_path: Path, tmp_path: Path) -> None:
    app = TuiDutorApp(
        path=po_path,
        db_path=tmp_path / "meta.sqlite3",
        check_connection=False,
    )
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        await pilot.pause()
        assert app.doc is not None
        table = app.query_one("#entries", DataTable)
        table.focus()
        await pilot.pause()

        active = {key for key in app.active_bindings}
        assert {"a", "s", "w", "d"}.issubset(active)

        await pilot.press("d")
        await _wait_for_key(pilot, app, app.doc.row_key(1))
        await pilot.press("a")
        await _wait_for_key(pilot, app, app.doc.row_key(4))
        await pilot.press("d")
        await _wait_for_key(pilot, app, app.doc.row_key(1))

        await pilot.press("w")
        await pilot.pause()
        area = app.query_one(TextArea)
        assert isinstance(app.focused, TextArea)
        area.text = ""
        await pilot.press("a", "s", "w", "d")
        await pilot.pause()
        assert area.text == "aswd"
        assert app.current_key == app.doc.row_key(1)

        area.text = "Adeus"
        await pilot.press("escape")
        await pilot.pause()
        assert isinstance(app.focused, DataTable)

        await pilot.press("s")
        await pilot.pause()
        await pilot.pause()
        assert app.doc.entries[1].msgstr == "Adeus"
        assert app.current_key == app.doc.row_key(1)

        await pilot.press("d")
        await _wait_for_key(pilot, app, app.doc.row_key(3))
        await pilot.press("s")
        await pilot.pause()
        await pilot.pause()
        assert "fuzzy" not in app.doc.entries[3].flags


async def test_termux_vertical_layout(po_path: Path, tmp_path: Path) -> None:
    app = TuiDutorApp(
        path=po_path,
        db_path=tmp_path / "meta.sqlite3",
        check_connection=False,
        layout_mode="termux",
    )
    async with app.run_test(size=(50, 80)) as pilot:
        await pilot.pause()
        await pilot.pause()
        assert app.doc is not None
        body = app.query_one("#body")
        assert body.has_class("termux")
        sidebar = app.query_one("#sidebar")
        assert sidebar.size.width > sidebar.size.height
        table = app.query_one("#entries", DataTable)
        assert len(table.columns) == 4
        assert table.row_count == 5
        assert app.query_one("#editor").display
        assert app.current_key is not None

        app.query_one(TextArea).text = "Olá!"
        assert app._commit_editor()
        assert app.doc.entries[0].msgstr == "Olá!"
