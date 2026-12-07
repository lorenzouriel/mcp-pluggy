# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A read-only MCP server over the [Pluggy](https://docs.pluggy.ai) API (Open Finance Brasil),
exposing nine tools that return a person's bank, card, investment and loan data. The design
rule, stated in the README: **thin tools hand back data; the model does the analysis.** No
server-side aggregation, categorisation or deduplication.

## Commands

```bash
uv sync                                   # install; recreates .venv
uv run pytest                             # 498 tests, no credentials or network needed
uv run pytest tests/test_loans.py         # one file
uv run pytest tests/test_config.py::test_the_package_root_is_the_project_root
uv run pytest -k "footer and not loans"   # by expression
uv run pluggy-mcp                         # stdio server; waits for a client, so it looks idle
```

There is no lint config in `pyproject.toml`. If `ruff` finds rules beyond its defaults
(UP, ISC, FURB, PYI…), it is reading a config from outside this repository, and most findings
predate any given change — measure against a worktree at the previous commit before claiming a
regression.

## Architecture

Three layers, and the dependency arrow only points one way:

| Layer | Contents | May import |
|---|---|---|
| `core/` | `client.py`, `config.py`, `fields.py` | nothing in the package |
| `tools/` | one module per MCP tool | `core`, and sibling tools for their row types |
| `server.py` | MCP wiring and tool registration | both halves |

`tests/test_server.py::test_no_two_modules_export_the_same_name_into_the_server` parses
`server.py`'s AST to catch two modules exporting one name, where the later import silently
wins.

### Every tool module has the same shape

A row dataclass, a `XFetch` result dataclass, `async fetch_x(...)`, `render_x(fetch) -> str`,
then private `_parse`, `_footer` and formatters. **`fetch_*` does the network and `render_*` is
pure**, which is why the whole suite runs without credentials: rendering is tested against
hand-built `XFetch` objects.

Keep `_footer`, `_parse`, `_text`, `_money` and `_currency_lines` per-module. They look shared
and are not — `_money` has three different implementations across the tools, and merging it
would change what two of them print. Only genuinely identical helpers live in
`core/fields.py` (`number`, `day`) and `core/client.py` (`api_error_text`), and tool modules
import them aliased to their old private names (`number as _number`) because
`accounts._money` and `transactions._installment` both keep a local called `number` that a
bare import would shadow.

### The read-only guarantee is three independent layers

In `core/client.py`, and the reason this server can be pointed at real accounts:

1. `READABLE_PATHS` — an allowlist of regexes; anything unmatched raises `PathNotAllowed`.
2. `FORBIDDEN_SUBSTRINGS` — `payment`, `pix`, `transfer`, `consent`, `identity` and friends are
   rejected even if a path would otherwise match. Both checks always run, on the path with the
   query stripped (an opaque cursor can contain a forbidden substring by chance).
3. `_request` hard-codes GET and is the only method that issues a request.

`tests/test_allowlist.py` guards this. Do not add a write path, a non-GET method, or a tool
that reaches a money-moving or PII surface.

### Output is TSV plus footers that state the traps

The footers are not decoration — they carry the measured caveats that keep a reader from
computing a confident wrong answer, and they are asserted by tests. Any new tool is expected
to do the same. The invariants already encoded:

- **Card amounts are signed opposite to bank amounts.** `amount` is always a magnitude and
  `flow` is `out`/`in`. Never pass Pluggy's sign through.
- **Never blend accounts or currencies.** A card bill paid from checking appears twice, and a
  BRL card carries foreign purchases with no exchange rate anywhere in the data.
- **Investment gain is `balance + taxes - invested`.** `balance` is net of provisioned tax, so
  `balance - invested` understates the gain by the whole tax column (~20% of it on real data).
- **A loan's debt is `outstanding`, never `scheduled_remaining`**, which carries unaccrued
  interest; and `contracted` on a revolving limit is a limit, not borrowed money.
