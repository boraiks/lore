import io
import os
import unittest
from contextlib import redirect_stdout
from unittest import mock

from lorelib import cli, frontmatter, jot, knowledge, mesh, organize, outcome, seal, vault
from tests.helpers import NOW, VaultCase

AWS = "AKIA" + "ABCDEFGHIJKLMNOP"
BODY = "Yapılan: staj takip notu açıldı\nKarar: şirket başına bir not, çünkü arama kolay\nSonraki: Acme'ye CV gönder"


class SealCase(VaultCase):
    def setUp(self):
        super().setUp()
        self.state = self.notes.parent / "state"
        vault.seed(self.notes, now=NOW, machine="M")
        vault.add_area(self.notes, "career", now=NOW, machine="M")
        self.put("career/acme.md", "---\ntitle: Acme\n---\nAcme notu")

    def cfg(self, **kw):
        return dict({"remind_min_messages": 10, "private_dirs": []}, **kw)

    def seal(self, body=BODY, links=("career/acme",), **kw):
        args = dict(client="claude", session_id="sess-1", topic="Staj takibi", cwd="/p/proje",
                    now=NOW, machine="M", state_dir=self.state, cfg=self.cfg(), env={})
        args.update(kw)
        return seal.seal(self.notes, body=body, links=list(links), **args)

    def existing_note(self, sid="sess-1", extra=""):
        """A session note that is already there, e.g. written by hand."""
        return self.put("sessions/2026-10-16-claude-elle.md",
                        f"---\ntitle: Elle\ntype: session\nsession: {sid}\nstatus: active\n{extra}"
                        "---\nElle yazılmış önceki metin.\n")

    def parse(self, path):
        return frontmatter.parse(path.read_text(encoding="utf-8"))


class SealTest(SealCase):
    def test_creates_note_from_scratch(self):
        result = self.seal(session_id=None, env={"CLAUDE_CODE_SESSION_ID": "claude-sid-1"})
        self.assertEqual(result.action, "created")
        self.assertEqual(result.path.name, "2026-10-17-claude-staj-takibi.md")
        meta, body = self.parse(result.path)
        self.assertEqual((meta["client"], meta["session"], meta["machine"], meta["status"],
                          meta["summarizer"], meta["type"]),
                         ("claude", "claude-sid-1", "M", "summarized", "agent", "session"))
        self.assertEqual(frontmatter.missing_fields(meta), [])
        self.assertIn("client/claude", meta["tags"])
        self.assertNotIn("claude", meta["tags"])
        found = outcome.extract(body)
        self.assertIn("- Karar: şirket başına bir not, çünkü arama kolay", found.block)
        self.assertIn("[[career/acme]]", found.block)

    def test_same_id_updates_in_place(self):
        env = {"CLAUDE_CODE_SESSION_ID": "claude-sid-2"}
        first = self.seal(session_id=None, env=env)
        second = self.seal(session_id=None, env=env, body="Yapılan: X\nKarar: Y çünkü Z\nAçık: W")
        self.assertEqual((second.action, second.path), ("updated", first.path))
        body = self.parse(first.path)[1]
        self.assertEqual(body.count("## Outcome"), 1)
        self.assertIn("- Açık: W", body)
        self.assertNotIn("Acme'ye CV gönder", body)
        self.assertEqual(len(list((self.notes / "sessions").glob("2*.md"))), 1)

    def test_existing_note_keeps_its_text(self):
        path = self.existing_note()
        result = self.seal()
        self.assertEqual((result.action, result.path), ("updated", path))
        meta, body = self.parse(path)
        self.assertEqual((meta["status"], meta["summarizer"]), ("summarized", "agent"))
        self.assertEqual(outcome.extract(body).raw, "Elle yazılmış önceki metin.")

    def test_codex_uses_reminder_session(self):
        result = self.seal(client="codex", session_id="019a-codex-thread", env={})
        self.assertEqual(self.parse(result.path)[0]["session"], "019a-codex-thread")

    def test_hookless_client_creates_note(self):
        result = self.seal(client="antigravity", session_id=None, topic="Ödev planı")
        self.assertEqual(result.action, "created")
        self.assertEqual(result.path.name, "2026-10-17-antigravity-odev-plani.md")
        meta, body = self.parse(result.path)
        self.assertEqual((meta["type"], meta["status"], meta["client"]),
                         ("session", "summarized", "antigravity"))
        self.assertIn("## Outcome", body)
        again = self.seal(client="antigravity", session_id=None, topic="Ödev planı",
                          body="Yapılan: a\nKarar: b\nSonraki: c")
        self.assertEqual((again.action, again.path), ("updated", result.path))

    def test_session_from_environment(self):
        path = self.existing_note(sid="env-sid-9")
        result = self.seal(session_id=None, env={"CLAUDE_CODE_SESSION_ID": "env-sid-9"})
        self.assertEqual(result.path, path)

    def test_secret_rejected_without_echo(self):
        path = self.existing_note()
        before = path.read_text(encoding="utf-8")
        with self.assertRaises(jot.SecretRejected) as ctx:
            self.seal(body="Yapılan: a\nAnahtar " + AWS + "\nSonraki: c")
        self.assertNotIn(AWS, str(ctx.exception))
        self.assertEqual([f.line for f in ctx.exception.findings], [2])
        self.assertEqual(path.read_text(encoding="utf-8"), before)

    def test_line_count_enforced(self):
        with self.assertRaises(ValueError):
            self.seal(body="tek satır")
        with self.assertRaises(ValueError):
            self.seal(body="\n".join(f"satır {i}" for i in range(9)))

    def test_links_required_and_must_resolve(self):
        with self.assertRaises(ValueError):
            self.seal(links=())
        with self.assertRaises(ValueError) as ctx:
            self.seal(links=("career/acme", "uydurma-not"))
        self.assertIn("uydurma-not", str(ctx.exception))
        self.assertFalse(list((self.notes / "sessions").glob("2*.md")))

    def test_links_build_graph_without_breaks(self):
        self.seal(links=("career/acme", "career/career"))
        report = mesh.check(self.notes)
        self.assertEqual(report.broken, [])
        self.assertNotIn("career/acme.md", report.orphans)


