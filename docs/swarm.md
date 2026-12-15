# Agent swarms

A swarm is the layer of agent cooperation. A fleet is many scoped processes running side by side, and a swarm is those processes or in-process engines working together on a task. A caller agent delegates subtasks to specialized sub-agents, auditors review the output, and the group iterates until the goal is met. Fleet and swarm orchestration are two layers, not two names for one thing.

| | Fleet orchestration | Swarm orchestration |
|---|---|---|
| Concern | Running agents | Making agents cooperate |
| Unit | `polyglav serve` process scoped to a folder | Agent with a role, either a fleet process or an in-process engine |
| Primitives | Supervisor with port allocation, health checks, restart policy, config generation | `/agent` roles, `call` tool, sub-agent loops, auditor agents |
| Channel | None | `POST /chat` (cross-process) or an in-process sub-engine |
| Question | How do I keep the agents alive? | How do the agents get the job done? |

The two compose. A swarm can run on top of a fleet, each swarm agent a fleet process and `call` routing over the same `POST /chat` API. Delegation also works in-process as a sub-`Engine` with no fleet at all. The two tasks are therefore separable, and neither is subordinate to the other. See [fleet.md](fleet.md) for the fleet side.

## Building blocks

- **Roles** (`/agent`): per-agent system prompt, session namespace, and optional model override. A role makes a sub-agent specialized instead of a copy of the caller. Per-agent permission profiles build on this.
- **`call(target, task)` tool**: spawns a sub-agent loop that runs a task with a named role, session, and model, or runs a named team, and returns the result. The core swarm primitive.
- **`delegate(task)` tool**: spawns a role-less sibling for context offloading, without naming a role. The sibling inherits the caller's mode and permission cap, so it can never exceed the caller. A short identity note tells it that it is a delegated sibling, not the root, so it does not create roles or treat the task as a new root session.
- **Auditor agents**: sub-agents that review a produced output (tests, code review, fact-checking) instead of producing content themselves.
- **Generate to check to correct**: run a main agent, an auditor, and a fix pass in a loop until the auditor passes. A team expresses this as a `loop` over a producer/reviewer stage block (see [teams.md](teams.md#review-loop)).
- **PM/dev/tester orchestration**: multiple specialized agents cooperating on one outcome as a user-facing pattern.

## Roles and delegation

Roles are named agent definitions (a system prompt, optional model override, and optional per-agent tool permissions) stored in a single JSON catalog with plugin, global, and local layers (schema and permission rule in [roles.md](roles.md)). `call(target, task)` spawns a sub-agent that runs the task with the role's prompt, session, and model, and returns the result. A call resolves its permission from the selected target: a configured role uses its own `tool_permission` overrides (category `call` defaults to `allow`, so a call runs without a prompt unless a role sets `ask`), while a temporary role created only for parallel work defaults to `deny` until opted in. `delegate(task)` is the anonymous, role-less sibling for read-class context offloading.

In-process sub-engines execute synchronously (one sub-agent at a time) and render through `SubRunUI`, so `verbosity.subruns=off` keeps only the stage line and step summary, `summary` adds the dimmed task and result, and `full` streams the sub-run text dimmed under the caller. Each keeps its own session (`sub_<ts>_<id>` in the shared `sessions/` dir, the calling session recorded as `parent_id`, saved as a complete log). A caller may resume an existing run or session with `call(target=..., task=..., resume=..., context=...)`, so the same agent keeps its prior context while per-run skills extend it (see [teams.md](teams.md#resuming-a-member-run)). A resumed session whose last turn is paused continues that turn in place, with the new task appended to it. There is no standing warm-session name, because a session belongs to the run that started it. A sub-engine inherits the caller's provider, plugin manager, and worktree. The role's `system_prompt` becomes the sub-agent's system prompt, its `model` overrides the caller's when set, and its `tool_permission` carve narrows the caller's categories. The role's standing skills are injected, and a caller may layer per-run skills through `call` or a team stage, so a reusable agent keeps its identity while each task adds its own instructions. The carve is capped by the mode-derived ceiling, so a sub-agent can never gain a permission the caller was not authorized to delegate. A role that sets `grant_permission` may hand down categories it does not use itself (a supervisor that denies `edit`/`bash` can still delegate them). Sub-agents inherit the caller's mode, so a `read` session stays read-only at every depth and a role carve alone decides edit/bash within `write`. Ask-gated tools are auto-denied (no interactive confirm), so a sub-agent's effective permissions are exactly the categories its carve allows. A denial returns an explicit `permission denied` result rather than a user-decline marker, the sub-agent prompt names the auto-denied categories and forbids retrying, and the loop stops after a few consecutive denials so the agent escalates through `ask` or returns a final answer instead of looping. The `call` tool renders `↳ Call <target>`, or `↳ Delegate sibling` for a sibling, the step summary, and `✓ Worked: <target>`. At `verbosity.subruns=summary` it adds the dimmed diff of task and `↲ <result>`, and at `full` it also streams the sub-run text dimmed. A sub-agent or team stage that needs a decision or permission mid-run calls the core `ask` tool, which routes to its caller by default (a team member's caller is the manager) and to the user as the explicit escalation, prefixed with the asking session. The caller answers with a non-streaming consult of its provider, and the answer feeds back into the asking agent so it can continue instead of returning an open question. A `kind='permission'` ask is gated by `ask_policy.permission` and, when the caller's `grant_permission` ceiling covers it, adds a one-shot grant on the asking sub-agent with `granted_by=caller`. The user may grant `always` for the rest of that run. A running sub-agent shows an interruptible status line: the Braille spinner names the active stage and always yields while a confirm or `ask` prompt waits for input. There is no live focus or jump-into-session view. `/status` shows live runs and `/history --tree` shows the durable tree.

A document pipeline is a typical use: a caller agent asks a `researcher` for findings, hands them to a `writer`, has a `referencer` collect citations into a `.bib` file, and runs an `editor` to check the result against the original prompt. This is team orchestration built on roles and delegation. Named pipelines are stored as teams: sequential stage chains with per-stage task hints and stage notes, or a hierarchical manager with a member roster, in a three-layer registry (plugin contributions, global/local `teams.json`, see [teams.md](teams.md)). `Engine.run_team` executes a sequential stage chain, or runs a hierarchical manager that calls members, with per-run briefs built from the task, prior stage results, the shared team memory (`.polyglav/memory/teams/<name>.md`), and stage notes, and a rolling memory write after the run. A caller agent runs one with `call(target=<team>, kind=team, task=...)`, and the user with `/teams run <name> <task>`.

## In-process vs. cross-process

| | In-process | Cross-process |
|---|---|---|
| Unit | Sub-`Engine` in the same process | Another `polyglav serve` agent |
| Setup | Spawn a child engine with a role | Point `call` at a sibling agent's `POST /chat` |
| Isolation | Shares the caller's process | Process, worktree, and tool-policy boundaries (see fleet.md) |
| Uses | Auditors, quick subtasks, no fleet required | Team orchestration across scoped folders |

## Security

Sub-agents follow the same tool policy as any agent. In-process sub-engines share the caller's privileges. Cross-process delegation is confined by the target agent's own worktree and `tool_permission` config.