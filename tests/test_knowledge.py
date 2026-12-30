"""Knowledge: what we know about a project grows in its main note, one sourced line at a
time; and every area note lists its notes, so an area never looks empty."""

import io
import unittest
from contextlib import redirect_stdout
from datetime import timedelta
from unittest import mock

from lorelib import (cli, frontmatter, guard, jot, knowledge, mesh, organize, recall, seal,
                     vault)
from tests.helpers import NOW, VaultCase

LATER = NOW + timedelta(hours=2)


class KnowCase(VaultCase):
    def setUp(self):
        super().setUp()
        vault.seed(self.notes, now=NOW, machine="M")
        vault.add_area(self.notes, "work", now=NOW, machine="M")
        self.main = jot.jot(self.notes, "work", "LayerCraft", "3D modelleri levhalara bölen araç.",
                            tags=["layercraft"], client="claude", now=NOW, machine="M")[0]
        self.session = seal.seal(self.notes, "claude", "a\nb\nc", ["work/layercraft"],
                                 session_id="s1", topic="LayerCraft testleri", now=NOW,
                                 machine="M").path
        self.source = vault.rel(self.session, self.notes)[:-3]

    def body(self, path=None):
        return frontmatter.parse((path or self.main).read_text(encoding="utf-8"))[1]


