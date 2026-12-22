"""The Room in two parts: a project's own channel, and the whole-Hive chat.

Synthetic nests and ledger on a temporary root; nothing reaches a live member.
"""
import http.client
import importlib.machinery
import importlib.util
import io
import json
import os
from http.server import ThreadingHTTPServer
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOURCE / "share"))
import hive_members
import hive_messages as messages
import hive_projects


class RoomSplit(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="hive-room-split-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for name in ("alice", "bob", "carol", "dave", "beekeeper"):
            (self.root / "members" / name / "state").mkdir(parents=True)
        messages.initialize(self.root)
        for project in ("game", "tools", "empty"):
            hive_projects.create(self.root, project, f"{project} project", actor="beekeeper")
        for member, project in (("alice", "game"), ("bob", "game"), ("carol", "tools")):
            hive_projects.switch(self.root, member, project)
        for member in ("alice", "bob", "carol", "dave"):
            messages.join(self.root, member, new=True)
            self.deliver(member)  # take the one-time channel catch-up notes

    def deliver(self, member):
        offer = messages.prepare(self.root, member)
        if offer:
            messages.accept(self.root, member, offer)
        return offer

    def received(self, member):
        offer = self.deliver(member)
        return set(offer["ids"]) if offer else set()

    def follows(self, member, channel):
        return messages.following(messages.registry(self.root), member, channel)

    def say(self, sender, body, **kwargs):
        return messages.post(self.root, sender, body, **kwargs)

    # ------------------------------------------- where a member's words go
    def test_work_goes_to_the_project_channel_and_a_question_can_go_to_the_whole_hive(self):
        self.assertEqual(messages.default_channel(self.root, "bob"), "game")
        self.assertEqual(messages.default_channel(self.root, "dave"), "hive")  # no project: the whole Hive
        work = self.say("bob", "Hitboxes are in; reviewing the dodge window next.")
        self.assertEqual(work["channel"], "game")
        self.assertIn(work["id"], self.received("alice"))  # the same project hears it
        for outsider in ("carol", "dave"):
            self.assertEqual(self.received(outsider), set(), outsider)
        question = self.say("bob", "Has anyone packaged a Godot build for ARM?", channel="hive")
        for member in ("alice", "carol", "dave"):
            self.assertIn(question["id"], self.received(member), member)

    def test_every_member_follows_its_project_and_the_whole_hive(self):
        for member, project in (("alice", "game"), ("bob", "game"), ("carol", "tools")):
            self.assertTrue(self.follows(member, project), member)
            self.assertTrue(self.follows(member, "hive"), member)
        self.assertFalse(self.follows("carol", "game"))
        self.assertFalse(self.follows("dave", "game"))
        self.assertTrue(self.follows("dave", "hive"))
        # A profile edit alone (the dashboard's member form) is enough to follow.
        hive_members.update(self.root, "dave", project="tools")
        self.assertTrue(self.follows("dave", "tools"))
        self.assertEqual(messages.registry(self.root)["subscriptions"]["dave"]["tools"]["source"], "project")

    def test_moving_a_member_leaves_the_old_project_and_follows_the_new(self):
        hive_members.update(self.root, "bob", team="art")
        messages.channel_edit(self.root, "alice", "create", "game/boss", purpose="Boss fight")
        messages.channel_edit(self.root, "bob", "join", "game/boss")
        for channel in ("game", "game/art", "game/boss"):
            self.assertTrue(self.follows("bob", channel), channel)
        self.deliver("bob")

        hive_projects.switch(self.root, "bob", "tools")
        for channel in ("game", "game/art", "game/boss"):
            self.assertFalse(self.follows("bob", channel), channel)
        self.assertTrue(self.follows("bob", "tools"))
        self.assertTrue(self.follows("bob", "hive"))
        self.deliver("bob")
        old = self.say("alice", "Game talk bob no longer needs.", channel="game")
        new = self.say("carol", "Tools talk bob now needs.", channel="tools")
        named = self.say("alice", "bob, one last question about your hitboxes", channel="game", kind="request", recipients=["bob"])
        got = self.received("bob")
        self.assertNotIn(old["id"], got)
        self.assertIn(new["id"], got)
        self.assertIn(named["id"], got)  # a request by name still arrives from anywhere

        # Moving back follows the project again; nobody had to rejoin by hand.
        hive_projects.switch(self.root, "bob", "game")
        self.assertTrue(self.follows("bob", "game"))
        self.assertFalse(self.follows("bob", "tools"))
        # Out of every project (the dashboard's "unassign"): only the whole Hive is left.
        hive_members.update(self.root, "bob", project="")
        for channel in ("game", "game/art", "tools"):
            self.assertFalse(self.follows("bob", channel), channel)
        self.assertTrue(self.follows("bob", "hive"))

    def test_a_members_own_choices_are_kept(self):
        # Leaving one's own project channel by choice survives every later sync.
        messages.channel_edit(self.root, "carol", "leave", "tools")
        messages.sync_profile(self.root, "carol")
        hive_members.update(self.root, "carol", name="carol-b")
        self.assertFalse(self.follows("carol", "tools"))
        # A chosen visit to another project's channel is not undone by a sync,
        # only by moving out of that project.
        messages.channel_edit(self.root, "carol", "join", "game")
        messages.sync_profile(self.root, "carol")
        self.assertTrue(self.follows("carol", "game"))
        # Leaving the whole-Hive chat stays possible.
        messages.channel_edit(self.root, "dave", "leave", "hive")
        messages.sync_profile(self.root, "dave")
        self.assertFalse(self.follows("dave", "hive"))
        # An existing subscription keeps its baseline: no second catch-up.
        before = messages.registry(self.root)["subscriptions"]["alice"]["game"]
        self.say("bob", "more work", channel="game")
        messages.sync_profile(self.root, "alice")
        hive_members.update(self.root, "alice", name="alice-a")
        self.assertEqual(messages.registry(self.root)["subscriptions"]["alice"]["game"], before)

    # ------------------------------------------------------------ @all
    def test_all_is_the_project_in_its_channel_and_everyone_in_the_hive_chat(self):
        everyone, game = ["alice", "bob", "carol", "dave"], ["alice", "bob"]
        ask = lambda channel, sender="beekeeper": messages.targets(self.root, sender, "@all please look", channel)
        self.assertEqual(ask("game"), game)
        self.assertEqual(ask("game/art"), game)
        self.assertEqual(ask("game", "alice"), ["bob"])
        self.assertEqual(ask("tools"), ["carol"])
        self.assertEqual(ask("empty"), [])  # a project nobody works on yet
        for channel in ("hive", "dm", None):
            self.assertEqual(ask(channel), everyone, channel)
        messages.channel_edit(self.root, "alice", "create", "lunch", purpose="Not a project")
        self.assertEqual(ask("lunch"), everyone)
        self.assertEqual(messages.channel_project(self.root, "game/art"), "game")
        for channel in ("hive", "dm", "legacy", "lunch", "", None):
            self.assertIsNone(messages.channel_project(self.root, channel), channel)
        # Names and teams keep working everywhere.
        self.assertEqual(messages.targets(self.root, "beekeeper", "@carol and @bob", "game"), ["bob", "carol"])

    def test_command_line_scopes_all_by_the_channel_it_posts_to(self):
        env = dict(os.environ, HIVE_ROOT=str(self.root), HIVE_MEMBER="bob")
        def post(*options):
            done = subprocess.run([sys.executable, str(SOURCE / "share/hive_messages.py"), "post", "--json", "--defer-dispatch",
                                   *options, "--", "@all", "please", "look"], env=env, text=True, capture_output=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            row = next(r for r in messages.records(self.root) if r["id"] == json.loads(done.stdout)["id"])
            return row["channel"], row.get("recipients", [])
        self.assertEqual(post(), ("game", ["alice"]))  # no channel named: bob's project
        self.assertEqual(post("--channel", "hive"), ("hive", ["alice", "carol", "dave"]))
        self.assertEqual(post("--channel", "tools"), ("tools", ["carol"]))

    # ------------------------------------------------- reading one part
    def rows(self, **scope):
        return [(r["channel"], r["body"]) for r in messages.browse(self.root, limit=50, **scope)["messages"]]

    def test_a_project_page_holds_its_channel_and_team_channels_only(self):
        hive_members.update(self.root, "bob", team="art")
        self.say("alice", "g1", channel="game")
        self.say("bob", "g2")  # bob's default is now game/art
        self.say("carol", "t1", channel="tools")
        self.say("dave", "h1", channel="hive")
        self.say("alice", "d1", channel="dm", kind="request", recipients=["bob"])
        self.assertEqual(self.rows(project="game"), [("game", "g1"), ("game/art", "g2")])
        self.assertEqual(self.rows(project="tools"), [("tools", "t1")])
        self.assertEqual(self.rows(channel="hive"), [("hive", "h1")])
        self.assertEqual(self.rows(project="game", query="g2"), [("game/art", "g2")])
        self.assertEqual(self.rows(project="gam"), [])  # a whole name, never a prefix of one
        page = messages.browse(self.root, project="game", limit=1)
        self.assertEqual([r["body"] for r in page["messages"]], ["g2"])
        older = messages.browse(self.root, project="game", limit=1, before=page["next_before"])
        self.assertEqual([r["body"] for r in older["messages"]], ["g1"])
        for bad in ("hive", "dm", "legacy", "game/art", "Game", "../x", ""):
            with self.assertRaises(ValueError, msg=bad):
                messages.browse(self.root, project=bad)

    def test_dashboard_serves_a_project_page(self):
        os.environ.pop("HIVE_WEB_TOKEN_FILE", None)
        loader = importlib.machinery.SourceFileLoader("hive_web_room_split_test", str(SOURCE / "bin/hive-web"))
        web = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
        loader.exec_module(web)
        for name, value in (("HIVE_ROOT", self.root), ("TOKEN_FILE", None), ("ALLOWED_HOSTS", set(web.LOOPBACK_HOSTS))):
            change = patch.object(web, name, value)
            change.start()
            self.addCleanup(change.stop)
        quiet = patch.object(web.sys, "stderr", io.StringIO())
        quiet.start()
        self.addCleanup(quiet.stop)
        server = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(lambda: (server.shutdown(), server.server_close(), worker.join(timeout=2)))
        self.say("alice", "g1", channel="game")
        self.say("carol", "t1", channel="tools")
        self.say("dave", "h1", channel="hive")

        def get(path):
            connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            try:
                connection.request("GET", path)
                response = connection.getresponse()
                return response.status, json.loads(response.read())
            finally:
                connection.close()
        status, page = get("/api/messages?project=game&limit=20")
        self.assertEqual((status, [(r["channel"], r["body"]) for r in page["messages"]]), (200, [("game", "g1")]))
        status, page = get("/api/messages?channel=hive&limit=20")
        self.assertEqual((status, [(r["channel"], r["body"]) for r in page["messages"]]), (200, [("hive", "h1")]))
        self.assertEqual(get("/api/messages?project=hive")[0], 400)
        self.assertEqual(get("/api/messages?project=game/art")[0], 400)


if __name__ == "__main__":
    unittest.main()
