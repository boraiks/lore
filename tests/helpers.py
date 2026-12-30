import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from lorelib import config, digest, logbook, seal, sessionlog, vault, wire

NOW = datetime(2026, 10, 17, 10, 30)


class VaultCase(unittest.TestCase):
    """Gives each test an empty notes directory in a temp folder. The default log, state
    and config locations, the vault pointer and the Antigravity data folders also point into
    it, so no test touches the real vault, ~/.lore.json or ~/.gemini/."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self.notes = root / "notes"
        self._saved = (logbook.LOG_PATH, vault.STATE_DIR, config.CONFIG_PATH, seal.AG_ROOTS,
                       sessionlog.LOG_PATH, vault.VAULT, vault.NOTES_DIR, vault.POINTER)
        logbook.LOG_PATH = root / "default.log"
        vault.STATE_DIR = root / "default-state"
        config.CONFIG_PATH = root / "default-config.json"
        seal.AG_ROOTS = (root / "default-gemini",)
        sessionlog.LOG_PATH = root / "default-sessions.jsonl"
        vault.VAULT = vault.NOTES_DIR = root / "default-vault"
        vault.POINTER = root / "default-pointer.json"
        # Where the clients keep their transcripts: never the real home folder.
        self.transcripts = {"claude": [root / "default-claude"], "codex": [root / "default-codex"],
                            "antigravity": [root / "default-gemini"]}
        roots = mock.patch.object(digest, "roots", return_value=self.transcripts)
        roots.start()
        self.addCleanup(roots.stop)
        # Setup and update write the clients' hook settings: never the real ones.
        client_home = mock.patch.object(wire, "_home", return_value=root / "client-home")
        client_home.start()
        self.addCleanup(client_home.stop)
        # Whether Obsidian runs on this machine must not change a test's result.
        running = mock.patch.object(vault, "obsidian_running", return_value=False)
        self.obsidian_running = running.start()
        self.addCleanup(running.stop)

    def tearDown(self):
        (logbook.LOG_PATH, vault.STATE_DIR, config.CONFIG_PATH, seal.AG_ROOTS,
         sessionlog.LOG_PATH, vault.VAULT, vault.NOTES_DIR, vault.POINTER) = self._saved
        self._tmp.cleanup()

    def transcript_path(self, client, sid):
        """Where `client` would keep session `sid`'s transcript; its folder exists."""
        root = self.transcripts[client][0]
        rel = {"claude": f"proje/{sid}.jsonl", "codex": f"2026/10/rollout-x-{sid}.jsonl",
               "antigravity": f"brain/{sid}/.system_generated/logs/transcript.jsonl"}[client]
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        return root / rel

    def put(self, rel, text):
        path = self.notes / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path
