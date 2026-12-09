"""Interface TUI do tuidutor."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from contextlib import suppress
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Any, ClassVar, cast

import polib
from rich.text import Text
from textual import events, on, work
from textual.app import App, ComposeResult, ScreenStackError
from textual.binding import Binding, BindingType
from textual.containers import Container, Horizontal, Vertical, VerticalScroll
from textual.coordinate import Coordinate
from textual.screen import ModalScreen
from textual.timer import Timer
from textual.widget import Widget
from textual.widgets import (
    Button,
    DataTable,
    Footer,
    Header,
    Input,
    Label,
    ListItem,
    ListView,
    ProgressBar,
    Select,
    Static,
    TextArea,
)
from textual.worker import Worker

from .db import Database, EntryMeta, normalize_tags
from .po import (
    FUZZY_FLAG,
    STATE_FUZZY,
    STATE_TRANSLATED,
    STATE_UNTRANSLATED,
    PoDocument,
    entry_state,
    guess_target_language,
    is_translated,
    source_texts,
    translation_values,
)
from .translate import (
    DEFAULT_URL,
    LibreTranslateClient,
    TranslateConfig,
    TranslateError,
)

STATE_OPTIONS: list[tuple[str, str]] = [
    ("Todos", "all"),
    ("Não traduzidos", "untranslated"),
    ("Traduzidos", "translated"),
    ("Fuzzy", "fuzzy"),
    ("Com tags", "tagged"),
    ("Sem tags", "untagged"),
    ("Avaliados", "rated"),
    ("Sem avaliação", "unrated"),
]

RATING_OPTIONS: list[tuple[str, str]] = [
    ("—", "0"),
    ("★", "1"),
    ("★★", "2"),
    ("★★★", "3"),
    ("★★★★", "4"),
    ("★★★★★", "5"),
]

STATE_CELLS: dict[str, tuple[str, str]] = {
    STATE_TRANSLATED: ("✓ trad.", "green"),
    STATE_FUZZY: ("◐ fuzzy", "yellow"),
    STATE_UNTRANSLATED: ("○ vazio", "red"),
}


def one_line(value: str, limit: int = 240) -> str:
    text = " ".join(value.split())
    if len(text) > limit:
        return text[: limit - 1] + "…"
    return text


# ----------------------------------------------------------------------
# Telas modais
# ----------------------------------------------------------------------
class ConfirmScreen(ModalScreen[bool]):
    """Confirmação simples de descarte."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "cancel", "Cancelar", show=False)
    ]

    def __init__(self, message: str, *, confirm_label: str = "Descartar") -> None:
        super().__init__()
        self.message = message
        self.confirm_label = confirm_label

    def compose(self) -> ComposeResult:
        with Container(classes="dialog"):
            yield Static("Confirmar", classes="dialog-title")
            yield Static(self.message, classes="dialog-message")
            with Horizontal(classes="dialog-buttons"):
                yield Button(self.confirm_label, id="confirm", variant="warning")
                yield Button("Cancelar", id="cancel")

    @on(Button.Pressed, "#confirm")
    def _confirm(self) -> None:
        self.dismiss(True)

    @on(Button.Pressed, "#cancel")
    def _cancel(self) -> None:
        self.dismiss(False)

    def action_cancel(self) -> None:
        self.dismiss(False)


class QuitScreen(ModalScreen[str | None]):
    """Pergunta o que fazer com alterações não salvas ao sair."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "cancel", "Cancelar", show=False)
    ]

    def compose(self) -> ComposeResult:
        with Container(classes="dialog"):
            yield Static("Sair do tuidutor", classes="dialog-title")
            yield Static(
                "Há alterações no arquivo que ainda não foram gravadas.",
                classes="dialog-message",
            )
            with Horizontal(classes="dialog-buttons"):
                yield Button("Salvar e sair", id="save", variant="success")
                yield Button("Sair sem salvar", id="discard", variant="warning")
                yield Button("Cancelar", id="cancel")

    @on(Button.Pressed, "#save")
    def _save(self) -> None:
        self.dismiss("save")

    @on(Button.Pressed, "#discard")
    def _discard(self) -> None:
        self.dismiss("discard")

    @on(Button.Pressed, "#cancel")
    def _cancel(self) -> None:
        self.dismiss(None)

    def action_cancel(self) -> None:
        self.dismiss(None)


class SettingsScreen(ModalScreen[TranslateConfig | None]):
    """Configurações de conexão e comportamento da tradução automática."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "cancel", "Cancelar", show=False),
        Binding("ctrl+s", "save", "Salvar", show=False),
    ]

    def __init__(self, config: TranslateConfig) -> None:
        super().__init__()
        self.config = config

    def compose(self) -> ComposeResult:
        with Container(classes="dialog dialog-settings"):
            yield Static("Configurações", classes="dialog-title")
            with VerticalScroll(id="settings-body"):
                yield Static(
                    "O LibreTranslate pode rodar localmente: "
                    "docker run -p 5000:5000 libretranslate/libretranslate",
                    classes="dialog-hint",
                )
                yield Label("URL do LibreTranslate")
                yield Input(self.config.url, id="set-url")
                yield Label("Chave de API (opcional)")
                yield Input(self.config.api_key, password=True, id="set-key")
                with Horizontal(classes="field-row"):
                    with Vertical(classes="field"):
                        yield Label("Origem (auto = detectar)")
                        yield Input(self.config.source, id="set-source")
                    with Vertical(classes="field"):
                        yield Label("Destino (ex.: pt, en, es)")
                        yield Input(self.config.target, id="set-target")
                yield Label("Intervalo entre requisições em lote (segundos)")
                yield Input(str(self.config.delay), id="set-delay")
            with Horizontal(classes="dialog-buttons"):
                yield Button("Salvar (Ctrl+S)", id="set-save", variant="primary")
                yield Button("Cancelar", id="set-cancel")

    @on(Button.Pressed, "#set-save")
    def _save(self) -> None:
        self.action_save()

    @on(Button.Pressed, "#set-cancel")
    def _cancel(self) -> None:
        self.dismiss(None)

    @on(Input.Submitted)
    def _submitted(self) -> None:
        self.action_save()

    def action_cancel(self) -> None:
        self.dismiss(None)

    def action_save(self) -> None:
        url = self.query_one("#set-url", Input).value.strip() or DEFAULT_URL
        api_key = self.query_one("#set-key", Input).value.strip()
        source = self.query_one("#set-source", Input).value.strip().lower() or "auto"
        target = self.query_one("#set-target", Input).value.strip().lower() or "pt"
        raw_delay = self.query_one("#set-delay", Input).value.strip().replace(",", ".")
        try:
            delay = max(0.0, float(raw_delay))
        except ValueError:
            delay = 0.0
        self.dismiss(
            TranslateConfig(
                url=url,
                api_key=api_key,
                source=source,
                target=target,
                delay=delay,
                timeout=self.config.timeout,
            )
        )


