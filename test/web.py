#!/usr/bin/env python3
"""Focused dashboard control tests; no live sessions or Room are touched."""
import importlib.machinery
import importlib.util
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

sys.dont_write_bytecode = True
os.environ["HIVE_SHARE"] = str(Path(__file__).resolve().parents[1] / "share")
source = Path(__file__).resolve().parents[1] / "bin/hive-web"
loader = importlib.machinery.SourceFileLoader("hive_web_test", str(source))
spec = importlib.util.spec_from_loader(loader.name, loader)
web = importlib.util.module_from_spec(spec)
loader.exec_module(web)


class DashboardControls(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for member in ("alice", "bob", "beekeeper"):
            (self.root / "members" / member).mkdir(parents=True)
        self.root_patch = patch.object(web, "HIVE_ROOT", self.root)
        self.root_patch.start()
        self.addCleanup(self.root_patch.stop)
        sender = self.root / "send-member"
        sender.write_text('''#!/usr/bin/env bash
printf '%s\\n' "$2" >>"$HIVE_ROOT/sent-targets"
printf '%s' "$3" >"$HIVE_ROOT/sent-$2"
if [[ $2 == ${HIVE_TEST_FAIL_MEMBER:-} ]]; then echo 'member unavailable' >&2; exit 1; fi
if [[ $2 == ${HIVE_TEST_UNCONFIRMED_MEMBER:-} ]]; then echo 'submission unconfirmed; inspect terminal before resending' >&2; exit 2; fi
''')
        sender.chmod(0o755)
        env = patch.dict(os.environ, {"HIVE_MEMBER_BIN": str(sender)})
        env.start()
        self.addCleanup(env.stop)
        web.run_hive("hive", "init")
        # The browser in these tests reaches the dashboard as hive.local and
        # holds its token; test/web_access.py covers the refusals.
        hosts = patch.object(web, "ALLOWED_HOSTS", {*web.LOOPBACK_HOSTS, "hive.local"})
        hosts.start()
        self.addCleanup(hosts.stop)
        self.token = web.read_token(create=True)
        self.auth = {"Authorization": f"Bearer {self.token}"}

    def request(self, path, payload, origin="http://hive.local", cookie=None, drain=True):
        handler = object.__new__(web.Handler)
        body = json.dumps(payload).encode()
        handler.path = path
        handler.headers = {"Content-Length": str(len(body)), "Origin": origin, "Host": "hive.local", **self.auth}
        if cookie:
            handler.headers["Cookie"] = cookie
        handler.rfile = io.BytesIO(body)
        responses = []
        handler._send = lambda status, data, _, *headers: responses.append((status, json.loads(data)))
        handler.do_POST()
        # Existing routing assertions inspect the eventual report separately
        # from the HTTP acceptance contract (covered explicitly below).
        if drain and path == "/api/room" and responses[0][0] == 200:
            with patch.dict(os.environ, {"HIVE_ROOT": str(self.root)}):
                web.hive_messages.dispatch_outbox(self.root)
            job = web.hive_messages.load(self.root / "dispatch-outbox" / f"{responses[0][1]['id']}.json")
            if job.get("report"):
                return responses[0][0], job["report"]
        return responses[0]

    def get_json(self, path, cookie=None):
        handler = object.__new__(web.Handler)
        handler.path = path
        handler.headers = {"Host": "hive.local", **({"Cookie": cookie} if cookie else {})}
        handler._send = lambda status, data, _: responses.append((status, json.loads(data)))
        responses = []
        handler.do_GET()
        return responses[0]

    def test_room_acceptance_never_waits_for_dispatch_and_retry_is_idempotent(self):
        payload = {"message": "@all slow delivery", "client_id": "retry-1"}
        with patch.object(web.hive_messages, "dispatch", side_effect=AssertionError("must not dispatch in HTTP")):
            status, report = self.request("/api/room", payload, drain=False)
            self.assertEqual(status, 200)
            self.assertTrue(report["dispatch_pending"])
            self.assertEqual(report["sent"], [])
            self.assertEqual(report["queued"], ["alice", "bob"])
            self.assertFalse((self.root / "sent-targets").exists())
            self.assertEqual(self.request("/api/room", payload, drain=False)[1]["id"], report["id"])
            self.assertEqual(self.request("/api/room", {**payload, "message": "changed"}, drain=False)[0], 400)
            self.assertEqual(len(web.hive_messages.records(self.root)), 1)
        with patch.dict(os.environ, {"HIVE_ROOT": str(self.root)}):
            web.hive_messages.dispatch_outbox(self.root)
            web.hive_messages.dispatch_outbox(self.root)
        self.assertEqual((self.root / "sent-targets").read_text().splitlines(), ["alice", "bob"])
        report = self.request("/api/room", payload, drain=False)[1]
        self.assertEqual(report["sent"], ["alice", "bob"])

    def test_outbox_workers_are_serialized_across_overlapping_passes(self):
        self.request("/api/room", {"message": "@alice concurrent"}, drain=False)
        entered, release = threading.Event(), threading.Event()
        def slow(root, row):
            entered.set()
            release.wait(5)
            return {"ok": True, "sent": [], "queued": ["alice"]}
        with patch.object(web.hive_messages, "dispatch", side_effect=slow) as dispatch:
            worker = threading.Thread(target=web.hive_messages.dispatch_outbox, args=(self.root,))
            worker.start()
            try:
                self.assertTrue(entered.wait(3))
                web.hive_messages.dispatch_outbox(self.root)
                self.assertEqual(dispatch.call_count, 1)
            finally:
                release.set()
                worker.join(5)
        self.assertFalse(worker.is_alive())

    def test_restart_after_delivery_before_job_completion_does_not_resend(self):
        self.request("/api/room", {"message": "@all restart"}, drain=False)
        atomic = web.hive_messages.atomic
        def interrupted(path, value):
            if value.get("status") == "attempted":
                raise OSError("simulated interruption")
            return atomic(path, value)
        with patch.dict(os.environ, {"HIVE_ROOT": str(self.root)}):
            with patch.object(web.hive_messages, "atomic", side_effect=interrupted):
                web.hive_messages.dispatch_outbox(self.root)
            with patch.object(web.hive_messages.time, "time_ns", return_value=time.time_ns() + 6 * 10**9):
                web.hive_messages.dispatch_outbox(self.root)
        self.assertEqual((self.root / "sent-targets").read_text().splitlines(), ["alice", "bob"])

    def test_restart_keeps_ambiguous_attempt_latched_and_reaches_remaining_member(self):
        self.request("/api/room", {"message": "@all interrupted"}, drain=False)
        def interrupted(*args, **kwargs):
            raise KeyboardInterrupt()
        with patch.dict(os.environ, {"HIVE_ROOT": str(self.root)}):
            with patch.object(web.hive_messages.subprocess, "run", side_effect=interrupted):
                with self.assertRaises(KeyboardInterrupt):
                    web.hive_messages.dispatch_outbox(self.root)
            with patch.object(web.hive_messages.time, "time_ns", return_value=time.time_ns() + 6 * 10**9):
                web.hive_messages.dispatch_outbox(self.root)
        self.assertEqual((self.root / "sent-targets").read_text().splitlines(), ["bob"])
        pending = web.hive_messages.load(self.root / "members/alice/state/pending-wake.json")
        self.assertTrue(pending["attempted"])

    def test_room_only_cannot_be_upgraded_to_deferred_delivery(self):
        with self.assertRaises(RuntimeError):
            web.run_hive("hive", "say", "--room-only", "--defer-dispatch", "@alice passive")
        self.assertEqual(web.hive_messages.records(self.root), [])
        row = web.hive_messages.post(self.root, "beekeeper", "passive", message_id="existing")
        with self.assertRaisesRegex(ValueError, "refusing to upgrade"):
            web.hive_messages.post(self.root, "beekeeper", "passive", message_id="existing", defer_dispatch=True)
        self.assertFalse((self.root / "dispatch-outbox/existing.json").exists())

    def test_bad_outbox_jobs_do_not_starve_later_work(self):
        _, first = self.request("/api/room", {"message": "@alice first"}, drain=False)
        _, second = self.request("/api/room", {"message": "@bob second"}, drain=False)
        (self.root / "dispatch-outbox/broken.json").write_text("{")
        def deliver(root, row):
            if row["id"] == first["id"]:
                raise OSError("isolated job failure")
            return {"ok": True}
        with patch.object(web.hive_messages, "dispatch", side_effect=deliver) as dispatch:
            web.hive_messages.dispatch_outbox(self.root)
        self.assertEqual(dispatch.call_count, 2)
        self.assertEqual(web.hive_messages.load(self.root / "dispatch-outbox" / f"{first['id']}.json")["status"], "pending")
        self.assertEqual(web.hive_messages.load(self.root / "dispatch-outbox" / f"{second['id']}.json")["status"], "attempted")

    def test_outbox_fairness_and_backoff_after_sixteen_failing_jobs(self):
        messages = web.hive_messages
        bad = [messages.post(self.root, "beekeeper", f"bad {n}", defer_dispatch=True) for n in range(16)]
        good = messages.post(self.root, "beekeeper", "good", defer_dispatch=True)
        now = time.time_ns()
        def deliver(root, row):
            if row["id"] != good["id"]:
                raise OSError("persistent dispatch failure")
            return {"ok": True}
        with patch.object(messages.time, "time_ns", return_value=now), patch.object(messages, "dispatch", side_effect=deliver) as dispatch:
            messages.dispatch_outbox(self.root)
            self.assertEqual(dispatch.call_count, 16)
            messages.dispatch_outbox(self.root)
            self.assertEqual(dispatch.call_count, 17)
            self.assertEqual(dispatch.call_args.args[1]["id"], good["id"])
            messages.dispatch_outbox(self.root)
            self.assertEqual(dispatch.call_count, 17)  # failed jobs are backed off
        for row in bad:
            job = messages.load(self.root / "dispatch-outbox" / f"{row['id']}.json")
            self.assertEqual(job["status"], "pending")
            self.assertGreater(job["next_attempt_ns"], now)
        newer = messages.post(self.root, "beekeeper", "newer", defer_dispatch=True)
        with patch.object(messages.time, "time_ns", return_value=now + 6 * 10**9), patch.object(messages, "dispatch", side_effect=deliver) as dispatch:
            messages.dispatch_outbox(self.root)
            self.assertEqual(dispatch.call_args_list[0].args[1]["id"], newer["id"])
            self.assertEqual(dispatch.call_count, 16)
            self.assertTrue(all(not call.kwargs.get("retry") for call in dispatch.call_args_list))

    def test_sixteen_mismatched_intents_do_not_consume_dispatch_budget(self):
        messages = web.hive_messages
        for n in range(16):
            row = messages.post(self.root, "beekeeper", f"mismatch {n}", defer_dispatch=True)
            path = self.root / "dispatch-outbox" / f"{row['id']}.json"
            messages.atomic(path, {**messages.load(path), "fingerprint": "mismatched"})
        good = messages.post(self.root, "beekeeper", "good", defer_dispatch=True)
        with patch.object(messages, "dispatch", return_value={"ok": True}) as dispatch:
            messages.dispatch_outbox(self.root)
            dispatch.assert_called_once()
            self.assertEqual(dispatch.call_args.args[1]["id"], good["id"])

    def test_room_all_posts_once_and_sends_to_every_agent(self):
        status, data = self.request("/api/room", {"message": "@all please check status"})
        self.assertEqual(status, 200)
        self.assertEqual(data["sent"], ["alice", "bob"])
        self.assertEqual((self.root / ".room-generation").read_text().strip(), "1")
        self.assertEqual(sorted((self.root / "sent-targets").read_text().splitlines()), ["alice", "bob"])
        self.assertIn("sender_authority=owner", (self.root / "sent-alice").read_text())

    def test_cli_room_mentions_prompt_peers_and_skip_sender_and_beekeeper(self):
        data = json.loads(web.run_hive("hive", "say", "--json", "@all @alice @bob. check the interface", member="alice"))
        self.assertEqual(data["sent"], ["bob"])
        self.assertEqual((self.root / "sent-targets").read_text().splitlines(), ["bob"])
        self.assertIn("sender_authority=peer", (self.root / "sent-bob").read_text())

    def test_room_reports_partial_delivery_without_losing_or_reposting_message(self):
        with patch.dict(os.environ, {"HIVE_TEST_FAIL_MEMBER": "bob"}):
            status, data = self.request("/api/room", {"message": "@all check this"})
        self.assertEqual(status, 200)
        self.assertEqual(data["sent"], ["alice"])
        self.assertIn("member unavailable", data["failed"]["bob"])
        self.assertEqual((self.root / ".room-generation").read_text().strip(), "1")

    def test_direct_message_does_not_deliver_its_room_record_twice(self):
        web.run_hive("hive", "message", "bob", "@bob check this", member="alice")
        self.assertEqual((self.root / "sent-targets").read_text().splitlines(), ["bob"])

    def test_unconfirmed_submission_is_separate_from_failed_delivery(self):
        with patch.dict(os.environ, {"HIVE_TEST_UNCONFIRMED_MEMBER": "bob"}):
            status, data = self.request("/api/room", {"message": "@all check this"})
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertEqual(data["sent"], ["alice"])
        self.assertEqual(data["failed"], {})
        self.assertIn("inspect terminal", data["unconfirmed"]["bob"])
        self.assertEqual((self.root / ".room-generation").read_text().strip(), "1")
        self.assertEqual(sorted((self.root / "sent-targets").read_text().splitlines()), ["alice", "bob"])

    def test_room_only_and_human_mentions_do_not_prompt(self):
        report = json.loads(web.run_hive("hive", "say", "--json", "--room-only", "Quoting @all and @unknown", member="alice"))
        self.assertEqual(report["sent"], [])
        report = json.loads(web.run_hive("hive", "say", "--json", "@beekeeper please choose a direction", member="alice"))
        self.assertEqual(report["sent"], [])
        self.assertFalse((self.root / "sent-targets").exists())

    def test_plain_room_post_uses_hive_cli(self):
        with patch.object(web, "run_hive", wraps=web.run_hive):
            web.run_hive("hive", "init")
            status, data = self.request("/api/room", {"message": "A note for the Room"})
        self.assertEqual(status, 200)
        self.assertEqual(data["sent"], [])
        room = (self.root / "ROOM.md").read_text()
        self.assertIn("member=beekeeper", room)
        self.assertIn("A note for the Room", room)

    def test_channel_api_browsing_does_not_change_attention_and_posts_in_scope(self):
        web.hive_messages.channel_edit(self.root, "alice", "create", "chase", purpose="Movement and difficulty")
        status, data = self.request("/api/room", {"message": "@bob passive speed change", "channel": "chase", "kind": "info"})
        self.assertEqual(status, 200)
        self.assertEqual(data["sent"], [])
        self.assertFalse((self.root / "sent-targets").exists())
        before = (self.root / "channels.json").read_bytes()
        status, board = self.get_json("/api/channels?q=movement")
        self.assertEqual(status, 200)
        self.assertEqual(board["channels"][0]["name"], "chase")
        status, page = self.get_json("/api/messages?channel=chase&q=speed&limit=1")
        self.assertEqual(status, 200)
        self.assertEqual(page["messages"][0]["channel"], "chase")
        row = page["messages"][0]
        status, full = self.get_json("/api/messages?id=" + row["id"])
        self.assertEqual(full["body"], row["body"])
        self.assertEqual(before, (self.root / "channels.json").read_bytes())
        status, data = self.request("/api/room", {"message": "@bob check speed", "channel": "chase"})
        self.assertEqual(status, 200)
        self.assertEqual(data["sent"], ["bob"])
        self.assertFalse(web.hive_messages.following(web.hive_messages.registry(self.root), "bob", "chase"))

    def test_channel_api_validates_ranges_and_preserves_origin_boundary(self):
        for path in ("/api/messages?limit=0", "/api/messages?limit=101", "/api/channels?offset=-1",
                     "/api/messages?channel=missing", "/api/messages?id=missing"):
            self.assertEqual(self.get_json(path)[0], 400)
        status, _ = self.request("/api/room", {"message": "no", "channel": "hive", "kind": "info"}, origin="http://evil.test")
        self.assertEqual(status, 403)
        for payload in ({"channel": "../bad"}, {"kind": "result"}, {"channel": 12}):
            self.assertEqual(self.request("/api/room", {"message": "bad", **payload})[0], 400)

    def test_dashboard_reply_and_dismiss_do_not_close_work_but_explicit_resolution_does(self):
        web.hive_messages.channel_edit(self.root, "alice", "create", "choice")
        request = web.hive_messages.post(self.root, "alice", "@beekeeper Which choice?", channel="choice",
                                         kind="request", recipients=["beekeeper"])
        reply = "> Reply to alice · Room #1: Which choice?\n\n@alice Use B"
        self.assertEqual(self.request("/api/room", {"message": reply, "channel": "choice", "kind": "info"})[0], 200)
        self.assertEqual(self.request("/api/room-done", {"generation": 1})[0], 200)
        self.assertFalse(web.hive_messages.resolved(web.hive_messages.records(self.root), request))
        with self.assertRaisesRegex(ValueError, "open requests"):
            web.hive_messages.channel_edit(self.root, "alice", "archive", "choice")
        payload = {"message": reply, "channel": "choice", "kind": "decision",
                   "resolution": "ack", "reply_to": request["id"]}
        status, report = self.request("/api/room", payload)
        self.assertEqual(status, 200)
        self.assertEqual(report["sent"], ["alice"])
        rows = web.hive_messages.records(self.root)
        self.assertTrue(web.hive_messages.resolved(rows, request))
        self.assertEqual(rows[-1]["recipients"], ["alice"])
        self.assertEqual(rows[-1]["reply_to"], request["id"])
        self.assertEqual(rows[-1]["sender_authority"], "owner")
        self.assertEqual(self.request("/api/room", payload)[1]["id"], report["id"])
        self.assertEqual(len(web.hive_messages.records(self.root)), len(rows))
        self.assertEqual((self.root / "sent-targets").read_text().splitlines(), ["alice"])
        web.hive_messages.channel_edit(self.root, "alice", "archive", "choice")

    def test_dashboard_resolution_requires_explicit_recorded_request(self):
        for payload in ({"resolution": "ack"}, {"resolution": "cancel", "kind": "decision"},
                        {"resolution": "ack", "kind": "decision", "reply_to": "missing"},
                        {"resolution": "ack", "kind": "request", "reply_to": "missing"}):
            self.assertEqual(self.request("/api/room", {"message": "close", **payload})[0], 400)

    def test_unknown_mention_never_posts(self):
        status, data = self.request("/api/room", {"message": "@missing do work"})
        self.assertEqual(status, 400)
        self.assertIn("unknown member", data["error"])
        self.assertEqual((self.root / ".room-generation").read_text().strip(), "0")
        self.assertFalse((self.root / "sent-targets").exists())

    def test_delivery_uses_member_state_when_external_temp_directory_is_unavailable(self):
        blocked = self.root / "not-a-directory"
        blocked.write_text("blocked")
        with patch.dict(os.environ, {"TMPDIR": str(blocked)}):
            status, data = self.request("/api/room", {"message": "@alice please check this"})
        self.assertEqual(status, 200)
        self.assertEqual(data["sent"], ["alice"])
        self.assertEqual((self.root / ".room-generation").read_text().strip(), "1")
        self.assertIn("please check this", (self.root / "ROOM.md").read_text())

    def test_lifecycle_buttons_execute_session_commands(self):
        with patch.object(web, "run_hive", return_value="ok") as run:
            status, _ = self.request("/api/member", {"member": "alice", "action": "restart"})
        self.assertEqual(status, 200)
        run.assert_called_once_with("hive-member", "restart", "alice", "--force", "--no-attach")
        with patch.object(web, "run_hive", return_value="ok") as run:
            status, _ = self.request("/api/member", {"member": "alice", "action": "delete"})
        self.assertEqual(status, 200)
        run.assert_called_once_with("hive-member", "delete", "alice", "--force")

    def test_member_panes_selects_delivery_target_not_last_split(self):
        result = subprocess.CompletedProcess([], 0, stdout='hive-alice\t0\t0\t100\nhive-alice\t0\t1\t200\nhive-alice\t1\t0\t300\n')
        with patch.object(web.subprocess, 'run', return_value=result):
            self.assertEqual(web.member_panes(), {'alice': 100})

    def test_tmux_failure_is_unknown_not_dead(self):
        for failure in (subprocess.CompletedProcess([], 1, stdout=''), subprocess.TimeoutExpired('tmux', 3)):
            options = {'side_effect': failure} if isinstance(failure, Exception) else {'return_value': failure}
            with self.subTest(failure=failure), patch.object(web.subprocess, 'run', **options):
                self.assertIsNone(web.member_panes())
            with patch.object(web, 'member_panes', return_value=None), patch.object(web, 'pane_harness_pid') as find:
                member = next(m for m in web.members(0, 0, []) if m['member'] == 'alice')
                self.assertEqual(member['state'], 'unknown')
                self.assertIsNone(member['running'])
                find.assert_not_called()
        with patch.object(web, 'member_panes', return_value={}):
            member = next(m for m in web.members(0, 0, []) if m['member'] == 'alice')
            self.assertFalse(member['running'])
            self.assertEqual(member['state'], 'never')

    def test_live_pane_overrides_stale_telemetry_pid(self):
        values = {"/proc/100/comm": "bash", "/proc/100/task/100/children": "101",
                  "/proc/101/comm": ".codex-wrapped", "/proc/101/task/101/children": ""}
        with patch.object(web, "read", side_effect=lambda path, default="": values.get(str(path), default)):
            self.assertEqual(web.pane_harness_pid(100, "codex"), 101)
        telemetry = self.root / "telemetry/members/alice.json"
        telemetry.parent.mkdir(parents=True, exist_ok=True)
        telemetry.write_text(json.dumps({"harness": "codex", "pid": 99999, "status": "idle"}))
        with patch.object(web, "member_panes", return_value={"alice": 100}), \
             patch.object(web, "pane_harness_pid", return_value=101):
            alice = next(m for m in web.members(0, 0, []) if m["member"] == "alice")
        self.assertEqual((alice["state"], alice["pid"]), ("unknown", 101))
        self.assertEqual(alice["telemetry_binding"], "previous-process")

    def test_cross_origin_command_is_rejected(self):
        with patch.object(web, "run_hive") as run:
            status, _ = self.request("/api/member", {"member": "alice", "action": "kill"}, "http://other.site")
        self.assertEqual(status, 403)
        run.assert_not_called()

    def test_resumed_live_process_survives_ended_telemetry_without_faking_turn_state(self):
        telemetry = self.root / "telemetry/members/alice.json"
        telemetry.parent.mkdir(parents=True, exist_ok=True)
        telemetry.write_text(json.dumps({"harness":"codex", "pid":99999, "status":"ended"}))
        before = telemetry.read_bytes()
        with patch.object(web, "member_panes", return_value={"alice":100}), \
             patch.object(web, "pane_harness_pid", return_value=101):
            alice = next(m for m in web.members(0, 0, []) if m["member"] == "alice")
        self.assertTrue(alice["running"])
        self.assertEqual((alice["state"],alice["pid"]),("unknown",101))
        self.assertEqual(telemetry.read_bytes(),before)

    def test_stale_working_turn_keeps_guard_state_and_exposes_unknown_freshness(self):
        path=self.root/'telemetry/members/alice.json';path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text('{"status":"working","pid":123,"harness":"codex","last_activity":"2000-01-01T00:00:00+00:00"}')
        with patch.object(web,'member_panes',return_value={'alice':{}}), patch.object(web,'pane_harness_pid',return_value=123):
            member=next(m for m in web.members(0,1700000000,[]) if m['member']=='alice')
        self.assertEqual(member['state'],'working')
        self.assertEqual(member['telemetry_freshness'],'unknown')

    def test_inspection_endpoint_reads_current_evidence_without_delivery(self):
        (self.root / "telemetry/members").mkdir(parents=True, exist_ok=True)
        (self.root / "telemetry/members/alice.json").write_text('{"pid":99999,"status":"idle"}')
        before = {str(p): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        with patch.object(web, "member_panes", return_value={"alice":100}), patch.object(web,"pane_harness_pid",return_value=101), patch.object(web,"run_hive") as run:
            status, data = self.get_json("/api/inspect?member=alice")
        self.assertEqual(status,200)
        self.assertTrue(data["read_only"])
        self.assertEqual(data["members"][0]["state"],"unknown")
        run.assert_not_called()
        self.assertEqual(before, {str(p): p.read_bytes() for p in self.root.rglob("*") if p.is_file()})

    def test_corrupt_delivery_file_does_not_break_member_visibility(self):
        path=self.root/'members/alice/state/prompt-delivery.json';path.parent.mkdir(parents=True,exist_ok=True);path.write_text('{bad')
        with patch.object(web,"member_panes",return_value={"alice":100}), patch.object(web,"pane_harness_pid",return_value=101):
            member=next(m for m in web.members(0,0,[]) if m['member']=='alice')
        self.assertTrue(member['running'])
        self.assertEqual(member['delivery']['review_reason'],'delivery state unreadable')

    def test_member_card_uses_latest_room_message(self):
        posts = [{"member": "alice", "body": "first", "ts": "2026-10-01T10:00:00-04:00"},
                 {"member": "alice", "body": "latest", "ts": "2026-10-01T10:01:00-04:00"}]
        members = web.members(2, 0, posts)
        self.assertEqual(len(members), 2)
        self.assertEqual(next(m for m in members if m["member"] == "alice")["last_room"]["body"], "latest")

    def test_steer_uses_member_send(self):
        with patch.object(web, "run_hive", return_value="ok") as run:
            status, _ = self.request("/api/steer", {"member": "alice", "prompt": "do work"})
        self.assertEqual(status, 200)
        run.assert_called_once_with("hive-member", "send", "alice", "do work")

    def test_member_rename_preserves_nest_launch_conversation_and_room_history(self):
        state = self.root / "members/alice/state"
        state.mkdir()
        launch = state / "launch.json"
        launch.write_text(json.dumps({"harness": "codex", "dir": str(self.root / "projects")}))
        telemetry = self.root / "telemetry/members/alice.json"
        telemetry.write_text(json.dumps({"session_id": "ongoing-conversation", "cwd": str(self.root / "projects")}))
        web.run_hive("hive", "say", "Original discovery", member="alice")
        history = (self.root / "ROOM.md").read_bytes()
        with patch.object(web, "run_hive") as run:
            status, result = self.request("/api/member-profile", {"member": "alice", "name": " Atlas ", "team": "titantwoshot"})
        self.assertEqual(status, 200)
        run.assert_not_called()  # Editing names never sends keystrokes or restarts.
        self.assertEqual(result["profile"]["member"], "alice")
        self.assertEqual(result["profile"]["name"], "atlas")
        self.assertTrue((self.root / "members/alice").is_dir())
        self.assertFalse((self.root / "members/atlas").exists())
        self.assertEqual(json.loads(telemetry.read_text())["session_id"], "ongoing-conversation")
        self.assertEqual(json.loads(launch.read_text())["harness"], "codex")
        self.assertEqual((self.root / "ROOM.md").read_bytes(), history)
        _, snapshot = self.get_json("/api/state")
        member = next(m for m in snapshot["members"] if m["member"] == "alice")
        self.assertEqual((member["name"], member["team"]), ("atlas", "titantwoshot"))
        self.assertEqual(snapshot["teams"], {"titantwoshot": ["alice"]})
        text = web.run_hive("hive", "room", "--last", "1")
        self.assertIn("atlas (alice) @titantwoshot", text)

    def test_team_mentions_expand_aliases_once_in_the_shared_room(self):
        self.request("/api/member-profile", {"member": "alice", "name": "atlas", "team": "titantwoshot"})
        self.request("/api/member-profile", {"member": "bob", "name": "cedar", "team": "titantwoshot"})
        web.run_hive("hive", "join", "carol")
        self.request("/api/member-profile", {"member": "carol", "team": "poke"})
        status, data = self.request("/api/room", {"message": "@titantwoshot @atlas @alice review this"})
        self.assertEqual(status, 200)
        self.assertEqual(data["sent"], ["alice", "bob"])
        self.assertEqual(sorted((self.root / "sent-targets").read_text().splitlines()), ["alice", "bob"])
        self.assertEqual((self.root / ".room-generation").read_text().strip(), "1")
        self.assertIn("@titantwoshot @atlas @alice", web.room()[0]["body"])
        self.assertFalse((self.root / "teams").exists())
        data = json.loads(web.run_hive("hive", "say", "--json", "@titantwoshot @atlas @carol peers check this", member="alice"))
        self.assertEqual(data["sent"], ["bob", "carol"])
        self.assertEqual(data["queued"], [])

    def test_aliases_route_prompts_lifecycle_and_terminals_to_existing_sessions(self):
        self.request("/api/member-profile", {"member": "alice", "name": "atlas"})
        with patch.object(web, "run_hive", return_value="ok") as run:
            self.assertEqual(self.request("/api/steer", {"member": "atlas", "prompt": "check source"})[0], 200)
            run.assert_called_with("hive-member", "send", "alice", "check source")
            self.assertEqual(self.request("/api/member", {"member": "atlas", "action": "wake"})[0], 200)
            run.assert_called_with("hive-member", "wake", "alice", "--no-attach")
        data = json.loads(web.run_hive("hive", "say", "--json", "@atlas review", member="bob"))
        self.assertEqual(data["sent"], ["alice"])
        handler = object.__new__(web.Handler)
        handler.headers = {"Upgrade": "websocket", "Origin": "http://hive.local", "Host": "hive.local", "Sec-WebSocket-Key": "dGhlIHNhbXBsZSBub25jZQ==", **self.auth}
        handler.request = object()
        handler.send_response = handler.send_header = handler.end_headers = lambda *args: None
        with patch.object(web, "TerminalBridge") as bridge:
            bridge.return_value.running = False
            handler.handle_websocket(web.urlparse("/ws/terminal?member=atlas&mode=watch"))
            self.assertEqual(bridge.call_args.args[3], "=hive-alice")

    def test_member_and_team_namespace_collisions_fail_without_partial_edit(self):
        self.request("/api/member-profile", {"member": "alice", "name": "atlas", "team": "titantwoshot"})
        before = (self.root / "members/alice/state/profile.json").read_bytes()
        for values in ({"name": "bob"}, {"name": "all"}, {"name": "beekeeper-mina"},
                       {"name": "titantwoshot"}, {"team": "atlas"}, {"name": "new", "team": "bob"},
                       {"name": "../outside"}, {"name": "atlas."}, {"name": None}, {"team": True}, {"workdir": 3},
                       {"name": "new", "workdir": str(self.root / "missing")}, {"workdir": "relative"}):
            self.assertEqual(self.request("/api/member-profile", {"member": "alice", **values})[0], 400, values)
            self.assertEqual((self.root / "members/alice/state/profile.json").read_bytes(), before)
        self.assertEqual(self.request("/api/member-profile", {"member": "bob", "name": "atlas"})[0], 400)
        self.assertEqual(self.request("/api/member-profile", {"member": "beekeeper", "name": "owner"})[0], 400)
        self.assertEqual(self.request("/api/member-profile", {"member": "bob", "team": "poke"}, "http://other.site")[0], 403)
        with self.assertRaises(RuntimeError):
            web.run_hive("hive", "join", "atlas")
        with self.assertRaises(RuntimeError):
            web.run_hive("hive", "join", "titantwoshot")

    def test_leaving_a_team_removes_its_tag_and_unknown_tags_never_post(self):
        self.request("/api/member-profile", {"member": "alice", "team": "poke"})
        self.request("/api/member-profile", {"member": "alice", "team": ""})
        self.assertEqual(self.get_json("/api/state")[1]["teams"], {})
        self.assertEqual(self.request("/api/room", {"message": "@poke do this"})[0], 400)
        self.assertEqual((self.root / ".room-generation").read_text().strip(), "0")
        self.request("/api/member-profile", {"member": "alice", "name": "atlas", "team": "poke", "workdir": str(self.root / "projects")})
        profile = web.hive_members.index(self.root)
        self.assertEqual(profile["teams"], {"poke": ["alice"]})
        self.assertEqual(profile["members"][0]["workdir"], str(self.root / "projects"))

    def test_live_member_learns_its_new_name_and_team_once_without_room_noise(self):
        self.request("/api/member-profile", {"member": "alice", "name": "atlas", "team": "titantwoshot"})
        hook = source.parent / "hive-hook"
        env = dict(os.environ, HIVE_ROOT=str(self.root), HIVE_MEMBER="alice")
        def boundary():
            return subprocess.run([str(hook), "claude", "PostToolUse"], input=json.dumps({"cwd": str(self.root)}),
                                  text=True, capture_output=True, env=env, check=True).stdout
        context = json.loads(boundary())["hookSpecificOutput"]["additionalContext"]
        self.assertIn("HIVE member name: atlas (session identity alice)", context)
        self.assertIn("team: @titantwoshot", context)
        self.assertEqual(boundary(), "")
        self.assertEqual((self.root / ".room-generation").read_text().strip(), "0")

    def test_named_beekeeper_posts_and_prompts_keep_the_requester(self):
        self.assertEqual(self.request("/api/identity", {"name": " TCTinh "})[0], 200)
        status, data = self.request("/api/room", {"message": "@all review source", "member": "someone-else"}, cookie="hive_beekeeper=tctinh")
        self.assertEqual(status, 200)
        self.assertEqual(data["sent"], ["alice", "bob"])
        self.assertIn("member=beekeeper-tctinh", (self.root / "ROOM.md").read_text())
        self.assertIn("beekeeper-tctinh", (self.root / "sent-alice").read_text())
        self.assertFalse((self.root / "members/beekeeper-tctinh").exists())
        with patch.object(web, "run_hive", return_value="ok") as run:
            self.assertEqual(self.request("/api/steer", {"member": "alice", "prompt": "check the API"}, cookie="hive_beekeeper=tctinh")[0], 200)
        self.assertIn("Beekeeper beekeeper-tctinh via dashboard", run.call_args.args[-1])
        self.assertTrue(run.call_args.args[-1].endswith("check the API"))

    def test_name_selection_rejects_bad_handles_and_cross_origin_requests(self):
        for name in ("../escape", "a/b", "a\r\nInjected: yes", "", "a"*40, None):
            self.assertEqual(self.request("/api/identity", {"name": name})[0], 400)
        self.assertEqual(self.request("/api/identity", {"name": "eve"}, "https://other.site")[0], 403)
        (self.root / "members/beekeeper-conflict").mkdir()
        self.assertEqual(self.request("/api/identity", {"name": "conflict"})[0], 400)
        self.assertEqual(web.browser_beekeeper({"Cookie": "hive_beekeeper=unknown"})["member"], "beekeeper")

    def test_cookie_remembers_browser_name_and_rename_keeps_old_room_authors(self):
        handler = object.__new__(web.Handler)
        payload = json.dumps({"name": "mina"}).encode()
        handler.path = "/api/identity"
        handler.headers = {"Content-Length": str(len(payload)), "Origin": "https://hive.local", "Host": "hive.local", **self.auth}
        handler.rfile = io.BytesIO(payload)
        responses = []
        handler._send = lambda *args: responses.append(args)
        handler.do_POST()
        self.assertEqual(responses[0][0], 200)
        cookie = dict(responses[0][3])["Set-Cookie"]
        for flag in ("hive_beekeeper=mina", "HttpOnly", "SameSite=Lax", "Path=/", "Secure"):
            self.assertIn(flag, cookie)
        self.request("/api/room", {"message": "My original request"}, cookie="hive_beekeeper=mina")
        self.request("/api/identity", {"name": "new-name"})
        self.request("/api/room", {"message": "My next request"}, cookie="hive_beekeeper=new-name")
        posts = web.room()
        self.assertEqual([post["member"] for post in posts], ["beekeeper-mina", "beekeeper-new-name"])
        self.assertEqual(self.get_json("/api/state", cookie="hive_beekeeper=new-name")[1]["viewer"]["name"], "new-name")

    def test_named_human_mentions_and_done_are_personal(self):
        for name in ("mina", "lee"):
            self.request("/api/identity", {"name": name})
        web.run_hive("hive", "say", "@beekeeper Shared question?", member="alice")
        web.run_hive("hive", "say", "@beekeeper-mina Personal question?", member="alice")
        web.run_hive("hive", "say", "@beekeeper-lee Another question?", member="alice")
        self.assertFalse((self.root / "sent-targets").exists())
        def mentions(name):
            return [post["gen"] for post in self.get_json("/api/state", cookie=f"hive_beekeeper={name}")[1]["beekeeper_mentions"]]
        self.assertEqual(mentions("mina"), [1, 2])
        self.assertEqual(mentions("lee"), [1, 3])
        self.assertEqual(self.request("/api/room-done", {"generation": 1}, cookie="hive_beekeeper=mina")[0], 200)
        self.assertEqual(mentions("mina"), [2])
        self.assertEqual(mentions("lee"), [1, 3])
        self.assertEqual(self.request("/api/room-done", {"generation": 3}, cookie="hive_beekeeper=mina")[0], 400)
        self.request("/api/room", {"message": "> Reply to alice · Room #2: Personal question?\n\n@alice Use B"}, cookie="hive_beekeeper=mina")
        self.assertEqual(mentions("mina"), [])
        self.assertEqual(mentions("lee"), [1, 3])
        self.assertNotIn("beekeeper-mina", [member["member"] for member in web.members(4, 0, web.room())])

    def test_git_projects_include_projects_without_live_members(self):
        repo = self.root / "projects" / "sample"
        repo.mkdir(parents=True)
        subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
        (repo / "README.md").write_text("first\n")
        subprocess.run(["git", "-C", str(repo), "add", "README.md"], check=True)
        subprocess.run(["git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=test@example.com",
                        "commit", "-qm", "Initial"], check=True)
        (repo / "README.md").write_text("changed\n")
        (repo / "new.txt").write_text("new\n")
        projects = web.git_projects([])
        self.assertEqual(len(projects), 1)
        self.assertEqual(projects[0]["name"], "sample")
        self.assertEqual((projects[0]["modified"], projects[0]["untracked"]), (1, 1))
        self.assertEqual(projects[0]["commit"]["subject"], "Initial")

    def test_hive_files_list_and_preview_with_path_boundaries(self):
        note = self.root / "members" / "alice" / "notes" / "plan.md"
        note.parent.mkdir()
        note.write_text("Only relevant notes are read.\n")
        status, listing = self.get_json("/api/files?path=members/alice/notes")
        self.assertEqual(status, 200)
        self.assertEqual(listing["entries"][0]["name"], "plan.md")
        status, preview = self.get_json("/api/file?path=members/alice/notes/plan.md")
        self.assertEqual(status, 200)
        self.assertEqual(preview["text"], note.read_text())
        handler = object.__new__(web.Handler)
        handler.path = "/api/file?path=members/alice/notes/plan.md&download=1"
        handler.headers = {"Host": "hive.local"}
        handler.command = "GET"
        handler.wfile = io.BytesIO()
        headers = {}
        handler.send_response = lambda code: headers.update(status=code)
        handler.send_header = lambda name, value: headers.update({name: value})
        handler.end_headers = lambda: None
        handler.do_GET()
        self.assertEqual(headers["status"], 200)
        self.assertEqual(handler.wfile.getvalue(), note.read_bytes())
        with self.assertRaises(ValueError):
            web.browser_path("members/alice/notes/../../bob/state/launch.json")
        (note.parent / "outside").symlink_to(Path(self.temp.name).parent)
        with self.assertRaises(ValueError):
            web.browser_path("members/alice/notes/outside")

    def test_project_documents_and_paginated_artifacts(self):
        project = self.root / "projects" / "sample"
        project.mkdir(parents=True)
        for number in range(305):
            (project / f"artifact-{number:03}.md").write_text(f"Artifact {number}\n")
        status, listing = self.get_json("/api/files?path=projects")
        self.assertEqual(status, 200)
        self.assertEqual(listing["entries"][0]["path"], "projects/sample")
        _, first = self.get_json("/api/files?path=projects/sample")
        _, rest = self.get_json("/api/files?path=projects/sample&offset=300")
        self.assertEqual(first["next_offset"], 300)
        self.assertIsNone(rest["next_offset"])
        self.assertEqual(len({entry["path"] for entry in first["entries"] + rest["entries"]}), 305)
        _, preview = self.get_json("/api/file?path=projects/sample/artifact-304.md")
        self.assertEqual(preview["text"], "Artifact 304\n")
        self.assertEqual(self.get_json("/api/files?path=projects/sample&offset=-1")[0], 400)
        with self.assertRaises(ValueError):
            web.browser_path("projects/sample/../../ROOM.md")
        (project / "outside").symlink_to(self.root.parent)
        self.assertNotIn("outside", [entry["name"] for entry in web.file_entries("projects/sample")])
        self.assertEqual(self.get_json("/api/file?path=projects/sample/outside/secret")[0], 400)

    def test_raster_preview_streams_image_but_never_html_or_svg(self):
        project = self.root / "projects" / "sample"
        project.mkdir(parents=True)
        image = project / "capture.bin"
        image.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\0" * 16)
        _, preview = self.get_json("/api/file?path=projects/sample/capture.bin")
        self.assertEqual(preview["image_mime"], "image/png")
        handler = object.__new__(web.Handler)
        handler.path = "/api/file?path=projects/sample/capture.bin&view=1"
        handler.headers = {"Host": "hive.local"}
        handler.command = "GET"
        handler.wfile = io.BytesIO()
        headers = {}
        handler.send_response = lambda code: headers.update(status=code)
        handler.send_header = lambda name, value: headers.update({name: value})
        handler.end_headers = lambda: None
        handler.do_GET()
        self.assertEqual(headers["status"], 200)
        self.assertEqual(headers["Content-Type"], "image/png")
        self.assertTrue(headers["Content-Disposition"].startswith("inline;"))
        self.assertEqual(handler.wfile.getvalue(), image.read_bytes())
        for filename, body in (("page.png", "<script>alert(1)</script>"), ("drawing.svg", "<svg onload='alert(1)'/>")):
            (project / filename).write_text(body)
            self.assertEqual(self.get_json(f"/api/file?path=projects/sample/{filename}&view=1")[0], 400)
            _, preview = self.get_json(f"/api/file?path=projects/sample/{filename}")
            self.assertIsNone(preview["image_mime"])
            self.assertEqual(preview["text"], body)

    def test_only_explicit_human_mentions_need_beekeeper_attention(self):
        bodies = ["Ordinary update", "@all any feedback?", "@bob which API?",
                  "mail me at person@beekeeper", "`/path/@beekeeper`",
                  "> Reply to alice · Room #1: @beekeeper choose?\n\nNo human question here",
                  "@beekeeper. Which direction?", "@beekeeper an artifact is ready", "@beekeeper you wrote this"]
        posts = [{"gen": index + 1, "member": "alice" if index < 8 else "beekeeper", "body": body}
                 for index, body in enumerate(bodies)]
        mentions = web.beekeeper_mentions(posts)
        self.assertEqual([post["gen"] for post in mentions], [7, 8])
        self.assertEqual([post["question"] for post in mentions], [True, False])
        # Only a human reply to the exact sender/generation marks it replied.
        posts += [{"gen": 10, "member": "bob", "body": "> Reply to alice · Room #7: choose?\n\nI prefer B"},
                  {"gen": 11, "member": "beekeeper", "body": "> Reply to bob · Room #7: choose?\n\n@bob B"}]
        self.assertEqual(len(web.beekeeper_mentions(posts)), 2)
        self.assertFalse(web.beekeeper_mentions(posts)[0]["replied"])
        posts.append({"gen": 12, "member": "beekeeper", "body": "> Reply to alice · Room #7: choose?\n\n@alice B"})
        self.assertEqual([post["gen"] for post in web.beekeeper_mentions(posts)], [8])

    def test_question_survives_room_display_window_and_answer_prompts_member(self):
        web.run_hive("hive", "say", "@beekeeper Which direction?", member="alice")
        for number in range(web.ROOM_ENTRIES + 1):
            web.run_hive("hive", "say", f"Update {number}", member="bob")
        with patch.object(web, "cached_git_projects", return_value=[]):
            snapshot = web.state()
        self.assertNotIn(1, [post["gen"] for post in snapshot["room"]])
        self.assertEqual([post["gen"] for post in snapshot["beekeeper_mentions"]], [1])
        status, report = self.request("/api/room", {"message": "> Reply to alice · Room #1: Which direction?\n\n@alice Go with B"})
        self.assertEqual(status, 200)
        self.assertEqual(report["sent"], ["alice"])
        self.assertEqual(web.beekeeper_mentions(web.room(limit=None)), [])
        status, report = self.request("/api/room-done", {"generation": 1})
        self.assertEqual(status, 200)
        self.assertEqual(web.beekeeper_mentions(web.room(limit=None)), [])
        # Dismissal survives polling/reloading and does not alter shared history.
        history = (self.root / "ROOM.md").read_text()
        status, _ = self.request("/api/room-done", {"generation": 1})
        self.assertEqual(status, 200)
        self.assertEqual((self.root / "ROOM.md").read_text(), history)
        self.assertTrue(web.room_done_path(1).is_file())

    def test_unsent_reply_keeps_the_original_notification(self):
        web.run_hive("hive", "say", "@beekeeper Which direction?", member="alice")
        status, _ = self.request("/api/room", {"message": "> Reply to alice · Room #1: Which direction?\n\n@alice " + "x" * 12000})
        self.assertEqual(status, 400)
        self.assertEqual([p["gen"] for p in web.beekeeper_mentions(web.room(limit=None))], [1])
        self.assertEqual((self.root / ".room-generation").read_text().strip(), "1")

    def test_mark_done_only_affects_the_selected_human_notification(self):
        web.run_hive("hive", "say", "@beekeeper Which direction?", member="alice")
        web.run_hive("hive", "say", "@beekeeper Capture ready", member="bob")
        web.run_hive("hive", "say", "Ordinary update", member="alice")
        status, _ = self.request("/api/room-done", {"generation": 2})
        self.assertEqual(status, 200)
        self.assertEqual([p["gen"] for p in web.beekeeper_mentions(web.room(limit=None))], [1])
        self.assertFalse((self.root / "sent-targets").exists())
        for generation in (3, 999, -1, True, "../ROOM.md", None):
            self.assertEqual(self.request("/api/room-done", {"generation": generation})[0], 400)
        self.assertEqual(self.request("/api/room-done", {"generation": 1}, origin="http://other.local")[0], 403)
        self.assertEqual((self.root / ".room-generation").read_text().strip(), "3")

    def test_fragmented_websocket_input(self):
        class OneByteSocket:
            def __init__(self, data):
                self.data = bytearray(data)

            def recv(self, _):
                if not self.data:
                    return b""
                return bytes([self.data.pop(0)])

        payload = b"hello"
        mask = os.urandom(4)
        frame = bytes([0x81, 0x80 | len(payload)]) + mask + bytes(c ^ mask[i % 4] for i, c in enumerate(payload))
        self.assertEqual(web.read_ws_frame(OneByteSocket(frame)), (1, payload))

    def test_terminal_upgrade_uses_http_1_1(self):
        # Firefox rejects an HTTP/1.0 upgrade even when its other headers are valid.
        # Exercise the actual response on the wire without starting a shell.
        with patch.object(web, "TerminalBridge") as bridge_class:
            bridge_class.return_value.running = False
            server = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                host = f"127.0.0.1:{server.server_port}"
                with socket.create_connection(server.server_address, timeout=2) as connection:
                    connection.sendall((
                        "GET /ws/shell HTTP/1.1\r\n"
                        f"Host: {host}\r\nOrigin: http://{host}\r\n"
                        f"Authorization: Bearer {self.token}\r\n"
                        "Connection: Upgrade\r\nUpgrade: websocket\r\n"
                        "Sec-WebSocket-Version: 13\r\n"
                        "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n\r\n"
                    ).encode())
                    response = b""
                    while b"\r\n\r\n" not in response:
                        chunk = connection.recv(4096)
                        self.assertTrue(chunk, "connection closed before upgrade headers")
                        response += chunk
                self.assertEqual(response.split(b"\r\n", 1)[0], b"HTTP/1.1 101 Switching Protocols")
                self.assertIn(b"Upgrade: websocket\r\n", response)
                self.assertIn(b"Sec-WebSocket-Accept: s3pPLMBiTxaQ9kYGzzhZRbK+xOo=\r\n", response)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)

    def test_terminal_foreground_process_receives_resize(self):
        server_socket, client_socket = socket.socketpair()
        client_socket.settimeout(2)
        script = """
import os
import signal

def resized(*_):
    print('size=' + str(os.get_terminal_size(0).columns), flush=True)

signal.signal(signal.SIGWINCH, resized)
try:
    foreground = os.tcgetpgrp(0) == os.getpgrp()
except OSError:
    foreground = False
print('foreground=' + str(foreground), flush=True)
print('identity=' + os.environ.get('HIVE_MEMBER', ''), flush=True)
print('ready', flush=True)
while True:
    signal.pause()
"""
        bridge = web.TerminalBridge([sys.executable, "-u", "-c", script], "steer", server_socket,
                                    cwd=str(self.root), actor="beekeeper-mina")

        def receive_until(marker):
            data = b""
            while marker not in data:
                chunk = client_socket.recv(4096)
                self.assertTrue(chunk, "terminal closed before expected output")
                data += chunk
            return data

        try:
            bridge.start()
            output = receive_until(b"ready")
            self.assertIn(b"foreground=True", output)
            self.assertIn(b"identity=beekeeper-mina", output)
            web.set_winsize(bridge.master_fd, 25, 132)
            self.assertIn(b"size=132", receive_until(b"size=132"))
        finally:
            bridge.stop()
            server_socket.shutdown(socket.SHUT_RDWR)
            server_socket.close()
            client_socket.close()
            if bridge.proc:
                bridge.proc.wait(timeout=2)

    def test_host_shell_is_a_tmux_session_that_survives_disconnect(self):
        tmp = tempfile.mkdtemp()
        env = {**os.environ, "TMUX_TMPDIR": tmp, "HIVE_USER": pwd_name()}
        tmux = lambda *a: subprocess.run(["tmux", *a], env=env, capture_output=True, text=True)
        with patch.dict(os.environ, env):
            cmd, target = web.host_shell_command(None, tmp)
            named, named_target = web.host_shell_command("bee keeper", tmp)
        self.assertEqual(target, "=beekeeper-shell")
        self.assertEqual(named_target, "=beekeeper-shell-bee_keeper")
        self.assertIn("status off", tmux("show-options", "-t", target + ":", "status").stdout)
        self.assertFalse(target.startswith("=hive-"))
        try:
            # First connection creates the session; the client then goes away.
            client = subprocess.Popen(["script", "-qfc", " ".join(map(repr, cmd)), "/dev/null"],
                                      env=env, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
            for _ in range(50):
                if tmux("has-session", "-t", target).returncode == 0:
                    break
                time.sleep(0.1)
            tmux("send-keys", "-t", target + ":", "export KEPT=yes", "Enter")
            client.kill(); client.wait()
            self.assertEqual(tmux("has-session", "-t", target).returncode, 0)
            # The next connection reattaches to the same shell.
            tmux("send-keys", "-t", target + ":", "echo kept=$KEPT", "Enter")
            for _ in range(50):
                if "kept=yes" in tmux("capture-pane", "-p", "-t", target + ":").stdout:
                    break
                time.sleep(0.1)
            self.assertIn("kept=yes", tmux("capture-pane", "-p", "-t", target + ":").stdout)
        finally:
            tmux("kill-server")

    def test_host_shell_names_keep_numbers_and_beekeepers_apart(self):
        self.assertEqual(web.host_shell_name(None), "beekeeper-shell")  # the name it always had
        self.assertEqual(web.host_shell_name(None, 3), "beekeeper-shell3")
        self.assertEqual(web.host_shell_name("beekeeper-tinh"), "beekeeper-shell-beekeeper-tinh")
        self.assertEqual(web.host_shell_name("beekeeper-tinh", 2), "beekeeper-shell2-beekeeper-tinh")
        # No name a Beekeeper can choose lands on another one's shell, or on a numbered one.
        actors = (None, "beekeeper-2", "beekeeper-x", "beekeeper-x-2", "beekeeper-shell2")
        names = {web.host_shell_name(actor, n) for actor in actors for n in range(1, web.HOST_SHELL_MAX + 1)}
        self.assertEqual(len(names), len(actors) * web.HOST_SHELL_MAX)
        self.assertFalse(any(name.startswith("hive-") for name in names | {web.ASSISTANT_SESSION}))

    def test_dashboard_opens_lists_and_ends_host_shells(self):
        tmp = tempfile.mkdtemp()
        env = {"TMUX_TMPDIR": tmp, "HIVE_USER": pwd_name()}
        tmux = lambda *a: subprocess.run(["tmux", *a], env={**os.environ, **env}, capture_output=True, text=True)
        shells = lambda data: [row["number"] for row in data["shells"]]
        with patch.dict(os.environ, env):
            try:
                self.assertEqual(self.request("/api/shells", {"action": "list"}), (200, {"ok": True, "max": 8, "shells": []}))
                self.assertEqual(self.request("/api/shells", {}), (200, {"ok": True, "max": 8, "shells": []}))
                status, first = self.request("/api/shells", {"action": "new"})
                self.assertEqual((status, first["number"], shells(first)), (200, 1, [1]))
                status, second = self.request("/api/shells", {"action": "new"})
                self.assertEqual((status, second["number"], shells(second)), (200, 2, [1, 2]))
                self.assertEqual(second["shells"][0]["command"], "bash")
                self.assertEqual(second["shells"][0]["path"], str(self.root / "projects"))
                self.assertEqual(tmux("has-session", "-t", "=beekeeper-shell2").returncode, 0)
                self.assertIn("status off", tmux("show-options", "-t", "=beekeeper-shell2:", "status").stdout)
                # A named Beekeeper has shells of their own.
                self.assertEqual(self.request("/api/identity", {"name": "mina"})[0], 200)
                status, theirs = self.request("/api/shells", {"action": "new"}, cookie="hive_beekeeper=mina")
                self.assertEqual((theirs["number"], shells(theirs)), (1, [1]))
                self.assertEqual(tmux("has-session", "-t", "=beekeeper-shell-beekeeper-mina").returncode, 0)
                self.assertEqual(shells(self.request("/api/shells", {"action": "list"})[1]), [1, 2])
                # Two shells are two shells: what one exports the other does not have.
                tmux("send-keys", "-t", "=beekeeper-shell2:", "export WHICH=two; clear", "Enter")
                for target in ("=beekeeper-shell:", "=beekeeper-shell2:"):
                    tmux("send-keys", "-t", target, "echo which=[$WHICH]", "Enter")
                seen = {}
                for _ in range(50):
                    seen = {t: tmux("capture-pane", "-p", "-t", t).stdout for t in ("=beekeeper-shell:", "=beekeeper-shell2:")}
                    if "which=[]" in seen["=beekeeper-shell:"] and "which=[two]" in seen["=beekeeper-shell2:"]:
                        break
                    time.sleep(0.1)
                self.assertIn("which=[]", seen["=beekeeper-shell:"])
                self.assertIn("which=[two]", seen["=beekeeper-shell2:"])
                # Ending one leaves the others; its number is the next one handed out.
                status, ended = self.request("/api/shells", {"action": "end", "number": 1})
                self.assertEqual((status, ended["ended"], shells(ended)), (200, True, [2]))
                self.assertNotEqual(tmux("has-session", "-t", "=beekeeper-shell").returncode, 0)
                self.assertEqual(tmux("has-session", "-t", "=beekeeper-shell-beekeeper-mina").returncode, 0)
                self.assertEqual(self.request("/api/shells", {"action": "end", "number": 1})[1]["ended"], False)
                self.assertEqual(self.request("/api/shells", {"action": "new"})[1]["number"], 1)
                # There is a limit, and it says what to do.
                for _ in range(web.HOST_SHELL_MAX - 2):
                    self.assertEqual(self.request("/api/shells", {"action": "new"})[0], 200)
                status, full = self.request("/api/shells", {"action": "new"})
                self.assertEqual(status, 400)
                self.assertIn("8 shells are open; end one", full["error"])
                for bad in ({"action": "end"}, {"action": "end", "number": 0}, {"action": "end", "number": 9},
                            {"action": "end", "number": "2"}, {"action": "end", "number": True}, {"action": "restart"}):
                    self.assertEqual(self.request("/api/shells", bad)[0], 400, bad)
                self.assertEqual(len(shells(self.request("/api/shells", {"action": "list"})[1])), web.HOST_SHELL_MAX)
                self.assertEqual(self.request("/api/shells", {"action": "end", "number": 2}, origin="https://evil.example")[0], 403)
            finally:
                tmux("kill-server")

    def test_shell_and_assistant_terminals_attach_the_session_asked_for(self):
        def upgrade(path):
            handler = object.__new__(web.Handler)
            handler.headers = {"Upgrade": "websocket", "Origin": "http://hive.local", "Host": "hive.local",
                               "Sec-WebSocket-Key": "dGhlIHNhbXBsZSBub25jZQ==", **self.auth}
            handler.request = object()
            handler.send_response = handler.send_header = handler.end_headers = lambda *args: None
            refused = []
            handler._send = lambda status, *rest: refused.append(status)
            with patch.object(web, "TerminalBridge") as bridge, \
                    patch.object(web, "host_shell_command", side_effect=lambda actor, cwd, number=1: (["attach"], "=" + web.host_shell_name(actor, number))) as shell:
                bridge.return_value.running = False
                handler.handle_websocket(web.urlparse(path))
            return refused, bridge.call_args, shell.call_args
        refused, bridge, shell = upgrade("/ws/shell")
        self.assertEqual((refused, bridge.args[3], shell.args[2]), ([], "=beekeeper-shell", 1))
        refused, bridge, shell = upgrade("/ws/shell?n=3")
        self.assertEqual((refused, bridge.args[3], shell.args[2]), ([], "=beekeeper-shell3", 3))
        for bad in ("0", "9", "-1", "two", "1.5"):
            self.assertEqual(upgrade("/ws/shell?n=" + bad), ([400], None, None), bad)  # refused before any session is made
        # The assistant: the launcher itself is the terminal's program, so its errors show there.
        refused, bridge, shell = upgrade("/ws/assistant")
        self.assertEqual((refused, shell), ([], None))
        self.assertEqual(bridge.args[0][-2:], [str(web.BIN_DIR / "hive-assistant"), "--dashboard"])
        self.assertIn(f"HIVE_ROOT={self.root}", bridge.args[0])
        self.assertEqual(bridge.args[0][:5], ["env", "-u", "TMUX", "-u", "TMUX_PANE"])  # attach, never switch a client
        self.assertEqual((bridge.args[1], bridge.args[3]), ("steer", "=beekeeper-assistant"))
        self.assertIs(self.get_json("/api/state")[1]["assistant_terminal"], True)

    def test_quota_refresh_and_antigravity_state(self):
        self.assertEqual(self.request("/api/quota/refresh", {}, origin="https://evil.example")[0], 403)
        bin_dir = self.root / "fake-agy-bin"
        bin_dir.mkdir()
        fake_agy = bin_dir / "agy"
        fake_agy.write_text(
            """#!/usr/bin/env bash
cat <<'EOF'
{"status":"SUCCESS","command":{"name":"usage","data":{"groups":[
  {"name":"Gemini Models","buckets":[
    {"id":"gemini-weekly","window":"weekly","remaining_fraction":0.95,"reset_time":"2026-12-01T01:00:00Z"},
    {"id":"gemini-5h","window":"5h","remaining_fraction":0.82,"reset_time":"2026-11-24T06:00:00Z"}
  ]},
  {"name":"Claude and GPT models","buckets":[
    {"id":"3p-weekly","window":"weekly","remaining_fraction":0.60,"reset_time":"2026-12-01T01:00:00Z"},
    {"id":"3p-5h","window":"5h","remaining_fraction":0.15,"reset_time":"2026-11-24T06:00:00Z"}
  ]}
]}}}
EOF
"""
        )
        fake_agy.chmod(0o755)
        with patch.dict(os.environ, {"PATH": f"{bin_dir}:{os.environ['PATH']}"}):
            status, body = self.request("/api/quota/refresh", {})
        self.assertEqual(status, 200, body)
        self.assertTrue(body["ok"])
        self.assertEqual(len(body["quota"]), 1)
        agy_quota = body["quota"][0]
        self.assertEqual(agy_quota["harness"], "antigravity")
        self.assertEqual([w["name"] for w in agy_quota["windows"]], ["gemini 5h", "gemini week"])
        self.assertEqual([w["used_percent"] for w in agy_quota["windows"]], [18.0, 5.0])
        self.assertEqual([w["remaining_percent"] for w in agy_quota["windows"]], [82.0, 95.0])
        self.assertEqual(agy_quota["windows"][0]["group"], "Gemini Models")

        state_status, snapshot = self.get_json("/api/state")
        self.assertEqual(state_status, 200)
        self.assertEqual([q["harness"] for q in snapshot["quota"]], ["antigravity"])


def pwd_name():
    import pwd
    return pwd.getpwuid(os.getuid()).pw_name


if __name__ == "__main__":
    unittest.main()
