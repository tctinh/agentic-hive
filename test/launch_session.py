#!/usr/bin/env python3
"""hive-launch hands omp exactly one conversation: the saved one, or a new one.

Runs the launcher's in-pane step with a stand-in omp; no tmux, no model.
"""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

FAKE_OMP = """#!/bin/bash
# Stand-in omp: records the conversation Hive named and the arguments it got,
# leaving out the long instruction text.
printf 'session=%s\\n' "$HIVE_OMP_SESSION" >"$FAKE_LOG"
skip=0
for a in "$@"; do
  if ((skip)); then skip=0; continue; fi
  if [[ $a == --append-system-prompt ]]; then skip=1; continue; fi
  printf 'arg=%s ' "$a" >>"$FAKE_LOG"
done
"""


class OmpConversation(unittest.TestCase):
    def launch(self, *args):
        with tempfile.TemporaryDirectory(prefix="hive-launch-test.") as tmp:
            tmp = Path(tmp)
            (tmp / "bin").mkdir(); (tmp / "home").mkdir(); (tmp / "hive").mkdir()
            omp = tmp / "bin/omp"
            omp.write_text(FAKE_OMP)
            omp.chmod(0o755)
            env = {"HOME": str(tmp / "home"), "PATH": f"{tmp}/bin:{REPO}/bin:/usr/bin:/bin", "LANG": "C.UTF-8",
                   "HIVE_ROOT": str(tmp / "hive"), "HIVE_SHARE": str(REPO / "share"), "HIVE_MEMBER": "omp-2",
                   "HIVE_USER": subprocess.run(["id", "-un"], capture_output=True, text=True).stdout.strip(),
                   "FAKE_LOG": str(tmp / "log")}
            done = subprocess.run([str(REPO / "bin/hive-launch"), "--run", "omp", *args], env=env, capture_output=True,
                                  text=True, stdin=subprocess.DEVNULL, timeout=60, cwd=tmp)
            session, _, rest = (tmp / "log").read_text().partition("\n")
            return session.removeprefix("session="), rest, done.stderr

    def test_a_saved_conversation_is_the_only_one_passed(self):
        # hive-member wakes an omp member with "--session-id <saved>" as its first argument.
        session, args, errors = self.launch("--session-id", "saved-conversation")
        self.assertEqual(session, "saved-conversation")
        self.assertEqual(args.count("arg=--session-id"), 1, args)
        self.assertIn("arg=--session-id arg=saved-conversation", args)
        self.assertNotIn("unbound variable", errors)

    def test_a_first_launch_names_one_new_conversation(self):
        session, args, errors = self.launch()
        self.assertRegex(session, r"^[0-9a-f]{8}-[0-9a-f-]{27}$")
        self.assertEqual(args.count("arg=--session-id"), 1, args)
        self.assertIn(f"arg=--session-id arg={session}", args)
        self.assertNotIn("unbound variable", errors)

    def test_other_options_first_do_not_hide_the_saved_conversation(self):
        session, args, _ = self.launch("--model", "qwen", "--session-id", "saved-conversation")
        self.assertEqual(session, "saved-conversation")
        self.assertEqual(args.count("arg=--session-id"), 1, args)


if __name__ == "__main__":
    unittest.main()