- **A category filter never reaches that category's children**, so a parent with no rows of its
  own returns nothing while its subtree holds hundreds — indistinguishable from a misspelling.
- **A row ceiling (default 800) prints a `TRUNCATED` warning** telling the reader not to sum.
  `/v2` cursor endpoints return no total, so the real count cannot be reported.

### server.py

Tools are registered with `@mcp.tool(..., annotations=READ_ONLY)`. The docstring *is* the
tool description the model sees, which is why they are long and say when to call the tool.

`_State` builds credentials, config and the client lazily on first use, so a setup mistake
reaches the model as a readable tool error instead of killing the server at startup.

**Only `ToolError` carries its message to the model** — every other exception arrives as a bare
"Error executing tool", hiding exactly the setup mistakes the text explains. Raise `ToolError`.

### SDK quirks (mcp 2.3.0)

`MCPServer` replaced `FastMCP`, which is gone. Fields are snake_case: `ToolAnnotations` takes
them, and a client reads `tool.input_schema` and `result.is_error`, not the camelCase spellings
in much of the published documentation.

## Configuration

| | |
|---|---|
| Credentials | `PLUGGY_CLIENT_ID`, `PLUGGY_CLIENT_SECRET`, from the real environment or a gitignored `.env` **at the repository root only** |
| Item ids | `config/config.yml` (gitignored); `config/config.example.yml` is the template |
| Overrides | `PLUGGY_MCP_ENV` (replaces the `.env` path), `PLUGGY_MCP_CONFIG`, `MCP_MAX_ROWS` |

Credentials never go in `config.yml`, and the real environment wins over the file.

`config.yml` is optional in the code and necessary in practice: with no item ids the server
asks Pluggy which connections exist, and on a personal account `GET /v2/items` answers `200`
with an **empty list** while those items read fine one by one. Discovery then sees nothing and
cannot tell that it is seeing nothing, so a bank connected later is invisible with no error.
Pluggy issues one item per *bank*, not per account.

`core/config.py` derives `_PACKAGE_ROOT` by counting parent directories, so **moving that file
changes where the `.env` and `config.yml` are looked for, silently**. That already happened
once: the resulting `load_config()` returned zero items with no error and all 497 tests passed,
because every other test in `test_config.py` patches `_PACKAGE_ROOT` or derives its paths from
`tests/`. `test_the_package_root_is_the_project_root` now pins it against the directory holding
`pyproject.toml`. Do not weaken that test.

## Testing conventions

An autouse `_clear_env` fixture in `conftest.py` deletes the real credential variables and
points `PLUGGY_MCP_ENV` at a non-existent path, so a developer's own `.env` cannot change a
result; tests about `.env` set it themselves. Network behaviour is tested against a stubbed
transport, auth refresh and pagination included.

Tests name the behaviour they pin, often with the reason in the test name or a docstring
(`test_the_nearer_dotenv_wins`, `test_the_example_config_exists` explaining that without it the
next test passes while testing nothing). Follow that.

## Working in this repository

**A hook blocks any Bash command whose text names a `.env` path**, and `permissions.deny`
blocks Read/Edit of `.env*`. This includes `.env.example`, even though the hook's own message
recommends it. Do not route around it with globs or constructed strings — hand the user the
command instead. It is configured in `.claude/settings.json`.

`PLAN.md` and `DESIGN.md` were deleted; the README is the only prose documentation, and
nothing should link to those files again.

Two project skills live in `.claude/skills/`, both written in Portuguese: `conectar-pluggy`
(connecting banks and obtaining credentials) and `perfil-financeiro` (an interview that builds
a `profile/` of what Open Finance cannot answer — income, fixed bills, budget, goals).

`.gitignore` treats several things as one person's financial data and keeps them out of git:
`config/config.yml`, any `.env`, `**/profile/*.yml`, `*.ofx`/`*.qfx`, and `reports/`. Anything
generated from live data belongs in `reports/`.

Commit messages here are a short declarative subject with the reason attached
("`list_categories`, because a parent matches none of its children"), and a body that records
what was measured.
