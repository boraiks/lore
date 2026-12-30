"""Ranks notes by their best passage (BM25), so a long note wins by what it says, not by size."""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from . import turkish

PASSAGE_CHARS = 900

# Measured with bench/search_eval.py; every value has a wide flat top around it.
SATURATION, PASSAGE_LENGTH, NOTE_LENGTH = 1.2, 0.5, 0.75  # BM25: k1, b in a passage, b in a note
TITLE, TAGS = 2.0, 1.0      # a title word counts like this many words of the text
WHOLE_NOTE = 0.3            # share of the whole note's own score, for words spread over a note
COVERAGE = 0.5              # exponent: a note that lacks query words loses this much
ALL_PARTS, SOME_PARTS = 0.7, 0.3  # "circuit plan" for "circuit-plan", and only "circuit"
JOINED = 0.9                # "esp32" for "esp 32"


@dataclass
class Passage:
    first: int  # lines of the body, counted from 0; last is included
    last: int
    text: str
    counts: Counter = field(default_factory=Counter)


@dataclass
class Doc:
    title: Counter
    tags: Counter
    passages: list[Passage]


@dataclass
class Found:
    doc: int
    score: float
    terms: int               # how many words of the query the note has
    passage: Passage | None  # the best one; None when only the title or a tag matched


@dataclass
class Term:
    word: str
    parts: tuple[str, ...] = ()
    joined: list[str] = field(default_factory=list)  # written as one word with its neighbour
    rarity: float = 0.0  # set by the search