class KnowledgeTest(SealCase):
    """A `## Knowledge` part saves the project's lasting facts in the same call."""

    def setUp(self):
        super().setUp()
        self.main = self.put("career/acme.md", "---\ntitle: Acme\nupdated: 2026-10-01T09:00\n---\n"
                             "Acme notu\n\n## Knowledge\n- Maaş 100. ([[career/career]])\n\n"
                             "Related: [[career/career]]\n")
        self.other = self.put("career/beta.md", "---\ntitle: Beta\n---\nBeta notu\n")

    def text(self, path=None):
        return (path or self.main).read_text(encoding="utf-8")

    def live(self, path=None):
        return [l[2:].split(" ([[")[0] for l in self.text(path).split("\n")
                if l.startswith("- ") and "~~" not in l]

    def test_lines_go_to_the_main_note_not_the_session_note(self):
        result = self.seal(BODY + "\n## Knowledge\n- Mülakat iki tur.\n- outdated: Maaş 100\n"
                           "- Maaş 120.\n\n## Details\n- ayrıntı")
        source = vault.rel(result.path, self.notes)[:-3]
        self.assertIn(f"- Mülakat iki tur. ([[{source}]])", self.text())
        self.assertIn("- ~~Maaş 100.~~ (outdated 2026-10-17) ([[career/career]])", self.text())
        self.assertEqual(self.live(), ["Mülakat iki tur.", "Maaş 120."])
        note = self.text(result.path)
        for part in ("Knowledge", "Mülakat", "Maaş", "outdated"):
            self.assertNotIn(part, note)
        self.assertIn("### Details\n- ayrıntı", note)
        self.assertEqual(mesh.check(self.notes).broken, [])

    def test_target_is_the_first_link_that_can_hold_knowledge(self):
        first = self.seal(session_id="s0").path
        links = ["home", vault.rel(first, self.notes)[:-3], "career/career", "career/beta",
                 "career/acme"]
        self.seal(BODY + "\n## Knowledge\n- X.", links=links)
        self.assertEqual(self.live(self.other), ["X."])      # the area note only if nothing else
        self.seal(BODY + "\n## Knowledge\n- Y.", links=links[:3], session_id="s2")
        self.assertIn("- Y. ", self.text(self.notes / "career" / "career.md"))
        with self.assertRaises(ValueError):
            self.seal(BODY + "\n## Knowledge\n- Z.", links=["home"], session_id="s3")

    def test_named_notes_are_one_run(self):
        before = self.text(), self.text(self.other)
        self.seal(BODY + "\n## Details\n- d\n## Knowledge [[career/beta]]\n- B1.\n"
                  "## knowledge\n- A1.\n### Knowledge: career/beta\n- B2.")
        self.assertEqual(self.live(self.other), ["B1.", "B2."])
        self.assertIn("A1.", self.live())
        organize.undo(self.notes, now=NOW)
        self.assertEqual((self.text(self.other)), before[1])
        self.assertEqual(self.text().split("---\n", 2)[2], before[0].split("---\n", 2)[2])

    def test_a_failed_check_writes_nothing_at_all(self):
        before = self.text()
        for bad in ("- Yeni.\n- Anahtar " + AWS, "- Yeni.\n- outdated: yok böyle", "- Yeni.\n## Knowledge "
                    "career/yok\n- a", "- Yeni.\n## Knowledge me\n- a", "- " + "x" * 2000):
            with self.assertRaises((ValueError, jot.SecretRejected)):
                self.seal(BODY + "\n## Knowledge\n" + bad)
            self.assertEqual(self.text(), before)
            self.assertFalse(list((self.notes / "sessions").glob("2*.md")))
            self.assertFalse(organize._journal_path(self.notes).exists())

    def test_sealing_again_changes_nothing(self):
        body = BODY + "\n## Knowledge\n- outdated: Maaş\n- Maaş 120.\n- Mülakat iki tur."
        self.seal(body)
        once = self.text()
        result = self.seal(body)
        self.assertEqual(self.text(), once)
        self.assertEqual([(c.added, len(c.struck), c.same) for c in result.knowledge], [(0, 0, 3)])

    def test_sealing_again_leaves_later_lines_of_others_alone(self):
        body = BODY + "\n## Knowledge\n- outdated: Maaş\n- Maaş 120."
        self.seal(body)
        self.seal(BODY + "\n## Knowledge\n- outdated: Maaş 120\n- Maaş 140.", session_id="s2")
        now = self.text()
        self.seal(body)                   # neither strikes 140 nor brings 120 back
        self.assertEqual(self.text(), now)
        knowledge.archive(self.notes, "career/acme", apply=True, now=NOW)
        now = self.text()
        self.seal(body)
        self.assertEqual(self.text(), now)

    def test_sealing_again_with_a_new_wording_replaces_its_own_line(self):
        self.seal(BODY + "\n## Knowledge\n- outdated: Maaş\n- Maaş 120.")
        self.seal(BODY + "\n## Knowledge\n- outdated: Maaş\n- Maaş 130 oldu.")
        self.assertEqual(self.live(), ["Maaş 130 oldu."])

    def test_sealing_again_can_strike_another_line_with_a_like_fragment(self):
        self.seal(BODY + "\n## Knowledge\n- outdated: Maaş 100")
        self.seal(BODY + "\n## Knowledge\n- Maaş ayda bir.", session_id="s2")
        self.seal(BODY + "\n## Knowledge\n- outdated: Maaş")
        self.assertEqual(self.live(), [])

    def test_sealing_again_after_a_crash_adds_what_is_missing(self):
        body = BODY + "\n## Knowledge\n- outdated: Maaş\n- Maaş 120."
        with mock.patch.object(knowledge, "write", side_effect=OSError("disk")):
            with self.assertRaises(OSError):
                self.seal(body)
        self.seal(body)
        self.assertEqual(self.live(), ["Maaş 120."])

    def test_knowledge_heading_already_in_the_session_note_stays(self):
        path = self.put("sessions/2026-10-16-claude-elle.md",
                        "---\ntitle: Elle\ntype: session\nsession: sess-1\n---\n"
                        "## Knowledge\n- elle yazılmış\n")
        self.seal(BODY + "\n## Knowledge\n- Yeni.")
        self.assertIn("## Knowledge\n- elle yazılmış", self.text(path))
        self.assertNotIn("Yeni.", self.text(path))
        self.assertIn("Yeni.", self.live())

    def test_private_session_adds_no_knowledge(self):
        seal.mark_private(self.state, "sess-1")
        before = self.text()
        with self.assertRaises(seal.PrivateSession):
            self.seal(BODY + "\n## Knowledge\n- Yeni.")
        self.assertEqual(self.text(), before)

    def test_cli_reports_it_and_asks_for_nothing_more(self):
        out = io.StringIO()
        with redirect_stdout(out), mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": ""}):
            code = cli.main(["seal", "--client", "claude", "--session", "s9", "--topic", "T",
                             "--link", "career/acme", "--body",
                             BODY + "\n## Knowledge\n- Yeni.\n- maaş 100."], notes_dir=self.notes)
        self.assertEqual(code, 0, out.getvalue())
        self.assertIn("KNOWLEDGE career/acme.md: 1 added, 1 already there", out.getvalue())
        self.assertEqual(len(out.getvalue().strip().splitlines()), 2)


class PrivateTest(SealCase):
    def test_private_flag_blocks_seal(self):
        path = self.existing_note()
        before = path.read_text(encoding="utf-8")
        seal.mark_private(self.state, "sess-1")
        with self.assertRaises(seal.PrivateSession):
            self.seal()
        self.assertEqual(path.read_text(encoding="utf-8"), before)  # kept, not deleted

    def test_private_dir(self):
        cfg = self.cfg(private_dirs=[str(self.notes.parent / "gizli")])
        with self.assertRaises(seal.PrivateSession):
            self.seal(cwd=str(self.notes.parent / "gizli" / "alt"), cfg=cfg)
        self.assertFalse(list((self.notes / "sessions").glob("2*.md")))

    def test_private_note_meta(self):
        self.existing_note(extra="private: true\n")
        with self.assertRaises(seal.PrivateSession):
            self.seal()


if __name__ == "__main__":
    unittest.main()
