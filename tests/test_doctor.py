import io
import json
import os
import subprocess
import time
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from lorelib import cli, config, doctor, install, logbook, seal, sessionlog, vault, wire
from tests.helpers import VaultCase

STORE = r"C:\Users\x\AppData\Local\Microsoft\WindowsApps\python.exe"
DAY = 86400


class DoctorCase(VaultCase):
    """A healthy vault, an empty home folder and a lore copy without git."""

    def setUp(self):
        super().setUp()
        self.root = self.notes.parent
        self.home = self.root / "home"
        self.home.mkdir()
        self.repo = self.root / "code"
        self.repo.mkdir()
        (self.repo / "lore.py").write_text("", encoding="utf-8")
        self.python = self.root / "py" / "python.exe"
        self.python.parent.mkdir()
        self.python.write_text("", encoding="utf-8")
        for folder in ("skills", "vault"):  # the sources install() renders
            source = vault.REPO / folder
            for path in source.rglob("*.md"):
                dest = self.repo / folder / path.relative_to(source)
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(path.read_bytes())
        vault.VAULT = vault.NOTES_DIR = self.notes
        for patch in (mock.patch.object(Path, "home", return_value=self.home),
                      mock.patch.object(wire, "_home", return_value=self.home),
                      mock.patch.object(vault, "REPO", self.repo),
                      mock.patch.object(doctor.shutil, "which", return_value=STORE),
                      mock.patch.object(doctor.sys, "executable", str(self.python)),
                      mock.patch.dict(os.environ, {"LORE_HOME": str(self.notes)})):
            patch.start()
            self.addCleanup(patch.stop)
        self.transcripts.update(claude=[self.home / ".claude" / "projects"],
                                codex=[self.home / ".codex" / "sessions"],
                                antigravity=list(seal.AG_ROOTS))
        vault.seed(self.notes)
        install.install(self.notes)

    def found(self, check, level=None):
        return [f for f in doctor.run(self.notes)
                if f.check == check and f.level != doctor.INFO and level in (None, f.level)]

    def one(self, check, level):
        found = self.found(check)
        self.assertEqual([f.level for f in found], [level], found)
        self.assertTrue(found[0].fix)
        return found[0]

    def wire(self, *clients, python=None, lore=None):
        for client in clients:
            wire.apply(wire.plan(self.home, python=python or self.python,
                                 lore=lore or self.repo / "lore.py", only=client))

    def age(self, path, days):
        stamp = time.time() - days * DAY
        os.utime(path, (stamp, stamp))
        return path


class ReportTest(DoctorCase):
    def cli(self, *argv):
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.main(["doctor", *argv], notes_dir=self.notes)
        return code, out.getvalue()

    def test_healthy_is_one_line_and_the_counts(self):
        code, out = self.cli()
        self.assertEqual(code, 0)
        lines = out.splitlines()
        self.assertEqual(lines[0], "OK: lore works.", out)
        self.assertEqual(len(lines), 3)
        self.assertIn("0 broken links", lines[2])

    def test_warn_keeps_exit_code_0_and_fail_makes_it_1(self):
        self.put("ideas/x.md", "[[nowhere]]\n")
        code, out = self.cli()
        self.assertEqual(code, 0)
        self.assertIn("WARN notes: 1 broken link,", out)
        self.assertNotIn("nowhere", out)
        self.assertIn("OK: python, vault,", out)
        config.CONFIG_PATH.write_text("{", encoding="utf-8")
        code, out = self.cli()
        self.assertEqual(code, 1)
        self.assertTrue(out.startswith("FAIL state:"), out)

    def test_json(self):
        rows = json.loads(self.cli("--json")[1])
        self.assertEqual({r["level"] for r in rows}, {"INFO"})

    def test_a_check_that_raises_is_a_warning_and_the_rest_run(self):
        secret = "ghp_" + "a" * 36
        with mock.patch.object(doctor.mesh, "check", side_effect=RuntimeError(secret)):
            f = self.found("notes")[0]
            self.assertEqual(f.level, doctor.WARN)
            self.assertIn("RuntimeError", f.text)
            self.assertNotIn(secret, f.text)
            self.assertIn("state", doctor.format_report(doctor.run(self.notes)))

    def test_the_home_folder_is_masked_in_the_text(self):
        gone = self.home / "gone"
        config.CONFIG_PATH.write_text(json.dumps({"allowed_roots": [gone.as_posix()]}),
                                      encoding="utf-8")
        f = self.one("state", doctor.WARN)
        self.assertIn("~/gone", f.text)
        self.assertIn(f'scope remove "{gone.as_posix()}"', f.fix)

    def test_nothing_is_written(self):
        self.wire("claude", "codex")

        def snapshot():
            return {p: (p.stat().st_mtime_ns, p.stat().st_size)
                    for p in self.root.rglob("*") if p.is_file()}
        before = snapshot()
        doctor.run(self.notes)
        self.assertEqual(snapshot(), before)


