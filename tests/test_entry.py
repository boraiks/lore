"""lore.py itself: the hook runs on every message, so it must not load the other commands."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

LORE = Path(__file__).resolve().parents[1] / "lore.py"
PROBE = ("import runpy, sys; sys.argv = ['lore.py', *sys.argv[1:]]\n"
         "try: runpy.run_path({!r}, run_name='__main__')\n"
         "except SystemExit as e: print(e.code, 'lorelib.cli' in sys.modules)")


class EntryTest(unittest.TestCase):
    def run_lore(self, *argv):
        with tempfile.TemporaryDirectory() as home:
            data = {"hook_event_name": "UserPromptSubmit", "session_id": "s1", "cwd": home}
            done = subprocess.run(
                [sys.executable, "-c", PROBE.format(str(LORE)), *argv],
                input=json.dumps(data), capture_output=True, encoding="utf-8",
                cwd=LORE.parent, env=dict(os.environ, LORE_HOME=home))
        return done.stdout.split()[-2:]

    def test_hook_loads_only_the_hook(self):
        self.assertEqual(self.run_lore("hook", "claude"), ["0", "False"])
        self.assertEqual(self.run_lore("hook", "antigravity", "Stop"), ["0", "False"])

    def test_wrong_hook_arguments_still_get_the_usual_error(self):
        self.assertEqual(self.run_lore("hook"), ["2", "True"])


if __name__ == "__main__":
    unittest.main()
