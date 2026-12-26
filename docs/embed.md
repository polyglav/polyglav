# Embedding and Events

Polyglav's agent loop is front-end agnostic. The HTTP API, the REPL, the CLI, and
in-process callers all drive the same engine, and structured progress is exposed
through observer events with a versioned schema.

## Event schema v1

An observer is a callable `fn(event: dict)` registered with
`engine.add_observer(fn)`. Sub-engines inherit the caller's observers, so one
observer sees root and sub-agent events, distinguished by `role`, `sub`, and
`session`.

Every event carries the envelope fields:

| Field | Meaning |
|---|---|
| `v` | Schema version, currently `"1"` |
| `type` | Event type from the table below |
| `seq` | Monotonic per-engine sequence number, starting at `1` |
| `ts` | UTC ISO timestamp with milliseconds |
| `turn_id` | Turn handle (`""` until a turn is bound) |
| `run_id` | Run id from `RunRegistry` |
| `role` | Role name of the emitting engine, empty for the root |
| `sub` | `true` when emitted by a sub-engine |
| `session` | Session id of the emitting engine (the child session for `sub.*`) |

### Event types

| Type | Payload |
|---|---|
| `turn.start` | `origin`, `model`, `provider`, `mode` |
| `attachment` | `part`, `attachment_id`, `name`, `mime`, `size`, `path` |
| `turn.end` | `status`, `duration`, `usage`, `finish_reason`, `cost` |
| `round.start` | `turn`, `round`, `ctx_tokens`, `context_blocks`, `started_at`, `started_mono` |
| `round.end` | `turn`, `round`, `status`, `finish_reason`, `usage`, `input_tokens`, `cache_read_tokens`, `cache_reported`, `completion_tokens`, `ctx_tokens`, `started_at`, `started_mono`, `ended_at`, `ended_mono`, `duration`, `cost` |
| `thinking.delta` | `text` |
| `text.delta` | `text` |
| `tool.start` | `turn`, `round`, `part`, `name`, `category`, `arguments`, `path` |
| `tool.progress` | `name`, `chars` |
| `tool.end` | `turn`, `round`, `part`, `name`, `category`, `arguments`, `output`, `path`, `result_tokens`, `is_error`, `duration` |
| `usage` | `turn`, `round`, `usage`, `cost` |
| `compaction.start` | `compaction_index`, `turn`, `round`, `boundary_turn`, `boundary_part`, `context_before`, `rounds_summarized`, `tokens_summarized` |
| `compaction` | compaction record fields: `compaction_index`, `turn`, `round`, `auto`, `reason`, `usage`, `context_before`, `context_after` |
| `permission.request` | `request_id`, `name`, `label`, `deadline` |
| `ask.request` | `request_id`, `question`, `context`, `options`, `origin`, `deadline` |
| `sub.start` | `role`, `depth`, `run_id`, `task` (envelope `session` is the child session) |
| `sub.end` | `role`, `depth`, `run_id`, `status` |
| `stage.start` | `team`, `stage`, `index` |
| `stage.end` | `team`, `stage`, `index`, `status` |
| `error` | `code`, `message` |

Event emission does not depend on UI visibility. `verbosity.*` controls terminal
rendering only, and an attached observer receives every event listed above.

`polyglav.events.validate_event(event)` checks an event against the v1 schema,
and `EVENT_TYPES` / `EVENT_REQUIRED` expose the table. Changes after v1 are
additive only.

Each turn record and `TurnResult` carry a short hex `turn_id` and a `cost`
estimated from `cost.rates` (`input`, `output`, `cache_read` USD per million
tokens keyed by `provider/model`, `provider`, then `default`). `round.end`,
`usage`, and `turn.end` carry their `cost`. Events routed to a `TurnHandle`
receive a per-handle monotonic `seq`, so sub-engine events interleave in order.

## Attachments

