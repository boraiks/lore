import contextlib
import io
import unittest

from lorelib import cli, recall
from tests.helpers import VaultCase

AWS = "AKIA" + "ABCDEFGHIJKLMNOP"


def note(title, body, tags="x", updated="2026-10-01T09:00"):
    return (
        f'---\ntitle: "{title}"\ncreated: 2026-10-01T09:00\nupdated: {updated}\n'
        f"tags:\n  - {tags}\nstatus: active\ntype: note\nmachine: M\nclient: manual\n---\n{body}\n"
    )


class RecallTest(VaultCase):
    def setUp(self):
        super().setUp()
        self.put("career/acme.md", note("Acme başvurusu", "Mülakatı 20 Ekim'de.", tags="staj"))
        self.put("courses/algo.md", note("Algoritmalar", "Graf dersleri ve ödevler."))
        self.put("ideas/app.md", note("Uygulama fikri", "Staj ilanlarını toplayan araç."))

    def test_suffix_tolerant_hit(self):
        hits = recall.recall(self.notes, "mülakatlar")
        self.assertEqual([h.rel for h in hits], ["career/acme.md"])

    def test_title_and_tag_rank_first(self):
        hits = recall.recall(self.notes, "staj")
        self.assertEqual(hits[0].rel, "career/acme.md")
        self.assertIn("ideas/app.md", [h.rel for h in hits])

    def test_limit(self):
        for i in range(recall.MAX_LIMIT + 5):
            self.put(f"research/r{i}.md", note(f"Not {i}", "ortak kelime"))
        self.assertEqual(len(recall.recall(self.notes, "ortak", limit=3)), 3)
        self.assertEqual(len(recall.recall(self.notes, "ortak", limit=999)), recall.MAX_LIMIT)

    def test_archived_note_ranks_after_a_current_one(self):
        self.put("ideas/app-archive.md", note("Kamera", "Kamera seçimi: eski kamera.",
                                              updated="2026-10-05T09:00")
                 .replace("status: active", "status: archived"))
        self.put("ideas/lens.md", note("Lens", "Kamera seçimi yeni."))
        self.assertEqual([h.rel for h in recall.recall(self.notes, "kamera seçimi")],
                         ["ideas/lens.md", "ideas/app-archive.md"])

    def test_no_hits(self):
        self.assertEqual(recall.recall(self.notes, "kuantum"), [])

    def test_output_starts_with_data_warning(self):
        out = recall.format_hits(recall.recall(self.notes, "staj"), "staj")
        self.assertTrue(out.startswith(recall.DATA_WARNING))
        self.assertIn("career/acme.md", out)

    def test_empty_output_still_warns(self):
        out = recall.format_hits([], "yok")
        self.assertTrue(out.startswith(recall.DATA_WARNING))

    def test_snippets_are_redacted(self):
        self.put("research/leak.md", note("Sızıntı", "anahtar " + AWS + " burada"))
        out = recall.format_hits(recall.recall(self.notes, "anahtar"), "anahtar")
        self.assertNotIn(AWS, out)
        self.assertIn("anahtar", out)

    def test_note_without_frontmatter(self):
        self.put("research/plain.md", "kuantum bilgisayar")
        hits = recall.recall(self.notes, "kuantum")
        self.assertEqual(hits[0].title, "plain")

    def test_long_note_does_not_win_by_size(self):
        filler = "\n".join(f"- sensör {i} ve ekran kartı üzerine bir satır" for i in range(400))
        self.put("ideas/big.md", note("Büyük proje", filler + "\n- tek bir pil satırı"))
        self.put("ideas/pil.md", note("Kamera", "Pil ekran kartının arkasında duruyor."))
        hits = recall.recall(self.notes, "pil ekran")
        self.assertEqual([h.rel for h in hits], ["ideas/pil.md", "ideas/big.md"])
        self.assertIn("pil", " ".join(hits[1].snippets))  # from the end of the long note

    def test_snippet_of_a_long_line_shows_the_match(self):
        self.put("ideas/line.md", note("Uzun", "- " + "dolgu kelime " * 60 + "kuantum"))
        snippet = recall.recall(self.notes, "kuantum")[0].snippets[0]
        self.assertIn("kuantum", snippet)
        self.assertLessEqual(len(snippet), recall.SNIPPET_CHARS + 2)

    def test_outdated_line_is_shown_last(self):
        self.put("ideas/old.md", note("Karar", "- ~~kuantum eski renk~~ (outdated)\n- kuantum yeni"))
        self.assertEqual(recall.recall(self.notes, "kuantum renk")[0].snippets[-1][:3], "- k")
        self.assertEqual(recall.recall(self.notes, "kuantum")[0].snippets[0], "- kuantum yeni")

    def test_only_long_notes_bring_the_hint(self):
        def out():
            return recall.format_hits(recall.recall(self.notes, "kuantum"), "kuantum")
        self.put("ideas/short.md", note("Kısa", "kuantum"))
        self.assertNotIn("--note", out())
        self.put("ideas/long.md", note("Uzun", "kuantum\n" + "dolgu satırı\n" * 1000))
        self.assertIn("recall --note", out())


