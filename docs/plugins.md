# Plugins

Plugins extend Polyglav with **tools**, **providers**, **slash commands**, and **services** without changing the core. The core stays stdlib-only. Third-party dependencies live inside the plugin and are imported lazily, so they only matter when you install and use that plugin.

## Installation locations

| Root | Scope | Precedence |
|------|-------|------------|
| `polyglav.plugins.bundled` | **bundled** with polyglav (shipped in the package) | lowest |
| `~/.config/polyglav/plugins/` | global (under the workspace `global_dir`), all projects sharing it | middle |
| `plugin_roots` config directories | extra roots searched in order (loaded plugins report `origin: "extra"`) | above global |
| `.polyglav/plugins/` | local to a project | highest (wins on name collision) |

`plugin_roots` is a list of extra plugin directories. With a workspace profile, the global plugin root follows `Config.global_dir`, so different workspaces can use separate global plugin folders.

First-party plugins ship with polyglav. The default `plugins` config enables the everyday set, while jobs, fleet, MCP, webhook, eval, quality, and SQLite stay off until enabled. `polyglav-core-web` provides `web_search`, `web_fetch`, and the search provider registry (see [web.md](web.md)), and `polyglav-core-web-ddg` provides the default web scraping backend. `polyglav-core-webhook` provides the job report-back connector (`report.webhook`). `polyglav-core-fs` provides `file_read`, `list_dir`, `file_write`, `glob`, and `grep`. `polyglav-core-exec` provides `run_command`. `polyglav-core-mcp` provides the MCP client (`mcp_connect`/`mcp_list`/`mcp_disconnect`) and server (`polyglav mcp` and `POST /mcp`). See [mcp.md](mcp.md). `polyglav-core-eval` provides the eval harness, fixture catalog, and `polyglav eval` CLI. See [eval.md](eval.md). `polyglav-core-edit` provides `file_edit`, `polyglav-core-git` provides `git`/`git_commit` and `/diff`, `polyglav-core-dev` provides `code_test`/`code_check`, and `polyglav-core-onboarding` runs first-run project setup (`/onboard`) and shows the web search provider hint. `polyglav-core-providers` owns provider connections and model commands (`/connect`, `/model`, `/models`, `/provider`, `/providers`) and the `models` CLI. `polyglav-core-repl` owns the terminal front-end and `/clear`. `polyglav-core-roles` owns the role registry, the role catalog, and the `call` tool. `polyglav-core-teams` owns the team catalog and `/teams`, and depends on roles. `polyglav-core-skills` owns `/skills`. `polyglav-core-bookkeeping` owns the plan and todo tools and commands. `polyglav-core-memory` owns `/memorize`. `polyglav-core-jobs` owns `/jobs`. `polyglav-core-sessions` owns `/sessions`, `/print`, `/history`, session render, and export and import. `polyglav-core-serve` owns the `serve` CLI. `polyglav-core-fleet` owns the fleet supervisor and the `fleet` CLI. The vendor providers ship as bundled plugins too (`polyglav-core-ollama`, `polyglav-core-openai`, `polyglav-core-groq`, `polyglav-core-anthropic`, `polyglav-core-opencode`). See [providers.md](providers.md). They behave like any other plugin but cannot be uninstalled or updated, since they version with polyglav. Remove a name from `plugins` (or `/plugins disable`) to stop one loading. A global or local plugin with the same name overrides the bundled one. `polyglav-core-quality` provides `code_lint`/`code_format` and is off by default, so lint and format stay opt-in. `polyglav-core-storage-sqlite` provides the optional SQLite session store and is also off by default.

## Plugin layout

A plugin is a directory with a `manifest.json`, an entry module, and an optional unit-test suite. Source modules live under `src/`, tests under `tests/` (a bare `.py` file at the root is also accepted, where name = filename and defaults apply):

```
~/.config/polyglav/plugins/web-scraper/
  manifest.json
  src/
    plugin.py          # entry module (manifest "entry" points here)
    helpers.py         # sibling modules, importable by the entry
  tests/
    test_plugins.py    # optional - run by `polyglav plugins test` and the core suite
```

The entry module may sit anywhere under the plugin directory. The `manifest.json` `"entry"` key is a path relative to the plugin root (default `plugin.py`). Sibling imports resolve from the entry module's directory, so a `src/` layout works like a flat one.

## Manifest

```json
{
  "name": "polyglav-web-scraper",
  "version": "0.3.1",
  "description": "Full-page scraping with links and structure",
  "polyglav_version": ">=0.12.0,<1.0",
  "python": ">=3.11",
  "entry": "plugin.py",
  "requires": ["beautifulsoup4", "lxml"],
  "depends": ["polyglav-core-web"],
  "provides": {"tools": ["scrape_page"], "providers": [], "commands": ["/scrape"]},
  "source": "https://github.com/example/polyglav-web-scraper"
}
```

