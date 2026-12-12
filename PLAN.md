# Execution Plan

Groups the next tasks from `TODO.md` (`## Open`) into work packages, each providing a distinct next-level capability. Packages are ordered top-to-bottom by urgency and importance, vision-first. Re-rank the packages against the backlog before starting each next step (docs-first for the roadmap phases).

Finished tasks are removed from this file and live in detail under the matching version in `CHANGELOG.md`.

## Method

- Effort: S < M < L
- Provides: the capability the task delivers

## Autonomous asks

A dispatched run must not interrupt the operator with every question. The site promises "Start at one prompt. Let it work.", but every sub-agent and team ask currently reaches the terminal. Caller routing existed in v0.42 and was removed in v0.45 with the focus cleanup, and jobs kept the only agent-backed responder. Restore it with a permission-aware rule: the root asks the user, a sub-agent asks its caller when the caller can grant the request, and the manager role carries the one-time grants its members need.

| Task | Effort | Provides |
|------|--------|----------|
| Caller ask routing - root asks the user, a sub-agent asks its caller when the caller's grant ceiling covers the request, and a caller grant is one-shot with `granted_by=caller` | M | a run that does not interrupt the operator |
| Manager ask routing - team members ask the manager, answered by a consult of the manager model, with the manager role's `grant_permission` carrying the member categories | M | teams that resolve their own questions |
| Ask routing tests - root, delegate siblings, sequential and hierarchical teams, permission grants, and headless behavior | S | confidence in the autonomy path |

## Security hardening and honest boundaries

The shell allowlist, the JSON API, and the session store are where a local-first tool meets hostile input. The cheap gaps now fail closed, and the documentation no longer claims a boundary that only the exec sandbox can deliver. What remains is the static-check widening that those checks depend on.

| Task | Effort | Provides |
|------|--------|----------|
| Mypy widening - clean up the 48 findings in `engine.py`, move it into the allowlist, and widen module by module | M | a typecheck that covers the core |
| Ruff rule widening - the unused-import, redefined-while-unused, and nested-`with` tiers | S-M | a linter that catches more than syntax |

## Self-development team enablement

The selfdev teams run unattended and land their work. Runs are sequential, and the REPL can pause or resume one. The remaining gaps are replying to a parked ask and committing each docs task as it lands.

| Task | Effort | Provides |
|------|--------|----------|
| Ask continuation - answering a parked ask resumes and continues its origin run in place, not only injecting the answer into the session | M | reply to stacked questions and continue |
| Docs writer commits each added task - commit the tasks right after the operator's prompt, then work one point at a time | S | tasks land as agreed |

## Memory and role instructions

A delegated role remembers the user's instructions across runs, long role instructions live in full-length Markdown, and a conclusion stage lets a finished run improve the catalog.

| Task | Effort | Provides |
|------|--------|----------|
| Shared codebase research - a role consults a shared research note (or memory) so roles do not re-read the same files | S-M | no duplicated reads |
| `memorize` as a tool - memory writes through a tool an agent calls | S-M | memory the agent maintains |
| Memory references and self-improvement - bounded summaries point at full artifacts, and a conclusion stage distills finished runs into role memory and skills | M | recall and self-improvement |

The modes-first redesign removed root roles, so root-role memory folded into role memory for delegated roles. The remaining work is a refresh path for that memory (the conclusion stage), otherwise an updated memory file is not re-injected until the next run.

## Skill versioning and learning

A finished run can leave a shareable procedure, not only role memory. Skills stay local by default, carry a version and timestamp, and move to global only on an explicit promotion.

| Task | Effort | Provides |
|------|--------|----------|
| Skill version archive - version, timestamp, hash, and archived revisions under `.polyglav/skills/.versions` | M | recoverable skills |
| Skill version commands - `/skills versions`, `/skills restore`, and `/skills diff` | S | inspect and roll back |
| Learn command - draft a skill from a verified session and save it locally or globally | M | shareable procedures |
| Skill promotion - copy a local skill to `~/.config/polyglav/skills` with source and timestamp | S-M | manual sharing |
| Skill auto-enhancement - a gated conclusion stage writes or patches local skills only | M | a self-improvement loop |