class PythonTest(DoctorCase):
    def bare(self, rel):
        path = self.notes / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("run `python C:/x/lore.py mesh`\n", encoding="utf-8")

    def test_the_alias_alone_is_fine(self):
        self.assertEqual(self.found("python"), [])

    def test_old_rules_with_the_alias(self):
        install.install(self.notes, sources=install.sources(python="python"))
        f = self.one("python", doctor.WARN)
        self.assertIn("Store alias", f.text)
        self.assertIn("update --no-pull", f.fix)
        self.assertEqual(self.found("rules"), [])  # one problem, one line

    def test_the_users_own_skill_is_not_fixed_by_update(self):
        self.bare(".claude/skills/mine/SKILL.md")
        f = self.one("python", doctor.WARN)
        self.assertNotIn("update", f.fix)
        self.assertIn("mine", f.text)

    def test_missing_python(self):
        self.bare(".claude/skills/mine/SKILL.md")
        with mock.patch.object(doctor.shutil, "which", return_value=None):
            self.assertIn("not on PATH", self.one("python", doctor.WARN).text)

    def test_a_working_python_is_fine(self):
        self.bare(".claude/skills/mine/SKILL.md")
        with mock.patch.object(doctor.shutil, "which", return_value="C:/py/python.exe"):
            self.assertEqual(self.found("python"), [])
        with mock.patch.object(doctor.sys, "executable", STORE):  # a real Store Python
            self.assertEqual(self.found("python"), [])

    def test_bare_word_pattern(self):
        for text in ("python C:/a b/lore.py me", "    python /x/lore.py me", "python lore.py me"):
            self.assertTrue(doctor._BARE.search(text), text)
        for text in ("C:/py/python C:/x/lore.py", "C:/py/python.exe C:/x/lore.py",
                     "`python` or lore.py", "python3 /x/lore.py"):
            self.assertFalse(doctor._BARE.search(text), text)


class VaultTest(DoctorCase):
    def test_missing_vault_stops_only_what_needs_it(self):
        findings = doctor.run(self.root / "nowhere")
        self.assertEqual([f.level for f in findings if f.level != doctor.INFO], [doctor.FAIL])
        self.assertNotIn("OK:", doctor.format_report(findings))

    def test_missing_me_and_area(self):
        (self.notes / "me.md").unlink()
        (self.notes / "inbox" / "inbox.md").unlink()
        f = self.found("vault")[0]
        self.assertEqual(f.level, doctor.FAIL)
        self.assertIn("me.md, inbox/inbox.md", f.text)

    def test_not_writable(self):
        with mock.patch.object(doctor, "_writable", return_value=False):
            self.assertIn("not writable", self.one("vault", doctor.FAIL).text)

    def test_unreadable_pointer(self):
        vault.POINTER.write_text("{", encoding="utf-8")
        with mock.patch.dict(os.environ, {"LORE_HOME": ""}):
            self.assertIn("default", self.one("vault", doctor.WARN).text)


