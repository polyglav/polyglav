# Architecture

Polyglav is a terminal-based agentic REPL core: the model is the planner, the tool registry is how it acts. It is a zero-dependency Python app (stdlib only) built around a **single agent loop**: one SSE stream per turn where the model emits content or requests tool calls, which the loop executes and feeds back until the model answers.

## The three core layers

1. **Agent loop** (`src/polyglav/engine.py`) - the headless core. Each turn runs a single streaming request. The provider's `chat()` is a generator yielding events the engine reacts to:
   - `thinking` / `token` - streamed to the sink (`UISink`)
   - `tool_calls` - appends a `tool` part per call (name/input), executes each call, fills in its result, then continues the loop
   - `error` - records and prints, then bails
   - `done` - closes the turn (status, end timestamp) and stops

2. **ToolRegistry** (`src/polyglav/tools/registry.py`) - the single dispatch point. The model invokes tools via OpenAI function calling, slash commands are thin wrappers calling the same `execute()`. The loop never special-cases tool names - per-tool behavior comes from registration metadata. See [tools.md](tools.md).

3. **Commands** (`src/polyglav/commands/`) - user-facing affordances. A command either wraps a tool or performs a local action (`/model`, `/session`, `/sessions`).

Providers (`src/polyglav/providers/`) are OpenAI-compatible `/v1/chat/completions` backends implementing the event-generator `chat()` contract. See [providers.md](providers.md).

## Engine and TurnResult

`Engine.chat(text) -> TurnResult` is the front-end-agnostic entry point, called by the REPL (`ChatLoop`), the headless CLI (`polyglav run`), and the HTTP API (`polyglav serve`). A `TurnResult` carries:

```python
{content, thinking, tool_calls, errors, duration, usage,
 model, provider, session, status}
```

`status` is `ok`, `error`, `empty`, `truncated`, or `cancelled`. Any front-end addresses sessions via `Engine.load_or_create_session(name)`. `Engine.chat_tool(name, args)` runs a `loop`-registered tool (e.g. `call`) as a persisted agent-loop turn: the tool call and result land in the session, then the model streams its final answer.

The same runtime is callable as a tool. A UI or another agent can drive it over HTTP `POST /chat`, call its tools and read sessions over MCP, or use the CLI. In write mode, the `catalog` tool lets the assistant or an external client define roles, teams, and skills, and the same mode and tool policy apply to every caller.

## Runs

Every engine instance is a run, tracked in a process-local `RunRegistry` (`src/polyglav/runs.py`) shared across the delegation tree. A run records a numeric `id`, the agent `role`, the `session`, the `session_id` (a durable six-character handle, empty for explicit names), the `parent` run id and its ordered `children`, a `status` (`running`, `paused`, `done`, or `error`), the `task` brief, timestamps, and its `duration` and token `usage`. Delegated and team-stage engines register as children of the caller (`_new_sub_engine` passes the registry and parent id) and are finished when their `chat` returns. `RunRegistry.runs()` is the flat creation-order call log, `children(id)` walks the tree, and `rollup(id)` sums a run and its children. A sub-engine renders through `SubRunUI`. At `verbosity.subruns=summary` the caller shows the dimmed task and result, at `full` the sub-run text streams dimmed under the caller, and at `off` it keeps its text in its own session while still showing an activity line and step summary in the caller. `/status` shows live runs, and `/print session:<name>` prints a run's stored output.

## Focus

`ChatLoop.active()` returns the root engine. The REPL runs one process and one context at a time, and input follows a linear handoff to the deepest paused agent. `SubRunUI` forwards sub-run text into the caller at `verbosity.subruns=full` and the task and result at `summary`, while hidden text stays in the sub-run's own session. `/status` shows live runs, `/print session:<name>` reads a run's output, and Ctrl-C pauses the current agent, the deepest active run, where a plain prompt continues it, `/continue` resumes it, and `/cancel` cancels it and hands the cancellation to its caller, and idle Ctrl-C requires a second press within two seconds to exit. The `prompt_role` and `focus_on_delegate` config keys are gone. The live prompt is a mode-colored `> `, and the submitted line reprints in the same color.

## Memory

A run's own session is the context within a run. Across runs, continuity is bounded memory owned by `polyglav-core-memory`, one compacted Markdown summary per scope under `.polyglav/memory/` (`roles/<role>.md`, `teams/<name>.md`, `jobs/<name>.md`). Role memory is injected into a sub-agent's system prompt and refreshed after its run, and team/job memory is injected into briefs and refreshed after their runs, all through the same compaction summarizer with the previous memory as a seed. `memory`, `memory_scopes`, and `memory_max_chars` gate and cap it, and `/memorize` writes a scope on demand. See [memory.md](memory.md).