class HelpScreen(ModalScreen[None]):
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape,question_mark", "close", "Fechar", show=False)
    ]

    HELP_TEXT = """\
[bold]tuidutor[/] — visualizar, traduzir, editar e avaliar arquivos PO

[bold]Atalhos[/]
[bold]a[/]             retorna ao item não OK anterior
[bold]s[/]             aprova a entrada atual (confirma e remove fuzzy)
[bold]w[/]             edita a tradução manualmente
[bold]d[/]             vai ao próximo item não OK (vazio ou fuzzy)
Esc           volta do editor para a lista
Ctrl+S        gravar o .po (cria backup)
Ctrl+O        focar o campo de caminho do arquivo
Ctrl+T        traduzir a entrada atual com LibreTranslate
Ctrl+B        traduzir em lote as entradas não traduzidas visíveis
Ctrl+N/P      próxima / entrada anterior
F8 / Ctrl+J   alias de d (próximo não OK)
F9 / Ctrl+L   alias de a (não OK anterior)
F2            alias de w (edição manual)
F5            traduzir e editar manualmente
Ctrl+Enter    aplicar tradução/tags e ir ao próximo não OK
F3            alternar marca fuzzy
F4            aplicar tags, avaliação e nota
Ctrl+K        buscar
Ctrl+,        configurações do LibreTranslate
?             esta ajuda
Q             sair

[bold]Fluxo[/]
a/s/w/d funcionam com a lista focada; ao digitar no editor, as letras
são inseridas normalmente. Use Esc para voltar à lista após editar.
↑/↓ percorre a tabela; digite a tradução no painel inferior.
Use d para pular ao próximo item vazio/fuzzy e w para editar.
A edição fica em memória até Ctrl+S gravar. Tags, nota e avaliação
são persistidas no SQLite imediatamente ao clicar em Aplicar.
Traduções automáticas ficam em cache no SQLite e entram como fuzzy.

[bold]Layout[/]
Em Termux/celular, use o modo vertical compacto:
  tuidutor --termux arquivo.po
  tuidutor --layout termux arquivo.po
  tuidutor-termux arquivo.po
O --layout auto detecta Termux e terminais em retrato.
"""

    def compose(self) -> ComposeResult:
        with Container(classes="dialog dialog-help"):
            yield Static("Ajuda", classes="dialog-title")
            with VerticalScroll(id="help-body"):
                yield Static(self.HELP_TEXT, classes="help-text")
            with Horizontal(classes="dialog-buttons"):
                yield Button("Fechar", id="help-close", variant="primary")

    @on(Button.Pressed, "#help-close")
    def _close(self) -> None:
        self.dismiss(None)

    def action_close(self) -> None:
        self.dismiss(None)


