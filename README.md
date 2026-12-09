# tuidutor

TUI para **visualizar, traduzir, editar e avaliar** arquivos `.po` do GNU
gettext, com tradução automática opcional via [LibreTranslate](https://libretranslate.com/)
e metadados (tags, nota e avaliação de 0 a 5) guardados em SQLite.

```
┌────────────────────────────────────────────────────────────────────┐
│ tuidutor                       pt_BR.po ● não salvo                 │
├──────────────────┬─────────────────────────────────────────────────┤
│ Arquivo PO       │  #  Estado       Fonte          Tradução   Tags  │
│ [caminho.po  ]   │  1  ✓ traduzido Hello, world!   Olá, mundo!      │
│ Recentes         │  2  ○ vazio     About this…     —               │
│ ✓ 3  ◐ 1  ○ 2    │  3  ◐ fuzzy     Save (menu)     Salvar    ui    │
│ Busca / Estado   │  ...                                            │
│ Tags             ├─────────────────────────────────────────────────┤
│ #ui #revisar     │  Entrada #3 · ◐ fuzzy · ★★★★                    │
│                  │  msgid / msgctxt                                │
│                  │  [ tradução editável                     ]      │
│                  │  [tags          ] [★★★] [Aplicar]                │
└──────────────────┴─────────────────────────────────────────────────┘
```

## Recursos

- Lista todas as entradas do PO com estado (`traduzido`, `fuzzy`, `vazio`),
  origem, tradução, tags e avaliação.
- Painel de edição com suporte a **plural** (`msgstr[0]`, `msgstr[1]`, …) e
  número de formas detectado pelo cabeçalho `Plural-Forms`.
- Tradução da entrada atual (`Ctrl+T`) ou em lote (`Ctrl+B`) com
  LibreTranslate, incluindo cache em SQLite e marcação automática como
  `fuzzy`.
- Fluxo **traduzir + editar** (`F5`) que aplica a tradução e já posiciona o
  cursor no editor para revisão manual.
- Navegação rápida entre itens não OK (`F8`/`F9`) e atalho para aplicar e
  pular ao próximo pendente (`Ctrl+Enter`).
- Tags livres, nota de revisão e avaliação de 0 a 5 estrelas persistidas
  imediatamente no SQLite.
- Filtros por texto, estado e tag; estatísticas de progresso em tempo real.
- Gravação atômica do `.po`, com backup automático com timestamp.
- Tela de configurações (`Ctrl+,`) para URL/chave do LibreTranslate, idiomas e
  intervalo entre requisições.
- Verificação opcional de conectividade com o LibreTranslate na inicialização.

## Instalação

Requer Python 3.11+ e [uv](https://docs.astral.sh/uv/).

```bash
git clone <este-repo> tuidutor
cd tuidutor
uv sync
uv run tuidutor examples/pt_BR.po
```

Ou instale como ferramenta:

```bash
uv tool install .
tuidutor caminho/para/messages.po
```

### LibreTranslate

O aplicativo funciona sem o LibreTranslate (edição, tags e avaliação são
locais). Para tradução automática, suba uma instância:

```bash
docker run -p 5000:5000 libretranslate/libretranslate
```

Depois confira em **Config** (`Ctrl+,`) se a URL é `http://localhost:5000`.
Instâncias públicas podem exigir chave de API. A verificação de conexão é
feita ao abrir o app e aparece no rodapé da barra lateral.

## Uso

Abra um arquivo pela linha de comando, pelo campo de caminho da barra lateral
(`Ctrl+O`, Enter) ou pela lista de recentes.

| Atalho | Ação |
| --- | --- |
| `Ctrl+O` | Focar o campo de caminho do `.po` |
| `Ctrl+S` | Gravar o arquivo (com backup) |
| `Ctrl+T` | Traduzir a entrada atual |
| `Ctrl+B` | Traduzir em lote as entradas sem tradução visíveis |
| `Ctrl+N` / `Ctrl+P` | Próxima / anterior |
| `F8` / `Ctrl+J` | Próximo item não OK (vazio ou `fuzzy`) |
| `F9` / `Ctrl+L` | Item não OK anterior |
| `Ctrl+K` | Buscar |
| `F2` | Focar o editor de tradução (edição manual) |
| `F5` | Traduzir e editar manualmente |
| `Ctrl+Enter` | Aplicar tradução/tags e ir ao próximo não OK |
| `F3` | Alternar marca `fuzzy` |
| `F4` | Aplicar tags, avaliação e nota |
| `Ctrl+,` | Configurações |
| `Esc` | Cancelar tradução em andamento |
| `?` | Ajuda |
| `Q` | Sair |

A edição é aplicada ao documento em memória ao trocar de linha, traduzir,
aplicar metadados ou salvar. O título mostra `● não salvo` enquanto houver
alterações pendentes. Ao sair com alterações, o app pergunta se deseja salvar.

Para revisar rápido, use `F8` para saltar direto ao próximo item vazio ou
`fuzzy`, `F5` para traduzir e já editar o resultado, e `Ctrl+Enter` para
aplicar a tradução/tags e avançar automaticamente ao próximo pendente.

### Tags e avaliação

Tags são separadas por vírgula (ou ponto e vírgula), normalizadas e sem
duplicatas. A avaliação vai de 0 (sem avaliação) a 5 estrelas. Ao clicar em
**Aplicar** (ou `F4`), os dados vão para o SQLite na hora — independentemente
de salvar o `.po`. Clicar em uma tag na barra lateral filtra as entradas.

O banco fica em `$XDG_DATA_HOME/tuidutor/tuidutor.sqlite3` (por padrão
`~/.local/share/tuidutor/tuidutor.sqlite3`) e guarda:

- arquivos recentes e idioma de destino por arquivo;
- tags, nota e avaliação por entrada (chave estável baseada em
  `msgctxt` + `msgid` + `msgid_plural`);
- configurações do LibreTranslate;
- cache das traduções automáticas.

Use `--db caminho.sqlite3` para um banco alternativo.

## Estrutura

```
src/tuidutor/
├── app.py         # App Textual, telas e atalhos
├── app.tcss       # estilos
├── db.py          # SQLite (tags, notas, avaliações, cache)
├── po.py          # leitura/edição/gravação de PO (polib)
├── translate.py   # cliente assíncrono do LibreTranslate
└── __main__.py    # CLI
tests/             # testes de domínio, banco, cliente HTTP e app
examples/pt_BR.po  # catálogo de exemplo
```

## Desenvolvimento

```bash
uv sync
uv run ruff check .
uv run ruff format --check .
uv run ty check
uv run pytest
```

O `ty` é o verificador de tipos da Astral e o `ruff` cuida de lint e
formatação. Ambos estão no grupo de dependências `dev`; as configurações ficam
no `pyproject.toml`.

## Notas e limitações

- O número de formas plurais vem de `Plural-Forms` no cabeçalho; se ausente,
  usa 2 (ou o maior `msgstr_plural` encontrado).
- Entradas obsoletas (`#~`) não aparecem na tabela.
- Tags, notas e avaliações são vinculadas ao caminho do arquivo e à chave
  estável da entrada. Renomear o `.po` ou alterar `msgid`/`msgctxt` desassocia
  os metadados antigos.
- A tradução de plurais usa `msgid` para a primeira forma e `msgid_plural` para
  as demais — um heurística adequada para a maioria dos catálogos.
- Arquivos `.pot` podem ser abertos e traduzidos para gerar um `.po`.
