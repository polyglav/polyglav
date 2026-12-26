# Polyglav - Agent Guide

## Project

A terminal-based **agentic REPL core**. The model is the planner. The tool registry is how it acts. It is a zero-dependency Python app (`stdlib only`) built around a **single agent loop**: one SSE stream per turn where the model either emits content or requests tool calls, which the loop executes and feeds back until the model answers.

Multi-provider chat, web search, sessions, slash commands, machine access, roles and delegation, and plugins are all capabilities on top of that core.

## Tech Stack

- Python >=3.11, **stdlib only** (no external dependencies)
- `readline` - input history + tab completion for slash commands
- `urllib.request` - HTTP + SSE streaming
- `urllib.error` - HTTP error handling
- `json` / `pathlib` / `os` - config and session storage

## Architecture: Agentic Core

The agentic core has three layers:

1. **Agent loop** (`engine.py`) - the headless core. Each turn runs a single streaming request. The provider's `chat()` is a generator yielding events, and the engine reacts:
   - `thinking` / `token` - streamed to the sink (`UISink`), `ReplUI` renders ANSI thinking + optional markdown, `HeadlessUI` logs to stderr / buffers for JSON
   - `tool_calls` - append the assistant message, execute each call, append `tool` results, then continue the loop
   - `error` - record + print and bail
   - `done` - persist the assistant message (timestamp/duration/model) and stop

   One stream, one round trip when no tools are used. `chat_nonstreaming()` is reserved for query refinement, not the main path. The loop is front-end agnostic: `ChatLoop` (REPL), `polyglav run` (CLI), and `polyglav serve` (HTTP) all call `Engine.chat(text) -> TurnResult`. The `<thinking>` marker split lives in the engine so thinking stays separate from content.

2. **ToolRegistry** (`tools/registry.py`) - the **single dispatch point**. The model invokes tools via OpenAI function calling, slash commands are thin wrappers that call the same `execute()`. The loop never special-cases tool names - per-tool behavior comes from registration metadata (`refine`, `permission_fn`, `note`, later `confirm`). The `call` tool (`tools/call.py`) targets a named role or a named team, where a team is sequential stages or a hierarchical manager and members. The `delegate` tool (`tools/delegate.py`) is the read-class anonymous sibling. A role runs under its own sub-`Engine` (`Engine.run_subagent`), a team runs `Engine.run_team`, and a sibling runs a role-less sub-`Engine`. The call permission is a per-invocation `permission_fn` resolved from the target's `callable` action, while `tool_permission.call` gates whether the caller may initiate a call. Team runs keep the cycle and `max_team_depth` guards. The sibling keeps `delegate_depth`.

3. **Commands** (`commands/`) - user-facing affordances. A command either wraps a tool or performs a local action (`/model`, `/session`, `/sessions`).

Providers (`providers/`) keep the base classes and registry in the core (`BaseProvider`, `OpenAICompatibleProvider`, the `PROVIDERS` dict, host-pattern `detect_provider`). The vendor providers ship as bundled plugins that register through the `register_providers` hook. A fuller treatment of the core, UI sinks, and front-ends is in `docs/architecture.md`.

### Project Structure

