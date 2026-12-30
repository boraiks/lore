"""Turkish-aware lowercasing, accent folding and light suffix matching for search."""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

_FOLD = str.maketrans({"ç": "c", "ğ": "g", "ı": "i", "ö": "o", "ş": "s", "ü": "u",
                       "â": "a", "î": "i", "û": "u", "’": "'"})

# Folded (ASCII) inflectional endings in the order they are taken off a word, last one first.
# At most one per slot, so "başvurularım" stops at "başvuru". Derivational endings are left
# alone because they change the meaning.
_SLOTS = tuple(tuple(slot.split()) for slot in (
    "ki dir dur tir tur",
    "iyor uyor iyorum uyorum iyorsun uyorsun iyoruz uyoruz iyorlar uyorlar mak mek",
    "da de ta te dan den tan ten nda nde ndan nden a e i u ya ye yi yu na ne ni nu "
    "in un nin nun yla yle la le",
    "i u si su im um m imiz umuz miz muz in un n iniz unuz niz nuz",
    "lar ler",
))
_VOWELS = "aeiou"

# Final consonant softening before a vowel: kitap -> kitabı, renk -> rengi, git -> gidiyor.
_HARD = {"b": "p", "d": "t", "g": "k"}

# Words that lose their last vowel before a vowel ending: ağız -> ağzı, şehir -> şehrin.
_VOWEL_LOSS = {w[:-2] + w[-1]: w for w in (
    "agiz akil alin asil azim beniz beyin boyun burun cisim devir emir fikir gogus gonul "
    "hacim hapis hukum ilim isim izin karin kesif kisim metin nehir nesil nesir "
    "ogul omur omuz ozur resim sabir sehir sekil seyir sukur tavir vakit zihin"
).split()}
_VOWEL_LOSS.update(kayb="kayip", kayd="kayit", nakd="nakit")  # and softened

STOPWORDS = frozenset(
    "ve veya ile bir bu su o da de mi icin gibi ama the a an and or of to in on for".split()
)

# How far a match can be trusted: the shorter the word that is left, the likelier it is
# another word (kara -> kar).
_TRUST = {2: 0.2, 3: 0.3, 4: 0.5}
_LONG_TRUST = 0.7
SHARED_START = 5    # letters two words must share from the start when no ending explains them
SHARED_TRUST = 0.3

_WORD = re.compile(r"[a-z](?:#|\+\+)(?![a-z0-9])"           # c#, c++
                   r"|(?:\bv)?\d+(?:\.\d+)+(?![a-z0-9])"      # 0.7.1, v0.7.1
                   r"|[a-z0-9]+(?:[-_.'][a-z0-9]+)*")       # esp-32, node.js, docker'da
_VERSION = re.compile(r"v?\d+(?:\.\d+)+")
_APOSTROPHE = re.compile(r"(?<=[a-z0-9]{2})'[a-z]{1,8}(?![a-z0-9])")  # Docker'da
_MAX_PARTS = 5      # a file name slug is a sentence, not a name


def lower(text: str) -> str:
    return text.replace("İ", "i").replace("I", "ı").lower()


def fold(text: str) -> str:
    text = lower(text).translate(_FOLD)
    if text.isascii():
        return text
    text = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in text if not unicodedata.combining(ch))


def tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", fold(text))


def _name(word: str) -> tuple[str, list[str]]:
    """("esp32", ["esp", "32"]) for "esp-32". The name is empty when there are so many parts
    that nobody writes them as one word."""
    if word[-1] in "#+":
        return word, []
    if _VERSION.fullmatch(word):
        word = word.lstrip("v")
        return word, [p for p in word.split(".") if len(p) > 1]
    parts = re.split(r"[-_.']", _APOSTROPHE.sub("", word))
    if len(parts) == 1:
        return parts[0], []
    return "".join(parts) if len(parts) <= _MAX_PARTS else "", parts


def names(text: str) -> list[tuple[str, ...]]:
    """The words of a query, each as (word, its parts...). A version number has no parts:
    0.7.1 must not find every 7."""
    out = []
    for word in _WORD.findall(fold(text)):
        name, parts = _name(word)
        if name:
            out.append((name,) if _VERSION.fullmatch(word) else (name, *parts))
        else:
            out.extend((p,) for p in parts)
    return out


def words(text: str) -> list[str]:
    """Every form a text can be found by: plain words, joined names and their parts."""
    out = []
    for word in _WORD.findall(fold(text)):
        if word.isalnum():
            out.append(word)
            continue
        name, parts = _name(word)
        out.extend([name, *parts] if name else parts)
    return out


def _restore(root: str, ending: str) -> str:
    """The dictionary form of what is left after a vowel ending was taken off."""
    if ending[0] not in _VOWELS:
        return root
    if root in _VOWEL_LOSS:
        return _VOWEL_LOSS[root]
    return root[:-1] + _HARD[root[-1]] if root[-1] in _HARD else root


@lru_cache(maxsize=None)
def forms(word: str) -> dict[str, float]:
    """The folded word and what is left of it without its endings, with a trust from 0 to 1."""
    found = {word: 1.0}
    if not word.isalpha():
        return found
    level = {word}
    for slot in _SLOTS:
        for current in list(level):
            if not current.endswith(slot):
                continue
            for ending in slot:
                root = current[:-len(ending)]
                if len(root) < 2 or not current.endswith(ending):
                    continue
                if ending[0] in _VOWELS and root[-1] in _VOWELS:
                    continue  # after a vowel the ending has a letter in between: araba-yı
                if ending in "mn" and root[-1] not in _VOWELS:
                    continue  # the short possessive only follows a vowel: araba-m
                for form in {root, _restore(root, ending)}:
                    trust = _TRUST.get(len(form), _LONG_TRUST)
                    if trust > found.get(form, 0):
                        found[form] = trust
                    level.add(form)
    return found


@lru_cache(maxsize=None)
def stem(word: str) -> str:
    """The shortest form that is still likely the same word."""
    word = fold(word)
    likely = [f for f, trust in forms(word).items() if trust >= 0.3 and len(word) - len(f) > 1]
    return min(likely, key=len, default=word)


def strength(word: str, token: str) -> float:
    """How surely two folded words are the same one: 1 equal, 0 unrelated."""
    if word == token:
        return 1.0
    if word[:2] != token[:2]:
        return 0.0
    mine, other = forms(word), forms(token)
    best = max((min(trust, other[f]) for f, trust in mine.items() if f in other), default=0.0)
    if best < SHARED_TRUST and word[:SHARED_START] == token[:SHARED_START]:
        short, long = sorted((word, token), key=len)
        root = stem(short)
        if len(root) >= SHARED_START and long.startswith(root):
            return SHARED_TRUST
    return best


def match_kind(term: str, token: str) -> str | None:
    """'exact' if the folded forms are equal, 'stem' if they look like forms of one word."""
    a, b = ((names(text) or [("",)])[0][0] for text in (term, token))
    if a == b:
        return "exact"
    return "stem" if strength(a, b) else None


def matches(term: str, token: str) -> bool:
    return match_kind(term, token) is not None
