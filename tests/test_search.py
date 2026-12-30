import unittest

from lorelib import search


def ranked(query, *docs):
    index = search.Index([search.doc(*d) for d in docs])
    return index.search(index.terms(query))


class SplitTest(unittest.TestCase):
    def test_every_line_is_in_a_passage(self):
        lines = [f"satır {i} " + "x" * (i % 90) for i in range(200)]
        passages = search.split("\n".join(lines))
        self.assertEqual("\n".join(p.text for p in passages).split("\n"), lines)
        for p in passages:
            self.assertLessEqual(len(p.text), search.PASSAGE_CHARS)
            self.assertEqual(p.text, "\n".join(lines[p.first:p.last + 1]))

    def test_long_line_is_cut_at_spaces(self):
        line = "kelime " * 500
        passages = search.split(line)
        self.assertGreater(len(passages), 2)
        self.assertEqual("".join(p.text for p in passages), line)
        self.assertEqual({(p.first, p.last) for p in passages}, {(0, 0)})

    def test_heading_starts_a_passage(self):
        passages = search.split("dolgu " * 80 + "\n## Pil\n14 saat")
        self.assertEqual([p.first for p in passages], [0, 1])

    def test_empty_body(self):
        self.assertEqual(search.split("\n\n"), [])


class SearchTest(unittest.TestCase):
    def test_title_only_match_has_no_passage(self):
        found = ranked("kamera", ("Kamera", [], "boş"), ("Diğer", [], "boş"))
        self.assertEqual([(f.doc, f.passage) for f in found], [(0, None)])

    def test_words_of_one_passage_beat_scattered_words(self):
        filler = "\n".join("dolgu satırı burada duruyor" for _ in range(80))
        found = ranked("pil ömrü", ("A", [], f"pil\n{filler}\nömrü"),
                       ("B", [], f"{filler}\npil ömrü\n{filler}"))
        self.assertEqual(found[0].doc, 1)
        self.assertIn("pil ömrü", found[0].passage.text)

    def test_rare_word_weighs_more(self):
        docs = [("N", [], "proje notu")] * 8 + [("N", [], "lehim notu")]
        self.assertEqual(ranked("proje lehim", *docs)[0].doc, 8)

    def test_name_written_in_two_ways(self):
        docs = (("A", [], "ESP32 kartı"), ("B", [], "esp-32 kartı"), ("C", [], "esp 32 kartı"),
                ("D", [], "32 kart"))
        for query in ("esp32", "ESP-32", "esp 32"):
            self.assertEqual({f.doc for f in ranked(query, *docs)[:2]}, {0, 1}, query)
        self.assertEqual(ranked("esp-32", *docs)[2].doc, 2)

    def test_one_common_part_does_not_make_the_name(self):
        found = ranked("next.js", ("A", [], "a.js b.js c.js d.js e.js f.js g.js h.js"),
                       ("B", [], "Next.js ile yazılan bir site " + "ve başka sözler " * 9))
        self.assertEqual(found[0].doc, 1)

    def test_nothing_to_search(self):
        self.assertEqual(ranked("kamera"), [])
        self.assertEqual(ranked("?", ("A", [], "x")), [])


if __name__ == "__main__":
    unittest.main()