```
Polyglav/
├── AGENTS.md
├── CHANGELOG.md
├── plugins/                 # bundled plugins (shipped as polyglav.plugins.bundled), each is {src/, tests/}
│   ├── polyglav-core-anthropic/   # AnthropicProvider
│   ├── polyglav-core-bookkeeping/ # plan and todo tools and commands
│   ├── polyglav-core-dev/         # code_test, code_check
│   ├── polyglav-core-edit/        # file_edit
│   ├── polyglav-core-eval/        # eval fixtures and CLI (off by default)
│   ├── polyglav-core-exec/        # run_command
│   ├── polyglav-core-fleet/       # fleet supervisor CLI and /spawn (off by default)
│   ├── polyglav-core-fs/          # file_read, list_dir, file_write, glob, grep
│   ├── polyglav-core-git/         # git, git_commit
│   ├── polyglav-core-groq/        # GroqProvider
│   ├── polyglav-core-jobs/        # job model, registry, scheduler, CLI, and job memory (off by default)
│   ├── polyglav-core-mcp/         # MCP client and server (off by default)
│   ├── polyglav-core-memory/      # memory commands and summaries
│   ├── polyglav-core-ollama/      # OllamaProvider
│   ├── polyglav-core-onboarding/  # first-run project setup (/onboard)
│   ├── polyglav-core-openai/      # OpenAIProvider
│   ├── polyglav-core-opencode/    # OpenCodeProvider + OpenCodeGoProvider (session-id base)
│   ├── polyglav-core-providers/   # provider connections, model commands, models CLI
│   ├── polyglav-core-quality/     # code_lint, code_format (off by default)
│   ├── polyglav-core-repl/        # terminal front-end, ReplUI, display config, and /clear
│   ├── polyglav-core-roles/       # role registry, catalog, and the call tool
│   ├── polyglav-core-serve/       # serve CLI
│   ├── polyglav-core-sessions/    # session catalog, render, export, and import
│   ├── polyglav-core-skills/      # skill catalog
│   ├── polyglav-core-storage-sqlite/ # optional SQLite session store (off by default)
│   ├── polyglav-core-teams/       # team registry, runner, and team memory hooks
│   ├── polyglav-core-web/         # web_search, web_fetch + search provider registry
│   ├── polyglav-core-web-ddg/     # default web scraping search provider
│   └── polyglav-core-webhook/     # report-back connector (job run reports)
├── pyproject.toml
├── README.md
├── src/polyglav/
│   ├── __init__.py
│   ├── __main__.py          # python -m polyglav
│   ├── cli.py               # `polyglav run` / `polyglav serve` / `polyglav eval` / `polyglav metrics` headless entry points
│   ├── commands/
│   │   ├── __init__.py
│   │   ├── builtins.py      # /help, /connect, /model, /session, /sessions, /plugins, etc.
│   │   └── registry.py      # Command registration + dispatch
│   ├── config.py            # JSON config (global + local merge)
│   ├── cost.py              # Token cost model for metric records
│   ├── engine.py            # Headless agent core - Engine + TurnResult + run_subagent
│   ├── main.py              # CLI arg parsing + bootstrap (default REPL, run, serve)
│   ├── metrics.py           # Metric task runner, evidence tracking, and run records
│   ├── models.py            # global model registry - models.json (connections + keys)
│   ├── plugins/
│   │   ├── __init__.py
│   │   └── manager.py       # PluginManager - discovery, manifest/compat, install/update/uninstall
│   ├── providers/
│   │   ├── __init__.py      # PROVIDERS registry + detect_provider (host-pattern) + merged_providers
│   │   ├── base.py          # BaseProvider + OpenAICompatibleProvider (HOST_PATTERNS)
│   │   └── registry.py      # ProviderRegistry - providers.json (keys + custom base URLs)
│   ├── role_model.py        # Role model, frontmatter, and permission helpers
│   ├── sessions/
│   │   ├── __init__.py
│   │   ├── manager.py       # Session CRUD (turn/part JSON files)
│   │   └── turns.py         # Turn/part model + provider-context reconstruction
│   ├── tools/
│   │   ├── __init__.py
│   │   ├── ask.py           # Core ask tool - user mid-run questions
│   │   ├── call.py          # Core call tool - role or team target
│   │   ├── delegate.py      # Core delegate tool - read-class role-less sibling
│   │   ├── policy.py        # ToolPolicy - allow/ask/deny permissions + path scoping
│   │   └── registry.py      # Tool registration + dispatch (OpenAI function calling)
│   ├── ui.py                # HeadlessUI, NullUI, glyphs, markdown, and prompt primitives
│   └── utils/
│       ├── __init__.py
│       └── http.py          # urllib-based SSE streaming
├── tests/
│   └── test_tool_calling.py   # Mock tests (no network/API key needed)
└── TODO.md
```

## Conventions