class RulesTest(DoctorCase):
    def test_outdated_and_missing(self):
        (self.repo / "vault" / "AGENTS.md").write_text("new `python {{LORE}}/lore.py me`\n",
                                                       encoding="utf-8")
        (self.notes / "CLAUDE.md").unlink()
        found = self.found("rules")
        self.assertEqual([f.text for f in found],
                         ["1 file missing: CLAUDE.md", "1 file outdated: AGENTS.md"])
        self.assertIn("update --no-pull", found[0].fix)

    def test_edited(self):
        path = self.notes / "CLAUDE.md"
        path.write_text("mine\n", encoding="utf-8")
        self.assertEqual(self.found("rules"), [])  # nothing newer to offer
        (self.notes / "CLAUDE.md.new").write_text("lore's\n", encoding="utf-8")
        self.assertIn(".new", self.one("rules", doctor.WARN).fix)

    def test_edited_and_lore_has_a_newer_version(self):
        path = self.notes / "AGENTS.md"
        path.write_text(vault.read(path) + "mine\n", encoding="utf-8")
        source = self.repo / "vault" / "AGENTS.md"
        source.write_text(vault.read(source) + "newer\n", encoding="utf-8")
        self.assertIn("another version", self.one("rules", doctor.WARN).text)

    def test_lore_py_gone_or_another_copy(self):
        other = self.root / "other copy"
        install.install(self.notes, lore=other)
        self.assertIn("does not exist", self.one("rules", doctor.FAIL).text)
        other.mkdir()
        (other / "lore.py").write_text("", encoding="utf-8")
        self.assertIn("another copy", self.one("rules", doctor.WARN).text)

    def test_interpreter_gone(self):
        self.python.unlink()
        self.assertIn("python.exe", self.one("rules", doctor.FAIL).text)

    def test_another_working_interpreter_is_not_outdated(self):
        with mock.patch.object(doctor.sys, "executable", str(self.root / "py2" / "python.exe")):
            self.assertEqual(self.found("rules"), [])

    def test_named_command(self):
        for text, want in (
                ("`C:/p/python.exe C:/l/lore.py me`", ("C:/p/python.exe", "C:/l/lore.py")),
                ('`"C:/p q/python.exe" C:/a b/lore.py`', ('"C:/p q/python.exe"', "C:/a b/lore.py")),
                ("`lore.py me`, `/usr/bin/python3 /l/lore.py <command>`",
                 ("/usr/bin/python3", "/l/lore.py")),
                ('`python "/l m/lore.py" me`', ("python", "/l m/lore.py")),
                ("`lore.py me`", ("", ""))):
            self.assertEqual(doctor._named_command(text), want, text)


class HooksTest(DoctorCase):
    def test_a_client_that_is_not_here_is_no_problem(self):
        self.assertEqual(self.found("hooks"), [])
        (self.home / ".gemini").mkdir()  # another Google tool, not Antigravity
        self.assertEqual(self.found("hooks"), [])

    def test_installed(self):
        seal.AG_ROOTS[0].mkdir()
        self.wire("claude", "codex", "antigravity")
        self.assertEqual(self.found("hooks"), [])

    def test_another_working_interpreter_is_fine(self):
        other = self.root / "py other"
        other.mkdir()
        (other / "python.exe").write_text("", encoding="utf-8")
        self.wire("claude", python=other / "python.exe")
        self.assertEqual(self.found("hooks"), [])

    def test_missing_shares_one_line(self):
        (self.home / ".claude").mkdir()
        (self.home / ".codex").mkdir()
        self.assertEqual(self.one("hooks", doctor.WARN).text, "claude, codex: not installed")

    def test_outdated(self):
        self.wire("claude")
        path = self.home / ".claude" / "settings.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        del data["hooks"]["SessionStart"]
        path.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(self.one("hooks", doctor.WARN).text, "claude: outdated")

    def test_interpreter_or_lore_gone(self):
        self.wire("claude", python=self.root / "gone" / "python.exe")
        self.assertIn("gone/python.exe", self.one("hooks", doctor.FAIL).text)
        self.wire("claude", lore=self.root / "gone" / "lore.py")
        self.assertIn("gone/lore.py", self.one("hooks", doctor.FAIL).text)

    def test_bare_python_alias_in_a_hook(self):
        self.wire("claude", python=Path("python"))
        self.assertIn("`python`", self.one("hooks", doctor.FAIL).text)

    def test_another_copy(self):
        other = self.root / "other"
        other.mkdir()
        (other / "lore.py").write_text("", encoding="utf-8")
        self.wire("claude", lore=other / "lore.py")
        self.assertIn("another copy", self.one("hooks", doctor.WARN).text)

    def test_broken_settings(self):
        path = self.home / ".codex" / "hooks.json"
        path.parent.mkdir()
        path.write_text("{", encoding="utf-8")
        self.assertIn("by hand", self.one("hooks", doctor.FAIL).fix)


