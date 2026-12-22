"""One "handed off" test for every delivery path, and the operator's way out.

Synthetic ledger, state and terminal only: no tmux server, no live member.
"""
import json
import os
import pwd
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

SOURCE = Path(os.environ.get("HIVE_TEST_SOURCE", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(SOURCE / "share"))
import hive_messages as messages
import hive_prompt as prompt
from hive_runtime import atomic, load
from prompt import Terminal


class Handoff(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="hive-handoff-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        for member in ("alice", "bob", "beekeeper"):
            (self.root / "members" / member / "state").mkdir(parents=True)
        self.state = self.root / "members/bob/state"
        self.telemetry = self.root / "telemetry/members/bob.json"
        atomic(self.telemetry, {"session_id": "fixture-session", "status": "idle", "harness": "codex"})
        self.terminal = Terminal(self.root)
        messages.initialize(self.root)
        (self.root / ".room-generation").write_text("0\n")

    def post(self, body, kind):
        return messages.post(self.root, "alice", body, channel="dm", kind=kind, recipients=["bob"])

    def batch(self, *rows):
        return messages.WRAPPER + "".join(messages.envelope(row, 8000) for row in rows)

    def journal(self, *rows, session="fixture-session"):
        """A paste Hive made and never saw acknowledged."""
        record = {"version": 2, "attempt_id": "attempt-" + rows[0]["id"], "created_ns": 1,
            "hash": prompt.prompt_hash(self.batch(*rows)), "ids": [row["id"] for row in rows],
            "session_id": session, "pane_id": "%7", "receipt_before": "", "stage": "pasted"}
        atomic(self.state / "prompt-delivery.json", record)
        return record

    def hooks_deliver(self):
        offer = messages.prepare(self.root, "bob")
        if offer:
            messages.accept(self.root, "bob", offer)
        return offer

    def through_sender(self, call):
        """Run a dispatch through the real sender and the synthetic terminal."""
        def transport(args, **kwargs):
            with patch.dict(os.environ, kwargs.get("env", {})):
                code, detail = prompt.send(self.root, "bob", args[-1], run=self.terminal.run, require_idle=True)
            return subprocess.CompletedProcess(args, code, detail if code == 0 else "", detail if code else "")
        with patch("hive_messages.subprocess.run", side_effect=transport):
            return call()

    def dispatch(self, row):
        return self.through_sender(lambda: messages.dispatch(self.root, row))

    def files(self):
        return {str(p): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}

    def inputs(self):
        return [call[1] for call in self.terminal.calls if call[0] == "tmux" and call[1] in ("load-buffer", "paste-buffer", "send-keys")]

    # ------------------------------------------------------ the shared test
    def test_one_definition_of_handed_off(self):
        first, second = self.post("one", "decision"), self.post("two", "request")
        third, fourth = self.post("three", "info"), self.post("four", "request")
        ours = {row["id"] for row in (first, second, third, fourth)}
        rows = messages.records(self.root)
        value = {"cursor": first["sequence"], "seen": [third["id"]], "request_receipts": [second["id"]]}
        self.assertEqual(messages.handed_ids(rows, value) & ours, {first["id"], second["id"], third["id"]})
        self.assertEqual(messages.handed_ids(rows, value, [first["id"], fourth["id"], "unknown"]), {first["id"]})
        self.assertTrue(messages.handed_off(rows, value, [first["id"], second["id"], third["id"]]))
        self.assertFalse(messages.handed_off(rows, value, [first["id"], fourth["id"]]))
        self.assertFalse(messages.handed_off(rows, value, []))
        # A high cursor alone proves nothing: the ID must be a ledger record at or before it.
        self.assertFalse(messages.handed_off(rows, {"cursor": 10**9}, ["not-in-the-ledger"]))
        self.assertFalse(messages.handed_off((), {"cursor": 10**9}, [first["id"]]))
        self.assertTrue(messages.handed_off((), value, [second["id"], third["id"]]))

    def test_delivered_decision_no_longer_blocks_the_next_prompt(self):
        # omp-2, 18 to 22 December: a decision was pasted and never acknowledged,
        # the hooks then delivered it, and every later prompt was refused.
        decision = self.post("We ship on Friday.", "decision")
        self.journal(decision)
        self.assertTrue(self.hooks_deliver())
        value = messages.state(self.root, "bob")
        self.assertGreaterEqual(value["cursor"], decision["sequence"])
        self.assertEqual((value["seen"], value["request_receipts"]), ([], []))  # only the cursor says so
        request = self.post("Please review the plan.", "request")
        report = self.dispatch(request)
        self.assertEqual(report["sent"], ["bob"], report)
        self.assertEqual((self.terminal.pastes, self.terminal.enters), (1, 1))
        retired = load(self.state / "retired-prompt-delivery.json")
        self.assertEqual((retired["stage"], retired["ids"]), ("retired", [decision["id"]]))
        self.assertIn("submission unproven", retired["reason"])  # set aside, never called acknowledged
        active = load(self.state / "prompt-delivery.json")
        self.assertEqual((active["stage"], active["ids"]), ("acknowledged", [request["id"]]))
        self.assertIn("retire-hook-handoff", [load(p)["event"] for p in (self.state / "delivery-audit").glob("*.json")])

    def test_handed_off_journal_never_costs_an_unrelated_draft(self):
        decision = self.post("We ship on Friday.", "decision")
        record = self.journal(decision)
        self.hooks_deliver()
        self.terminal.draft = "OWNER DRAFT"
        report = self.dispatch(self.post("Please review the plan.", "request"))
        self.assertEqual(report["queued"], ["bob"], report)
        self.assertEqual((self.inputs(), self.terminal.draft), ([], "OWNER DRAFT"))
        self.assertEqual(load(self.state / "prompt-delivery.json"), record)
        self.assertFalse((self.state / "retired-prompt-delivery.json").exists())

    def test_message_the_member_does_not_hold_still_blocks(self):
        decision = self.post("We ship on Friday.", "decision")
        record = self.journal(decision)  # pasted, and nothing has delivered it since
        report = self.dispatch(self.post("Please review the plan.", "request"))
        self.assertEqual(report["queued"], ["bob"], report)
        self.assertEqual(self.inputs(), [])
        self.assertEqual(load(self.state / "prompt-delivery.json"), record)

    def test_status_reports_the_handoff_and_changes_nothing(self):
        decision = self.post("We ship on Friday.", "decision")
        self.journal(decision)
        self.hooks_deliver()
        before = self.files()
        report = prompt.delivery_status(self.root, "bob")
        self.assertEqual((report["status"], report["hook_handoff"], report["submission_proven"]),
                         ("inspection-required", True, False))
        self.assertIn("already handed off", report["reason"])
        self.assertEqual((self.files(), self.terminal.calls), (before, []))
        rows, telemetry = messages.records(self.root), load(self.telemetry)
        self.assertTrue(messages.journal_handed_off(self.state, telemetry, rows))
        self.assertFalse(messages.journal_handed_off(self.state, telemetry))  # the cursor needs the ledger
        self.assertFalse(messages.journal_handed_off(self.state, {"session_id": "another"}, rows))

    def test_request_handed_off_by_hooks_is_skipped_by_every_path(self):
        request = self.post("Please review the plan.", "request")
        self.journal(request)
        self.hooks_deliver()
        atomic(self.state / "pending-wake.json", {"ids": [request["id"]], "attempted": False})
        refuse = AssertionError("a handed-off message was sent again")
        with patch("hive_messages.subprocess.run", side_effect=refuse):
            report = messages.dispatch(self.root, request)
            self.assertEqual((report["sent"], report["queued"]), ([], []))
            self.assertEqual(messages.drain(self.root, "bob"), {"queued": []})
        self.assertTrue(prompt.journal_handed_off(self.root, self.state, load(self.state / "prompt-delivery.json")))
        self.assertTrue(prompt.delivery_status(self.root, "bob")["hook_handoff"])

    def test_handoff_never_licenses_another_batch_whose_own_attempt_is_unknown(self):
        decision = self.post("We ship on Friday.", "decision")
        self.journal(decision)
        self.hooks_deliver()
        request = self.post("Please review the plan.", "request")
        atomic(self.state / "pending-wake.json", {"ids": [request["id"]], "attempted": True,
            "batch": {"ids": [request["id"]], "text": self.batch(request)}})
        # The old journal is handed off, by cursor exactly as by receipt, so the
        # latch opens; the sender then finds no journal for this batch's own
        # earlier attempt and types nothing.
        report = self.dispatch(request)
        self.assertIn("bob", report["unconfirmed"], report)
        self.assertEqual(self.inputs(), [])
        resolved = prompt.resolve_delivery(self.root, "bob", "terminal checked: nothing was pasted", run=self.terminal.run)
        self.assertEqual((resolved["handed_off"], resolved["owed"]), ([decision["id"]], [request["id"]]))
        self.assertEqual(self.dispatch(request)["sent"], ["bob"])
        self.assertEqual((self.terminal.pastes, self.terminal.enters), (1, 1))

    # ------------------------------------------------- the operator's command
    def test_journal_from_an_earlier_session_waits_for_the_operator(self):
        decision = self.post("We ship on Friday.", "decision")
        self.journal(decision, session="earlier-session")
        self.hooks_deliver()
        request = self.post("Please review the plan.", "request")
        self.assertEqual(self.dispatch(request)["queued"], ["bob"])  # not settled automatically
        self.assertEqual(self.inputs(), [])
        report = prompt.resolve_delivery(self.root, "bob", "bob was restarted; the old paste is gone", run=self.terminal.run)
        self.assertEqual((report["status"], report["handed_off"], report["owed"], report["composer"]),
                         ("resolved", [decision["id"]], [], "empty"))
        self.assertIn("nothing is sent again", report["summary"])
        self.assertEqual(self.dispatch(request)["sent"], ["bob"])
        self.assertEqual((self.terminal.pastes, self.terminal.enters), (1, 1))

    def test_operator_sets_an_unprovable_delivery_aside_and_keeps_the_draft(self):
        request = self.post("Please review the plan.", "request")
        record = self.journal(request)
        text = self.batch(request)
        self.terminal.draft = text.strip()  # pasted; Enter never arrived; no proof either way
        atomic(self.state / "pending-wake.json", {"ids": [request["id"]], "attempted": True,
            "batch": {"ids": [request["id"]], "text": text}})
        before = messages.state(self.root, "bob")
        with patch.dict(os.environ, {"HIVE_MEMBER": "claude-ops"}):
            report = prompt.resolve_delivery(self.root, "bob",
                "  Enter never arrived;\n the Beekeeper will submit it by hand ", run=self.terminal.run)
        self.assertEqual((report["status"], report["owed"], report["handed_off"], report["composer"], report["latch_released"]),
                         ("resolved", [request["id"]], [], "occupied", True))
        kept = load(Path(report["kept"]))
        self.assertEqual(Path(report["kept"]).parent, self.state / "retired-journals")
        self.assertEqual((kept["journal"], kept["reason"], kept["by"]["member"]),
                         (record, "Enter never arrived; the Beekeeper will submit it by hand", "claude-ops"))
        self.assertEqual(kept["pending"]["batch"]["text"], text)  # the prompt Hive prepared
        self.assertEqual(prompt.normalized(kept["draft"]["text"]), prompt.normalized(text))  # what the composer held
        # The draft stays in the terminal: no key, no paste, nothing cleared.
        self.assertEqual((self.inputs(), self.terminal.draft), ([], text.strip()))
        self.assertEqual(load(self.state / "prompt-delivery.json"), {})
        self.assertEqual(load(self.state / "pending-wake.json"), {"ids": [request["id"]], "attempted": False})
        # No receipt is invented and the cursor does not move.
        self.assertEqual(messages.state(self.root, "bob"), before)
        self.assertFalse((self.state / "journal-prompt-receipt.json").exists())
        audit = [load(p) for p in (self.state / "delivery-audit").glob("*.json")]
        self.assertEqual([(e["event"], e["reason"], e["journal"]) for e in audit],
                         [("operator-resolve", kept["reason"], record)])
        # While that draft sits there nothing is pasted over it.
        self.assertEqual(self.dispatch(request)["queued"], ["bob"])
        self.assertEqual((self.inputs(), self.terminal.draft), ([], text.strip()))
        # Once it is cleared by hand, the owed request is delivered.
        self.terminal.draft = ""
        self.assertEqual(self.dispatch(request)["sent"], ["bob"])
        self.assertEqual((self.terminal.pastes, self.terminal.enters), (1, 1))
        self.assertIn(request["id"], messages.state(self.root, "bob")["request_receipts"])

    def test_operator_must_say_why_and_proof_comes_first(self):
        request = self.post("Please review the plan.", "request")
        record = self.journal(request)
        for reason in ("", "   ", None):
            with self.assertRaisesRegex(ValueError, "--reason"):
                prompt.resolve_delivery(self.root, "bob", reason, run=self.terminal.run)
        self.assertEqual(load(self.state / "prompt-delivery.json"), record)
        # Exact proof of submission settles it; no operator retirement is recorded.
        atomic(self.state / "last-submitted-prompt.json", {"receipt": f"{time.time_ns()} {record['hash']}",
            "session_id": "fixture-session", "event": "UserPromptSubmit"})
        report = prompt.resolve_delivery(self.root, "bob", "checking", run=self.terminal.run)
        self.assertEqual(report["status"], "settled-by-proof")
        self.assertEqual(load(self.state / "prompt-delivery.json")["stage"], "acknowledged")
        # Nothing unsettled is left, so nothing changes.
        before = self.files()
        self.assertEqual(prompt.resolve_delivery(self.root, "bob", "again", run=self.terminal.run)["status"], "nothing-to-resolve")
        self.assertEqual(self.files(), before)
        self.assertFalse((self.state / "retired-journals").exists())
        self.assertEqual(self.inputs(), [])

    def test_latched_queue_without_a_journal_is_released(self):
        request = self.post("Please review the plan.", "request")
        text = self.batch(request)
        atomic(self.state / "pending-wake.json", {"ids": [request["id"]], "attempted": True,
            "batch": {"ids": [request["id"]], "text": text}})
        with patch("hive_messages.subprocess.run", side_effect=AssertionError("a latched batch was sent")):
            self.assertEqual(messages.drain(self.root, "bob"), {"queued": ["bob"]})  # wedged with no tool
        report = prompt.resolve_delivery(self.root, "bob", "no journal and an empty terminal", run=self.terminal.run)
        self.assertEqual((report["status"], report["latch_released"], report["owed"], report["composer"]),
                         ("resolved", True, [request["id"]], "empty"))
        self.assertEqual(load(self.state / "pending-wake.json"), {"ids": [request["id"]], "attempted": False})
        self.assertEqual(load(Path(report["kept"]))["pending"]["batch"]["text"], text)
        self.assertEqual(self.through_sender(lambda: messages.drain(self.root, "bob"))["sent"], ["bob"])
        self.assertEqual((self.terminal.pastes, self.terminal.enters), (1, 1))

    def test_command_line_runs_the_same_resolution(self):
        request = self.post("Please review the plan.", "request")
        record = self.journal(request)
        stub = self.root / "stub"
        stub.mkdir()
        (stub / "tmux").write_text("#!/bin/sh\nexit 1\n")  # no terminal to read: the member is gone
        (stub / "tmux").chmod(0o755)
        env = dict(os.environ, HIVE_ROOT=str(self.root), HIVE_USER=pwd.getpwuid(os.getuid()).pw_name,
            HIVE_SHARE=str(SOURCE / "share"), CODEX_HOME=str(self.root / "codex"),
            PATH=f"{stub}:{os.environ['PATH']}", HIVE_MEMBER="claude-ops")
        command = [str(SOURCE / "bin/hive-member"), "delivery-resolve", "bob"]
        missing = subprocess.run(command, env=env, text=True, capture_output=True)
        self.assertEqual(missing.returncode, 1)
        self.assertIn("--reason", missing.stderr)
        self.assertEqual(load(self.state / "prompt-delivery.json"), record)
        done = subprocess.run([*command, "--reason", "the session that held this paste is gone"],
                              env=env, text=True, capture_output=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        report = json.loads(done.stdout)
        self.assertEqual((report["status"], report["composer"], report["owed"], report["by"]["member"]),
                         ("resolved", "unreadable", [request["id"]], "claude-ops"))
        self.assertEqual(load(self.state / "prompt-delivery.json"), {})
        self.assertEqual(load(Path(report["kept"]))["journal"], record)
        status = subprocess.run([str(SOURCE / "bin/hive-member"), "delivery-status", "bob"], env=env, text=True, capture_output=True)
        self.assertEqual(json.loads(status.stdout)["status"], "no-journal")
        usage = subprocess.run([str(SOURCE / "bin/hive-member"), "--help"], env=env, text=True, capture_output=True)
        self.assertIn("delivery-resolve <member> --reason", usage.stdout)


if __name__ == "__main__":
    unittest.main()
