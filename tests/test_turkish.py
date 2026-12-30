import unittest

from lorelib import turkish


class LowerFoldTest(unittest.TestCase):
    def test_dotted_and_dotless_i(self):
        self.assertEqual(turkish.lower("İSTANBUL"), "istanbul")
        self.assertEqual(turkish.lower("ISPARTA"), "ısparta")

    def test_fold_removes_turkish_marks(self):
        self.assertEqual(turkish.fold("Şirket Görüşmesi ÇAĞRI"), "sirket gorusmesi cagri")

    def test_tokens(self):
        self.assertEqual(turkish.tokens("Staj: başvuru-2026!"), ["staj", "basvuru", "2026"])


class WordsTest(unittest.TestCase):
    def test_name_and_its_parts(self):
        self.assertEqual(turkish.words("ESP-32 kartı"), ["esp32", "esp", "32", "karti"])
        self.assertEqual(turkish.names("ESP-32 kartı"), [("esp32", "esp", "32"), ("karti",)])

    def test_version_stays_whole(self):
        self.assertEqual(turkish.words("v0.7.1 çıktı."), ["0.7.1", "cikti"])
        self.assertEqual(turkish.names("30.12.2026"), [("30.12.2026",)])
        self.assertIn("2026", turkish.words("30.12.2026"))

    def test_long_slug_is_not_one_word(self):
        self.assertEqual(turkish.words("a1-b2-c3-d4-e5-f6"), ["a1", "b2", "c3", "d4", "e5", "f6"])


class StemTest(unittest.TestCase):
    def test_plural_and_case(self):
        self.assertEqual(turkish.stem("şirketlerde"), "sirket")
        self.assertEqual(turkish.stem("başvurularım"), "basvuru")
        self.assertEqual(turkish.stem("notlarından"), "not")

    def test_short_words_untouched(self):
        self.assertEqual(turkish.stem("ev"), "ev")
        self.assertEqual(turkish.stem("masa"), "masa")


class MatchTest(unittest.TestCase):
    def test_suffix_tolerance(self):
        self.assertTrue(turkish.matches("mülakatı", "mulakat"))
        self.assertTrue(turkish.matches("başvuru", "basvurusu"))
        self.assertTrue(turkish.matches("şirketlerde", "sirketi"))

    def test_consonant_softening(self):
        self.assertTrue(turkish.matches("kitap", "kitabi"))
        self.assertTrue(turkish.matches("kitabı", "kitap"))

    def test_short_words_do_not_match_longer_ones(self):
        for a, b in (("kar", "karar"), ("ara", "araba"), ("not", "notion"), ("isim", "ismail")):
            self.assertFalse(turkish.matches(a, b), (a, b))
            self.assertFalse(turkish.matches(b, a), (b, a))

    def test_many_endings_at_once(self):
        self.assertTrue(turkish.matches("proje", "projelerimdeki"))
        self.assertTrue(turkish.matches("mülakat", "mülakatlarımızdan"))
        self.assertTrue(turkish.matches("projelerimdeki", "projesinde"))

    def test_vowel_loss(self):
        for a, b in (("ağız", "ağzı"), ("şehir", "şehrin"), ("fikir", "fikrimizden"),
                     ("burun", "burnu"), ("kayıt", "kaydı")):
            self.assertTrue(turkish.matches(a, b), (a, b))
            self.assertTrue(turkish.matches(b, a), (b, a))

    def test_softened_verb(self):
        self.assertTrue(turkish.matches("git", "gidiyorum"))

    def test_technical_names(self):
        for a, b in (("ESP32", "esp-32"), ("circuitplan", "circuit-plan"), ("0.7.1", "v0.7.1"),
                     ("nodejs", "Node.js"), ("Docker", "Docker'da")):
            self.assertEqual(turkish.match_kind(a, b), "exact", (a, b))
        self.assertFalse(turkish.matches("0.7.1", "0.7.2"))
        self.assertFalse(turkish.matches("C#", "C++"))

    def test_strength_orders_the_matches(self):
        equal, form, shared = (turkish.strength("devre", w) for w in ("devre", "devreler", "x"))
        self.assertEqual((equal, shared), (1.0, 0.0))
        self.assertTrue(0 < form < 1)
        self.assertLess(turkish.strength("circuit", "circuitplan"), form)
        self.assertGreater(turkish.strength("circuit", "circuitplan"), 0)

    def test_no_match(self):
        self.assertFalse(turkish.matches("staj", "proje"))

    def test_exact_flag(self):
        self.assertEqual(turkish.match_kind("staj", "staj"), "exact")
        self.assertEqual(turkish.match_kind("staj", "stajlar"), "stem")
        self.assertIsNone(turkish.match_kind("staj", "ders"))


if __name__ == "__main__":
    unittest.main()