| Key              | Default       | Description |
|------------------|---------------|-------------|
| `name`           | *(required)*  | Plugin name, also the install directory name |
| `version`        | `"0.0.0"`     | Plugin version |
| `description`    | `""`          | Shown in `/plugins` and `polyglav plugins list` |
| `polyglav_version` | `""`          | Semver range the plugin is compatible with (`>=0.12.0,<1.0`). Incompatible plugins are skipped at load |
| `python`         | `""`          | Minimum/maximum Python, same range syntax (`>=3.11`) |
| `entry`          | `"plugin.py"` | Module to load, relative to the plugin directory (may point into `src/`) |
| `requires`       | `[]`          | Third-party packages, metadata for status and `--deps` install, never imported by the core |
| `depends`        | `[]`          | Other plugin names that must load first. Missing, disabled, incompatible, or cyclic dependencies block the dependent |
| `provides`       | `{}`          | Declared tools/providers/commands for `/plugins` display |
| `source`         | `""`          | Origin recorded on install, used by `update` |

### Plugin dependencies

`depends` lists other plugin names, not Python packages. Loading is topological: every dependency loads before its dependent. A missing dependency is an error, a disabled or incompatible dependency disables the dependent, and a cycle marks every member as an error. Disabling a plugin disables the plugins that depend on it. `/plugins` shows the declared dependencies.

```json
{ "name": "polyglav-core-teams", "depends": ["polyglav-core-roles"] }
```

### Core boundary and ownership

The core keeps the agent loop, `ToolRegistry`, command dispatch, `ToolPolicy`, the provider base and registry, config, sessions, runs, the plugin manager, modes, and the `ask`, `delegate`, and `catalog` tools. Headless, null, glyph, markdown, and prompt primitives stay in the core so `polyglav run` and `polyglav serve` work without a terminal plugin.

Plugins own the optional surfaces: roles, teams, skills, memory, jobs, fleet, MCP, webhook, eval, quality, sessions rendering and export, serve, providers, and the REPL. Each plugin declares its commands, tools, services, frontends, and config keys in `provides`. A plugin that owns a service exports it through `register_services`, and core features resolve it by name and degrade cleanly when it is absent.

Defaults are explicit. The everyday bundled set is enabled in `DEFAULT_CONFIG['plugins']`, while jobs, fleet, MCP, webhook, eval, quality, and SQLite stay off until enabled. Enabling a dependent plugin without its dependency is an error, not a silent fallback.

## Entry contract

The entry module may define any of eleven hooks (all optional):

```python
def register_tools(registry) -> None: ...        # @registry.register(...) - same as core tools
def register_providers(providers) -> None: ...   # providers["name"] = ProviderClass
def register_commands(commands) -> None: ...     # @commands.register(...) - same as core commands
def register_services(services) -> None: ...     # services["name"] = service object for core features
def register_roles(registry) -> None: ...     # registry.add_plugin({...}) - plugin-owned roles
def register_teams(teams) -> None: ...           # register into the TeamRegistry (see swarm.md)
def register_skills(skills) -> None: ...         # skills.add_plugin({...}) - see skills.md
def register_fixtures(fixtures) -> None: ...     # fixtures["id"] = fixture data - see eval.md
def register_startup(hooks) -> None: ...         # hooks.append(callable(chat)) - run once when the REPL starts
def register_cli(cli) -> None: ...               # cli.add_parser(...) - plugin CLI subcommand
def register_frontends(frontends) -> None: ...   # frontends.register(name, factory) - access layer
```

`register_cli(cli)` runs while the command-line parser is built, after the core subcommands. `cli.add_parser(name, **kwargs)` returns an `argparse` parser and rejects duplicate names. A plugin attaches its handler with `parser.set_defaults(func=handler)`. The handler receives the parsed `args`, and `args._polyglav_config` and `args._polyglav_plugins` are available for the loaded config and plugin manager. A plugin that raises while registering its command is marked as an error, and the rest of the CLI still starts.

`register_frontends(frontends)` registers a named front-end factory `factory(config, plugin_manager)`. `polyglav-core-repl` registers the default `repl` front-end. Another plugin may register a different front-end name. `--frontend <name>` selects another registered front-end when no subcommand is given. Unknown names fail with a clear error.

