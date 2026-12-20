# API

`polyglav serve` runs an HTTP JSON API on `127.0.0.1:8787` by default (override with `--host` / `--port`).

```bash
polyglav serve
# polyglav serve (read mode, no auth) - http://127.0.0.1:8787 (POST /chat, POST /turns, GET /turns/<id>, GET /turns/<id>/events, POST /turns/<id>/cancel, POST /cancel, GET /sessions, GET /health, GET /version)
```

All responses are JSON with `Content-Type: application/json`.

## Authentication

`polyglav serve` refuses to bind a non-loopback host without a token. Supply it with `--token`, `POLYGLAV_TOKEN`, or `serve.token` in config. Every route except `/health` and `/version` requires `Authorization: Bearer <token>`, and a missing or wrong token returns `401`.

```bash
TOKEN=$(openssl rand -hex 16)
polyglav serve --token "$TOKEN"
curl -H "Authorization: Bearer $TOKEN" localhost:8787/chat -X POST \
  -H 'Content-Type: application/json' -d '{"prompt": "Hi"}'
```

`--allow-unauthenticated` (or `serve.allow_unauthenticated`) permits a non-loopback bind without a token. Use it only for a container that publishes its ports on `127.0.0.1`, where the container-internal bind has to be `0.0.0.0` and nothing leaves the host. `/health` stays open so a monitor can poll it without credentials.

## POST /chat

Runs one agent turn on the same engine as the REPL and CLI. Request body:

| Field         | Type     | Description                                             |
|---------------|----------|---------------------------------------------------------|
| `prompt`      | string   | **Required.** The user message                          |
| `session`    | string   | Optional. Load or create a persistent session by name   |

Example:

```bash
curl localhost:8787/chat -X POST -H 'Content-Type: application/json' \
  -d '{"prompt": "Hi", "session": "api"}'
```

Response is the same `TurnResult` the CLI returns (see the README). `session` is the resolved session name. Errors: `400` for a missing/empty `prompt` or invalid JSON body.

`POST /chat` returns the completed turn; the response also carries the turn's `turn_id`. The REPL and CLI stream live output. For live events over HTTP use `POST /turns`.

## POST /turns

Starts a turn and returns immediately with a turn handle. Request body:

| Field         | Type     | Description                                             |
|---------------|----------|---------------------------------------------------------|
| `prompt`      | string   | **Required.** The user message                          |
| `session`    | string   | Optional. Load or create a persistent session by name   |
| `origin`      | string   | Optional. Recorded as the user part's origin (default `api`) |

Response: `202 {"turn_id": "<hex>", "status": "running"}`. Turns on the same session are serialized; different sessions run concurrently on separate engines.

## GET /turns/{turn_id}

Returns the turn handle state: `{"turn_id", "closed"}`, plus `"status"` and `"result"` (a `TurnResult` object) when the turn finished, or `"status": "error"` and `"error"` when the worker raised. Unknown ids return `404`.

## GET /turns/{turn_id}/events

Server-Sent Events stream of the turn's v1 events (see [embed.md](embed.md#event-schema-v1)). Each event is sent as `id: <seq>`, `event: <type>`, and `data: <json>`. The stream ends after the final `turn.end` event. Heartbeat comments (`: heartbeat`) are written every `serve.stream_heartbeat` seconds while the turn is quiet.

Replay from a sequence number with `?after=<seq>` or the `Last-Event-ID` header, bounded by the per-turn `serve.event_buffer` events. Browser `EventSource` clients cannot set an `Authorization` header, so send the bearer token with `fetch()` streaming instead.

When a tool call needs confirmation the turn emits `permission.request` and blocks. When the `ask` tool reaches the user the turn emits `ask.request` and blocks. Both carry a `request_id` and `deadline`, and neither blocks the HTTP server.

## GET /turns/{turn_id}/pending

Lists the turn's open decision requests: `{"turn_id": "...", "pending": [{"request_id", "type", "turn_id", "deadline", "role", "session", ...}]}`. A `permission.request` entry carries `name` and `label`. An `ask.request` entry carries `question`, `context`, `options`, and `origin`.

## POST /decisions/{request_id}

Answers a pending `permission.request` or `ask.request`.

| Request field | Type | Description |
|---|---|---|
| `decision` | string | Required. `allow` or `deny` for a permission request. `answer` or `deny` for an ask request |
| `answer` | string | The answer text when `decision` is `answer` |

Responses: `200 {"status": "decided", "request_id", "decision"}`. `404` when the request id is unknown, already decided, or expired. `400` when the decision or answer does not match the request type. An unanswered request times out after `serve.decision_timeout` (default 120 seconds) and is denied or given an empty answer.

## POST /turns/{turn_id}/cancel

Requests cancellation of one running turn: `200 {"status": "cancelling", "turn_id": "..."}`. Unknown or already finished turns return `404`, and a queued turn that is not running returns `409`. The loop checks the request between provider tokens, before each tool execution, and before the next round. The turn ends with status `cancelled`, and any tool call not yet started is recorded as `[cancelled]`.

## As a tool for another agent or UI

`POST /chat` is the full-turn entry point for a UI or another agent. `POST /turns` plus `GET /turns/{turn_id}/events` streams a live turn, and `POST /turns/{turn_id}/cancel` stops it. `POST /cancel` keeps its legacy behavior for paused turns and also cancels running turns. `GET /sessions` reads saved session names. In write mode, the prompt can use the `catalog` tool to create roles, teams, and skills. The same mode and tool policy apply to every caller. For structured tool calls and session resources, use MCP. Jobs and fleet are CLI-first today.

## POST /cancel

Cancels paused turns in the workspace and running turns when none are paused. The response is `{"status": "cancelled", "turns": N}` when anything was cancelled, or `{"status": "idle"}` when there was nothing to cancel. For one turn, use `POST /turns/{turn_id}/cancel`.

## GET /sessions

Lists saved session names.

```bash
curl localhost:8787/sessions
# {"sessions": ["ses_20260814_192251_ab12cd", "api"]}
```

## GET /health

Liveness check.

```bash
curl localhost:8787/health
# {"status": "ok"}
```

## GET /version

Returns the installed version.

```bash
curl localhost:8787/version
# {"version": "0.57.0"}
```

Unknown routes return `404 {"error": "not found"}`.
