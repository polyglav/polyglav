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
| `turn.end` | `status`, `duration`, `usage`, `finish_reason` |
| `round.start` | `turn`, `round`, `ctx_tokens`, `context_blocks`, `started_at`, `started_mono` |
| `round.end` | `turn`, `round`, `status`, `finish_reason`, `usage`, `input_tokens`, `cache_read_tokens`, `cache_reported`, `completion_tokens`, `ctx_tokens`, `started_at`, `started_mono`, `ended_at`, `ended_mono`, `duration` |
| `thinking.delta` | `text` |
| `text.delta` | `text` |
| `tool.start` | `turn`, `round`, `part`, `name`, `category`, `arguments`, `path` |
| `tool.progress` | `name`, `chars` |
| `tool.end` | `turn`, `round`, `part`, `name`, `category`, `arguments`, `output`, `path`, `result_tokens`, `is_error`, `duration` |
| `usage` | `turn`, `round`, `usage` |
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
rendering only; an attached observer receives every event listed above.

`polyglav.events.validate_event(event)` checks an event against the v1 schema,
and `EVENT_TYPES` / `EVENT_REQUIRED` expose the table. Changes after v1 are
additive only.

## UI sink protocol

`polyglav.ui.UISink` is a `typing.Protocol` for the methods the loop calls as it
runs (`token`, `thinking`, `tool_begin`, `tool_end`, `tool_status`, `activity`,
`turn_begin`, `turn_end`, `footer`, `confirm`, `ask`, `error`, ...). The bundled
sinks (`ReplUI`, `HeadlessUI`, `SubRunUI`, `NullUI`) satisfy it, and
`tests/test_events.py` checks protocol conformance.