### Code Style
- No external dependencies, stdlib only. Plugins may opt into third-party deps via their manifest, but the core never depends on them. Development tooling (linter, typechecker, coverage) lives in the `dev` extra and is never imported at runtime
- No comments in code
- Type hints required for all function signatures
- Use `from __future__ import annotations` if needed for `|` syntax
- Prefer `pathlib.Path` over `os.path`
- ANSI escape codes for terminal coloring (no `rich`/`colorama`)
- `\001` / `\002` readline markers around ANSI codes in prompts

### Architecture Rules
- One agent loop, one SSE stream per turn, with no separate non-streaming decision round
- `ToolRegistry` is the single dispatch point: commands call tools, they never reimplement them
- No tool-name special-casing in the loop. Use registration metadata instead
- `BaseProvider.chat()` is a generator yielding events: `thinking`, `token`, `tool_calls`, `error`, `done`
- `BaseProvider` uses OpenAI-compatible `/v1/chat/completions` format
- Config: global (`~/.config/polyglav/config.json`) > local (`.polyglav/config.json`) merge, local wins. Unknown keys are stored and ignored, and the stability rules are in `docs/config.md`
- Sessions stored as `.polyglav/sessions/<name>.json`
- Slash commands registered via `@registry.register()` decorator
- Tools registered via `@tool_registry.register()` decorator (OpenAI function calling format)

### Doc Conventions
- Four planning files with distinct roles, kept in sync with actual project state:
  - `VISION.md` - the **why**: vision, decisions, and architecture (stable, changes rarely and deliberately). The assistant track is planned there, including its context economics and out-of-scope list.
  - `PLAN.md` - the **what**: the structured mapping of open TODO tasks into work packages. Each package is a table (`Task | Effort | Provides`, effort S < M < L), packages ordered top-to-bottom by urgency and importance, re-ranked against the backlog before each next step. **Finished tasks are removed from `PLAN.md` and `TODO.md`** and live in detail in `CHANGELOG.md`.
  - `TODO.md` - the **backlog**: ideas at the very top (plain bullets, no header, no checkbox, since they evolve over time), `## Open` (defined `[ ]` tasks). Within `## Open`, items are sorted newest-first so new tasks are added at the top of their zone without reorganizing, nested sub-bullets are preserved (e.g. machine tools, tool policy). Completed items are removed and detailed change descriptions live in `CHANGELOG.md` under the matching version.
  - `CHANGELOG.md` - the **history**: grouped by versions, newest at the top, so new `## vX.Y.Z` sections go above previous ones and the latest changes are readable with `head`. A new version section starts without a date, and the ` - YYYY-MM-DD` suffix is added only when the version is complete and ready to publish. Entries under each version form a **single flat bullet list, newest first** (no `### Added`/`### Changed`/`### Removed` grouping).
- After completing a planned task: add entries under the current version section at the top of `CHANGELOG.md` (start a new version section first if none exists), and remove the task from `PLAN.md` so the execution plan only ever lists open work.
- Do not mention work-package labels (e.g. `WP0`) or test-case counts (e.g. `(28 cases)`) in planning docs or `CHANGELOG.md`. Describe the task or change itself. `PLAN.md` packages are identified by capability, not numbers, and test coverage lives in the suite and `docs/testing.md`.
- Documentation-only changes (adding/rewriting docs, planning-file restructures) get no `CHANGELOG.md` entry, since they are visible in git history. `CHANGELOG.md` records code and behavior changes. Docs delivered as part of a code feature are mentioned inside that feature's entry.
- Keep the four files in sync with actual project state.
- Keep `version` in `pyproject.toml` in sync with the current version in `CHANGELOG.md`, and bump it whenever a release section is started or finalized.
- Use only ASCII punctuation and glyphs in docs. Avoid typographic Unicode substitutes for hyphens, dashes, quotation marks, and the ellipsis, and avoid non-breaking spaces. Use plain hyphens (`-`) or ASCII three dots (`...`) instead. Inline code and quoted strings may keep non-ASCII only when they reproduce literal runtime output, such as the truncation marker the session log writes.
- Split clauses with periods or commas rather than semicolons.
- Do not break a sentence with a dash-set-aside clause (for example `layers - swarm, jobs - with MCP`). Let the sentence flow as one statement, using commas, parentheses, or a separate sentence instead. Reserve the hyphen for compound words, list markers, bullet-list convention, and version separators. The dash-aside construction reads as machine-generated.
- Sort enumerated lists alphanumerically: file trees, command and subcommand tables, tool/provider/role rosters, doc indexes, config key tables, and test coverage maps. New entries slot into their sorted position, never appended.