class KnowTest(KnowCase):
    def test_line_goes_into_a_knowledge_section_with_its_source(self):
        self.assertTrue(knowledge.add(self.notes, "work/layercraft", "Kesit için çift-tek kuralı kullanılıyor.",
                                      self.source, now=LATER))
        body = self.body()
        self.assertIn(f"## Knowledge\n- Kesit için çift-tek kuralı kullanılıyor. ([[{self.source}]])", body)
        self.assertLess(body.index("## Knowledge"), body.index("Related:"))
        meta = frontmatter.parse(self.main.read_text(encoding="utf-8"))[0]
        self.assertEqual(meta["updated"], "2026-10-17T12:30")
        self.assertEqual(mesh.check(self.notes).broken, [])

    def test_lines_add_up_and_repeats_are_ignored(self):
        knowledge.add(self.notes, "work/layercraft", "Bir.", self.source)
        knowledge.add(self.notes, "work/layercraft", "İki.", self.source)
        self.assertFalse(knowledge.add(self.notes, "work/layercraft", "- bir.", self.source))
        body = self.body()
        self.assertEqual(body.count("## Knowledge"), 1)
        self.assertLess(body.index("Bir."), body.index("İki."))

    def test_outdated_line_is_struck_not_deleted(self):
        knowledge.add(self.notes, "work/layercraft", "Delik 3 mm.", self.source)
        knowledge.outdate(self.notes, "work/layercraft", "Delik 3", now=LATER)
        self.assertIn("- ~~Delik 3 mm.", self.body())
        self.assertIn("(outdated 2026-10-17)", self.body())

    def test_refusals(self):
        with self.assertRaises(ValueError):                     # source must exist
            knowledge.add(self.notes, "work/layercraft", "x", "sessions/yok")
        with self.assertRaises(ValueError):                     # not into session notes
            knowledge.add(self.notes, self.source, "x", self.source)
        with self.assertRaises(ValueError):                     # nor me.md
            knowledge.add(self.notes, "me", "x", self.source)
        with self.assertRaises(Exception):                      # secrets
            knowledge.add(self.notes, "work/layercraft", "anahtar sk-ant-api03-" + "A" * 30,
                          self.source)
        with self.assertRaises(ValueError):                     # outdated needs one match
            knowledge.outdate(self.notes, "work/layercraft", "yok böyle bir şey")

    def test_undo_takes_the_lines_back(self):
        organize.start_run(self.notes, now=NOW)
        knowledge.add(self.notes, "work/layercraft", "Kalıcı.", self.source, now=NOW)
        knowledge.add(self.notes, "work/layercraft", "Eski bilgi.", self.source, now=NOW)
        knowledge.outdate(self.notes, "work/layercraft", "Kalıcı", now=NOW)
        organize.undo(self.notes, now=NOW)
        body = self.body()
        self.assertNotIn("Eski bilgi.", body)
        self.assertNotIn("Kalıcı", body)

    def test_cli(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.main(["know", "work/layercraft", "Rust ile yazıldı.", "--source", self.source],
                            notes_dir=self.notes)
        self.assertEqual(code, 0, out.getvalue())
        self.assertIn("ADDED", out.getvalue())
        self.assertIn("Rust ile yazıldı.", self.body())


class SeveralLinesTest(KnowCase):
    """One call, several changes: all of them or none."""

    def know(self, facts=(), outdated=(), **kw):
        return knowledge.know(self.notes, "work/layercraft", facts, outdated,
                              source=self.source, now=NOW, **kw)

    def text(self):
        return self.main.read_text(encoding="utf-8")

    def cli(self, *argv, stdin=""):
        out = io.StringIO()
        with redirect_stdout(out), mock.patch("sys.stdin", io.TextIOWrapper(
                io.BytesIO(stdin.encode("utf-8")), encoding="utf-8")):
            code = cli.main(["know", *argv], notes_dir=self.notes)
        return code, out.getvalue()

    def test_adds_and_strikes_in_one_run(self):
        before = self.text()
        self.know(["Delik 3 mm.", "Rust ile yazıldı."])
        middle = frontmatter.parse(self.text())[1]
        change = self.know(["Delik 4 mm.", "rust ile yazıldı."], ["delik 3"])
        self.assertEqual((change.added, len(change.struck), change.same), (1, 1, 1))
        self.assertIn("- ~~Delik 3 mm.~~ (outdated 2026-10-17)", self.body())
        organize.undo(self.notes, now=NOW)
        self.assertEqual(self.body(), middle)
        organize.undo(self.notes, now=NOW)
        self.assertEqual(self.text(), before)

    def test_one_bad_line_stops_everything(self):
        self.know(["Delik 3 mm.", "Delik kenarı 1 mm."])
        before = self.text()
        journal = organize._journal_path(self.notes).read_text(encoding="utf-8")
        for facts, outdated in ((["Yeni.", "anahtar sk-ant-api03-" + "A" * 30], []),
                                (["Yeni."], ["delik"]),              # two lines match
                                (["Yeni."], ["böyle bir şey yok"]),
                                (["Yeni.", "x" * (knowledge.FACT_CHARS + 1)], []),
                                ([f"Bilgi {i}." for i in range(knowledge.FACTS_MAX + 1)], []),
                                (["Yeni."], [""]), ([], [])):
            with self.assertRaises((ValueError, guard.SecretRejected)):
                self.know(facts, outdated)
        self.assertEqual(self.text(), before)
        self.assertEqual(organize._journal_path(self.notes).read_text(encoding="utf-8"), journal)

    def test_ambiguous_fragment_shows_the_lines_it_fits(self):
        self.know(["Delik 3 mm.", "Delik kenarı 1 mm."])
        with self.assertRaises(ValueError) as ctx:
            self.know([], ["delik"])
        self.assertIn("2 knowledge lines", str(ctx.exception))
        self.assertIn("Delik kenarı", str(ctx.exception))

    def test_fragment_never_strikes_what_the_same_call_adds(self):
        self.know(["Delik 3 mm."])
        self.know(["Delik 4 mm."], ["Delik"])
        self.assertIn("\n- Delik 4 mm. (", self.body())

    def test_line_that_starts_another_line_is_struck_alone(self):
        text = self.text().replace("Related:", "## Knowledge\n- Kural A geçerli\n- Kural A\n\nRelated:")
        self.main.write_text(text.replace("geçerli", "her yerde geçerli"), encoding="utf-8")
        self.know([], ["yerde"])
        with self.assertRaises(ValueError):          # still in line 1? no: that one is struck
            self.know([], ["yerde"])
        self.know([], ["kural a"])
        self.assertIn("\n- ~~Kural A~~ (outdated 2026-10-17)\n", self.body())
        organize.undo(self.notes, now=NOW)
        organize.undo(self.notes, now=NOW)
        self.assertIn("- Kural A her yerde geçerli\n- Kural A\n", self.body())

    def test_minus_sign_is_not_a_bullet(self):
        self.know(["-5 V besleme.", "- 5 V besleme."])
        self.assertIn("- -5 V besleme.", self.body())
        self.assertIn("- 5 V besleme.", self.body())

    def test_heading_in_a_code_block_is_not_the_section(self):
        self.main.write_text(self.text().replace(
            "Related:", "```\n## Knowledge\n- örnek\n```\n\nRelated:"), encoding="utf-8")
        self.know(["Gerçek."])
        self.assertIn("```\n\n## Knowledge\n- Gerçek.", self.body())
        self.know(["İkinci."])
        self.assertEqual(self.body().count("## Knowledge"), 2)

    def test_parse(self):
        self.assertEqual(knowledge.parse(["- Bir.", "", "* İki.", "Üç.", '- Outdated: "eski"',
                                          "- outdated: `kod`"]),
                         (["Bir.", "İki.", "Üç."], ["eski", "kod"]))
        with self.assertRaises(ValueError):
            knowledge.parse(["## Başka"])

    def test_cli_takes_several_facts_and_a_body(self):
        code, out = self.cli("work/layercraft", "Bir.", "İki.", "--source", self.source)
        self.assertEqual((code, out.strip()), (0, "ADDED 2 lines to the Knowledge section."))
        code, out = self.cli("work/layercraft", "--source", self.source, "--body-file", "-",
                             stdin="- Üç.\n- bir.\n- outdated: İki\n")
        self.assertEqual(code, 0, out)
        for part in ("OUTDATED: - ~~İki.~~", "ADDED to", "ALREADY there: 1."):
            self.assertIn(part, out)
        code, out = self.cli("work/layercraft", "Dört.")
        self.assertEqual(code, 5)
        self.assertIn("--source", out)
        code, out = self.cli("work/layercraft", "--outdated", "Üç")    # the old form, no source
        self.assertEqual(code, 0, out)


class ArchiveTest(KnowCase):
    def setUp(self):
        super().setUp()
        knowledge.know(self.notes, "work/layercraft", [f"Bilgi {i}." for i in range(6)],
                       source=self.source, now=NOW)
        knowledge.know(self.notes, "work/layercraft", outdated=["Bilgi 0", "Bilgi 3", "Bilgi 5"],
                       now=NOW)
        self.dest = self.notes / "work" / "layercraft-archive.md"

    def text(self, path=None):
        return (path or self.main).read_text(encoding="utf-8")

    def archive(self, **kw):
        return knowledge.archive(self.notes, "work/layercraft", apply=True, now=LATER,
                                 machine="M", **kw)

    def test_dry_run_writes_nothing(self):
        before = self.text()
        plan = knowledge.archive(self.notes, "work/layercraft", now=LATER)
        self.assertEqual((plan.lines, plan.path, plan.before), (3, self.dest, len(before)))
        self.assertLess(plan.after, plan.before)
        self.assertEqual(self.text(), before)
        self.assertFalse(self.dest.exists())

    def test_struck_lines_move_with_their_sources_and_links_both_ways(self):
        struck = [l for l in self.text().split("\n") if "~~" in l]
        self.archive()
        self.assertNotIn("~~", self.text())
        self.assertIn("- Bilgi 4.", self.text())
        self.assertIn("[[work/layercraft-archive]]", self.text())
        meta, body = frontmatter.parse(self.text(self.dest))
        self.assertEqual((meta["status"], meta["title"]), ("archived", "LayerCraft archive"))
        self.assertEqual(frontmatter.missing_fields(meta), [])
        self.assertIn("\n".join(struck), body)
        self.assertIn("[[work/layercraft]]", body)
        report = mesh.check(self.notes)
        self.assertEqual((report.broken, report.orphans), ([], []))
        self.assertIn("layercraft-archive", self.text(self.notes / "work" / "work.md"))

    def test_undo_restores_the_note_exactly(self):
        for tail in ("", "\n## Plan\nsonra\n"):
            for related in (True, False):
                with self.subTest(tail=tail, related=related):
                    text = self.text() + tail
                    if not related:
                        text = text.replace("Related: [[work/work]]", "[[work/work]] notu")
                    self.main.write_bytes(text.encode("utf-8"))
                    before = self.main.read_bytes()
                    self.archive()
                    self.assertNotEqual(self.main.read_bytes(), before)
                    result = organize.undo(self.notes, now=LATER)
                    self.assertEqual(result.skipped, [])
                    self.assertEqual(self.main.read_bytes(), before)
                    self.assertFalse(self.dest.exists())
                    self.assertEqual(mesh.check(self.notes).broken, [])
        self.assertTrue(list((self.notes / ".trash").glob("layercraft-archive*.md")))

    def test_second_archive_appends_and_undoes_alone(self):
        self.archive()
        first, archived = self.text(), self.text(self.dest)
        knowledge.know(self.notes, "work/layercraft", outdated=["Bilgi 1"], now=LATER)
        middle = self.text()
        self.archive()
        self.assertEqual(self.text(self.dest).count("~~ (outdated"), 4)
        self.assertEqual(self.text().count("layercraft-archive"), 1)
        organize.undo(self.notes, now=LATER)
        self.assertEqual(self.text(), middle)
        self.assertEqual(self.text(self.dest), archived)
        organize.undo(self.notes, now=LATER)                   # the strike
        self.assertEqual(frontmatter.parse(self.text())[1], frontmatter.parse(first)[1])

    def test_lines_added_since_survive_the_undo(self):
        self.archive()
        knowledge.add(self.notes, "work/layercraft", "Yeni.", self.source, now=LATER)
        entries = organize._entries(self.notes)
        rec = next(e for e in entries if e.get("kind") == "archive")
        self.assertTrue(knowledge.revert_archive(self.notes, rec, LATER))
        rows = [l.split(" ([[")[0] for l in self.body().split("\n") if l.startswith("- ")]
        self.assertEqual([r.replace("~~", "").replace(" (outdated 2026-10-17)", "") for r in rows],
                         [f"- Bilgi {i}." for i in range(6)] + ["- Yeni."])

    def test_undo_keeps_an_archive_someone_wrote_in(self):
        self.archive()
        self.dest.write_text(self.text(self.dest) + "\nBenim notum.\n", encoding="utf-8")
        organize.undo(self.notes, now=LATER)
        self.assertEqual(self.text().count("~~ (outdated"), 3)
        self.assertIn("Benim notum.", self.text(self.dest))
        self.assertNotIn("~~", self.text(self.dest))
        self.assertIn("[[work/layercraft-archive]]", self.text())

    def test_a_crash_between_the_two_writes_loses_and_doubles_nothing(self):
        with mock.patch.object(organize, "_write", side_effect=OSError("disk")):
            with self.assertRaises(OSError):
                self.archive()
        self.assertEqual(self.text().count("~~ (outdated"), 3)       # still in the note
        self.assertEqual(self.text(self.dest).count("~~ (outdated"), 3)
        self.archive()
        self.assertNotIn("~~", self.text())
        self.assertEqual(self.text(self.dest).count("~~ (outdated"), 3)

    def test_what_does_not_move(self):
        self.main.write_text(self.text().replace(
            "## Knowledge\n", "## Knowledge\n- ~~yarısı~~ geçerli\n- ~~üst~~\n  - alt satır\n"),
            encoding="utf-8")
        self.assertEqual(self.archive().lines, 3)
        self.assertIn("- ~~yarısı~~ geçerli\n- ~~üst~~\n  - alt satır\n", self.text())
        self.assertEqual(self.archive().lines, 0)

    def test_refusals(self):
        own = self.put("work/layercraft-archive.md", "---\ntitle: Benim\n---\nmetin\n")
        with self.assertRaises(ValueError):                  # the user's own note of that name
            self.archive()
        self.assertEqual(self.text().count("~~ (outdated"), 3)
        own.unlink()
        self.archive()
        with self.assertRaises(ValueError):                  # no knowledge into an archive
            knowledge.add(self.notes, "work/layercraft-archive", "x", self.source)

    def test_archive_is_found_after_the_note_moved(self):
        self.archive()
        vault.add_area(self.notes, "ideas", now=NOW, machine="M")
        organize.move_notes(self.notes, [self.main], "ideas", apply=True, now=LATER)
        knowledge.know(self.notes, "ideas/layercraft", outdated=["Bilgi 1"], now=LATER)
        done = knowledge.archive(self.notes, "ideas/layercraft", apply=True, now=LATER)
        self.assertEqual(done.path.resolve(), self.dest.resolve())
        self.assertEqual(mesh.check(self.notes).broken, [])

    def test_cli(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(cli.main(["know", "work/layercraft", "--archive"], self.notes), 0)
            self.assertFalse(self.dest.exists())
            self.assertEqual(cli.main(["know", "work/layercraft", "--archive", "x"], self.notes), 5)
            self.assertEqual(cli.main(["know", "work/layercraft", "--archive", "--apply"],
                                      self.notes), 0)
            self.assertEqual(cli.main(["undo"], self.notes), 0)
        for part in ("WOULD MOVE: 3 outdated lines", "Dry run", "MOVED: 3", "3 outdated lines back"):
            self.assertIn(part, out.getvalue())


class SizeHintTest(KnowCase):
    def fill(self, live, struck):
        rows = [f"- {i} " + "a" * 990 for i in range(live)]
        rows += [f"- ~~{i} " + "b" * 990 + "~~ (outdated 2026-10-17)" for i in range(struck)]
        self.main.write_text("---\ntitle: L\n---\n## Knowledge\n" + "\n".join(rows) + "\n",
                             encoding="utf-8")
        return knowledge.size_hint(self.notes, self.main)

    def test_only_a_long_section_with_lines_worth_moving_is_mentioned(self):
        self.assertEqual(self.fill(30, 5), "")         # short enough
        self.assertEqual(self.fill(60, 0), "")         # nothing to do about it
        self.assertEqual(self.fill(60, 1), "")         # not worth a command
        hint = self.fill(60, 5)
        self.assertIn("know work/layercraft --archive", hint)
        self.assertNotIn("\n", hint)


class IndexTest(KnowCase):
    def hub(self, area="work"):
        return self.notes / area / f"{area}.md"

    def test_area_note_lists_its_notes(self):
        changed = knowledge.refresh_index(self.notes, "work")
        self.assertTrue(changed)
        body = self.body(self.hub())
        self.assertIn("[[work/layercraft|LayerCraft]]: 3D modelleri levhalara bölen araç.", body)
        self.assertIn("Home: [[home]]", body)                   # the rest stays
        self.assertFalse(knowledge.refresh_index(self.notes, "work"))   # nothing new
        self.assertEqual(mesh.check(self.notes).broken, [])

    def test_text_the_user_wrote_is_kept(self):
        text = self.hub().read_text(encoding="utf-8").replace("Home: [[home]]", "Benim notum.\n\nHome: [[home]]")
        self.hub().write_text(text, encoding="utf-8")
        knowledge.refresh_index(self.notes, "work")
        jot.jot(self.notes, "work", "Staj takibi", "Başvurular.", client="claude", now=LATER)
        knowledge.refresh_index(self.notes, "work")
        body = self.body(self.hub())
        self.assertIn("Benim notum.", body)
        self.assertEqual(body.count(knowledge.INDEX_BEGIN), 1)
        self.assertLess(body.index("Staj takibi"), body.index("LayerCraft"))  # newest first

    def test_jot_through_the_cli_refreshes_the_index(self):
        with redirect_stdout(io.StringIO()):
            cli.main(["jot", "--area", "work", "--title", "Ön yazı", "--tags", "kariyer",
                      "--client", "claude", "--body", "Şablon."], notes_dir=self.notes)
        self.assertIn("Ön yazı", self.body(self.hub()))

    def test_search_does_not_rank_the_area_note_by_its_index(self):
        knowledge.refresh_index(self.notes, "work")
        hits = recall.recall(self.notes, "levhalara")
        self.assertEqual([h.rel for h in hits], ["work/layercraft.md"])


if __name__ == "__main__":
    unittest.main()
