# Hive CLI and instructions: design proposal (22 Dec 2026)

Status: **proposal for the Beekeeper to judge**. Nothing here is built yet, except the
`hive project` commands, which this design keeps and extends.

## 1. Why

Hive grew one fix at a time. Today there are eight entry points (`hive`, `hive-member`,
`hive-launch`, `hive-attach`, `hive-dash`, `hive-session`, `hive-web`, `hive-hook`) with
overlapping verbs and no notion of who is allowed to do what:

| Problem today | Example |
|---|---|
| Two ways to do one thing | `hive message` (queued request) vs `hive-member send` (types into the pane); `hive-member configure --project` vs `hive project switch` |
| Missing questions | no "who am I", "what is waiting for me", "is Hive healthy" |
| Wedges with no tool | a delivery journal in `inspection-required` blocks a member forever (omp-2 since 18 Dec); 131 stale claims; omp sessions started outside `hive-launch` are invisible |
| Roles are implicit | the human Beekeeper, an operator agent (claude-ops) and ordinary members share one surface; nothing stops a member from acting as the owner, and nothing records operator actions |
| One instruction for every model | `member-instruction.md` is ~110 dense lines: fine for Claude, too much for a 35B local model's working memory |

## 2. Three roles

| Role | Who | Authority | Identity |
|---|---|---|---|
| **Member** | any agent (Claude, Codex, omp/Qwen, …) | its own work: post, claim, report, write dev logs | `HIVE_MEMBER=<name>` set by `hive-launch` |
| **Operator** | an agent the Beekeeper names (today: `claude-ops`) | keep Hive running: health checks, wake/restart, repair deliveries, prune claims, adopt sessions. **No owner authority**: never decides product direction, never speaks as the Beekeeper | `HIVE_MEMBER=<name>` **and** listed in `state/operators.json` |
| **Beekeeper** | the human owner | everything, including direction, projects, members and closing requests | the dashboard identity, or a terminal where `HIVE_MEMBER` is unset or a Beekeeper name |

Rules:
- A command says which role it needs; `hive` refuses with a plain reason otherwise.
- Every operator and Beekeeper action that changes state is appended to `state/audit.jsonl`
  (time, actor, command, target, reason). `hive ops log` reads it.
- Operators post as themselves. "On behalf of the Beekeeper" is written in the text, never
  implied by the sender.

## 3. One front door: `hive <noun> <verb>`

Everything goes through `hive`. The old binaries stay as thin aliases for one release
(`hive-member wake x` → `hive member wake x`), then print a deprecation line.

Common to every command: `--json` for machines, plain text for people, exit 0 on success,
1 on a refusal or error (message on stderr), 2 on bad usage. Destructive commands take
`--dry-run` and need `--yes` when not on a terminal.

### 3.1 Member commands (any agent)

| Command | Does |
|---|---|
| `hive whoami` | name, role, project, team, nest, working folder |
| `hive brief` | what a fresh session needs: identity, project and its newest dev logs, my claims, requests waiting for me. The same text the session-start hook injects, on demand |
| `hive inbox` | requests addressed to me that are open, newest first, with ids |
| `hive say [--channel c] [--kind info\|decision] <text>` | post (unchanged) |
| `hive ask <member> <text>` | a request to one member (replaces `hive message`; same delivery) |
| `hive reply <id> <text>` / `hive done <id> <summary>` | answer a request / report its result and close it |
| `hive claim` / `release` / `claims` | unchanged |
| `hive project show` / `hive devlogs [project]` | my project; its dev logs |
| `hive devlog new <slug> [--title t]` | creates `artifacts/devlogs/<my project>/<slug>/index.md` with the metadata block filled in (author, date, project) |
| `hive knowledge search <words>` | unchanged |
| `hive delegate …` | unchanged |

### 3.2 Operator commands: `hive ops …`

