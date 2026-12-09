"""Ponto de entrada de linha de comando."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

from . import __version__
from .app import TuiDutorApp
from .translate import DEFAULT_URL


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tuidutor",
        description=(
            "TUI para visualizar, traduzir, editar e avaliar arquivos PO "
            "do GNU gettext."
        ),
        epilog=(
            "Exemplos:\n"
            "  tuidutor locale/pt_BR/LC_MESSAGES/messages.po\n"
            "  tuidutor messages.po --target en --url http://localhost:5000\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "path",
        nargs="?",
        type=Path,
        help="arquivo .po/.pot (ou diretório com um único .po) a abrir",
    )
    parser.add_argument(
        "--url",
        default=None,
        help=f"URL do LibreTranslate (padrão salvo ou {DEFAULT_URL})",
    )
    parser.add_argument("--api-key", default=None, help="chave da API, se houver")
    parser.add_argument(
        "--source", default=None, help="idioma de origem (padrão: auto)"
    )
    parser.add_argument(
        "--target", default=None, help="idioma de destino (ex.: pt, en)"
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=None,
        help="caminho alternativo para o banco SQLite",
    )
    parser.add_argument(
        "--no-ping",
        action="store_true",
        help="não verificar a conexão com o LibreTranslate ao iniciar",
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    app = TuiDutorApp(
        path=args.path,
        db_path=args.db,
        check_connection=not args.no_ping,
    )
    config = app.config
    if args.url:
        config = replace(config, url=args.url)
    if args.api_key is not None:
        config = replace(config, api_key=args.api_key)
    if args.source:
        config = replace(config, source=args.source)
    if args.target:
        config = replace(config, target=args.target)
    app.config = config
    app.force_target = args.target
    app.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
