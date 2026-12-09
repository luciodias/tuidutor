from __future__ import annotations

import os

from tuidutor.__main__ import build_parser, detect_layout, resolve_layout


def test_layout_cli_arguments() -> None:
    parser = build_parser()
    assert parser.parse_args(["--layout", "termux"]).layout == "termux"
    assert parser.parse_args(["--termux"]).termux is True
    assert resolve_layout("horizontal") == "horizontal"
    assert resolve_layout("auto", termux_flag=True) == "termux"


def test_detect_layout_on_termux(monkeypatch) -> None:
    monkeypatch.setenv("TERMUX_VERSION", "0.118")
    assert detect_layout() == "termux"


def test_detect_layout_portrait_terminal(monkeypatch) -> None:
    monkeypatch.delenv("TERMUX_VERSION", raising=False)
    monkeypatch.setattr(
        "tuidutor.__main__.shutil.get_terminal_size",
        lambda fallback: os.terminal_size((50, 80)),
    )
    assert detect_layout() == "termux"


def test_detect_layout_desktop(monkeypatch) -> None:
    monkeypatch.delenv("TERMUX_VERSION", raising=False)
    monkeypatch.setattr(
        "tuidutor.__main__.shutil.get_terminal_size",
        lambda fallback: os.terminal_size((120, 40)),
    )
    assert detect_layout() == "horizontal"


def test_main_termux_prepends_layout(monkeypatch) -> None:
    captured: dict[str, object] = {}

    def fake_main(argv=None) -> int:
        captured["argv"] = argv
        return 0

    monkeypatch.setattr("tuidutor.__main__.main", fake_main)
    from tuidutor.__main__ import main_termux

    assert main_termux(["--no-ping", "x.po"]) == 0
    assert captured["argv"] == ["--layout", "termux", "--no-ping", "x.po"]
