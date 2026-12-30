"""Setup installs the hooks and update completes them, without a separate step."""

import io
import json
import os
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from lorelib import cli, install, vault, wire
from tests.helpers import VaultCase


class AutoHooksTest(VaultCase):
    def setUp(self):
        super().setUp()
        self.home = wire._home()
        (self.home / ".claude").mkdir(parents=True)
        self.claude = self.home / ".claude" / "settings.json"
        self.codex = self.home / ".codex" / "hooks.json"

    def cli(self, *argv):
        out = io.StringIO()
        with redirect_stdout(out), mock.patch.dict(os.environ, {"LORE_HOME": ""}), \
                mock.patch("lorelib.skills.sync", return_value=[]):
            code = cli.main(list(argv))
        self.assertEqual(code, 0, out.getvalue())
        return out.getvalue()

    def events(self, path):
        hooks = json.loads(path.read_text(encoding="utf-8"))["hooks"]
        return {e for e, groups in hooks.items() if "lore.py" in json.dumps(groups)}

    def old_hooks(self, **where):
        """Hooks from before UserPromptSubmit was added."""
        events = {k: v for k, v in wire.EVENTS["claude"].items() if k != "UserPromptSubmit"}
        with mock.patch.dict(wire.EVENTS, {"claude": events}):
            wire.apply(wire.plan(only="claude", **where))
        self.assertNotIn("UserPromptSubmit", self.events(self.claude))

    def set_up(self, *more):
        return self.cli("home", str(self.notes.parent / "vault"), *more)

    # --- first setup

    def test_first_setup_installs_for_the_clients_that_are_here(self):
        out = self.set_up()
        self.assertEqual(self.events(self.claude), set(wire.EVENTS["claude"]))
        self.assertFalse(self.codex.exists())
        self.assertIn("HOOKS: installed for claude", out)
        self.assertNotIn("codex", out)

    def test_codex_needs_its_own_approval(self):
        (self.home / ".codex").mkdir()
        self.assertIn("/hooks", self.set_up())
        self.assertTrue(self.codex.exists())

    def test_no_hooks(self):
        self.set_up("--no-hooks")
        self.assertFalse(self.claude.exists())

    def test_the_users_own_hooks_and_settings_stay(self):
        mine = {"model": "x", "hooks": {"Stop": [{"hooks": [{"type": "command",
                                                            "command": "mine"}]}]}}
        self.claude.write_text(json.dumps(mine), encoding="utf-8")
        self.set_up()
        data = json.loads(self.claude.read_text(encoding="utf-8"))
        self.assertEqual(data["model"], "x")
        self.assertIn("mine", json.dumps(data["hooks"]["Stop"]))
        self.assertEqual(len(list(self.claude.parent.glob("*.lore-backup-*"))), 1)

    def test_unreadable_settings_are_left_alone_and_setup_goes_on(self):
        self.claude.write_text("{broken", encoding="utf-8")
        out = self.set_up()
        self.assertEqual(self.claude.read_text(encoding="utf-8"), "{broken")
        self.assertIn("HOOKS ERROR: claude", out)

    def test_a_file_that_cannot_be_written_does_not_stop_setup(self):
        with mock.patch.object(wire, "apply", side_effect=PermissionError("denied")):
            self.assertIn("HOOKS ERROR: claude", self.set_up())

    def test_setting_the_vault_again_keeps_an_earlier_no(self):
        self.set_up("--no-hooks")
        out = self.set_up()
        self.assertFalse(self.claude.exists())
        self.assertIn("wire --apply", out)

    # --- update

    def test_update_adds_what_is_missing(self):
        self.old_hooks()
        out = self.cli("update", "--no-pull")
        self.assertEqual(self.events(self.claude), set(wire.EVENTS["claude"]))
        self.assertIn("HOOKS: updated for claude", out)
        self.assertIn("up to date", self.cli("update", "--no-pull"))

    def test_update_does_not_install_where_the_user_has_none(self):
        self.old_hooks()
        (self.home / ".codex").mkdir()
        out = self.cli("update", "--no-pull")
        self.assertFalse(self.codex.exists())
        self.assertIn("not installed for codex", out)

    def test_update_keeps_another_interpreter_that_works(self):
        other = self.home / "py" / "python.exe"
        other.parent.mkdir()
        other.write_text("", encoding="utf-8")
        self.old_hooks(python=other)
        self.cli("update", "--no-pull")
        text = self.claude.read_text(encoding="utf-8")
        self.assertIn(other.as_posix(), text)
        self.assertNotIn(Path(sys.executable).as_posix() + " ", text)

    def test_update_repairs_a_moved_copy_or_a_gone_interpreter(self):
        self.old_hooks(python=self.home / "gone" / "python.exe", lore=self.home / "gone" / "lore.py")
        self.cli("update", "--no-pull")
        text = self.claude.read_text(encoding="utf-8")
        self.assertNotIn("gone", text)
        self.assertIn((vault.REPO / "lore.py").as_posix(), text)

    def test_a_second_copy_of_lore_does_not_take_the_hooks_over(self):
        other = self.home / "lore" / "lore.py"
        other.parent.mkdir()
        other.write_text("", encoding="utf-8")
        self.old_hooks(lore=other)
        before = self.claude.read_text(encoding="utf-8")
        out = self.cli("update", "--no-pull")
        self.assertEqual(self.claude.read_text(encoding="utf-8"), before)
        self.assertIn("another copy", out)

    def test_after_a_pull_the_new_code_does_the_rest(self):
        with mock.patch.object(install, "pull", return_value=(True, "Updating")), \
                mock.patch.object(install, "head", side_effect=["a", "b"]), \
                mock.patch.object(install, "rerun", return_value=0) as rerun:
            out = self.cli("update")
        rerun.assert_called_once()
        self.assertNotIn("Existing notes", out)

    def test_rerun_starts_the_code_on_disk(self):
        repo = self.notes.parent / "code"
        repo.mkdir()
        (repo / "lore.py").write_text("import sys; sys.exit(len(sys.argv))", encoding="utf-8")
        with mock.patch.object(vault, "REPO", repo):
            self.assertEqual(install.rerun(), 3)  # lore.py update --no-pull

    # --- updated by an older version, which could not do it

    def test_me_asks_for_the_missing_hooks_once(self):
        vault.seed(self.notes)
        self.old_hooks()
        with mock.patch.object(vault, "NOTES_DIR", self.notes):
            self.assertIn("HOOKS:", self.cli("me"))
            self.cli("update", "--no-pull")
            self.assertNotIn("HOOKS:", self.cli("me"))


if __name__ == "__main__":
    unittest.main()