## Role boundaries, skills, and project knowledge

A role's file and folder access is a config rule, not a prompt, and a skill is tool or framework centered while the project description lives in `AGENTS.md`.

| Task | Effort | Provides |
|------|--------|----------|
| `.polyglav` directory layout - reserved subfolders and file names, documented | S-M | a predictable state layout |
| Catalog review - add a `python` skill and keep each skill tool, language, or framework centered | S | reusable skills |
| Hidden files and allowed roots - hide secrets and config from tools by default, restrict visible paths | M | no accidental exposure |

## Agent catalog, permissions, and presentation

The catalog grows the fields and rule shapes an agent needs to be a first-class, self-describing profile: resource-scoped access, presentation, kind, durable approvals, and a Markdown catalogue for teams and skills.

| Task | Effort | Provides |
|------|--------|----------|
| Ordered resource-scoped permission rules - `{action, resource, effect}`, wildcards, last match wins, multi-file deny | M | policy-enforced boundaries |
| Agent kind and default agent - root/delegated/both plus a default startup role | S-M | role selection by kind |
| Agent presentation and limits - `color`, `hidden`, `disabled`, and a step cap | S | a first-class agent profile |
| Durable approvals and a hard-deny layer - project-scoped `always` grants, exact-args, deny-only policy | M | approvals that outlive a run |
| Markdown catalogue for teams and skills - JSON index plus Markdown body, migrated | M | portable, editable catalogs |
| Per-agent request overlays - request headers and body overlay per role | S-M | per-agent request tuning |

## Output legibility

A session leaves a durable record, status lines stay legible when a tool argument is large, and role prompts keep reports short.

| Task | Effort | Provides |
|------|--------|----------|
| Batched structured asks - several decisions in one structured ask | S | fewer round trips |
| Prompt brevity budget - every role prompt states a short output budget and a fixed report shape, so a report is a few lines instead of an essay | S | less scrolling |

## Delegation & swarm

Agents cooperate through types, delegation, and team stages. Sub-agents use the caller's provider, plugin manager, and worktree (see `docs/swarm.md`).

| Task | Effort | Provides |
|------|--------|----------|
| Per-agent todo lists - view a delegated agent's tasks, mark items done, read its session after the run, and ask for the current state (OpenCode-style) | M | current state of a delegation |
| `/agent` types - interactive type selection/run UX (type registry, sub-engine, and `call` landed) | M | pick a type and run with it |
| Custom system prompts per session | S-M | per-site instructions |
| Role directory scan for export/import - read `.polyglav/roles/*.md` (front-matter roles) to import and export roles to Markdown | S-M | portable role definitions |

## Jobs operations + report-back

React to and see jobs from outside the box. Run teams on schedule.

| Task | Effort | Provides |
|------|--------|----------|
| Job event hooks - the scheduler emits typed transitions (`proposed`, `approved`, `will_run`, `executing`, `verified`, `failed`, `timeout`, `waiting_approval`) to registered `services`, channel-agnostic core | M | notification source |
| Job notifications and outbound connectors - one event stream over a stdlib webhook, then email and Telegram, with approve, reject, run, and disable routed to the jobs API | M | one notification stream |
| Inbound run triggers - accept webhook events that start a run or answer a job question | M | external triggers |
| Jobs and fleet control API, then Control UI - `GET /jobs` and `POST /jobs/<name>/approve|reject|run|disable` on `polyglav serve`, a fleet-wide `--root` list, and a stdlib web Control UI | M | one control surface |

## Tool engineering for agents

Tools are the provider-facing surface: one OpenAI-compatible contract, registry metadata drives the loop. Hardening it for any provider (weak OpenAI-compatible backends especially), from the Anthropic tool-writing principles (choosing the right tools, namespacing, meaningful context, token efficiency, description prompt-engineering) and the tool-use evaluation methodology.