class AliveTest(DoctorCase):
    def transcript(self, rel, days):
        path = self.home / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("not json, must not be read", encoding="utf-8")
        return self.age(path, days)

    def claude(self, folder, days):
        return self.transcript(f".claude/projects/{doctor._slug(folder)}/s.jsonl", days)

    def seen(self, client, days):
        sessionlog.record(client, "s1", 5, "Stop",
                          now=datetime.now() - timedelta(days=days))

    def test_silent_hook(self):
        self.wire("claude")
        self.seen("claude", 40)
        self.claude(self.notes, 1)
        f = self.one("alive", doctor.WARN)
        self.assertIn("claude", f.text)
        self.assertNotIn("perhaps", f.text)

    def test_seen_lately_or_not_used_since(self):
        self.wire("claude")
        self.seen("claude", 40)
        self.claude(self.notes, 39)
        self.assertEqual(self.found("alive"), [])
        self.claude(self.notes, 1)
        self.seen("claude", 3)
        self.assertEqual(self.found("alive"), [])

    def test_claude_folders_outside_the_scope_do_not_count(self):
        self.wire("claude")
        self.seen("claude", 40)
        self.claude(self.root / "elsewhere", 1)
        self.claude(str(self.notes) + "-old", 1)  # reads like a subfolder "old"
        self.assertEqual(self.found("alive"), [])
        self.claude(self.notes / "inbox", 1)
        self.assertEqual(len(self.found("alive")), 1)

    def test_private_folders_do_not_count(self):
        self.wire("claude")
        self.seen("claude", 40)
        self.claude(self.notes / "inbox", 1)
        config.CONFIG_PATH.write_text(json.dumps(
            {"private_dirs": [str(self.notes / "inbox")]}), encoding="utf-8")
        self.assertEqual(self.found("alive"), [])

    def test_codex_and_antigravity(self):
        self.wire("codex", "antigravity")
        self.seen("codex", 40)
        self.seen("antigravity", 40)
        self.transcript(".codex/sessions/2026/12/29/rollout-x.jsonl", 1)
        path = (seal.AG_ROOTS[0] / "brain" / "id" / ".system_generated" / "logs"
                / "transcript.jsonl")
        path.parent.mkdir(parents=True)
        path.write_text("x", encoding="utf-8")
        found = self.found("alive")
        self.assertEqual(len(found), 2)
        self.assertIn("/hooks", found[0].fix)
        self.assertTrue(all("perhaps" in f.text for f in found))

    def test_never_seen_counts_from_the_hook_file(self):
        self.wire("codex")
        self.transcript(".codex/sessions/2026/12/29/rollout-x.jsonl", 1)
        self.assertEqual(self.found("alive"), [])  # just installed
        self.age(self.home / ".codex" / "hooks.json", 40)
        self.assertIn("never seen", self.one("alive", doctor.WARN).text)

    def test_no_hook_no_finding(self):
        self.claude(self.notes, 1)
        self.assertEqual(self.found("alive"), [])