`POST /turns` and `POST /chat` accept `attachments: [{name, mime, data_base64}]`,
and `Runtime.chat(..., attachments=...)` accepts the same list plus
`Runtime.run`. Entries are validated and base64-decoded synchronously. URL
attachments are rejected. Each file is written under
`.polyglav/attachments/<session>/<attachment_id>/<safe name>` with private
permissions (mode `0600`), and its metadata (`id`, `name`, `mime`, `size`,
`path`, `sha256`) is stored as an `attachment` part after the user part.
`attachment_max_bytes` (default 10 MB) caps each decoded file.

An `attachment` observer event announces each stored part after `turn.start`.
For provider messages, text-like attachments are inlined as a text content part
with the file text (capped at 20,000 characters), images become an
`image_url` data URL part when the provider sets `supports_images = True`, and
binary attachments fall back to a text note with their stored path.

## Embedded runtime

`polyglav.embed.Runtime` wraps one engine, attaches itself as an observer, and
runs turns off the calling thread so callers can stream events or wait for the
result:

```python
from polyglav.embed import Runtime

runtime = Runtime.open('/path/to/project', sink=my_sink)
handle = runtime.chat('summarize the readme', session='work')
for event in handle.events():
    print(event['type'], event.get('text', ''))
result = handle.wait()
```

| Method or attribute | Description |
|---|---|
| `Runtime.open(path=None, *, sink=None, ui=None, config=None, engine=None, plugin_manager=None, provider=None, runs=None, approve_models=False)` | Build a runtime from a project path or an existing config or engine |
| `runtime.chat(prompt, session=None, *, sink=None, origin='embed', turn_id=None)` | Start a turn and return a `TurnHandle` immediately |
| `runtime.run(prompt, session=None, *, origin='embed')` | Start a turn and block for its `TurnResult` |
| `runtime.cancel(turn_id)` | Request cancellation of a running turn, returning whether the request matched |
| `runtime.handle(turn_id)` | The `TurnHandle` for a known turn |
| `runtime.sessions` / `runtime.close()` | Session manager and flush-on-close |

`TurnHandle` exposes `turn_id`, `closed`, `result`, `error`, `events(after_seq=0, follow=True)`
(also its iterator), `wait(timeout=None)` (raises `TimeoutError` when the turn is
still running and re-raises a turn exception), and `cancel()`.

`Engine.request_cancel(turn_id=None)` is the underlying flag. The loop checks it
between provider tokens, before each tool execution, and before the next round.
A cancelled turn ends with status `cancelled`, its in-flight stream closes, any
tool call not yet started is recorded as `[cancelled]`, and `round.end` /
`turn.end` report `cancelled`. The REPL's paused-turn `continue_turn()` /
`cancel_turn()` behavior is separate and unchanged.

A `Runtime` owns one workspace: one plugin manager, one run registry, one
session manager, and lazily created session engines. Each session behaves like
its own engine (`runtime.chat(..., session='work')` and `session='other'` run
concurrently), while turns on the same session serialize on a per-session lock.
`serve.max_sessions` caps live engines (least recently used idle engines are
evicted after their session is materialized), and `serve.session_idle_seconds`
evicts idle engines on later access. `runtime.handles()` returns known turn
handles, `runtime.engines()` the live engines, `runtime.default_engine()` the
engine for the unnamed default session, and `runtime.plugin_manager` the shared
plugin manager.

`Runtime.open(..., provider=..., approve_models=True)` injects a provider for
every engine and approves the configured model, which is useful for embedding
and tests. `serve.event_buffer` bounds each turn's replay buffer in `TurnHandle`.
`runtime.rename_session(old, new)` evicts or updates the live session engine and
renames the stored document, references, and sidecars. `runtime.delete_session(name)`
evicts the engine, deletes the files, and gives a fixed engine a fresh session
when its current one is removed.

## Decision handler