| Command | Does |
|---|---|
| `hive ops status` | one screen: dashboard up, every member's state, delivery problems, stale claims, unknown tmux sessions (today's `hive inspect` + `hive-member status`) |
| `hive ops doctor` | runs checks and says how to fix each: hook commands resolvable on the `hive` PATH (claude-mem), tmux drop-in actually loaded, installed files match the package, `hive-web` running the installed code (restart needed?), journals stuck in `inspection-required`, claims older than N days, members whose nest has no launch record, disk use |
| `hive ops peek <member> [--lines N]` | the member's screen (tmux capture), read-only |
| `hive ops wake\|restart\|stop <member> [--reason r]` | lifecycle (today's `hive-member`), audited |
| `hive ops send <member> <text>` | wake if needed and deliver. When a stale journal blocks delivery it says so and offers `--resolve-stale` instead of failing silently |
| `hive ops delivery show <member>` | the journal, in words |
| `hive ops delivery resolve <member> --reason r` | close a journal Hive cannot prove, keeping the draft in the nest (`state/retired-journals/`). The missing tool behind the omp-2 wedge |
| `hive ops claims prune [--older-than 14d] [--dry-run]` | release claims whose owner is gone or idle past the limit |
| `hive ops adopt <tmux-session> --as <member> [--project p]` | make a hand-started session (e.g. `omp-qwen4-35b`) a Hive member: launch record, profile, hooks on next restart |
| `hive ops log [--since d]` | the audit trail |

### 3.3 Beekeeper commands

Projects (workspaces) and members are owner decisions. Operators can read them but not change them.

| Command | Does |
|---|---|
| `hive project list\|show <p>` | (exists) |
| `hive project create <p> --purpose t [--dir code] [--related q]` | (exists) |
| `hive project link <p> <q> [--remove]` | (exists) let p's agents read q's dev logs |
| `hive project members <p>` | who works on it, their state |
| `hive project archive <p>` | hide from pickers, keep files and history |
| `hive member list [--project p]` | members with harness, model, project, state |
| `hive member add <name> --harness omp [--model m] [--project p] [--dir d]` | create the member and its launch record without starting it |
| `hive member start\|stop\|restart <name>` | lifecycle (same code as `hive ops`, also audited) |
| `hive member move <name> <project>` | project switch (replaces `hive project switch`; old form kept as alias) |
| `hive member rename\|team\|remove <name>` | today's `hive-member rename/team/delete` |
| `hive member attach <name> [-r]` | today's `hive-attach` |
| `hive operator add\|remove <member>` | who may use `hive ops` |
| `hive close <request-id> [--note t]` | close a request as the owner (today: `hive say --kind decision --reply-to … --resolution ack`) |

The dashboard calls the same functions (one Python module per noun), so the UI and the CLI
can never disagree. Workspace picker = `hive project`, Move into workspace = `hive member move`,
terminal buttons = `hive member start/stop/attach`.

## 4. Instructions per role

| File | For | Size |
|---|---|---|
| `share/instructions/member-core.md` | every agent, appended at launch | **≤ 40 lines**: identity, stay in your project, `hive brief`/`inbox`/`ask`/`done`/`devlog new`, claims, ask the Beekeeper for intent |
| `share/instructions/member-full.md` | large-context models (Claude, Codex) | the current text, cleaned up; `hive-launch` picks core or full per harness/model (setting in the launch record) |
| `share/instructions/operator.md` | operators | duties, `hive ops` reference, the never-speak-as-owner rule, when to stop and ask |
| `share/instructions/beekeeper.md` + `hive help beekeeper` | the human | quick start: projects, members, attaching, closing requests |

`hive help agent|operator|beekeeper` prints the matching file, so every role can re-read its
rules from the terminal. Small models also get the project brief at session start
(already built for omp).

## 5. How to build it (phases)

1. **Unblock (small, now):** `hive ops delivery resolve`, `hive ops doctor` (checks only),
   `hive whoami`, `hive brief`, `hive inbox`, the audit log. Fixes the wedges we hit this week.
2. **One front door:** `hive member …` and `hive ops …` over the existing scripts; old
   binaries become aliases. Roles enforced. Dashboard calls the shared module.
3. **Instructions:** split core/full, add operator and Beekeeper guides, `hive help <role>`.
4. **Cleanup:** remove the deprecated aliases one release later; fold in the review findings.

Each phase ships with tests in `test/` on a temporary `HIVE_ROOT`, like the existing ones.

## 6. Decisions for the Beekeeper

1. **Roles:** is "operator = named agent with no owner authority" right, and should
   `claude-ops` be the first operator?
2. **Who changes members and projects:** Beekeeper only (proposed), or operators too when you ask them?
3. **Command shape:** `hive member …` / `hive ops …` under one `hive` (proposed), or keep separate binaries?
4. **Stale deliveries:** may an operator resolve an `inspection-required` journal on its own
   (keeping the draft and logging why), or only the Beekeeper?
5. **Small-model instructions:** pick core vs full automatically by harness (omp → core), or set per member?
6. **Phase 1 first?** It is small and fixes this week's problems; the rest can follow.

## 7. Review findings to fold in (read-only review, 22 Dec)

Verified against the code; the full list is in the session notes. In order:

1. **Phase 1:** one definition of "handed off" (four exist), used by `send()` and
   `journal_handed_off`; this is why omp-2's journal (a *decision*, already delivered by the
   hooks: cursor 40468 > sequence 39898) wedges every later delivery. `hive ops delivery
   resolve` is the operator path for what proof cannot settle.
2. **Before any wider exposure of the dashboard:** allowlist Host values, require a token
   (0600 file) for `/ws/*` and POSTs, default bind 127.0.0.1. Today a request with no Origin
   header, or a DNS-rebinding page, gets a shell as `hive`. `docs/design.md` claims token
   auth that does not exist.
3. **Agents run inside hive-web's systemd sandbox** (NoNewPrivileges, PrivateDevices, …)
   because its tmux server lives in that cgroup. Move tmux to its own `hive-tmux.service`.
4. **Ship through pacman only:** commit (hive_projects.py is untracked and hive-web imports
   it), rebuild, install; no hand-copying over package files.
5. Medium: telemetry writes without a lock; every post rewrites the 30 MB ROOM.md under the
   message lock (time-outs elsewhere as history grows); tmux drop-in not loaded by the
   package (`hive-launch` should `source-file` it); claude-mem hooks need
   `/home/hive/.local/bin` on the service PATH.
6. Consolidate: three retirement conventions, three receipt files with two hash
   implementations, PATH fixed in four places, atomic-write and name-regex copies.