### Commits
- One line only: no body, no trailers, no conventional-commit prefixes (`feat:`, `fix:`, `chore:`), no scope, no emoji, no issue numbers.
- Start with a capital letter and one of these past-tense verbs: `Added`, `Changed`, `Fixed`, `Moved`, `Removed`, `Renamed`. No other verbs.
- Keep the message short: a past-tense verb plus a terse object, no articles, no brackets, and no enumerations, for example `Added providers command` rather than `Added the providers command to list provider connections`.
- No trailing period, and ASCII punctuation only, per `### Doc Conventions`.
- Do not add standalone version-start or release commits. Start the `CHANGELOG.md` section and bump `pyproject.toml` as part of a work commit, and add the date when the version is complete.
- Use normal case, not all-caps emphasis. Write "the vision doc" or name the file `VISION.md`, not `VISION` as a word.
- Commit each finished step as part of the work, without waiting for a per-commit request.
- Commit independent changes separately. Do not commit bookkeeping doc updates (`CHANGELOG.md`, `PLAN.md`, `TODO.md`, `AGENTS.md`, `docs/`) on their own when they describe a code change. Fold them into that change's commit.
- Never push. `git push` is never run, and commits stay local.

## Extension Points

### Adding a Tool
1. Use the `@registry.register(name, description, parameters)` decorator in the plugin/module where the tool belongs
2. `parameters` follow the OpenAI function calling JSON schema format. The handler receives keyword arguments matching the schema and returns a string (the tool result injected into the conversation)
3. Add optional metadata for loop behavior and permissions: `refine`, `category`, `permission`, `path_arg`, `key_arg`, `glyph`/`verb`, `status`, `echo`, `permission_fn`, `aliases`, `param_aliases`, `note`, `loop`, with the full reference in `docs/tools.md`. `loop=True` marks a tool whose result must run as a persisted agent-loop turn (`Engine.chat_tool`) instead of a one-shot direct call. It is used by `call` so the plan, result, and answer land in the session
4. `ToolRegistry.execute()` passes only args declared in the tool's schema. Undeclared and `null`-valued args (e.g. a hallucinated `recursive`, or `depth: null`) are dropped, never forwarded to the handler
5. `aliases` (extra tool names resolving to this tool, e.g. `read`/`view` for `file_read`, `open`/`fetch_page` for `web_fetch`) and `param_aliases` (caller-side param synonyms mapped onto declared params, e.g. `{'cursor': 'offset'}`) let the registry absorb model-dialect tool and argument names without advertising them in the schema. `/help`, policy, confirm, and glyphs work through aliases unchanged