def _pieces(line: str) -> list[str]:
    """A line much longer than a passage is cut at spaces."""
    out = []
    while len(line) > PASSAGE_CHARS * 1.5:
        cut = line.rfind(" ", PASSAGE_CHARS // 2, PASSAGE_CHARS)
        cut = cut if cut > 0 else PASSAGE_CHARS
        out.append(line[:cut])
        line = line[cut:]
    return out + [line]


def split(body: str) -> list[Passage]:
    """Passages of about PASSAGE_CHARS that end at line ends. A heading starts a new one,
    unless the passage before it is still short."""
    out: list[Passage] = []
    size = 0  # of the passage being filled; 0 when the next line starts a new one
    for no, line in enumerate(body.split("\n")):
        for piece in _pieces(line):
            if (size + len(piece) > PASSAGE_CHARS
                    or piece.startswith("#") and size > PASSAGE_CHARS // 3):
                size = 0
            if size:
                out[-1].text += "\n" + piece
                out[-1].last = no
            elif piece.strip():
                out.append(Passage(no, no, piece))
            else:
                continue
            size += len(piece) + 1
    for passage in out:
        passage.counts = Counter(turkish.words(passage.text))
    return out


def doc(title: str, tags: list[str], body: str) -> Doc:
    return Doc(Counter(turkish.words(title)), Counter(turkish.words(" ".join(tags))), split(body))


def _saturate(count: float) -> float:
    return count * (SATURATION + 1) / (count + SATURATION)


class Index:
    """The words of all notes, built in memory for each command: there is no index file."""

    def __init__(self, docs: list[Doc]):
        self.docs = docs
        self.passages = [(i, p) for i, d in enumerate(docs) for p in d.passages]
        self.sizes = [sum(p.counts.values()) for _, p in self.passages]
        self.doc_sizes = [sum(sum(p.counts.values()) for p in d.passages) for d in docs]
        self.fields: dict[str, dict[str, list]] = {
            "title": self._postings(d.title for d in docs),
            "tags": self._postings(d.tags for d in docs),
            "text": self._postings(p.counts for _, p in self.passages)}
        self.starts = defaultdict(set)  # first two letters -> words, to compare fewer words
        for postings in self.fields.values():
            for word in postings:
                self.starts[word[:2]].add(word)
        self._alike: dict[str, dict[str, float]] = {}

    @staticmethod
    def _postings(counters) -> dict[str, list]:
        out = defaultdict(list)
        for where, counts in enumerate(counters):
            for word, n in counts.items():
                out[word].append((where, n))
        return out

    def alike(self, word: str) -> dict[str, float]:
        """The words in the notes that are forms of this one, with how sure that is."""
        if word not in self._alike:
            pairs = ((w, turkish.strength(word, w)) for w in self.starts.get(word[:2], ()))
            self._alike[word] = {w: s for w, s in pairs if s}
        return self._alike[word]

    def _count(self, name: str, alike: dict[str, float]) -> dict[int, float]:
        out: dict[int, float] = defaultdict(float)
        for word, sure in alike.items():
            for where, n in self.fields[name].get(word, ()):
                out[where] = out[where] + sure * n if name == "text" else max(out[where], sure)
        return out

    def _where(self, name: str, term: Term) -> dict[int, float]:
        """Weighted count of a term by passage (text) or by note (title, tags)."""
        out = self._count(name, {**self.alike(term.word), **{w: JOINED for w in term.joined}})
        parts = [self._count(name, self.alike(p)) for p in term.parts]
        for where in set().union(*parts):
            have = [p[where] for p in parts if where in p]
            if len(have) == len(parts):
                worth = ALL_PARTS * min(have)
            else:  # once is enough: a text full of "js" says nothing about next.js
                worth = SOME_PARTS * len(have) / len(parts) * min(1.0, *have)
            out[where] = max(out[where], worth)
        return out

    def terms(self, query: str) -> list[Term]:
        names = [name for name in turkish.names(query) if len(name[0]) >= 2]
        kept = [name for name in names if name[0] not in turkish.STOPWORDS] or names
        found = [Term(name[0], name[1:]) for name in dict.fromkeys(kept)]
        for a, b in zip(found, found[1:]):
            one = a.word + b.word
            if not a.parts and not b.parts and one in self.starts.get(one[:2], ()):
                a.joined.append(one)
                b.joined.append(one)
        return found

    def search(self, terms: list[Term]) -> list[Found]:
        """Every note that has one of the terms, best first."""
        passage_avg = sum(self.sizes) / max(1, len(self.sizes)) or 1
        note_avg = sum(self.doc_sizes) / max(1, len(self.docs)) or 1
        by_passage: dict[int, dict[int, float]] = defaultdict(lambda: defaultdict(float))
        whole, covered = defaultdict(float), defaultdict(float)
        matched: Counter = Counter()
        best_possible = 0.0
        heads = []  # per term: (rarity, title and tag count by note)
        for term in terms:
            head, sure, total = defaultdict(float), defaultdict(float), defaultdict(float)
            for name, weight in (("title", TITLE), ("tags", TAGS)):
                for i, s in self._where(name, term).items():
                    head[i] += weight * s
                    sure[i] = max(sure[i], s)
            text = self._where("text", term)
            for where, count in text.items():
                i = self.passages[where][0]
                total[i] += count
                sure[i] = max(sure[i], min(1.0, count))
            # A note that only has a doubtful form counts as part of a note.
            having = sum(sure.values())
            rarity = term.rarity = math.log(1 + (len(self.docs) - having + 0.5) / (having + 0.5))
            best_possible += rarity
            for i, s in sure.items():
                matched[i] += 1
                covered[i] += rarity * s
                size = 1 - NOTE_LENGTH + NOTE_LENGTH * self.doc_sizes[i] / note_avg
                whole[i] += rarity * _saturate(head[i] + total[i] / size)
            for where, count in text.items():
                size = 1 - PASSAGE_LENGTH + PASSAGE_LENGTH * self.sizes[where] / passage_avg
                i = self.passages[where][0]
                # The title belongs to every passage; its own share is added below.
                by_passage[i][where] += rarity * (_saturate(head[i] + count / size)
                                                  - _saturate(head[i]))
            heads.append((rarity, head))
        out = []
        for i in matched:
            top = max(by_passage[i], key=lambda w: (by_passage[i][w], -w), default=None)
            score = sum(rarity * _saturate(head[i]) for rarity, head in heads)
            score += by_passage[i][top] if top is not None else 0
            score = (score + WHOLE_NOTE * whole[i]) * (covered[i] / best_possible) ** COVERAGE
            out.append(Found(i, score, matched[i],
                             None if top is None else self.passages[top][1]))
        return sorted(out, key=lambda f: -f.score)
