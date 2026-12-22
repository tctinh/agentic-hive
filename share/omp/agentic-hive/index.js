// Agentic Hive adapter for omp (oh-my-pi).
//
// Maps omp's extension events onto the same lifecycle that `hive-hook` serves
// for Claude Code, Codex, OpenCode and Antigravity: SessionStart,
// UserPromptSubmit, PostToolUse, Stop and SessionEnd. Inert unless HIVE_MEMBER
// is set, so it is safe to load for every omp session of the hive account.
// hive-launch loads it with `-e` and names the session up front, so the member
// has an identity before its first prompt.
//
// Context returned by hive-hook is persisted where the model will keep seeing
// it: appended to the submitted prompt, or to a completed tool result. Context
// that arrives where neither is possible waits in the member's nest until the
// next such point, so a delivered Room entry is never silently dropped.
import { execFile, spawn } from "node:child_process"
import { appendFileSync, existsSync, readFileSync, renameSync } from "node:fs"
import { join } from "node:path"

const member = process.env.HIVE_MEMBER || ""
const root = process.env.HIVE_ROOT || "/srv/hive"

function hookCommand() {
  const bin = process.env.HIVE_BIN_DIR
  if (bin && existsSync(join(bin, "hive-hook"))) return join(bin, "hive-hook")
  return "hive-hook"
}

// Run `hive-hook omp <event>` with a Claude-shaped payload and return the
// additionalContext it produced. Never throws: Hive must not break the harness.
function hook(event, payload) {
  return new Promise((resolve) => {
    let out = ""
    let child
    try {
      child = spawn(hookCommand(), ["omp", event], { stdio: ["pipe", "pipe", "ignore"], env: process.env })
    } catch {
      return resolve("")
    }
    const timer = setTimeout(() => child.kill("SIGKILL"), 15_000)
    child.on("error", () => {
      clearTimeout(timer)
      resolve("")
    })
    child.stdout.on("data", (chunk) => (out += chunk))
    child.on("close", () => {
      clearTimeout(timer)
      const parts = []
      for (const line of out.split("\n")) {
        if (!line.trim()) continue
        try {
          const text = JSON.parse(line)?.hookSpecificOutput?.additionalContext
          if (typeof text === "string" && text.trim()) parts.push(text.trim())
        } catch {}
      }
      resolve(parts.join("\n\n"))
    })
    child.stdin.on("error", () => {})
    child.stdin.end(JSON.stringify({ hook_event_name: event, ...payload }))
  })
}

// The member's project and its dev logs. A local model has no way to guess where
// they live, so say it once at session start and again whenever the Beekeeper
// switches the member to another project (the profile file changes).
function hiveCommand() {
  const bin = process.env.HIVE_BIN_DIR
  if (bin && existsSync(join(bin, "hive"))) return join(bin, "hive")
  return "hive"
}

function projectBrief() {
  return new Promise((resolve) => {
    try {
      execFile(hiveCommand(), ["project", "brief", member, "--limit", "6"], { env: process.env, timeout: 10_000 }, (error, out) =>
        resolve(error ? "" : String(out).trim()),
      )
    } catch {
      resolve("")
    }
  })
}

function profileProject() {
  try {
    return JSON.parse(readFileSync(join(root, "members", member, "state", "profile.json"), "utf8"))?.project || ""
  } catch {
    return ""
  }
}

const pendingFile = () => join(root, "members", member, "state", "omp-pending-context")

function stash(text) {
  if (!text) return
  try {
    appendFileSync(pendingFile(), text + "\n\n", { mode: 0o664 })
  } catch {}
}

function takePending() {
  const file = pendingFile()
  const claimed = `${file}.${process.pid}`
  try {
    renameSync(file, claimed)
  } catch {
    return ""
  }
  try {
    return readFileSync(claimed, "utf8").trim()
  } catch {
    return ""
  } finally {
    try {
      renameSync(claimed, `${file}.delivered`)
    } catch {}
  }
}