### Machine Access & Permissions
- Modes are the outermost bound: `read` (default) denies every permission key not in `access.read_tools`, `write` leaves write keys to `tool_permission`. The cap is applied last, after grants and resolvers, and a sub-agent inherits the caller's mode, so neither can widen past it. Unknown and new plugin keys default write (fail-closed). `/mode` switches the session, `/config mode` persists, any unknown value falls back to `read`. See `docs/modes.md`
- `ToolPolicy` (`tools/policy.py`) is the single permission resolution point. The loop routes through it, so never special-case tool names for permission logic
- Actions: `allow` (no prompt), `ask` (y/N confirm in the loop via `_confirm_tool`), `deny` (tool filtered from the provider schema and refused on direct calls)
- Precedence: a name-level `deny`, the `tools.allow` allowlist, and a category `deny` win outright and skip the resolver. Otherwise the category action from `tool_permission` applies (default `ask`), and the per-invocation resolver (`permission_fn`, resolved from the tool's current arguments, e.g. `call` per role or `git_commit` except for `all=true`) may override a non-`deny` category action or return `None` to keep it. Worktree escalation turns an `allow` into `ask` for read/write/list outside the worktree
- The worktree is the directory holding the local `.polyglav/`, i.e. the launch directory, or `--path`. Launching from `~` makes the whole home directory the worktree, so subdirectories (including other projects) do **not** escalate. Launch inside the project or pass `--path` for project-scoped prompting
- `bash: ask` by default, so every `run_command` confirms. Set `tool_permission.bash = "allow"` to disable prompting. `call` defaults to `allow`, refined per target: a role uses its own `callable` action (`allow`/`ask`/`deny`, default `allow`), a sequential team uses its stage callability, and a hierarchical team uses the manager's `tool_permission.call` action plus callable members. `tool_permission.call` means the role may call others, and `callable` means it may be called. `delegate` is the read-class sibling and keeps its own `delegate` key. A role outside the registry is denied. `git_commit` is gated by `vcs` (default `ask`): a role whose carve sets `vcs: allow` commits without a prompt while every other role confirms, and `all=true` always asks. Permission grants are write-mode only: in `read` a permission ask redirects to a session mode switch, and the mode sets the grant ceiling (`grant_permission` can only narrow it)
- Delegation (`run_subagent`) builds an in-process sub-`Engine` with the role's prompt (or the caller's for a role-less sibling), model override, and merged `tool_permission`, inherits the caller's mode, shares the caller's provider/plugin manager/worktree, and renders through `SubRunUI` under `verbosity.subruns` and `verbosity.thinking`, where ask-gated tools auto-deny, so a sub-agent's effective permissions are exactly its carve. `verbosity.subruns` takes `off`, `summary`, or `full`: `off` keeps the activity line and step summary, `summary` adds the dimmed task and result, and `full` streams the sub-run text dimmed. Old keys and values are not migrated and fall back to the preset. Each sub-agent persists its own `sub_<ts>_<id>` session. The `ask` tool (core) routes to the caller agent by default, a non-streaming consult of the caller's provider, and a team member's caller is the manager, so a manager role sets `grant_permission` for the member categories it approves. A caller grant is one-shot and recorded as `granted_by=caller`. The user answers at the root or as the explicit escalation, and a headless root with no caller returns an error result without blocking
- Confirm prompts and tool status are ephemeral REPL UI, never persisted to session files. The permission decision itself (granted / declined / denied) is recorded in the session `permissions` audit array
- Full policy flow and registration metadata in `docs/tools.md`. Threat model in `docs/security.md`
- Sandboxed exec (namespace/container isolation) is planned future work (see TODO). Per-agent permission profiles landed with roles (`tool_permission` on each role)

### Adding a Provider
1. Subclass `OpenAICompatibleProvider` (core, in `src/polyglav/providers/base.py`) and set `DEFAULT_BASE_URL` / `DEFAULT_MODEL` (override `_headers()`/`_payload()` only for non-standard auth or bodies)
2. Declare `HOST_PATTERNS` (URL substrings that identify the provider) so `/connect <url>` auto-detects it (longest pattern wins for shared hosts, e.g. `opencode.ai/zen` vs `opencode.ai/zen/go`)
3. Register it via a plugin's `register_providers(providers)` hook (`providers[name] = ProviderClass`) and list the name in the manifest's `provides.providers`. Vendor providers ship as bundled plugins in `plugins/`. The core `PROVIDERS` registry stays `openai-compatible` only and wins on name conflicts with plugin registrations

The chat() event contract and full provider reference are in `docs/providers.md`.

### Adding a Slash Command
1. Open `commands/builtins.py`
2. Use `@registry.register('name', aliases=['a1', 'a2'])` decorator
3. Handler receives one string argument (the text after the command name)
4. If the command performs a tool action, call `chat_loop._tool_registry.execute(name, args)` rather than reimplementing it

