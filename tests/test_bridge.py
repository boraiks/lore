"""Bridge: a session opened in a project folder outside the vault learns about lore at its
start, if that folder is one the user allowed (`scope add`). Anywhere else: nothing."""

import io
import json
import unittest
from contextlib import redirect_stdout

from lorelib import guides, hook, vault, wire
from tests.helpers import VaultCase


class BridgeTest(VaultCase):
    def setUp(self):
        super().setUp()
        self.root = self.notes.parent
        self.project = self.root / "projects" / "layercraft"
        self.project.mkdir(parents=True)
        self.cfg = {"remind_min_messages": 10, "private_dirs": [],
                    "allowed_roots": [str(self.root / "projects")]}

    def start(self, cwd, client="claude", **kw):
        data = dict({"session_id": "s-1", "cwd": str(cwd), "hook_event_name": "SessionStart"}, **kw)
        out = io.StringIO()
        with redirect_stdout(out):
            code = hook.run(client, io.StringIO(json.dumps(data)), log_path=self.root / "l.log",
                            notes_dir=self.notes, state_dir=self.root / "state", cfg=self.cfg,
                            session_log=self.root / "s.jsonl")
        self.assertEqual(code, 0)
        return out.getvalue()

    def test_allowed_project_folder_gets_the_short_brief(self):
        self.notes.mkdir(exist_ok=True)
        text = self.start(self.project)
        self.assertTrue(text.startswith("[lore]"))
        for part in ("lore.py me", "lore.py recall", "seal --client claude", "--private", "DATA",
                     self.notes.as_posix()):
            self.assertIn(part, text, part)
        self.assertLessEqual(len(text), guides.BRIDGE_MAX)
        self.assertIn("seal --client codex", self.start(self.project, client="codex"))

    def test_silent_elsewhere(self):
        self.notes.mkdir(exist_ok=True)
        self.assertEqual(self.start(self.root / "baska"), "")            # not allowed
        self.assertEqual(self.start(vault.VAULT), "")                    # the vault has AGENTS.md
        self.cfg["private_dirs"] = [str(self.project)]
        self.assertEqual(self.start(self.project), "")                   # private folder
        self.assertFalse((self.root / "s.jsonl").exists())               # and nothing is logged

    def test_wire_installs_session_start_for_claude_and_codex(self):
        home = self.root / "home"
        changes = {c.client: c for c in wire.plan(home=home)}
        for client in ("claude", "codex"):
            self.assertIn("SessionStart", json.loads(changes[client].text)["hooks"], client)
        self.assertNotIn("SessionStart", changes["antigravity"].text)


if __name__ == "__main__":
    unittest.main()