# ----------------------------------------------------------------------
# Aplicação principal
# ----------------------------------------------------------------------
class TuiDutorApp(App[None]):
    CSS_PATH = "app.tcss"
    TITLE = "tuidutor"
    SUB_TITLE = "tradutor PO"

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("ctrl+o", "focus_open", "Abrir", show=False),
        Binding("a", "previous_pending", "Retorna"),
        Binding("s", "approve_current", "Aprova"),
        Binding("w", "focus_translation", "Edita"),
        Binding("d", "next_pending", "Próximo"),
        Binding("ctrl+s", "save_file", "Salvar"),
        Binding("ctrl+t", "translate_current", "Traduzir", show=False),
        Binding("ctrl+b", "translate_pending", "Lote", show=False),
        Binding("ctrl+n", "next_entry", "Próxima", show=False),
        Binding("ctrl+p", "previous_entry", "Anterior", show=False),
        Binding("ctrl+j,f8", "next_pending", "Não OK", show=False, priority=True),
        Binding(
            "ctrl+l,f9",
            "previous_pending",
            "Pendente ↑",
            show=False,
            priority=True,
        ),
        Binding("ctrl+k", "focus_search", "Buscar", show=False),
        Binding("ctrl+r", "reload_file", "Recarregar", show=False),
        Binding("f2", "focus_translation", "Editar", show=False),
        Binding("f3", "toggle_fuzzy", "Fuzzy", show=False),
        Binding("f4", "apply_meta", "Tags/nota", show=False),
        Binding("f5", "translate_and_edit", "Traduzir+editar", show=False),
        Binding("ctrl+enter", "apply_and_next", "Aplicar+próximo", show=False),
        Binding("ctrl+comma", "settings", "Config", show=False),
        Binding("question_mark", "help", "Ajuda", show=False),
        Binding("escape", "cancel_worker", "Cancelar", show=False),
        Binding("q", "quit", "Sair"),
    ]

    def __init__(
        self,
        path: str | Path | None = None,
        *,
        db_path: str | Path | None = None,
        config: TranslateConfig | None = None,
        check_connection: bool = True,
        layout_mode: str = "horizontal",
    ) -> None:
        super().__init__()
        if layout_mode not in {"horizontal", "termux"}:
            raise ValueError(f"layout inválido: {layout_mode!r}")
        self.initial_path = Path(path).expanduser() if path else None
        self.force_target: str | None = None
        self.layout_mode = layout_mode
        self.db = Database(db_path)
        self.config = config or self._config_from_db()
        self.check_connection = check_connection

        self.doc: PoDocument | None = None
        self.meta: dict[str, EntryMeta] = {}
        self.current_key: str | None = None
        self.row_indices: dict[str, int] = {}
        self.recent_paths: list[Path] = []
        self.tag_counts: list[tuple[str, int]] = []
        self.tag_filter: str | None = None
        self.batch_worker: Worker[Any] | None = None
        self.translate_worker: Worker[Any] | None = None
        self._search_timer: Timer | None = None

    def _config_from_db(self) -> TranslateConfig:
        try:
            delay = float(self.db.get_setting("batch_delay", "0.0"))
        except ValueError:
            delay = 0.0
        return TranslateConfig(
            url=self.db.get_setting("lt_url", DEFAULT_URL),
            api_key=self.db.get_setting("lt_api_key", ""),
            source=self.db.get_setting("source_lang", "auto"),
            target=self.db.get_setting("target_lang", "pt"),
            delay=delay,
        )

    # ------------------------------------------------------------------
    # Composição e ciclo de vida
    # ------------------------------------------------------------------
    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        with Horizontal(id="body"):
            with VerticalScroll(id="sidebar"):
                yield Static("tuidutor", id="brand")
                yield Static("GNU gettext · PO", id="brand-sub")
                yield Label("Arquivo PO", classes="section")
                with Horizontal(id="open-row"):
                    yield Input(placeholder="caminho/arquivo.po", id="path-input")
                    yield Button("Abrir", id="btn-open", variant="primary")
                yield Label("Recentes", classes="section")
                yield ListView(id="recent")
                yield Static("", id="stats")
                yield Label("Busca", classes="section")
                yield Input(placeholder="texto, tag, nota…", id="search")
                yield Label("Estado", classes="section")
                yield Select(
                    STATE_OPTIONS,
                    id="state-filter",
                    value="all",
                    allow_blank=False,
                )
                with Horizontal(id="tags-head"):
                    yield Label("Tags", classes="section grow")
                    yield Button("limpar", id="btn-clear-filter", classes="link")
                yield ListView(id="tags")
                with Vertical(id="quick-actions"):
                    yield Button(
                        "Traduzir pendentes",
                        id="btn-translate-all",
                        classes="wide",
                    )
                    yield Button(
                        "Próximo não OK (d)",
                        id="btn-next-pending",
                        classes="wide",
                    )
                yield ProgressBar(total=100, show_eta=False, id="progress")
                yield Static("LibreTranslate: verificando…", id="lt-status")
                with Horizontal(id="side-buttons"):
                    yield Button("Config", id="btn-settings")
                    yield Button("Ajuda", id="btn-help")
            with Vertical(id="main"):
                yield DataTable(id="entries", cursor_type="row", zebra_stripes=True)
                yield Static("", id="empty-hint")
                with Vertical(id="editor"):
                    with Horizontal(id="editor-head"):
                        yield Static("", id="entry-meta")
                        with Horizontal(id="editor-actions"):
                            yield Button(
                                "Traduzir",
                                id="btn-translate",
                                variant="primary",
                            )
                            yield Button(
                                "Traduzir + editar",
                                id="btn-translate-edit",
                            )
                            yield Button(
                                "Salvar",
                                id="btn-save",
                                variant="success",
                            )
                    yield Static("", id="source-info")
                    with VerticalScroll(id="translation-forms"):
                        yield Label("Tradução", classes="form-label")
                        yield TextArea(
                            "",
                            id="translation-0",
                            classes="translation-area",
                            soft_wrap=True,
                            tab_behavior="focus",
                            placeholder="Digite a tradução…",
                        )
                    with Horizontal(id="meta-row"):
                        yield Input(placeholder="tags: ui, revisado", id="tags-input")
                        yield Select(
                            RATING_OPTIONS,
                            id="rating",
                            value="0",
                            allow_blank=False,
                        )
                        yield Button("Aplicar", id="btn-apply", variant="primary")
                    yield Input(placeholder="nota de revisão…", id="note-input")
        yield Static("Pronto", id="status")
        yield Footer(
            compact=self.layout_mode == "termux",
            show_command_palette=self.layout_mode != "termux",
        )

    async def on_mount(self) -> None:
        body = self.query_one("#body")
        if self.layout_mode == "termux":
            body.add_class("termux")
            self.query_one("#btn-translate-all", Button).label = "Traduzir pendentes"
        else:
            self.query_one(
                "#btn-translate-all", Button
            ).label = "Traduzir pendentes (Ctrl+B)"
        self._configure_columns()

        self.query_one("#progress", ProgressBar).display = False
        self.query_one("#editor", Vertical).display = False
        if self.layout_mode == "termux":
            hint = (
                "Abra um arquivo .po para começar.\n"
                "Use o campo de caminho no topo (Ctrl+O) e pressione Enter,\n"
                "ou rode: tuidutor-termux caminho/arquivo.po"
            )
        else:
            hint = (
                "Abra um arquivo .po para começar.\n"
                "Use o campo de caminho à esquerda (Ctrl+O) e pressione Enter,\n"
                "ou passe o arquivo como argumento: tuidutor caminho/arquivo.po"
            )
        self.query_one("#empty-hint", Static).update(hint)
        self.query_one("#empty-hint", Static).display = True
        self._set_status(
            "a retorna · s aprova · w edita · d próximo · Ctrl+S salva · ? ajuda"
        )

        await self._refresh_recent()
        self._refresh_stats()
        self._update_title()
        self._update_editor_actions()
        if self.initial_path is not None:
            self.call_after_refresh(self.open_file, self.initial_path)
        if self.check_connection:
            self._check_libretranslate()

    def _configure_columns(self) -> None:
        """Distribui as colunas conforme o layout e a largura do terminal."""
        table = self.query_one("#entries", DataTable)
        if self.layout_mode == "termux":
            # Retrato: 4 colunas, sem a coluna de metadados.
            available = max(24, self.size.width - 2)
            fixed = 2 + 7 + 8  # índices/estado + padding das 4 colunas
            source_width = max(5, (available - fixed) // 2)
            table.add_column("#", key="index", width=2)
            table.add_column("Estado", key="state", width=7)
            table.add_column("Fonte", key="source", width=source_width)
            table.add_column("Tradução", key="target", width=source_width)
            return
        available = max(60, self.size.width - 34)
        fixed = 4 + 8 + 16 + 10  # colunas fixas + padding das 5 colunas
        source_width = max(18, (available - fixed) // 2)
        table.add_column("#", key="index", width=4)
        table.add_column("Estado", key="state", width=8)
        table.add_column("Fonte", key="source", width=source_width)
        table.add_column("Tradução", key="target", width=source_width)
        table.add_column("Tags / aval.", key="tags", width=16)

    def on_resize(self, event: events.Resize) -> None:
        # Em terminais estreitos, deixa só os botões essenciais; F5 continua ativo.
        button = next(iter(self.query("#btn-translate-edit")), None)
        if button is not None:
            button.display = event.size.width >= 96

    def on_unmount(self) -> None:
        if self._search_timer is not None:
            self._search_timer.stop()
            self._search_timer = None
        self.db.close()

    def _update_title(self) -> None:
        if self.doc is None:
            self.sub_title = "nenhum arquivo"
            return
        marker = " ● não salvo" if self.doc.dirty else ""
        self.sub_title = f"{self.doc.path.name}{marker}"

    # ------------------------------------------------------------------
    # Arquivo
    # ------------------------------------------------------------------
    async def open_file(self, path: str | Path) -> None:
        self._commit_editor()
        target = Path(path).expanduser()
        if self.doc is not None and self.doc.dirty:
            message = f"Descartar as alterações não salvas de {self.doc.path.name}?"
            self.push_screen(
                ConfirmScreen(message),
                partial(self._after_open_confirm, target),
            )
            return
        await self._open_path(target)

    async def _open_path(self, path: Path) -> None:
        if path.is_dir():
            candidates = sorted(path.glob("*.po")) + sorted(path.glob("*.pot"))
            if len(candidates) != 1:
                self.notify(
                    f"{len(candidates)} arquivo(s) .po/.pot em {path}; "
                    "informe o caminho completo.",
                    severity="warning",
                )
                return
            path = candidates[0]
        try:
            doc = PoDocument.load(path)
        except (OSError, ValueError) as exc:
            self.notify(
                f"Não foi possível abrir: {exc}", severity="error", markup=False
            )
            self._set_status(f"Erro ao abrir {path}: {exc}", error=True)
            return

        self.doc = doc
        self.meta = self.db.all_meta(doc.path)
        remembered = self.db.remembered_language(doc.path)
        detected = guess_target_language(doc.po, doc.path)
        language = self.force_target or remembered or detected or self.config.target
        self.config = self.config.with_target(language)
        self.db.set_setting("target_lang", language)
        self.db.record_file(doc.path, language)

        self.current_key = None
        self.tag_filter = None
        self.query_one("#search", Input).value = ""
        self.query_one("#state-filter", Select).value = "all"
        self.query_one("#path-input", Input).value = str(doc.path)
        self._refresh_tags()
        await self._refresh_recent()
        self._refresh_table()
        self._refresh_stats()
        self._update_title()
        self._update_editor_actions()
        if doc.stats().total == 0:
            self._set_empty("O arquivo não contém entradas traduzíveis.")
        self._set_status(
            f"{doc.path} · {doc.stats().total} entradas · destino {language}"
        )

    def action_reload_file(self) -> None:
        if self.doc is None:
            self.notify("Nenhum arquivo aberto.", severity="warning")
            return
        self._commit_editor()
        if self.doc.dirty:
            self.push_screen(
                ConfirmScreen("Descartar as alterações e recarregar o arquivo?"),
                self._after_reload_confirm,
            )
            return
        self.call_later(self._reload)

    def _after_open_confirm(self, target: Path, confirmed: bool | None) -> None:
        if confirmed:
            self.call_later(self._open_path, target)

    def _after_reload_confirm(self, confirmed: bool | None) -> None:
        if confirmed:
            self.call_later(self._reload)

    async def _reload(self) -> None:
        if self.doc is not None:
            await self._open_path(self.doc.path)

    def save_file(self) -> bool:
        self._commit_editor()
        if self.doc is None:
            self.notify("Nenhum arquivo aberto.", severity="warning")
            return False
        if not self.doc.dirty:
            self._set_status("Nada para salvar: o arquivo já está atualizado.")
            return True
        backup = self.db.get_bool("backup_on_save", True)
        try:
            result = self.doc.save(backup=backup)
        except OSError as exc:
            self.notify(f"Falha ao salvar: {exc}", severity="error", markup=False)
            self._set_status(f"Falha ao salvar: {exc}", error=True)
            return False
        self._update_title()
        self._update_editor_actions()
        extra = f" · backup {result.backup.name}" if result.backup else ""
        self._set_status(f"Arquivo salvo: {result.path}{extra}")
        self.notify("Arquivo .po salvo.", timeout=3)
        return True

    def action_save_file(self) -> None:
        self.save_file()

    # ------------------------------------------------------------------
    # Tabela, filtros e editor
    # ------------------------------------------------------------------
    def _visible_indices(self) -> list[int]:
        if self.doc is None:
            return []
        search = self.query_one("#search", Input).value.strip().casefold()
        state_filter = str(self.query_one("#state-filter", Select).value)
        tag_filter = self.tag_filter.casefold() if self.tag_filter else None
        result: list[int] = []
        for index, entry in enumerate(self.doc.entries):
            key = self.doc.row_key(index)
            meta = self.meta.get(key, EntryMeta())
            state = entry_state(entry, self.doc.plural_count)
            tags_cf = {tag.casefold() for tag in meta.tags}
            if tag_filter and tag_filter not in tags_cf:
                continue
            if state_filter == "untranslated" and state != STATE_UNTRANSLATED:
                continue
            if state_filter == "translated" and state != STATE_TRANSLATED:
                continue
            if state_filter == "fuzzy" and state != STATE_FUZZY:
                continue
            if state_filter == "tagged" and not meta.tags:
                continue
            if state_filter == "untagged" and meta.tags:
                continue
            if state_filter == "rated" and meta.rating == 0:
                continue
            if state_filter == "unrated" and meta.rating > 0:
                continue
            if search:
                parts = [
                    entry.msgid,
                    entry.msgid_plural or "",
                    entry.msgctxt or "",
                    *translation_values(entry, self.doc.plural_count),
                    *meta.tags,
                    meta.note,
                ]
                if search not in " ".join(parts).casefold():
                    continue
            result.append(index)
        return result

    def _state_cell(self, entry: polib.POEntry) -> Text:
        assert self.doc is not None
        state = entry_state(entry, self.doc.plural_count)
        label, color = STATE_CELLS[state]
        return Text(label, style=color)

    def _target_cell(self, entry: polib.POEntry) -> Text:
        assert self.doc is not None
        values = [
            value
            for value in translation_values(entry, self.doc.plural_count)
            if value.strip()
        ]
        if not values:
            return Text("—", style="dim")
        return Text(
            one_line(" | ".join(values)),
            no_wrap=True,
            overflow="ellipsis",
        )

    def _meta_cell(self, meta: EntryMeta) -> Text:
        text = Text()
        if meta.rating:
            text.append("★" * meta.rating, style="yellow")
        if meta.tags:
            if meta.rating:
                text.append(" ")
            text.append(one_line(", ".join(meta.tags), 60))
        if not meta.tags and not meta.rating and meta.note:
            text.append(one_line(meta.note, 60), style="dim")
        if not text:
            return Text("—", style="dim")
        text.no_wrap = True
        text.overflow = "ellipsis"
        return text

    def _cells(self, index: int, meta: EntryMeta) -> Sequence[Text | str]:
        assert self.doc is not None
        entry = self.doc.entry_at(index)
        cells: list[Text | str] = [
            Text(str(index + 1), style="dim", justify="right"),
            self._state_cell(entry),
            Text(
                one_line(entry.msgid),
                no_wrap=True,
                overflow="ellipsis",
            ),
            self._target_cell(entry),
            self._meta_cell(meta),
        ]
        if self.layout_mode == "termux":
            return cells[:4]
        return cells

    def _refresh_table(self, *, keep_key: str | None = None) -> None:
        if self.doc is None:
            return
        table = self.query_one("#entries", DataTable)
        selected = keep_key if keep_key is not None else self.current_key
        table.clear(columns=False)
        self.row_indices = {}
        visible = self._visible_indices()
        for index in visible:
            key = self.doc.row_key(index)
            self.row_indices[key] = index
            table.add_row(*self._cells(index, self.meta.get(key, EntryMeta())), key=key)
        if not visible:
            self._set_empty(
                "Nenhuma entrada corresponde aos filtros atuais.\n"
                "Ajuste a busca/estado ou clique em “limpar” nas tags."
            )
            self._update_editor_actions()
            return
        self._set_empty(None)
        target = (
            selected if selected in self.row_indices else self.doc.row_key(visible[0])
        )
        with suppress(Exception):  # pragma: no cover - tabela vazia
            table.move_cursor(row=table.get_row_index(target))
        self.call_later(self._ensure_selection, target)
        self._update_editor_actions()

    def _set_empty(self, message: str | None) -> None:
        hint = self.query_one("#empty-hint", Static)
        table = self.query_one("#entries", DataTable)
        editor = self.query_one("#editor", Vertical)
        if message is not None:
            hint.update(message)
            hint.display = True
            table.display = False
            editor.display = False
        elif self.doc is not None:
            hint.display = False
            table.display = True
            editor.display = self.current_key is not None
        else:
            hint.display = True
            table.display = False
            editor.display = False

    async def _ensure_selection(self, key: str) -> None:
        if self.doc is None:
            return
        if key not in self.row_indices:
            return
        if self.current_key != key:
            await self._load_entry(key)

    def _source_renderable(self, index: int, entry: polib.POEntry) -> Text:
        assert self.doc is not None
        text = Text()
        meta_bits: list[str] = [f"#{index + 1}"]
        if entry.flags:
            meta_bits.append("flags: " + ", ".join(entry.flags))
        if entry.occurrences:
            meta_bits.append(f"{len(entry.occurrences)} referência(s)")
        text.append("  ·  ".join(meta_bits), style="dim")
        text.append("\n\nmsgid", style="bold cyan")
        text.append("\n" + entry.msgid)
        if entry.msgctxt:
            text.append("\n\nmsgctxt", style="bold cyan")
            text.append("\n" + entry.msgctxt)
        if entry.msgid_plural:
            text.append("\n\nmsgid_plural", style="bold cyan")
            text.append("\n" + entry.msgid_plural)
        comments = entry.comment or entry.tcomment
        if comments:
            text.append("\n\n")
            text.append(one_line(comments, 400), style="dim italic")
        return text

    def _entry_meta_renderable(self, index: int, meta: EntryMeta) -> Text:
        assert self.doc is not None
        entry = self.doc.entry_at(index)
        state = entry_state(entry, self.doc.plural_count)
        label, color = STATE_CELLS[state]
        text = Text()
        text.append(f"Entrada #{index + 1}", style="bold")
        text.append("  ")
        text.append(label, style=color)
        if meta.rating:
            text.append("  ")
            text.append("★" * meta.rating, style="yellow")
        if meta.tags:
            text.append("  ")
            text.append(", ".join(meta.tags), style="magenta")
        if entry.linenum:
            text.append(f"  linha {entry.linenum}", style="dim")
        return text

    async def _render_forms(self, entry: polib.POEntry, *, focus: bool = False) -> None:
        assert self.doc is not None
        container = self.query_one("#translation-forms", VerticalScroll)
        await container.remove_children()
        values = translation_values(entry, self.doc.plural_count)
        nplurals = len(values) if entry.msgid_plural else 1
        widgets: list[Widget] = []
        for position in range(max(1, nplurals)):
            label = (
                "Tradução"
                if nplurals == 1
                else f"Forma plural {position + 1}/{nplurals}"
            )
            widgets.append(Label(label, classes="form-label"))
            widgets.append(
                TextArea(
                    values[position] if position < len(values) else "",
                    id=f"translation-{position}",
                    classes="translation-area",
                    soft_wrap=True,
                    tab_behavior="focus",
                    placeholder="Digite a tradução…",
                )
            )
        await container.mount_all(widgets)
        if focus:
            areas = list(self.query(TextArea))
            if areas:
                areas[0].focus()

    async def _load_entry(self, row_key: str, *, focus: bool = False) -> None:
        if self.doc is None:
            return
        index = self.doc.index_for_row_key(row_key)
        if index is None:
            return
        self.current_key = row_key
        entry = self.doc.entry_at(index)
        meta = self.meta.get(row_key, EntryMeta())
        await self._render_forms(entry, focus=focus)
        self.query_one("#source-info", Static).update(
            self._source_renderable(index, entry)
        )
        self.query_one("#entry-meta", Static).update(
            self._entry_meta_renderable(index, meta)
        )
        self.query_one("#tags-input", Input).value = ", ".join(meta.tags)
        self.query_one("#rating", Select).value = str(meta.rating)
        self.query_one("#note-input", Input).value = meta.note
        self.query_one("#editor", Vertical).display = True
        self._update_editor_actions()

    def _commit_editor(self) -> bool:
        if self.doc is None or self.current_key is None:
            return False
        index = self.doc.index_for_row_key(self.current_key)
        if index is None:
            return False
        areas = list(self.query(TextArea))
        if not areas:
            return False
        values = [area.text for area in areas]
        if not self.doc.set_translations(index, values):
            return False
        self._update_row(index)
        self._refresh_stats()
        self._update_title()
        self._update_editor_actions()
        self._set_status("Edição aplicada em memória — Ctrl+S grava o arquivo .po.")
        return True

    def _update_row(self, index: int) -> None:
        if self.doc is None:
            return
        key = self.doc.row_key(index)
        if key not in self.row_indices:
            return
        table = self.query_one("#entries", DataTable)
        meta = self.meta.get(key, EntryMeta())
        try:
            table.update_cell(key, "state", self._state_cell(self.doc.entry_at(index)))
            table.update_cell(
                key, "target", self._target_cell(self.doc.entry_at(index))
            )
            if self.layout_mode != "termux":
                table.update_cell(key, "tags", self._meta_cell(meta))
        except Exception:  # pragma: no cover - linha pode ter saído do filtro
            pass

    def _refresh_stats(self) -> None:
        widget = self.query_one("#stats", Static)
        if self.doc is None:
            widget.update(Text("Nenhum arquivo aberto.", style="dim"))
            return
        stats = self.doc.stats()
        meta_counts = self.db.counts(self.doc.path)
        text = Text()
        text.append(f"{stats.total}", style="bold")
        text.append(" entradas\n")
        text.append(f"✓ {stats.translated}", style="green")
        text.append("   ")
        text.append(f"◐ {stats.fuzzy}", style="yellow")
        text.append("   ")
        text.append(f"○ {stats.untranslated}", style="red")
        text.append("\n")
        text.append(f"{stats.progress:.0f}% traduzido", style="bold")
        text.append("\n")
        text.append(
            f"{meta_counts['tagged']} com tags · {meta_counts['rated']} avaliadas",
            style="dim",
        )
        widget.update(text)

    def _update_editor_actions(self) -> None:
        has_doc = self.doc is not None
        has_entry = has_doc and self.current_key is not None
        self.query_one("#btn-save", Button).disabled = not has_doc
        self.query_one("#btn-translate", Button).disabled = not has_entry
        self.query_one("#btn-translate-edit", Button).disabled = not has_entry
        self.query_one("#btn-apply", Button).disabled = not has_entry
        self.query_one("#btn-translate-all", Button).disabled = not has_doc
        self.query_one("#btn-next-pending", Button).disabled = not has_doc

    # ------------------------------------------------------------------
    # Metadados (tags, nota, avaliação)
    # ------------------------------------------------------------------
    def apply_meta(self) -> None:
        if self.doc is None or self.current_key is None:
            self.notify("Selecione uma entrada primeiro.", severity="warning")
            return
        index = self.doc.index_for_row_key(self.current_key)
        if index is None:
            return
        tags = normalize_tags(self.query_one("#tags-input", Input).value)
        try:
            rating = int(str(self.query_one("#rating", Select).value))
        except (TypeError, ValueError):
            rating = 0
        note = self.query_one("#note-input", Input).value
        meta = self.db.update_meta(
            self.doc.path,
            self.current_key,
            tags=tags,
            rating=rating,
            note=note,
        )
        self.meta[self.current_key] = meta
        self.query_one("#tags-input", Input).value = ", ".join(meta.tags)
        self.tag_counts = self.db.tag_counts(self.doc.path)
        self.call_later(self._refresh_tags)
        self._update_row(index)
        self._entry_meta_updated(index)
        self._refresh_stats()
        self._set_status(
            f"Metadados salvos: {len(meta.tags)} tag(s), avaliação {meta.rating}/5."
        )

    def _entry_meta_updated(self, index: int) -> None:
        if self.doc is None or self.current_key is None:
            return
        meta = self.meta.get(self.current_key, EntryMeta())
        self.query_one("#entry-meta", Static).update(
            self._entry_meta_renderable(index, meta)
        )
        self.query_one("#editor", Vertical).display = True

    def action_apply_meta(self) -> None:
        self.apply_meta()

    def action_approve_current(self) -> None:
        """Confirma a tradução atual e remove a marca fuzzy."""
        if self.doc is None or self.current_key is None:
            self.notify("Selecione uma entrada primeiro.", severity="warning")
            return
        if self._translation_running():
            self.notify(
                "Cancele a tradução em andamento (Esc) antes de aprovar.",
                severity="warning",
            )
            return
        index = self.doc.index_for_row_key(self.current_key)
        if index is None:
            return
        self._commit_editor()
        entry = self.doc.entry_at(index)
        if not is_translated(entry, self.doc.plural_count):
            self.notify(
                "Preencha a tradução antes de aprovar.",
                severity="warning",
            )
            self._set_status("Nada para aprovar: a tradução está vazia.")
            return
        self.apply_meta()
        removed = self.doc.set_fuzzy(index, False)
        self._update_row(index)
        self._refresh_stats()
        self._update_title()
        self._entry_meta_updated(index)
        self._refresh_table(keep_key=self.current_key)
        detail = " Marca fuzzy removida." if removed else ""
        self._set_status(
            f"Entrada #{index + 1} aprovada.{detail} Pressione d para avançar."
        )
        self.notify("Entrada aprovada.", timeout=3)

    def action_toggle_fuzzy(self) -> None:
        self._commit_editor()
        if self.doc is None or self.current_key is None:
            return
        index = self.doc.index_for_row_key(self.current_key)
        if index is None:
            return
        entry = self.doc.entry_at(index)
        enabled = FUZZY_FLAG not in entry.flags
        if self.doc.set_fuzzy(index, enabled):
            self._update_row(index)
            self._refresh_stats()
            self._update_title()
            self._entry_meta_updated(index)
            self._refresh_table(keep_key=self.current_key)
            self._set_status(
                "Marcada como fuzzy." if enabled else "Marca fuzzy removida."
            )

    # ------------------------------------------------------------------
    # Tradução automática
    # ------------------------------------------------------------------
    def action_translate_current(self) -> None:
        if self.doc is None or self.current_key is None:
            self.notify("Selecione uma entrada primeiro.", severity="warning")
            return
        if self._translation_running():
            self.notify(
                "Já existe uma tradução em andamento (Esc para cancelar).",
                severity="warning",
            )
            return
        self._commit_editor()
        assert self.current_key is not None
        self.translate_worker = cast(
            Worker[Any], self._translate_entry(self.current_key)
        )

    def action_translate_and_edit(self) -> None:
        if self.doc is None or self.current_key is None:
            self.notify("Selecione uma entrada primeiro.", severity="warning")
            return
        if self._translation_running():
            self.notify(
                "Já existe uma tradução em andamento (Esc para cancelar).",
                severity="warning",
            )
            return
        self._commit_editor()
        assert self.current_key is not None
        self.translate_worker = cast(
            Worker[Any],
            self._translate_entry(self.current_key, focus_after=True),
        )

    @work(exclusive=True, group="translate", exit_on_error=False)
    async def _translate_entry(self, row_key: str, focus_after: bool = False) -> None:
        if self.doc is None:
            return
        index = self.doc.index_for_row_key(row_key)
        if index is None:
            return
        doc = self.doc
        entry = doc.entry_at(index)
        texts = source_texts(entry, doc.plural_count)
        self._set_status("Traduzindo com LibreTranslate…")
        try:
            async with LibreTranslateClient(self.config) as client:
                values = await self._translate_texts(client, texts)
        except TranslateError as exc:
            self.notify(str(exc), severity="error", timeout=8, markup=False)
            self._set_status(str(exc), error=True)
            return
        if self.doc is not doc:
            return
        index = doc.index_for_row_key(row_key)
        if index is None:
            return
        if doc.set_translations(index, values):
            if self.db.get_bool("fuzzy_after_mt", True):
                doc.set_fuzzy(index, True)
            self._update_row(index)
            self._refresh_stats()
            self._update_title()
            if row_key == self.current_key:
                await self._load_entry(row_key, focus=focus_after)
            self._refresh_table(keep_key=self.current_key)
            if focus_after:
                self.action_focus_translation()
                self._set_status(
                    "Tradução aplicada — revise/edite e use Ctrl+S para gravar."
                )
            else:
                self._set_status("Tradução automática aplicada (marcada como fuzzy).")
            self.notify("Tradução aplicada.", timeout=3)
        else:
            self._set_status("A tradução retornou igual ao texto atual.")

    def action_translate_pending(self) -> None:
        if self.doc is None:
            self.notify("Abra um arquivo .po primeiro.", severity="warning")
            return
        if self._translation_running():
            self.notify(
                "Já existe uma tradução em andamento (Esc para cancelar).",
                severity="warning",
            )
            return
        self._commit_editor()
        visible = self._visible_indices()
        assert self.doc is not None
        candidates = [
            index
            for index in visible
            if not is_translated(self.doc.entry_at(index), self.doc.plural_count)
        ]
        if not candidates:
            self.notify(
                "Nenhuma entrada sem tradução no filtro atual.",
                severity="warning",
            )
            return
        self.batch_worker = cast(Worker[Any], self._translate_pending(candidates))

    @work(exclusive=True, group="translate", exit_on_error=False)
    async def _translate_pending(self, indices: list[int]) -> None:
        if self.doc is None:
            return
        doc = self.doc
        progress = self.query_one("#progress", ProgressBar)
        progress.display = True
        progress.update(total=len(indices), progress=0)
        self._set_editor_enabled(False)
        done = 0
        failures = 0
        delay = max(0.0, self.config.delay)
        try:
            async with LibreTranslateClient(self.config) as client:
                for position, index in enumerate(indices, start=1):
                    if self.doc is not doc:
                        break
                    if index >= len(doc.entries):
                        continue
                    entry = doc.entry_at(index)
                    try:
                        values = await self._translate_texts(
                            client, source_texts(entry, doc.plural_count)
                        )
                    except TranslateError as exc:
                        failures += 1
                        self.notify(str(exc), severity="error", timeout=8, markup=False)
                        break
                    if doc.set_translations(index, values):
                        if self.db.get_bool("fuzzy_after_mt", True):
                            doc.set_fuzzy(index, True)
                        done += 1
                        self._update_row(index)
                    progress.update(progress=position)
                    if delay:
                        await asyncio.sleep(delay)
        except asyncio.CancelledError:
            self._set_status("Tradução em lote cancelada.")
            raise
        finally:
            progress.display = False
            self._set_editor_enabled(True)
            if self.doc is doc:
                current = self.current_key
                self._refresh_stats()
                self._update_title()
                self._refresh_table(keep_key=current)
                if current is not None and doc.index_for_row_key(current) is not None:
                    await self._load_entry(current)
        self._set_status(
            f"Lote concluído: {done} entrada(s) traduzida(s)"
            + (f", {failures} falha(s)." if failures else ".")
        )
        self.notify(
            f"Lote concluído: {done} traduzida(s)"
            + (f", {failures} falha(s)" if failures else ""),
            timeout=5,
        )

    async def _translate_texts(
        self, client: LibreTranslateClient, texts: Sequence[str]
    ) -> list[str]:
        results: list[str | None] = [None] * len(texts)
        missing: list[tuple[int, str]] = []
        source = self.config.source
        target = self.config.target
        for position, text in enumerate(texts):
            if not text.strip():
                results[position] = ""
                continue
            cached = self.db.get_cached_translation(
                text, source, target, "libretranslate"
            )
            if cached is not None:
                results[position] = cached
            else:
                missing.append((position, text))
        if missing:
            translated = await client.translate_many(
                [text for _, text in missing],
                source=source,
                target=target,
            )
            for (position, text), value in zip(missing, translated, strict=True):
                results[position] = value
                self.db.cache_translation(text, value, source, target)
        return [value or "" for value in results]

    def _set_editor_enabled(self, enabled: bool) -> None:
        for area in self.query(TextArea):
            area.disabled = not enabled
        self.query_one("#tags-input", Input).disabled = not enabled
        self.query_one("#note-input", Input).disabled = not enabled
        self.query_one("#rating", Select).disabled = not enabled
        self.query_one("#btn-apply", Button).disabled = not enabled
        self.query_one("#btn-translate", Button).disabled = not enabled
        self.query_one("#btn-translate-edit", Button).disabled = not enabled
        self.query_one("#btn-translate-all", Button).disabled = not enabled
        self.query_one("#btn-next-pending", Button).disabled = not enabled

    def _translation_running(self) -> bool:
        return any(
            worker is not None and worker.is_running
            for worker in (self.batch_worker, self.translate_worker)
        )

    def action_cancel_worker(self) -> None:
        cancelled = False
        for worker in (self.batch_worker, self.translate_worker):
            if worker is not None and worker.is_running:
                worker.cancel()
                cancelled = True
        if cancelled:
            self._set_status("Cancelando tradução…")
            return
        # Sem tradução em andamento, Esc devolve o foco à lista para
        # permitir navegar e aprovar com as teclas a/s/w/d.
        table = self.query_one("#entries", DataTable)
        if self.current_key is not None and table.display:
            table.focus()

    def _check_libretranslate(self) -> None:
        self._check_lt()

    @work(exclusive=True, group="ping", exit_on_error=False)
    async def _check_lt(self) -> None:
        widget = self.query_one("#lt-status", Static)
        widget.update(Text("LibreTranslate: verificando…", style="dim"))
        config = replace(self.config, timeout=5.0)
        try:
            async with LibreTranslateClient(config) as client:
                languages = await client.languages()
        except TranslateError:
            widget.update(Text("LibreTranslate: offline (Ctrl+,)", style="red"))
        else:
            widget.update(
                Text(
                    f"LibreTranslate: online · {len(languages)} idiomas",
                    style="green",
                )
            )

    # ------------------------------------------------------------------
    # Configurações, ajuda e saída
    # ------------------------------------------------------------------
    def action_settings(self) -> None:
        self.push_screen(SettingsScreen(self.config), self._apply_settings)

    def _apply_settings(self, config: TranslateConfig | None) -> None:
        if config is None:
            return
        self.config = config
        self.db.set_setting("lt_url", config.url)
        self.db.set_setting("lt_api_key", config.api_key)
        self.db.set_setting("source_lang", config.source)
        self.db.set_setting("target_lang", config.target)
        self.db.set_setting("batch_delay", str(config.delay))
        self._set_status("Configurações salvas.")
        self._check_libretranslate()

    def action_help(self) -> None:
        self.push_screen(HelpScreen())

    async def action_quit(self) -> None:
        self._commit_editor()
        if self.doc is not None and self.doc.dirty:
            self.push_screen(QuitScreen(), self._handle_quit_result)
        else:
            self.exit()

    def _handle_quit_result(self, result: str | None) -> None:
        if result == "save":
            if self.save_file():
                self.exit()
        elif result == "discard":
            self.exit()

    # ------------------------------------------------------------------
    # Navegação e foco
    # ------------------------------------------------------------------
    def action_focus_open(self) -> None:
        self.query_one("#path-input", Input).focus()

    def action_focus_search(self) -> None:
        self.query_one("#search", Input).focus()

    def action_focus_translation(self) -> None:
        areas = list(self.query(TextArea))
        if areas:
            areas[0].focus()
        else:
            self.notify("Selecione uma entrada primeiro.", severity="warning")

    def action_next_entry(self) -> None:
        self._move_cursor(1)

    def action_previous_entry(self) -> None:
        self._move_cursor(-1)

    def action_next_pending(self) -> None:
        self._move_to_pending(1)

    def action_previous_pending(self) -> None:
        self._move_to_pending(-1)

    def action_apply_and_next(self) -> None:
        if self.doc is None or self.current_key is None:
            self.notify("Selecione uma entrada primeiro.", severity="warning")
            return
        self._commit_editor()
        self.apply_meta()
        self._refresh_table(keep_key=self.current_key)
        self._move_to_pending(1)

    def _move_to_pending(self, delta: int) -> None:
        """Pula para a próxima entrada vazia ou fuzzy na ordem visível."""
        if self.doc is None:
            self.notify("Abra um arquivo .po primeiro.", severity="warning")
            return
        table = self.query_one("#entries", DataTable)
        if table.row_count == 0 or not table.display:
            return
        self._commit_editor()
        total = table.row_count
        start = table.cursor_row
        for step in range(1, total + 1):
            row = (start + delta * step) % total
            key = table.coordinate_to_cell_key(Coordinate(row, 0)).row_key.value
            index = self.row_indices.get(key) if key is not None else None
            if index is None:
                continue
            state = entry_state(self.doc.entry_at(index), self.doc.plural_count)
            if state == STATE_TRANSLATED:
                continue
            table.move_cursor(row=row)
            table.focus()
            label = "vazia" if state == STATE_UNTRANSLATED else "fuzzy"
            self._set_status(
                f"Entrada #{index + 1} ({label}) — w editar · s aprovar · d próximo."
            )
            return
        self.notify(
            "Nenhuma entrada pendente no filtro atual.",
            severity="warning",
        )
        self._set_status("Todas as entradas visíveis já estão traduzidas.")

    def _move_cursor(self, delta: int) -> None:
        table = self.query_one("#entries", DataTable)
        if table.row_count == 0 or not table.display:
            return
        row = (table.cursor_row + delta) % table.row_count
        table.move_cursor(row=row)
        table.focus()

    # ------------------------------------------------------------------
    # Eventos de widgets
    # ------------------------------------------------------------------
    @on(DataTable.RowHighlighted, "#entries")
    async def _row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        # Ignora eventos atrasados de linhas que já não são o cursor atual
        # (a tabela emite um highlight transitório ao ser reconstruída).
        if event.cursor_row != event.data_table.cursor_row:
            return
        row_key = event.row_key.value
        if row_key is None or row_key == self.current_key:
            return
        self._commit_editor()
        await self._load_entry(row_key)

    @on(DataTable.RowSelected, "#entries")
    async def _row_selected(self, event: DataTable.RowSelected) -> None:
        if event.cursor_row != event.data_table.cursor_row:
            return
        row_key = event.row_key.value
        if row_key is None:
            return
        if row_key != self.current_key:
            self._commit_editor()
            await self._load_entry(row_key)
        areas = list(self.query(TextArea))
        if areas:
            areas[0].focus()

    @on(Button.Pressed)
    async def _button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id
        if button_id == "btn-open":
            await self._open_from_input()
        elif button_id == "btn-save":
            self.save_file()
        elif button_id == "btn-translate":
            self.action_translate_current()
        elif button_id == "btn-translate-edit":
            self.action_translate_and_edit()
        elif button_id == "btn-translate-all":
            self.action_translate_pending()
        elif button_id == "btn-next-pending":
            self.action_next_pending()
        elif button_id == "btn-apply":
            self.apply_meta()
        elif button_id == "btn-settings":
            self.action_settings()
        elif button_id == "btn-help":
            self.action_help()
        elif button_id == "btn-clear-filter":
            self._clear_filters()

    @on(Input.Submitted)
    async def _input_submitted(self, event: Input.Submitted) -> None:
        input_id = event.input.id
        if input_id == "path-input":
            await self._open_from_input()
        elif input_id in {"tags-input", "note-input"}:
            self.apply_meta()
        elif input_id == "search":
            self.query_one("#entries", DataTable).focus()

    @on(Input.Changed, "#search")
    def _search_changed(self) -> None:
        if self._search_timer is not None:
            self._search_timer.stop()
        self._search_timer = self.set_timer(0.2, self._apply_search)

    def _apply_search(self) -> None:
        if self.doc is None or not self.is_running:
            return
        try:
            screen = self.screen
        except ScreenStackError:
            return
        if not screen.is_attached:
            return
        self._commit_editor()
        self._refresh_table(keep_key=self.current_key)

    @on(Select.Changed, "#state-filter")
    def _state_filter_changed(self) -> None:
        self._commit_editor()
        self._refresh_table(keep_key=self.current_key)

    @on(ListView.Selected, "#tags")
    async def _tag_selected(self, event: ListView.Selected) -> None:
        if self.doc is None or not (0 <= event.index < len(self.tag_counts)):
            return
        self._commit_editor()
        chosen = self.tag_counts[event.index][0]
        if self.tag_filter and self.tag_filter.casefold() == chosen.casefold():
            self.tag_filter = None
        else:
            self.tag_filter = chosen
        self._refresh_tags()
        self._refresh_table(keep_key=self.current_key)
        filter_label = self.tag_filter or "todas"
        self._set_status(f"Filtro de tag: {filter_label}")

    @on(ListView.Selected, "#recent")
    async def _recent_selected(self, event: ListView.Selected) -> None:
        if 0 <= event.index < len(self.recent_paths):
            await self.open_file(self.recent_paths[event.index])

    async def _open_from_input(self) -> None:
        raw = self.query_one("#path-input", Input).value.strip()
        if not raw:
            self.notify("Informe o caminho de um arquivo .po.", severity="warning")
            return
        await self.open_file(Path(raw).expanduser())

    def _clear_filters(self) -> None:
        self.tag_filter = None
        self.query_one("#search", Input).value = ""
        self.query_one("#state-filter", Select).value = "all"
        self._refresh_tags()
        self._refresh_table(keep_key=self.current_key)
        self._set_status("Filtros limpos.")

    async def _refresh_recent(self) -> None:
        recent = self.query_one("#recent", ListView)
        await recent.clear()
        rows = self.db.recent_files(8)
        self.recent_paths = [Path(row["path"]) for row in rows]
        items: list[ListItem] = []
        for row in rows:
            path = Path(row["path"])
            label = Text(path.name, style="bold")
            label.append(f"\n{path.parent}", style="dim")
            items.append(ListItem(Label(label)))
        if items:
            await recent.extend(items)
        else:
            await recent.append(ListItem(Label(Text("nenhum ainda", style="dim"))))

    def _refresh_tags(self) -> None:
        tags_widget = self.query_one("#tags", ListView)
        self.call_later(self._populate_tags, tags_widget)

    async def _populate_tags(self, tags_widget: ListView) -> None:
        await tags_widget.clear()
        if self.doc is None:
            return
        self.tag_counts = self.db.tag_counts(self.doc.path)
        items: list[ListItem] = []
        active = self.tag_filter.casefold() if self.tag_filter else None
        for tag, count in self.tag_counts:
            label = Text(tag)
            if active is not None and tag.casefold() == active:
                label.stylize("bold reverse")
            label.append(f"  {count}", style="dim")
            items.append(ListItem(Label(label)))
        if not items:
            items.append(ListItem(Label(Text("sem tags", style="dim"))))
        await tags_widget.extend(items)

    def _set_status(self, message: str, *, error: bool = False) -> None:
        status = self.query_one("#status", Static)
        status.update(Text(message, style="red" if error else ""))