| Task | Effort | Provides |
|------|--------|----------|
| Tool spec polish - `grep.glob` -> `include`, description examples / preference guidance | S | unambiguous parameters and clearer tool selection |
| Full `file_*` namespace extension - if `file_glob`/`file_grep` prove better with most models, extend the prefix to `list_dir`/`glob`/`grep` (old names stay aliases) | S-M | consistent namespace |

## Fleet & control plane

Run many scoped agents under a supervisor with a control surface.

| Task | Effort | Provides |
|------|--------|----------|
| Immutable agent config - `polyglav serve` agents cannot change their own configuration, permissions, or tool list | S-M | control-plane rule |
| Multiuser API and queue - a fleet-level central model layer with request queues and per-token rate limits | M | many feeds without blocking the loop |
| Headless web API plugin-first - stdlib `http.server` fallback, richer framework (FastAPI) via the dependency plugin | S-M | fast API without core deps |
| Observability + telemetry decision - latency/cost/error metrics, Pi-style contracts | M | measured operations |

## Plugin ecosystem

Capabilities install as discoverable, isolated packages.

| Task | Effort | Provides |
|------|--------|----------|
| PyPI plugin source - install from `importlib.metadata` entry points | M | regular-package plugins |
| Plugin registry / marketplace - discoverable plugin sharing | M-L | plugin discovery |
| Shared plugin virtualenv - one venv for all plugin dependencies | M | isolated deps, one venv |
| Per-plugin virtualenv isolation - per-plugin `.venv`, site-packages injected at import | M | strongest dependency separation |
| Externalize bundled plugins - versioned repos, bundled copies stay the default | M | versioned bundled plugins |
| Cross-plugin tool router - virtual tool names (`open`, `search`, ...) dispatch per-argument to the matching plugin handler | M | context-aware dispatch |
| Content ingestion - cache web and PDF results under `.polyglav/files`, scrape full pages, and convert local or remote PDFs to text | M | reusable content |
| Agent folder watcher - process new files on arrival | S-M | arrival-driven work |

## Apple Foundation Models on-device integration

Apple's on-device model is reachable from Python through the `apple-fm-sdk` alpha. It has no HTTP endpoint, a 4096-token context, cumulative streaming snapshots, and no tool calls on the streaming path, so it cannot reuse the OpenAI-compatible provider base. One bundled plugin integrates it in two stages: an `on_device` tool for an immediate, low-risk SDK check, then an `apple-fm` chat provider.

| Task | Effort | Provides |
|------|--------|----------|
| `on_device` tool - bundled `polyglav-core-apple-fm` plugin exposing an `on_device` tool for summarize, classify, and extract prompts, with lazy SDK import, availability reasons, and input and output caps | S-M | first on-device call and a private local helper |
| `apple-fm` chat provider - `BaseProvider` subclass with snapshot-to-delta streaming, provider-side context trimming, no tool calling, and `_fetch_models` and `check_connection` overrides | M | offline, private chat provider |
| Apple FM docs and tests - `docs/providers.md` row and section, `docs/plugins.md` bundled list, `docs/testing.md` row, default `plugins` entry, mocked SDK tests | S | documented and tested integration |

The provider uses a fresh `LanguageModelSession` per turn, since Polyglav's provider context is authoritative and a persisted SDK transcript would duplicate history against the 4096-token window. Tool calling stays out of the first provider cut, and the relay that would add it lives in `TODO.md` only.

## Developer workflow

Repo-aware coding assistance: version control, lint/format/test wrappers, scoped shell policy, per-worktree context.

| Task | Effort | Provides |
|------|--------|----------|
| Workspace sessions - tools write into a scoped `--workspace` dir, optional git sync | M | scoped workspaces |
| `code_debug` / `compile` - pdb/gcc/rustc wrappers (test/lint/format landed as `code_test`/`code_lint`/`code_format`) | S-M | debug + compile |
| Dev tool fallback - `code_lint`/`code_format` print a setup hint when the configured linter/formatter is absent and honor the `dev.lint_cmd`/`dev.format_cmd` overrides | S | lint/format in any repo |

