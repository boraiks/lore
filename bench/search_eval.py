"""How often lore finds the right note: invented Turkish notes and questions, known answers.

    python bench/search_eval.py [reworded] [questions] [sealed]     (default: reworded questions)

reworded   searches an agent would type for a question; this is how lore is used, tune on it
questions  the same questions as the user dictated them, with filler words and typos
sealed     other questions by other authors: look once, after the tuning is done

The right note is one that answers the question or is listed as useful for it. "answer shown"
means that the printed results already hold the answer. Data and licence: bench/search_eval/.
"""

from __future__ import annotations

import json
import re
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from lorelib import frontmatter, recall  # noqa: E402

SETS = ("reworded", "questions", "sealed")


def rows(name: str) -> list[dict]:
    text = (HERE / "search_eval" / f"{name}.jsonl").read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line]


def write_vault(folder: Path, notes: list[dict]) -> None:
    """Each note in a folder named after its id, because some file names occur twice."""
    for note in notes:
        path = folder / note["id"] / note["file"]
        path.parent.mkdir(parents=True)
        meta = {k: note[k] for k in ("title", "updated") if k in note}
        path.write_text(frontmatter.render(meta) + note["body"] + "\n", encoding="utf-8")


def cases(name: str) -> list[tuple[str, dict]]:
    """(query, question) pairs."""
    if name != "reworded":
        return [(q["prompt"], q) for q in rows({"sealed": "sealed_questions"}.get(name, name))]
    by_id = {q["id"]: q for q in rows("questions")}
    return [(query, by_id[r["id"]]) for r in rows("rewordings") for query in r["search"]]


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def measure(notes: recall.Notes, pairs: list[tuple[str, dict]]) -> str:
    places, shown, chars = [], 0, 0
    for query, question in pairs:
        right = {*question["gold"], *question.get("also", [])}
        hits = notes.find(query, recall.MAX_LIMIT)
        places.append(next((i for i, h in enumerate(hits, 1) if h.rel.split("/")[0] in right), 0))
        printed = _flat(" ".join(s for h in hits[:recall.DEFAULT_LIMIT] for s in h.snippets))
        shown += any(_flat(a) in printed for a in question.get("answer", []))
        chars += len(printed)
    n = len(places)
    return (f"n {n}  hit@1 {sum(p == 1 for p in places) / n:.3f}  "
            f"hit@5 {sum(0 < p <= 5 for p in places) / n:.3f}  "
            f"MRR {sum(1 / p for p in places if p) / n:.3f}  "
            f"answer shown {shown / n:.3f}  snippet characters {chars / n:.0f}")


def main(argv: list[str]) -> int:
    unknown = [a for a in argv if a not in SETS]
    if unknown:
        print(f"unknown set: {', '.join(unknown)}; choose from {', '.join(SETS)}")
        return 2
    chosen = argv or ["reworded", "questions"]
    for sealed in (False, True):
        names = [name for name in chosen if (name == "sealed") == sealed]
        if not names:
            continue
        with tempfile.TemporaryDirectory() as tmp:
            write_vault(Path(tmp), rows("notes") + (rows("sealed_notes") if sealed else []))
            notes = recall.Notes(Path(tmp))
        for name in names:
            print(f"{name:10} {measure(notes, cases(name))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