Plugin tools automatically inherit the tool permission policy, `/help`, query refinement, and the session tool log. The loop never special-cases plugin names. A tool handler may declare a `_config` keyword argument to receive the engine's `Config` (e.g. to read a config key like `tool_max_result_chars`). The registry passes it only when the handler's signature accepts it. It is never exposed to the model. See [tools.md](tools.md).

### Providers

`register_providers` contributes to the same provider set as the core `PROVIDERS` dict: the plugin provider appears in the `/connect` picker, and passing its `DEFAULT_BASE_URL` as a `/connect <url>` argument selects it automatically (see [providers.md](providers.md)). A plugin provider's `DEFAULT_BASE_URL` also makes it a model-ref target (`<name>/<model>`). A provider class may declare `HOST_PATTERNS` (a tuple of URL substrings) so `/connect <url>` auto-detects it from the host (see [Auto-detection](providers.md#auto-detection)). The core `detect_provider()` scans the merged set and prefers the longest matching pattern. The bundled vendor providers (`polyglav-core-ollama`, `-openai`, `-groq`, `-anthropic`, `polyglav-core-opencode`) are plugins themselves, so an external plugin registering a provider with the same name as a bundled one does not override it, because the core `PROVIDERS` registry wins on name conflicts.

### Services

`register_services` lets a plugin power a core feature that is not tool-calling. The core resolves services by name and degrades when one is absent. The main services are `search` from `polyglav-core-web`, `report` from `polyglav-core-webhook`, `session_store` from `polyglav-core-storage-sqlite`, `role_registry` from `polyglav-core-roles`, `team_registry` and `team_runner` from `polyglav-core-teams`, `skill_registry` and `skills_section` from `polyglav-core-skills`, `memory` from `polyglav-core-memory`, `bookkeeping` from `polyglav-core-bookkeeping`, and `job_registry`, `job_scheduler`, and `job_service` from `polyglav-core-jobs`.