## One stream, one round trip

When no tools are used, a turn is a single streaming request, with no separate non-streaming decision round. `chat_nonstreaming()` is reserved for auxiliary decisions: query refinement, tool-result analysis, compaction. The `<thinking>` marker split lives in the engine so thinking stays separate from content in JSON results and session logs.

## UI sinks

The loop renders through a `UISink`, a `typing.Protocol` of methods the loop calls as events happen (`token`, `thinking`, `tool_status`, `tool_begin`, `tool_end`, `activity`, `turn_begin`, `turn_end`, `footer`, `confirm`, `error`, ...). Structured progress is also emitted as versioned observer events, independent of sink visibility; see [embed.md](embed.md):

| Sink | Purpose |
|------|---------|
| `ReplUI` | Terminal REPL: ANSI streaming with a color language (teal read prompts, orange write prompts, asks, and confirm prompts, bright blue call/delegate lines, green exec, red errors, dim reasoning and output), optional markdown, compact step summaries, single-key `[Y/n]` confirm prompts, footer stats |
| `HeadlessUI` | `run` / `serve`: stderr diagnostics, auto-approve/deny confirm policy, never blocks on stdin |
| `SubRunUI` | Forwards sub-run task and result at `verbosity.subruns=summary` and text at `full`, and forwards reasoning under `verbosity.thinking`, with indentation and role context |
| `NullUI` | Silent, for tests and hidden sub-engines, whose output goes to their own session |

`ReplUI`'s markdown rendering (code blocks, inline code, bold) is a lightweight token-level state machine in `polyglav-core-repl`, gated by `streaming=markdown`.

The compact step summary is driven by `tool_begin` and `tool_end` sink events. `ReplUI` counts commands, edits, reads, searches, and tools into the current segment, prints `= ... (duration, tokens)` when the segment ends, and starts a new segment after every `Call`, `Delegate`, or question. The engine stores the aggregate counts on the root turn as `steps` for `/history`, and tool parts carry their `category` and any spawned `sub_sessions`.

## Front-ends

| Front-end | Entry | Mode |
|-----------|-------|------|
| REPL | `polyglav` | Interactive shell with readline history, tab completion, slash commands |
| CLI | `polyglav run` | One-shot headless chat, JSON or text output, for scripting and CI/CD |
| HTTP | `polyglav serve` | Stdlib `ThreadingHTTPServer` JSON API over the same engine |

Agents talk to each other over the same `POST /chat` API that `polyglav serve` exposes, which is how fleets and swarms compose. See [fleet.md](fleet.md), [swarm.md](swarm.md), [api.md](api.md).

## Sessions

Every turn appends to a session, a complete append-only JSON log of messages, tool calls and results, reasoning, and errors. The provider payload is prepared from the log by `_provider_messages()`. See [session.md](session.md).

## Plugins

Plugins extend the core with tools, providers, commands, and services without changing it. `PluginManager` discovers plugins in the bundled, global, and local roots, validates manifests, and hooks them into the live registries. The core stays stdlib-only, and plugin dependencies are imported lazily. See [plugins.md](plugins.md).

## Source layout

```
src/polyglav/
├── __main__.py          # python -m polyglav
├── cli.py               # headless entry points
├── commands/            # command registry + builtins
├── config.py            # JSON config (global + local merge)
├── engine.py            # headless agent core - Engine, TurnResult, chat_tool, run_subagent, run_team
├── main.py              # CLI arg parsing + bootstrap (REPL, run, serve, ...)
├── modes.py             # read/write caps and descriptions merged into tool policy
├── models.py            # global approved-model registry (models.json)
├── plugins/             # plugin manager
├── providers/
│   ├── __init__.py      # PROVIDERS registry + detect_provider (host patterns)
│   ├── base.py          # BaseProvider + OpenAICompatibleProvider
│   └── registry.py      # ProviderRegistry (providers.json - keys + base URLs)
├── sessions/            # session CRUD
├── tools/               # tool registry, tool policy, call, delegate, ask, plan, todo
├── role_model.py        # role model and permission helpers
├── ui.py                # HeadlessUI, NullUI, glyphs, markdown, and prompt primitives
└── utils/               # urllib-based SSE streaming
```

## Extension points

- **Adding a tool** - see [tools.md](tools.md)
- **Adding a provider** - see [providers.md](providers.md)
- **Adding a command** - registered via `@registry.register()`. A command performing a tool action calls the tool registry rather than reimplementing it
- **Adding a plugin** - see [plugins.md](plugins.md)