## Knowledge & memory

Answers drawn from past sessions and local documents, bridging toward a vector store.

| Task | Effort | Provides |
|------|--------|----------|
| Session recall - full-text search over past sessions | M | answer from own history |
| Grep text index - internal bundled plugin (stdlib) indexing converted text files | M | search my notes in the worktree |
| `docs_search` - local grep + DuckDuckGo doc lookups | M | documentation lookups |
| Hybrid RAG + vector store | L | local semantic search |
| Topic-aware ranking - classifier for query intent to weight search results | M | intent-weighted results |
| Citations / source attribution - URL + snippet with every answer | S-M | grounded answers |

## Remote channels

Command agents from messaging apps.

| Task | Effort | Provides |
|------|--------|----------|
| Channel gateway - one adapter surface over the engine/serve API | M | one adapter surface |
| Telegram adapter - long-polling bot, send + receive | S-M | Telegram channel |
| WhatsApp adapter - business-API HTTP channel | M | WhatsApp channel |
| More adapters (Discord, Signal, email) | S-M | extra channels as plugins |
| Remote auth + session scoping + headless deny | M | secure remote command |

## Interactive analysis & notebooks

Data work inside the loop.

| Task | Effort | Provides |
|------|--------|----------|
| Interactive data analysis - CSV querying, SQL execution | M | data work in the loop |
| Notebook mode - persistent editable cells with run outputs | L | iterative data work |

## Share & polish

Session artifacts become navigable.

| Task | Effort | Provides |
|------|--------|----------|
| Bookmarks (`/bookmark`) | S | session pinning |
| Command palette / fuzzy history - CTRL-P style history search | M | fast history search |

## Enterprise operations & data

Durable, auditable workflows over plant and business data.

| Task | Effort | Provides |
|------|--------|----------|
| Hash-chained audit log | M | tamper-evident additive log |
| Edge / offline store-and-forward | M | buffering for unreliable connectivity |
| Sandboxed exec - namespace/container isolation for `run_command` | L | safe shell |
| Tool dry-run mode - propose args/effects without executing | S-M | safe tool gateway |
| Connectors (`read_stream`/`write_stream`) - MQTT, OPC-UA, Modbus data channels | M-L | industrial data channels |
| Time-series, inference, optimisation tools - anomaly/forecast, `model_infer`, scheduling | M | plant analytics |
| SCADA control + reporting - registers, Markdown/PDF/BI push | M | plant control + reporting |
| Onboarding wizard, RBAC, queue scaling - MES/data-source setup, roles, concurrency | M | enterprise readiness |

## Release & community

Distribution and outward-facing presence.

| Task | Effort | Provides |
|------|--------|----------|
| `polyglav update` | M | self-update |
| Standalone binary build | M | single executable |
| Docs site (ReadTheDocs) | S-M | ReadTheDocs reference docs |
| Community channels - Discord/X slots in README | S | community presence |

## How the layers compose

One round hands off in three steps:

1. **Start** - the operator starts a task: `polyglav jobs add`/`run` for scheduled work, or a REPL prompt or `/tool call <target>` for ad-hoc work. The jobs operator API adds a remote start (`POST /jobs/<name>/approve`) later
2. **Distribute + review** - the assistant splits the task into subtasks and calls them: sequentially by type or team stage today (`call`, `Engine.run_team`), routed to fleet agents over `POST /chat` once cross-process calls land, with auditor agents reviewing the output (generate > check > correct)
3. **Return** - results come back to the operator: the call result, team memory, or job summary today, the jobs operator API + webhook/email/Telegram connectors when the jobs layer lands. The fleet supervisor restarts crashed processes underneath. The jobs layer restarts failed work - two kinds of restart, both compose

Fleet is the substrate that stays up, not the conductor of the work.
