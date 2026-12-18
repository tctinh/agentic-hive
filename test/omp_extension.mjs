// Drives share/omp/agentic-hive/index.js with a fake omp extension API and a
// stand-in hive-hook that records each lifecycle event. Run: node test/omp_extension.mjs
import { mkdtempSync, mkdirSync, writeFileSync, readFileSync, chmodSync, existsSync } from "node:fs"
import { tmpdir } from "node:os"
import { join, dirname } from "node:path"
import { fileURLToPath, pathToFileURL } from "node:url"
import assert from "node:assert/strict"

const here = dirname(fileURLToPath(import.meta.url))
const dir = mkdtempSync(join(tmpdir(), "hive-omp-ext-"))
const log = join(dir, "events.log")
mkdirSync(join(dir, "bin"))
mkdirSync(join(dir, "root", "members", "m1", "state"), { recursive: true })
writeFileSync(join(dir, "bin", "hive-hook"), `#!/bin/sh\ncat >/dev/null\necho "$2" >>"${log}"\n`)
chmodSync(join(dir, "bin", "hive-hook"), 0o755)
Object.assign(process.env, { HIVE_MEMBER: "m1", HIVE_BIN_DIR: join(dir, "bin"), HIVE_ROOT: join(dir, "root") })

const handlers = {}
const pi = { on: (name, fn) => ((handlers[name] ||= []).push(fn)) }
const { default: extension } = await import(pathToFileURL(join(here, "..", "share", "omp", "agentic-hive", "index.js")))
extension(pi)

const main = { agent: { kind: "main" }, sessionManager: { getSessionId: () => "s1" }, cwd: "/tmp" }
const sub = { ...main, agent: { kind: "sub" } }
const fire = async (name, event = {}, ctx = main) => { for (const fn of handlers[name] || []) await fn(event, ctx) }
const events = () => (existsSync(log) ? readFileSync(log, "utf8").trim().split("\n").filter(Boolean) : [])
const reset = () => writeFileSync(log, "")
const check = async (name, steps, expected) => {
  reset()
  for (const [event, payload, ctx] of steps) await fire(event, payload, ctx)
  assert.deepEqual(events(), expected, name)
  console.log("ok -", name)
}

for (const name of ["session_start", "input", "agent_start", "agent_end", "session_stop", "tool_result", "session_shutdown"])
  assert.ok(handlers[name], `registers ${name}`)

await check("pause then finish ends the turn once", [
  ["input", { text: "hi" }], ["agent_end", { willContinue: true, awaitingAsyncWork: true }],
  ["agent_end", { isTerminal: false }], ["agent_end", {}], ["session_stop", {}],
], ["UserPromptSubmit", "Stop"])
await check("a run omp resumes by itself is reported and ends", [
  ["agent_start", {}], ["tool_result", { toolName: "bash" }], ["agent_end", {}],
], ["ToolUse", "PostToolUse", "Stop"])
await check("both loop-end notifications give one Stop", [
  ["input", { text: "again" }], ["session_stop", {}], ["agent_end", {}],
], ["UserPromptSubmit", "Stop"])
await check("subagents never speak for the member", [
  ["agent_start", {}, sub], ["tool_result", { toolName: "read" }, sub], ["agent_end", {}, sub],
], [])
console.log("all omp extension checks passed")