The bundled `polyglav-core-web` registers `services['search']` with `search(query, num)`, `display(query, results)`, and `context(query, results)` methods, and `services['web']` with the search and fetch provider registry (`register_search`, `register_fetch`, `search`, `fetch`, `status`, and the key store). A search provider plugin declares `depends: ["polyglav-core-web"]` and registers itself from `register_services`. The bundled `polyglav-core-webhook` registers `services['report']` with a `report(payload, config)` method: the scheduler calls it once per completed job run with a `job.run.completed` payload and its `Config`, so the connector reads its own keys (e.g. `report.webhook`) and posts the report. Any plugin can register a `report` service the same way to deliver run summaries elsewhere (email, chat, a local log). See [jobs.md](jobs.md#report-back).

### Catalog adapters

`register_catalog(catalog)` registers a catalog adapter under a kind such as `role`, `team`, or `skill`. The core `catalog` tool delegates `list`, `show`, `save`, `remove`, and `validate` to that adapter, so the core never imports a role, team, or skill model. The roles, teams, and skills plugins own their adapters.

### Roles, teams, and skills

`register_roles(registry)` contributes roles to the `RoleRegistry` via `registry.add_plugin(entry)` (same entry shape as `roles.json`). Plugin roles form an in-memory layer below global and local, so precedence is `plugin < global < local`, and a `roles.json` entry can always override or replace a plugin-provided role. `register_teams(teams)` and `register_skills(skills)` register into the team and skills registries the same way (`teams.add_plugin(...)` / `skills.add_plugin(...)`, entry shapes in [teams.md](teams.md) and [skills.md](skills.md)). The `/roles` list marks plugin roles `(plugin)`. After `/plugins install`/`update`/`uninstall` the running REPL re-applies all three hooks immediately. Tools and commands still activate on the next start.

### Eval fixtures

`provides.config` declares plugin-owned config keys. Each key maps to an object with `default` and `description`. Loaded plugins register those defaults with the config service, so `/config` validates the key, shows the description, and uses the default when neither the global nor the local file sets it.

```json
{
  "provides": {
    "config": {
      "web.search_results": {
        "default": 10,
        "description": "Number of search results to fetch"
      }
    }
  }
}
```

`register_fixtures(fixtures)` contributes task fixtures to the tool-use evaluation harness. The hook receives a dict of fixture `id` to fixture data (same shape as the JSON fixtures under `.polyglav/eval/`, see [eval.md](eval.md)). Local and global fixture files override plugin fixtures by `id`. The bundled `polyglav-core-eval` plugin ships the default catalog this way.

### Startup

`register_startup(hooks)` appends a `callable(chat)` that the REPL runs once when it starts, after plugins load, after the banner, and before the first prompt. It is the first-run hook: the bundled `polyglav-core-onboarding` plugin uses it to detect an unconfigured project and walk through connection, system prompt, verbosity, output log, and tool output one section at a time. Each setting prints its command hint and a prefilled slash command; Enter echoes and runs it, and setting values still accept raw input. Missing provider or model values pause with `/connect` or `/model <provider>/`, choosing the first provider with a stored key, showing a spinner while preloading its model completion cache, describing the system prompt in the summary, and never reprinting the filled provider line after `/connect`. It writes local values only when they differ from the global value or built-in default, creates the local config file when missing, and defaults the output log to `ansi`. `/onboard` reruns the same interactive flow. A hook that raises is swallowed so one plugin cannot stop the REPL from starting. Only `ChatLoop` runs startup hooks, so headless `run`/`serve` engines never prompt.

### Lazy dependencies

Keep third-party imports **inside** the tool function, not at module top level. A missing dependency then surfaces as a normal tool result with install guidance. Plugin packages are only imported in the process running your configured plugins, and only when their tools are actually called:

```python
def register_tools(registry):
    @registry.register(name='pdf2text', description='Extract text from a PDF',
                       parameters={'type': 'object', 'properties': {'path': {'type': 'string'}},
                                   'required': ['path']})
    def pdf2text(path):
        try:
            from pypdf import PdfReader
        except ImportError:
            return 'Error: pdf2text requires "pypdf" - pip install pypdf'
        ...
```

## Managing plugins

### Config activation

```json
{
  "plugins": ["polyglav-core-web", "polyglav-core-fs", "polyglav-core-exec"]
}
```

- `plugins` is the list of plugins to load. **Empty (`[]`) = all discovered plugins load.** The default config lists the bundled plugins so they are active by default. Remove a name (or `/plugins disable`) to stop one loading.
- `plugin_roots` lists extra plugin directories searched after the global root and before `.polyglav/plugins`; a plugin found there reports origin `extra`.
- `/plugins enable <name>` appends a name. `/plugins install` and `/plugins uninstall` add or remove the name automatically.
- Changes apply on the next start (plugins load once at engine init). `plugins.enabled` / `plugins.deny` from earlier versions are migrated automatically.

### REPL

```
/plugins                          # list plugins
/plugins <name>                   # detail: manifest, deps, status
/plugins enable <name>            # add to the plugins list, applies next start
/plugins disable <name>           # remove from the plugins list, applies next start
/plugins install <git-url|path> [--global] [--deps]
/plugins update <name>            # re-fetch from the recorded source
/plugins uninstall <name>
```

### CLI

The same operations are available headless (e.g. before a CI `polyglav run`):

```
polyglav plugins list
polyglav plugins install <git-url|path> --deps
polyglav plugins update <name>
polyglav plugins uninstall <name>
polyglav plugins test [name]
```

- `install` clones a git URL or copies a local directory into `.polyglav/plugins/` (or `~/.config/polyglav/plugins/` with `--global`), records `source`, and with `--deps` runs `pip install` on the declared `requires`.
- `update` runs `git pull` for remote sources or re-copies a local path.
- `test` runs a plugin's `tests/` unit suite (`--verbose` for per-test output). Without a name it runs every plugin that has one. The core test suite also runs these through `tests/test_plugin_suites.py`.
- The same test contract applies to bundled and external plugins. Each `tests/test*.py` module must import cleanly, and an import failure is reported as a failing test rather than skipped. A plugin without tests is valid, but `polyglav plugins test <name>` returns an error for it.
- Bundled plugins report an error for `update` and `uninstall`. Disable them instead.

## Status

`/plugins` (and `polyglav plugins list`) shows each plugin's name, version, **origin** (`bundled` / `global` / `local`), load status, and unmet `requires`:

- `loaded` - active
- `disabled` - not in the `plugins` list (when it is non-empty)
- `incompatible` - `polyglav_version` or `python` range not satisfied (reason shown)
- `error` - invalid manifest, missing entry module, or the entry module raised while loading

## Security

Plugins are arbitrary Python code that run with your user's privileges. Install only plugins you trust. A plugin's `register_providers` hook runs at load. Its tools run on demand like any built-in tool.

## Future paths

- **Dependency isolation**: today plugin deps install into the same Python environment (lazy imports keep the core clean). Shared-plugin and per-plugin virtualenvs are planned for stronger separation.
- **PyPI source**: the same hooks will be discoverable through `importlib.metadata` entry points, so plugins can be distributed as regular packages.
- **Externalizing bundled plugins**: the bundled `polyglav-core-*` plugins are the migration path for optional features. Web and machine tools now ship through them, and they can be forked or superseded by global/local plugins of the same name.