class RecallNoteTest(VaultCase):
    def setUp(self):
        super().setUp()
        lines = [f"- satır {i} sıradan bir bilgi veriyor ve biraz uzun sürüyor" for i in range(600)]
        lines[431] = "- ESP-32 kartının pil ömrü 14 saat ölçüldü"
        lines[500] = "- anahtar " + AWS
        self.path = self.put("ideas/big.md", note("Büyük", "\n".join(lines)))
        self.put("ideas/other.md", note("Başka", "esp32 pil"))

    def run_cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(["recall", *args], notes_dir=self.notes)
        return code, out.getvalue()

    def test_best_part_first_with_real_line_numbers(self):
        code, out = self.run_cli("--note", "big", "esp32 pil")
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith(recall.DATA_WARNING))
        self.assertIn("14 saat", out)
        first, last = map(int, out.split("[lines ")[1].split("]")[0].split("-"))
        shown = self.path.read_text(encoding="utf-8").split("\n")[first - 1:last]
        self.assertTrue(any("14 saat" in line for line in shown))
        self.assertTrue(out.split("]\n")[1].startswith(shown[0]))

    def test_output_is_capped(self):
        out = recall.recall_note(self.notes, "ideas/big.md", "sıradan bilgi")
        self.assertGreater(len(out), recall.NOTE_CHARS // 2)
        self.assertLessEqual(len(out), recall.NOTE_CHARS)

    def test_secret_is_hidden(self):
        out = recall.recall_note(self.notes, str(self.path), "anahtar")
        self.assertIn("anahtar", out)
        self.assertNotIn(AWS, out)

    def test_secret_in_an_endless_line_is_hidden(self):
        self.put("ideas/line.md", note("Satır", "anahtar " + "x" * 880 + " parola: gizli-9876 son"))
        for query in ("anahtar", "parola gizli 9876", "son"):
            out = recall.recall_note(self.notes, "line", query)
            self.assertNotIn("9876 ", out.split(":\n", 1)[1])

    def test_no_match_still_warns(self):
        out = recall.recall_note(self.notes, "big", "kuantum")
        self.assertTrue(out.startswith(recall.DATA_WARNING))
        self.assertIn("No results", out)

    def test_only_notes_of_the_vault(self):
        outside = self.notes.parent / "outside.md"
        outside.write_text("kuantum", encoding="utf-8")
        for target in (str(outside), "../outside.md", "missing"):
            code, out = self.run_cli("--note", target, "kuantum")
            self.assertEqual(code, 5, target)
            self.assertIn("note not found", out)


if __name__ == "__main__":
    unittest.main()
