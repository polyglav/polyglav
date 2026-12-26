# Tools

Tools are how the model acts. The `ToolRegistry` (`src/polyglav/tools/registry.py`) is the single dispatch point: the model invokes tools via OpenAI-compatible function calling, slash commands are thin wrappers over the same `execute()`, and the loop never special-cases tool names, because per-tool behavior comes from registration metadata.

This page is the reference: what the registry supports, the bundled tools, and the policy that gates them. Tool definitions follow the OpenAI function calling JSON schema format. The model sees the schema (filtered by policy), requests a tool call, and the loop executes it and feeds the result back. For how to design, name, and describe a new tool so agents use it well, see [writing-tools.md](writing-tools.md).

## Bundled tools

The built-in web and machine tools ship as bundled plugins, loaded out of the box:

| Tool | Plugin | Category | Permission | Purpose |
|------|--------|----------|------------|---------|
| `ask` | core | `ask` | `ask` | Ask the user for a decision, pausing until answered |
| `call` | core | `call` | `call` | Call a named role or team (`target`, `kind`) |
| `catalog` | core | `catalog` | `catalog` | Manage roles, teams, and skills: list/show/save/validate/remove, plus reload |
| `code_check` | polyglav-core-dev | `exec` | `bash` | Check Python syntax with stdlib `compileall` |
| `code_format` | polyglav-core-quality | `exec` | `bash` | Run the project formatter (`dev.format_cmd`, default `ruff format .`) |
| `code_lint` | polyglav-core-quality | `exec` | `bash` | Run the project linter (`dev.lint_cmd`, default `ruff check .`) |
| `code_test` | polyglav-core-dev | `exec` | `bash` | Run the project test suite (`dev.test_cmd`, default `python -m unittest discover`, resolved to the current interpreter) |
| `delegate` | core | `delegate` | `delegate` | Delegate a sub-task to an anonymous sibling that inherits the caller mode and cap |
| `file_edit` | polyglav-core-edit | `write` | `edit` | Targeted search-and-replace in a file with a diff preview (`count` occurrences, `0` = all, alias `edit`) |
| `file_read` | polyglav-core-fs | `read` | `read` | Read a file with numbered lines (aliases `read_file`, `read`, `view`) |
| `file_write` | polyglav-core-fs | `write` | `edit` | Create/overwrite/append a file (aliases `write_file`, `write`) |
| `git` | polyglav-core-git | `read` | `read` | Read-only git: status/diff/log/branch/show/rev_parse (aliases `git_status`, `git_diff`, `git_log`, ...) |
| `git_commit` | polyglav-core-git | `write` | `vcs` | Stage/commit git changes, confirm-gated unless the `vcs` carve is `allow` (`all=true` always asks). Alias `commit` |
| `glob` | polyglav-core-fs | `search` | `read` | Recursive pattern lookup |
| `grep` | polyglav-core-fs | `search` | `read` | Regex content search (`file:line:` results, alias `find`) |
| `list_dir` | polyglav-core-fs | `read` | `list` | List a directory (`depth` for trees, alias `ls`) |
| `plan_write` | core | `read` | `read` | Write or revise the internal plan under `plan.dir`, and attach it to the session |
| `run_command` | polyglav-core-exec | `exec` | `bash` | Run a shell command with timeout (aliases `bash`, `exec`). Restricted by `exec_allow`, and a `cwd` outside the worktree escalates to `ask` |
| `todo` | core | `todo` | `read` | Track the current work in `.polyglav/todos/<session>.json` (`add`, `start`, `done`, `block`, `remove`, `list`, `show`) |
| `web_fetch` | polyglav-core-web | `read` | `read` | Fetch a page by URL or by `web_search` result `id` (aliases `open`, `fetch_page`) |
| `web_search` | polyglav-core-web | `search` | `web` | Web search (aliases `search`, `web`) |

Plugins register additional tools the same way and automatically inherit tool policy, `/help`, query refinement, the session tool log. See [plugins.md](plugins.md).

## Asking for a decision