class NotesTest(DoctorCase):
    def test_big_notes(self):
        for i in range(7):
            self.put(f"ideas/big{i}.md", "[[home]]\n" + "x" * (61_000 + i * 1000))
        self.put("ideas/wide.md", "[[home]]\n" + "ş" * 40_000)  # many bytes, few characters
        f = self.one("notes", doctor.WARN)
        self.assertIn("7 notes", f.text)
        self.assertIn("ideas/big6.md (67k), ideas/big5.md", f.text)
        self.assertNotIn("big1.md", f.text)
        self.assertNotIn("wide", f.text)

    def test_pending_is_a_count_without_the_session_asking(self):
        sessionlog.record("claude", "s1", 50, "Stop")
        sessionlog.record("claude", "s2", 50, "Stop")
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "s2"}):
            findings = doctor.run(self.notes)
        self.assertIn("1 pending", doctor.format_report(findings))
        self.assertEqual([f for f in findings if f.level != doctor.INFO], [])


class StateTest(DoctorCase):
    def test_wrong_type_in_config(self):
        config.CONFIG_PATH.write_text('{"private_dirs": "C:/x"}', encoding="utf-8")
        self.assertIn("private_dirs", self.one("state", doctor.FAIL).text)

    def test_hook_errors(self):
        now = datetime.now()

        def line(days, result):
            when = (now - timedelta(days=days)).isoformat(timespec="seconds")
            return f"{when} hook client=claude result={result} error=private words\n"
        logbook.LOG_PATH.write_text(line(60, "error") + line(1, "recorded"), encoding="utf-8")
        self.assertEqual(self.found("state"), [])
        logbook.LOG_PATH.write_text(line(3, "error") + line(1, "error"), encoding="utf-8")
        f = self.one("state", doctor.WARN)
        self.assertTrue(f.text.startswith("2 hook errors"))
        self.assertNotIn("private words", f.text)

    def test_leftovers(self):
        fresh = self.put("ideas/a.md.tmp", "x")
        self.assertEqual(self.found("state"), [])  # maybe being written right now
        self.age(fresh, 1)
        self.age(self.put(".lore/installed.json.lore-tmp", "x"), 1)
        self.assertIn("2 files", self.one("state", doctor.WARN).text)


class CodeTest(DoctorCase):
    def git(self, folder, *args):
        subprocess.run(["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@t",
                        "-c", "core.autocrlf=false", "-c", "commit.gpgsign=false", *args],
                       check=True, capture_output=True)

    def test_without_git_is_silent(self):
        self.assertEqual(self.found("code"), [])
        (self.repo / ".git").mkdir()
        with mock.patch.object(doctor.subprocess, "run", side_effect=FileNotFoundError):
            self.assertEqual(self.found("code"), [])

    def test_local_changes_and_behind(self):
        try:
            self.git(self.repo, "init", "-q")
        except (OSError, subprocess.CalledProcessError):
            self.skipTest("git not available")
        self.git(self.repo, "add", ".")
        self.git(self.repo, "commit", "-qm", "one")
        clone = self.root / "clone"
        self.git(self.root, "clone", "-q", str(self.repo), str(clone))
        (self.repo / "lore.py").write_text("# two\n", encoding="utf-8")
        self.git(self.repo, "commit", "-qam", "two")
        with mock.patch.object(vault, "REPO", clone):
            self.assertEqual(self.found("code"), [])  # doctor never fetches
            self.git(clone, "fetch", "-q")
            self.assertIn("1 commit behind", self.one("code", doctor.WARN).text)
            (clone / "new.txt").write_text("x", encoding="utf-8")
            self.assertIn("1 local", self.found("code")[0].text)


if __name__ == "__main__":
    unittest.main()