`Engine.set_decision_handler(fn, timeout=...)` replaces the interactive UI for
confirmation and ask decisions. When set, a confirming tool call emits
`permission.request` with `request_id`, `name`, `label`, and `deadline`, then
calls `fn(event)` and allows the call only when the returned mapping has
`{"decision": "allow"}`. The `ask` tool's user channel emits `ask.request` with
`request_id`, `question`, `context`, `options`, `origin`, and `deadline`, then
calls `fn(event)` and reads `{"answer": "..."}` from the result. Exceptions,
`None`, or an empty result fail closed: deny or no answer.

`Runtime.set_decision_handler(fn, timeout=...)` stores the handler for future
session engines and applies it to live engines. Sub-engines inherit the handler
and their own ask adapter, so a sub-agent's user-routed ask and permission
confirm still report the sub-agent's role and session. Caller-routed asks keep
resolving in-process through the delegating agent's provider.

`serve.decision_timeout` clears an unanswered request after the configured
seconds (auto-deny, empty answer) so a disconnected client cannot hang a worker.
`DecisionBroker` in `polyglav-core-serve` implements this handler over HTTP
decisions.

## Tools, providers, models

`Runtime.list_tools(session=None)` returns the tool schemas and metadata allowed
by the policy for that session's mode. `Runtime.execute_tool(name, arguments=None,
session=None)` runs a direct tool synchronously through the same policy and
returns `{output, is_error, permission}`, or starts a loop tool as a persisted
turn and returns `{status, turn_id, loop}`.

`Runtime.providers` and `Runtime.models` are the workspace registries, rooted at
`Config.global_dir`. `Runtime.provider_entries()` returns masked entries,
`connect_provider(provider, base_url='', api_key=None, model='')` probes before
storing, and `remove_provider`, `check_provider`, `provider_models(provider,
refresh=False)`, `select_model(provider, model)`, `current_target()`, and
`update_config(key, value, persist=True, reinit_provider=False)` cover the HTTP
API. Injected providers (`Runtime.open(..., provider=...)`) are never
reinitialized by these operations.

## Workspace profile

`polyglav.workspace.Workspace` describes one workspace profile: `id`, `root`
(the project directory holding `.polyglav`), optional `global_dir` (the
home-style base for `.config/polyglav`, credentials, models, roles, teams, and
skills), `plugin_roots`, and an optional `token`. `Workspace.config()` builds a
`Config(path=root, global_dir=...)` and applies the extra plugin roots.
`Workspace.from_spec(id, spec)` accepts a path, a dict, or another profile.

`Runtime.open(..., workspace=workspace)` builds the runtime from the profile.
`runtime.describe_workspace()` and `runtime.update_workspace(patch)` read and
edit profile-level settings, `runtime.config_listing()` and
`runtime.set_config(key, value)` expose the masked config view, and
`runtime.plugin_entries()` / `runtime.set_plugin_enabled(name, enabled)` list
and toggle plugins. Catalog helpers cover roles and teams
(`list_roles`, `get_role`, `validate_role`, `save_role`, `delete_role` and the
team equivalents), skills (`list_skills`, `get_skill`), and role or team runs
(`run_role`, `run_team`) that return a `TurnHandle` streaming `sub.*` and
`stage.*` events under the root turn id.

## Memory and cost helpers

`Runtime.read_memory(scope, name)`, `write_memory(scope, name, content)`, and
`delete_memory(scope, name)` expose the memory service for the workspace
worktree, with scopes `role`, `team`, and `job`. `cost.rates` drives the `cost`
field on `TurnResult`, `round.end`, `usage`, and `turn.end`.

## UI sink protocol

`polyglav.ui.UISink` is a `typing.Protocol` for the methods the loop calls as it
runs (`token`, `thinking`, `tool_begin`, `tool_end`, `tool_status`, `activity`,
`turn_begin`, `turn_end`, `footer`, `confirm`, `ask`, `error`, ...). The bundled
sinks (`ReplUI`, `HeadlessUI`, `SubRunUI`, `NullUI`) satisfy it, and
`tests/test_events.py` checks protocol conformance.