const joined = (...parts) => parts.filter(Boolean).join("\n\n")
const wrap = (text) => `<hive>\n${text}\n</hive>`

export default function (pi) {
  if (!member) return
  // Subagent sessions rebind this factory with their own API; only the main
  // session's agent is the member.
  const main = (ctx) => ctx?.agent?.kind === "main"
  const sessionId = (ctx) => {
    try {
      return ctx.sessionManager.getSessionId() || process.env.HIVE_OMP_SESSION || ""
    } catch {
      return process.env.HIVE_OMP_SESSION || ""
    }
  }
  const cwdOf = (ctx) => ctx?.cwd || process.cwd()
  let stopped = false
  let started = ""
  let briefed = null

  const start = async (ctx, source, force = false) => {
    const sid = sessionId(ctx)
    if (!sid || (!force && sid === started)) return
    started = sid
    stash(await hook("SessionStart", { session_id: sid, cwd: cwdOf(ctx), source }))
    briefed = profileProject()
    stash(await projectBrief())
  }

  pi.on("session_start", async (_event, ctx) => {
    if (main(ctx)) await start(ctx, "startup")
  })
  // A switch or an in-place clear starts a fresh Hive conversation: re-anchor.
  pi.on("session_switch", async (_event, ctx) => {
    if (main(ctx)) await start(ctx, "new")
  })
  pi.on("session_clear", async (_event, ctx) => {
    if (main(ctx)) await start(ctx, "clear", true)
  })

  // Submission ingress: the receipt is recorded against the original draft,
  // while the delivered Hive context rides along for the model.
  pi.on("input", async (event, ctx) => {
    if (!main(ctx)) return
    stopped = false
    const prompt = typeof event.text === "string" ? event.text : ""
    // A project switch from the dashboard or `hive project switch` reaches a
    // running session here, on its next prompt.
    const project = profileProject()
    if (briefed !== null && project !== briefed) {
      briefed = project
      stash(await projectBrief())
    }
    const fresh = await hook("UserPromptSubmit", { session_id: sessionId(ctx), cwd: cwdOf(ctx), prompt })
    const text = joined(takePending(), fresh)
    if (!text) return
    return { text: `${prompt}\n\n${wrap(text)}` }
  })

  pi.on("tool_result", async (event, ctx) => {
    if (!main(ctx)) return
    const text = joined(takePending(), await hook("PostToolUse", { session_id: sessionId(ctx), cwd: cwdOf(ctx), tool_name: event.toolName }))
    if (!text) return
    return { additionalContext: wrap(text) }
  })

  // A run starts without a prompt too: omp resumes on its own after async work,
  // a subagent or a queued follow-up. Re-arm the turn end and report working.
  pi.on("agent_start", async (_event, ctx) => {
    if (!main(ctx)) return
    stopped = false
    await hook("ToolUse", { session_id: sessionId(ctx), cwd: cwdOf(ctx) })
  })

  // Turn end. A finished turn reaches both loop-end notifications; an
  // interrupted one may skip session_stop, so both feed one one-shot Stop.
  const stop = async (ctx) => {
    if (!main(ctx) || stopped) return
    stopped = true
    await hook("Stop", { session_id: sessionId(ctx), cwd: cwdOf(ctx) })
  }
  // omp also sends agent_end when the agent only pauses (waiting on async work
  // or a subagent) and will continue by itself. That is not the end of a turn:
  // marking the member idle then would start message delivery into a busy
  // session, and the real turn end would be swallowed by the one-shot latch.
  const pausing = (event) => event?.willContinue === true || event?.isTerminal === false
  pi.on("agent_end", async (event, ctx) => {
    if (pausing(event)) return
    await stop(ctx)
  })
  pi.on("session_stop", async (_event, ctx) => stop(ctx))

  pi.on("session_shutdown", async (_event, ctx) => {
    if (!main(ctx)) return
    await hook("SessionEnd", { session_id: sessionId(ctx), cwd: cwdOf(ctx) })
  })
}