### Adding a Plugin
Plugins are external repositories, so never modify the core to add optional functionality:
1. Create a plugin directory with a `manifest.json` (`name`, `version`, `polyglav_version` semver range, `python` range, `entry` default `plugin.py` (may point into `src/`), `requires` third-party deps, `provides`), an entry module under `src/`, and an optional `tests/` unit suite (stdlib `unittest`, found by `polyglav plugins test` and the core suite)
2. The entry module may define `register_tools(registry)`, `register_providers(providers: dict)`, `register_commands(commands)`, `register_services(services)`, `register_roles`/`register_teams`/`register_skills`, `register_fixtures(fixtures)` (eval fixture catalog, see `docs/eval.md`), `register_startup(hooks)` (append a `callable(chat)` run once when the REPL starts, e.g. first-run onboarding), `register_cli(cli)` (add a CLI subcommand), and `register_frontends(frontends)` (register a named access layer), using the same decorators as core builtins
3. Import third-party deps lazily **inside** tool functions, the core never imports them
4. Install via `/plugins install <git-url|path>` or `polyglav plugins install`. Activation is the `plugins` config list (empty = all), and `install`/`uninstall`/`enable`/`disable` maintain it automatically
5. See `docs/plugins.md` for the full manifest schema, compatibility contract, and management commands
6. Bundled plugins live in the repo `plugins/` dir (shipped as `polyglav.plugins.bundled`), so add a new bundled plugin there + to the `plugins` config default, never to the core

### Future: Plugin sources
Plugins currently install from git URLs or local paths into the plugin roots. Shared/per-plugin virtualenv dependency isolation and a PyPI entry-point source are planned future work (see TODO).

## Config Schema

Full schema and defaults are in `docs/config.md`. Notable edge cases:

- `max_tokens` defaults to `8192`, the cap sent to the provider, which overrides low provider-side defaults (e.g. Ollama's 2048). Set it to `0` to omit it from the provider payload, so the provider's own default applies. Hitting the limit prints a warning (distinguishing a configured cap from the provider's default) and logs a session `errors` entry.
- `compact_auto` defaults to `true`. `compact_at` is a fraction of `context_window` below `1` and absolute tokens above `1`, and `1` is rejected as ambiguous. `context_window` is a context budget, not a hard model limit. It defaults to `0` (unknown) and is resolved from the model entry first, so a relative limit is skipped with a warning until a budget is known. `compact_keep` counts rounds, not turns.
- `confirm_timeout` (seconds, default `0` = forever) makes attended confirm and ask prompts self-deny after a timeout instead of hanging. Jobs route `ask` to the job supervisor, `assistant` by default, and never to a human.
- `report.webhook` (default `""`) is the URL the bundled `polyglav-core-webhook` connector POSTs a completed job run to (the scheduler dispatches one `job.run.completed` event per run to the registered `report` service). Empty disables out-of-band reporting.
- `plugins` lists the plugins to load, and the bundled plugins are in the default. An empty list loads all discovered plugins. `plugins.enabled` and `plugins.deny` from earlier versions are ignored, with no migration.

## Testing

Run tests before committing changes to verify core logic isn't broken. The suite is stdlib `unittest` with mock providers (no network, no API key). The canonical setup installs the package (`pip install -e .`). On a source checkout without installing, point `PYTHONPATH` at the absolute `src` path, since a bare `python -m unittest` raises `ModuleNotFoundError: No module named 'polyglav'`:

```bash
PYTHONPATH=$PWD/src python -m unittest discover tests
```

Single-file runs use the same prefix (`PYTHONPATH=$PWD/src python -m unittest tests.test_turns`). The per-file coverage map is in `docs/testing.md`.

`pip install -e ".[dev]"` adds the static checks that CI runs: `ruff check src plugins tests`, a `mypy` allowlist that starts with the clean core modules and widens toward `engine.py`, and `coverage report`. The runtime stays stdlib only, so the dev extra is tooling, never an import.

Test incrementally. Before each commit run only the tests for the code just changed, as a single file or single class. After the last commit of a series, run the full suite (`discover tests`) and fix anything it finds.

## Sessions

Sessions are complete, append-only logs: every turn (the user prompt, thinking, each tool call with its result, and the answer) and every error is persisted, and entries are **never removed** (compaction only trims the provider context). The full schema (file location, turn and part fields, `errors`, the `<session>.tools.log` sidecar and line-range refs, provider-context preparation, and compaction) is in `docs/session.md`. Files written before the turn format (flat `messages`) and before the `session_name`/`session_id` rename are left untouched and no longer load.