The `ask` tool (core, like `call`) pauses the run and routes a decision or permission request to the caller agent by default, so a sub-agent or team stage gets a decision mid-run instead of returning open questions at the end. The user answers at the root or as the explicit escalation. Schema: `question` (required), `context`, `options` (suggested answers), `kind` (`permission`/`direction`, default `direction`), `permission` (the tool or category for a permission request), and `target` (`user`/`caller`, an optional per-ask override):

- A sub-agent's ask goes to its caller, which is the engine that started it. A team member's caller is the manager. The caller answers with a non-streaming consult of its own provider, given the question, context, options, and the asking agent's task preview. The answer feeds back into the asking agent's context and the run continues. A root ask prompts the terminal directly.
- The user is the fallback when there is no caller, when the policy forces `user`, or when the caller cannot answer. A sub-agent's user ask is prefixed with its `sub_<...>` session name so the user knows who is asking.
- `kind='permission'` - a request for a tool or category the run is not allowed to use. A caller may grant one use when its `grant_permission` ceiling covers the key, and the grant records `granted_by=caller`. A caller grant is always one-shot, so a manager role carries `grant_permission` for the categories its members need. A user grant may be `once` or `always` (reusable for the rest of that sub-agent's run). `ask_policy.permission` is `auto` (caller when it can grant, otherwise user), `caller`, `user`, or `deny`. See [config.md](config.md#permission-authority).
- `kind='direction'` - a decision or scope change. `ask_policy.direction` is `caller` (default), `user`, or empty for auto. The caller answers first, and the user is the fallback.
- A `kind='direction'` ask must be self-contained. A question shorter than `ask_min_question_chars` with no `context` and no `options` is rejected with an error, so a placeholder such as `probe` cannot reach a person. `0` disables the guard.
- Options render as a numbered block (`  1) opt`), the first option is marked `(default)`, and Enter confirms it. The answer prompt is `> ` at column 0 in the mode color. The answer also accepts a number, a letter (`a`, `b`), or the option text, and any other input is a free-text answer. With no options, Enter cancels.
- The ask prints as its own block: the origin header for a sub-agent ask, the gray question, then the context, then the numbered options, then the `> ` prompt. The spinner stops before the block so the question is never appended to a status line.
- When no one can answer (headless `run`/`serve`/jobs with no caller and no terminal), `ask` returns an `Error: ask has no one to answer ...` result and the run continues autonomously. It never blocks on stdin outside the REPL. The asynchronous "pause a job and wait for a user reply over a connector" variant is tracked separately (see [jobs.md](jobs.md)).

The ask is not additionally gated: `tool_permission.ask` defaults to `allow`, since the question and answer are the point. Users can block it with `tools.deny: ["ask"]`. The question (tool arguments) and answer (tool result) persist in the asking session's log, and the call is recorded in the session `permissions` audit array like any tool call. A permission grant adds `scope` and `granted_by` fields to that audit entry.

## Plan and todo bookkeeping

`plan_write` is the optional internal plan for a long run. It uses the `read` permission key and writes only `.polyglav/plans/`, never the workspace. It validates the required sections (Goal, Instructions and constraints, Findings, Decisions, Steps, Role and team split, Verification, Open questions, Next), derives `plan_<ts>_<session_id>.md` under `plan.dir`, and attaches the path to the session. A later call appends a `## Revision <n>` block unless `replace=true`. The file is injected as a bounded system block every turn, so it survives compaction and reaches sub-runs and team briefs. Its activity line uses the first `#` heading, or the first non-empty line under `## Goal`, instead of the tool name. `/plan`, `/plan use`, `/plan off`, `/plans`, and `/plans <id>` inspect and attach it. The tool prints a system note when it saves or updates the plan.

`todo` is the optional current-work list. It uses the `read` permission key and writes only `.polyglav/todos/<session>.json`. Actions are `add`, `start`, `done`, `block`, `remove`, `list`, and `show`. The list is injected as a compact current-work block, and the tool calls are in the session log. `/todo`, `/todo add`, `/todo done`, `/todos`, and `/todos <id>` inspect and edit it. The tool prints a system note when it updates the list.

## The tool loop

1. The provider's `chat()` stream yields a `tool_calls` event with the requested function calls.
2. The loop appends an `assistant` message with the `tool_calls` and `thinking`.
3. Each call is checked against the tool policy, then executed through `ToolRegistry.execute()`.
4. Each result is appended as a `tool` message (with `tool_call_id` and the tool name), plus a one-line `analysis` when `tool_analysis` is enabled.
5. The loop continues with the enriched context until the model answers.

Ctrl-C interrupts the current agent: streaming stops, partial output is persisted, the turn stays open, and the prompt returns with an interrupt hint. The current agent is the deepest active run, so after Ctrl-C in a sub-run a plain prompt continues that sub-run with its context, `/continue` resumes it unchanged, and `/cancel` cancels it and hands a cancellation mark back to the caller. When the sub-run finishes, its answer is written into the caller's paused tool result and the caller resumes automatically, up the run stack. At an `ask` prompt, Ctrl-C cancels the question and the run continues. At a Y/n confirm, Ctrl-C cancels the tool and follows the same current-agent rule. Idle Ctrl-C prints a hint, and a second Ctrl-C within two seconds exits. `polyglav run` exits `130` when interrupted, `polyglav jobs run` reports a cancelled run and exits `130`, `serve` and the job daemon stop cleanly, and fleet Ctrl-C is a graceful down that escalates to `SIGKILL` after the grace period.

## Inspecting a tool

`/help <tool>` shows a tool's description, parameters, category, and permission. There is no direct REPL tool runner. Tools run through the model loop or a command that wraps them.

## Registration metadata

Tools are registered with `@registry.register(name, description, parameters)` plus optional metadata that shapes loop behavior:

| Key | Description |
|-----|-------------|
| `aliases` | Extra tool names resolving to this tool (e.g. `read`/`view` for `file_read`, `open`/`fetch_page` for `web_fetch`) - absorbed at call time, never advertised |
| `category` | `ask` / `call` / `catalog` / `delegate` / `exec` / `mcp` / `read` / `search` / `todo` / `write` - drives the default activity glyph and verb |
| `confirm` | When false, the tool is never Y/n confirm-gated even when its category action is `ask`, so the call proceeds and the permission audit records it as granted. Used by `ask` so a question is never blocked by the prompt it needs |
| `echo` | When true, the tool result is printed dimmed below the status oneliner (used by `run_command`) |
| `error` | A `Callable[[str], bool]` predicate over the raw result. When true, the echoed result renders red instead of dim, so a failed command is visible. Used by `run_command` and the dev wrappers, which read the `exit N` line |
| `glyph` / `verb` | Per-tool activity-line overrides (e.g. `glob` uses `* Glob`, `web_fetch` uses `↓ Fetch`) |
| `key_arg` | Which argument appears in status/confirm labels and glyph activity lines |
| `loop` | When true, the tool runs as a real agent-loop turn (`Engine.chat_tool`) - the tool call and result persist, then the model streams its final answer. Used by `call` so a call plan, results, and answer land in the session and a later prompt can continue the work. Direct `ToolRegistry.execute()` calls are unaffected |
| `param_aliases` | Caller-side parameter synonyms mapped onto declared parameters (e.g. `cursor` -> `offset`, `query` -> `pattern`) |
| `path_arg` | Which parameter is a filesystem path, for worktree scope checks |
| `permission` | The `tool_permission` key that gates the tool: `bash` / `call` / `catalog` / `delegate` / `edit` / `list` / `mcp` / `read` / `vcs` / `web` |
| `permission_fn` | Optional `Callable[[dict], str]` resolving the action (`allow`/`ask`/`deny`) from the current arguments - refines a non-`deny` base action at call time, or returns `None` to defer to the category action (see `call`, `git_commit`) |
| `refine` | Auto-refine short `query` args via a lightweight model call, gated by `query_refine` |
| `refs` | A `Callable[[dict, str], list[dict]]` that extracts structured references from the call and result, stored on the tool part and rendered by `/print` |
| `short` | Short label for `/help` listing (defaults to the description truncated) |
| `status` | A `Callable[[dict], str]` receiving the cleaned args, returning a block whose first line becomes the `[tool: <value>]` oneliner and the rest render as dimmed detail lines (used by `file_write` to preview/diff the written text) |
| `write_actions` | Optional list of argument-level actions that count as write-class even under a read-class `permission` key (for example the `catalog` tool's `save`/`remove`/`reload`), so a read-mode permission ask is redirected to a mode switch |

`ToolRegistry.execute()` passes only arguments declared in the tool's schema. Undeclared and `null`-valued arguments (e.g. a hallucinated `recursive`, or `depth: null`) are dropped. It also passes the engine `Config` to handlers that declare a `_config` keyword argument (e.g. `def file_read(path, offset=1, limit=500, _config=None)`), so a tool can read config keys like `tool_max_result_chars` without exposing them to the model.

Models often guess tool and argument names instead of reading the schema (`search` for `web_search`, `find` for `grep`, `cursor` for `offset`). `aliases` (extra tool names resolving to a tool, e.g. `search`/`find`) and `param_aliases` (caller-side parameter synonyms, e.g. `cursor -> offset`, `query -> pattern`) let the registry absorb that dialect without advertising it in the schema. An unregistered tool call returns `Error: unknown tool "<name>. Available tools: <...>"`, and the loop lists the registered tools so the model can pick a real one. `open` also tolerates a URL string in its `id` argument by treating it as the URL.

## Adding a tool

1. Open the plugin or module where the tool belongs.
2. Use the `@registry.register(name, description, parameters)` decorator.
3. `parameters` follow the OpenAI function calling JSON schema format.
4. The handler receives keyword arguments matching the schema.
5. Return a string - the tool result injected into the conversation.
6. Add the optional metadata above for loop behavior, permissions, and display.

Example:

```python
@registry.register(
    name='pdf2text',
    description='Extract text from a PDF',
    parameters={'type': 'object',
                'properties': {'path': {'type': 'string'}},
                'required': ['path']},
    permission='read',
    path_arg='path',
    key_arg='path',
)
def pdf2text(path):
    return extract(path)
```

## Result size and large files

Tool results are sent to the model verbatim, up to the `tool_max_result_chars` cap (default `100000`, `0` = unlimited). A result over the cap is cut at a line boundary with a trailing `... (truncated)` marker. `list_dir` also caps returned entries (`list_dir_max_entries`, default `200`) with a `... (showing first N of M entries)` marker, so a large tree stays bounded regardless of name lengths.

`file_read` helps the model page through large files without hitting a cap:

- Every result header reports the total size: `# <path> - <N> lines, <M> chars` (plus `(showing a-b)` for partial windows), so the model learns a file's size from the first read.
- `limit=0` returns just the header as a size probe, so the model can check size before committing to a read.
- A large file is read in windows via `offset` / `limit` arguments (`file_read(path, offset=1, limit=200)`, then `offset=201`, ...).

## Tool policy

Every tool call is gated by `ToolPolicy` (`src/polyglav/tools/policy.py`), the single permission resolution point. The loop routes through it, so never special-case tool names for permission logic.

Actions are `allow` (no prompt), `ask` (single-key Y/n confirm in the loop, with Enter accepting the default), or `deny` (tool filtered from the provider schema and refused on direct calls). A declined confirm prints nothing.

Every resolution and its outcome (granted / declined / denied) is recorded to the session `permissions` array as an append-only audit trail. See [session.md](session.md).

Resolution precedence:

1. **Name-level** - `tools.deny` (always denied) and `tools.allow` (when non-empty, it is an allowlist, so everything else is denied).
2. **Category action** - the `tool_permission.<key>` action for the tool's `permission` key. `deny` here is final, skips the resolver, and filters the tool from the provider schema and from tool listings, not just direct calls.
3. **Per-invocation resolver** - a tool may declare a `permission_fn` that overrides a non-`deny` base action from its current arguments, and returning `None` defers to the category action. It fails closed: a resolver that raises denies the call instead of deferring. It is skipped when the base action is `deny` and when no arguments are available, so schema filtering (`allowed()`) keeps the tool visible for `ask`/`allow` categories. `call` resolves per target: a configured role uses its own `callable` action (default `allow`), a role outside the registry is `deny`. A sequential team asks when any stage asks and is denied when any stage is denied. A hierarchical team uses the manager's `tool_permission.call` action and requires the manager and every member to be callable. `tool_permission.call` controls whether a run may initiate a call, while `callable` controls whether it may be a target. `git_commit` defers to the `vcs` category except for `all=true`, which asks.
4. **Worktree escalation** - `read` / `list` / `write` tools pointing outside the project worktree escalate from `allow` to `ask`, and `run_command` does the same through its `cwd` argument.

The mode ([modes.md](modes.md)) is the outermost bound, applied last, after grants and per-invocation resolvers. `read` (default) denies every permission key not listed in config `access.read_tools`, so write, exec, commit, MCP, and delegation tools are filtered from the schema and refused on direct calls. `write` leaves write keys to `tool_permission`, still bounded by each key's action. A mode may also set `system_prompt`/`color` and append `tools.deny` or replace `tools.allow` in its spec. An unknown `mode` falls back to `read`. Switch with `/mode <name>` in the REPL or `--mode <name>` on `polyglav run` / `polyglav serve`.

### Worktree

The worktree is the directory holding the local `.polyglav/`, which is the launch directory, or `--path`. Launching from `~` makes the whole home directory the worktree, so subdirectories (including other projects) do not escalate. Launch inside the project or pass `--path` for project-scoped prompting. `bash` defaults to `ask`, so every `run_command` confirms unless `tool_permission.bash = "allow"`.

In headless mode (`run` / `serve`), `ask`-gated tools are denied outright (`--yes` / `--no` override), so an agent's reachable surface is exactly its `allow` tools on paths inside its worktree.

## Configuration

Tool behavior is controlled by config keys (see [config.md](config.md) for the full schema and defaults):

| Key | Default | Controls |
|-----|---------|----------|
| `exec_allow` | `[]` | `run_command` allowlist owned by `polyglav-core-exec` - token-matched prefix per chained segment, with substitution, redirection, heredocs, and multi-line commands rejected (see [config.md](config.md)) |
| `fetch_provider` | `""` | Page fetch provider for `web_fetch`, empty keeps built-in HTTP extraction |
| `glyphs` | `{}` | Glyph overrides by meaning, or `"ascii"` for the ASCII preset |
| `list_dir_max_entries` | `200` | Cap the number of entries `list_dir` returns (`0` = unlimited) |
| `project_instructions` | `"AGENTS.md"` | Per-worktree instructions file auto-loaded into the system prompt, `""` disables |
| `query_refine` | `false` | Auto-refine short `query` args via a lightweight model call |
| `query_refine_context` | `4` | Recent-message context injected into refinement |
| `query_refine_min_words` | `3` | Minimum query length before refinement applies |
| `search_fallback` | `""` | Provider retried on a search failure, empty uses the default backend, `off` disables |
| `search_provider` | `""` | Search provider name, empty uses the default backend |
| `search_results` | `10` | Number of results `web_search` returns |
| `tool_analysis` | `false` | Model-generated one-line analysis of each tool result (log-only) |
| `tool_calling` | `true` | Enable OpenAI-compatible function calling |
| `tool_max_result_chars` | `100000` | Cap every tool result at N chars (`0` = unlimited) |
| `tool_permission` | *(see config.md)* | Category actions - `read`/`list`/`edit`/`bash`/`web`/`mcp` -> `allow`/`ask`/`deny` |
| `tools.allow` | `[]` | Name-level allowlist. When non-empty, only these tools are callable |
| `tools.deny` | `[]` | Name-level deny list (takes precedence over allow) |
| `verbosity.stats` | `"inherit"` | `off` hides duration and tokens, `footer` shows them on Worked and Done, `all` also adds them to step summaries and, at `tools=all`, appends per-tool duration and result token estimates |
| `verbosity.tools` | `"inherit"` | `off` hides per-call lines and leaves the compact step summary, `all` shows one line per call without contents or params |

Handlers read config at runtime via the `_config` keyword argument, passed only when declared.

See [config.md](config.md) for the `tools.allow`, `tools.deny`, and `tool_permission` keys, and [security.md](security.md) for the threat model.

## Status and activity lines

Tool status is ephemeral REPL/CLI UI, never persisted to session files (tool calls and results are already recorded there). The default REPL display is compact: `verbosity.tools = off` prints one summary line per run of non-call steps, and the summary always prints regardless of tool detail, for example `~ 1 command, 1 edit, 1 read`. Declined, denied, or otherwise unexecuted tool calls are not counted as steps. Duration and tokens join the summary only at `verbosity.stats = all`. In every mode the live line shows the accumulating step counts, for example `1 command, 2 edits` or `1 thought` while hidden reasoning is in progress, and each stage ends with its `~` summary. In compact mode the live line shows the pending summary and never falls back to `Thinking`: an empty segment shows `1 thought` while the next stage runs, and full mode keeps `Thinking` when no steps are pending. The `ask` tool shows its question block and is not counted as a step. Each `Call`, `Delegate`, confirm prompt, question, tool error, or tool note flushes the pending summary, prints its own line, and the next summary segment starts after it. The `~` summary prints before the prompt and before `✓ approved`, so ordered segments read as `~ 1 thought`, the question, `✓ approved`, then the next segment. Set `verbosity.tools = all` to print one typed activity line per tool, `<glyph> <verb> <key_arg>` (e.g. `← Read README.md`, `→ Write test.md`, `$ Shell pytest`). Category defaults map to glyphs: read `←` Read, write `→` Write, search `%` Search, exec `$` Run, ask `?` Ask, todo `-` Todo, call `↳` Call, delegate `↳` Delegate, catalog `+` Catalog. `run_command` overrides the exec verb with `Shell`. Unmapped categories fall back to the `* <name> <value>` one-line label. Filesystem tools use the `*` glyph with distinct verbs: `* Glob`, `* List`, `* Grep`. MCP and Git use `*`.

Result contents and parameters are never printed live at any level. `/print` reprints a tool part in full, `/history` lists the parts, and `/diff` prints changed files in git diff style. At `verbosity.tools = all` and `verbosity.stats = all`, every activity line includes the tool's duration and result token estimate, for example `← Read engine.py (1s, 4,965 tokens)`. The duration is the tool's wall time in whole seconds, and the token estimate is the result size divided by four and not the request or round total. A thinking stage ends with `✓ Thought <duration>` when reasoning is visible for the agent or `verbosity.tools = all`. With tool lines off the marker shows only when reasoning is visible for the agent. Confirm prompts use the activity verb and label, for example `? Shell pytest - approve? [Y/n]`, without parameters. Call and delegate activity lines use bright blue, read mode uses teal for its prompt, and exec stays green.

When a tool call fails, the first line of its `Error:` result is echoed as a red `✗ ...` line under the activity line. Errors are never hidden. This applies to every tool through the shared dispatch point: the agent loop and policy-denied calls alike.

Soft tool results (short one-line informational notes a tool returns instead of content, like `(empty file)`, `(empty directory)`, `(no matches for "x")`, `(end of content)`, or `No search results found.`) surface as a dimmed info line. In compact mode the pending `~` summary prints first, so the note interrupts the summary and the next segment starts after it. A tool opts in by declaring a `note` predicate (a callable taking the raw result and returning whether it is a note) in its registration metadata. The result itself is unchanged and still fed to the model.

`VERDICT:` lines are internal review markers. The core hides them when it echoes a stored result or tool output, but keeps them when the model streams them directly. The session log always keeps the full text.
