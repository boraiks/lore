"""What we know, kept where it belongs.

Knowledge: a project or topic's main note carries a `## Knowledge` section that grows one
line at a time, each line ending with a link to the session note it came from. Lines are
only added or struck through as outdated, never deleted; `archive` moves the struck ones to
a sibling note when the section gets long. Every change is journaled, so `lore.py undo`
reverts it with the rest of the latest run.

`seal` and `know` share one path: `parse` reads the lines, `plan` checks them against the
note without writing, `write` applies what was planned.

Index: every area note holds a lore-managed list of the notes in its folder, newest first,
so an area never looks empty in Obsidian and its node links to everything in it. Only the
block between the markers is rewritten; recall ignores it."""

from __future__ import annotations

import os
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import command, frontmatter, guard, mesh, organize, vault
from .turkish import fold

HEADING = "## Knowledge"
FACT_CHARS = 1200          # one knowledge line
FACTS_MAX = 20             # changes in one call; the rules ask for about five
BIG_SECTION = 40_000       # characters of a Knowledge section worth a remark
ARCHIVE_WORTH = 2_000      # outdated characters below this do not pay for another command
INDEX_BEGIN = "<!-- lore:index -->"
INDEX_END = "<!-- /lore:index -->"
INDEX_HEADING = "## Notes"
INDEX_MAX = 50
DESC_CHARS = 110

_INDEX_BLOCK = re.compile(re.escape(INDEX_BEGIN) + r".*?" + re.escape(INDEX_END), re.S)
_SOURCE = re.compile(r"\s*\(\[\[([^\]]*)\]\]\)\s*$")
_LINK = re.compile(r"\[\[([^\]|]*)(?:\|([^\]]*))?\]\]")
_BULLET = re.compile(r"^\s*[-*•]\s+")
_OUTDATED = re.compile(r"outdated\s*:\s*(.*)$", re.I)
_DATE_NOTE = re.compile(r"\s*\(outdated \d{4}-\d{2}-\d{2}\)\s*$")
# A bullet struck through as a whole: by `outdate`, or by hand without the date.
_STRUCK = re.compile(r"^[-*•]\s+~~(?:.+~~ \(outdated \d{4}-\d{2}-\d{2}\)|(?:(?!~~).)+~~)"
                     r"\s*(?:\(\[\[[^\]]*\]\]\)\s*)?$")


def strip_index(body: str) -> str:
    return _INDEX_BLOCK.sub("", body)


# --- finding notes -------------------------------------------------------------------------

def _resolve(vault_dir: Path, target: str, what: str) -> Path:
    path = Path(target)
    if path.is_absolute():
        hit = path if path.is_file() else None
    else:
        hit = mesh.LinkIndex(vault_dir).resolve(str(target).replace("\\", "/").removesuffix(".md"))
    if hit is None:
        raise ValueError(f"{what} not found: {target} (find the note with recall first)")
    return hit


def _is_archive(path: Path) -> bool:
    """An archive note made by `archive`, not just a note whose name ends like one."""
    return (path.stem.endswith(ARCHIVE_SUFFIX)
            and frontmatter.parse(vault.read(path))[0].get("status") == "archived")


def knowledge_target(vault_dir: Path, target: str) -> Path:
    path = _resolve(vault_dir, target, "note")
    parts = path.relative_to(vault_dir).parts
    if path.suffix.lower() != ".md":
        raise ValueError(f"not a note: {target}")
    if parts[0] == "sessions":
        raise ValueError("knowledge goes into a project or topic note, not a session note")
    if len(parts) == 1 and path.stem in (vault.HOME, vault.ME):
        raise ValueError("knowledge does not go into home.md or me.md")
    if _is_archive(path):
        raise ValueError("this is an archive of outdated lines; use the note it belongs to")
    return path


def default_target(vault_dir: Path, links) -> Path:
    """The first link that can hold knowledge. An area note only if no other note fits:
    it is linked for the graph more often than it is what the session was about."""
    area_note = None
    for link in links:
        try:
            path = knowledge_target(vault_dir, link)
        except ValueError:
            continue
        if not organize._is_hub(path, vault_dir):
            return path
        area_note = area_note or path
    if area_note is None:
        raise ValueError(f"no --link can hold knowledge; name the note: {HEADING} <main note>")
    return area_note


# --- reading a note's section ----------------------------------------------------------------

def _plain(line: str) -> str:
    """One line without its bullet; a leading minus sign (-5 V) stays."""
    return " ".join(_BULLET.sub("", str(line)).split())


def _norm(line: str) -> str:
    return fold(_plain(_SOURCE.sub("", line)).replace("~~", ""))


def _was(line: str) -> str:
    """What a struck line said before it was struck, normalized."""
    return _norm(_DATE_NOTE.sub("", _SOURCE.sub("", line)))


def _source_of(line: str) -> str:
    m = _SOURCE.search(line)
    return m.group(1) if m else ""


def _in_code(lines: list[str]) -> list[bool]:
    """Which lines belong to a fenced code block; none if a fence is never closed."""
    out, fenced = [], False
    for line in lines:
        fence = bool(mesh._FENCE.match(line))
        out.append(fenced or fence)
        fenced = fenced != fence
    return [False] * len(lines) if fenced else out


_AFTER = ("Related: [[", "Home: [[", "<!-- lore:")   # what stands below a note's own text


def _section(lines: list[str]) -> tuple[int | None, int]:
    """(index of the heading or None, index where the section ends). A heading inside a
    code block is an example, not the section."""
    code = _in_code(lines)
    start = None
    for i, line in enumerate(lines):
        s = line.strip()
        if code[i]:
            continue
        if start is None:
            start = i if s == HEADING else None
        elif s.startswith(("## ", *_AFTER)):
            return start, i
    return start, len(lines)


def _foot(lines: list[str]) -> int:
    """Where a new block goes: under the note's text, above its links and index."""
    code = _in_code(lines)
    at = next((i for i, l in enumerate(lines) if not code[i] and l.strip().startswith(_AFTER)),
              len(lines))
    while at > 0 and not lines[at - 1].strip():
        at -= 1
    return at


def _put_block(lines: list[str], block: list[str]) -> tuple[int, list[str]]:
    """Insert a block with blank lines around it; returns (index, the lines inserted)."""
    at = _foot(lines)
    block = ["", *block] + ([""] if at < len(lines) and lines[at].strip() else [])
    lines[at:at] = block
    return at, block


def _insert(lines: list[str], line: str) -> None:
    start, end = _section(lines)
    if start is None:
        _put_block(lines, [HEADING, line])
        return
    while end - 1 > start and not lines[end - 1].strip():
        end -= 1
    lines.insert(end, line)


# --- adding and striking lines -----------------------------------------------------------------

@dataclass
class Change:
    """What one call does to one note, worked out before anything is written."""
    path: Path
    text: str                                         # the note as it will be
    records: list[dict] = field(default_factory=list)  # for the journal, in order
    added: int = 0
    struck: list[str] = field(default_factory=list)
    same: int = 0                                     # already there, or struck before


def parse(rows) -> tuple[list[str], list[str]]:
    """(facts, fragments of outdated lines) from lines like `- <fact>` and
    `- outdated: <part of a line>`."""
    facts, outdated = [], []
    for row in rows:
        if re.match(r"\s*#{1,6}\s", row):
            raise ValueError("a knowledge line cannot be a heading; start each fact with '- '")
        text = guard.mask_home(_plain(row))
        m = _OUTDATED.match(text)
        if m:
            outdated.append(re.sub(r'^(["\'`])(.*)\1$', r"\2", m.group(1).strip()))
        elif text:
            facts.append(text)
    return facts, outdated


def _check(facts, outdated) -> None:
    if not facts and not outdated:
        raise ValueError("the line is empty")
    if len(facts) + len(outdated) > FACTS_MAX:
        raise ValueError(f"at most {FACTS_MAX} knowledge lines in one call "
                         f"({len(facts) + len(outdated)} given)")
    long = [i for i, fact in enumerate(facts, 1) if len(fact) > FACT_CHARS]
    if long:
        raise ValueError(f"knowledge line longer than {FACT_CHARS} characters: "
                         f"{', '.join(map(str, long))}")
    findings = guard.scan("\n".join([*facts, *outdated]), field="knowledge")
    if findings:
        raise guard.SecretRejected(findings)
    if not all(_norm(f) for f in outdated):
        raise ValueError("outdated needs a part of the line it strikes")


def _struck_by(vault_dir: Path, rel: str, link: str) -> set[str]:
    """Fragments this session already struck in the note (and nobody undid), from the journal."""
    entries = organize._entries(vault_dir)
    undone = {e.get("undo") for e in entries if "undo" in e}
    return {_norm(e["fragment"]) for e in entries
            if e.get("kind") == "know" and e.get("path") == rel and e.get("source") == link
            and "fragment" in e and e.get("run") not in undone}


def plan(vault_dir: Path, path: Path, facts, outdated, link: str, now: datetime,
         again: bool = False) -> Change:
    """Check facts and fragments against the note and work out its new text; writes nothing.

    `again`: the session was sealed before, and may repeat the same lines. Then a fact it
    added and later struck is not added back, and a fragment it already struck is done: it
    must not hit a line another session wrote meanwhile."""
    _check(facts, outdated)
    text = vault.read(path)
    meta, body = frontmatter.parse(text)
    lines = body.split("\n")
    rel = vault.rel(path, vault_dir)
    start, end = _section(lines)
    rows = range(start + 1, end) if start is not None else range(0)
    change = Change(path, text)
    old = [lines[i] for i in rows if _STRUCK.match(lines[i])]
    if again:
        archived = _archive_note(vault_dir, path, body)
        if archived.is_file():
            old += [l for l in vault.read(archived).split("\n") if _STRUCK.match(l)]
    mine = _struck_by(vault_dir, rel, link) if again and outdated else set()
    ours = {_norm(fact) for fact in facts}     # never strike what this very call states

    strikes: dict[int, str] = {}
    for fragment in outdated:
        key = _norm(fragment)
        hits = [i for i in rows if key in _norm(lines[i]) and "~~" not in lines[i]
                and _norm(lines[i]) not in ours]
        if key in mine:
            hits = [i for i in hits if _source_of(lines[i]) == link]
            done = len(hits) != 1
        else:
            done = again and not hits and any(key in _norm(line) for line in old)
        if done or (len(hits) == 1 and hits[0] in strikes):
            change.same += 1
        elif len(hits) == 1:
            strikes[hits[0]] = fragment
        else:
            shown = "".join(f"\n  {guard.clip(lines[i].strip(), 100)}" for i in hits[:3])
            raise ValueError(f"{len(hits)} knowledge lines in {rel} match \"{fragment}\"; "
                             f"give a part that fits exactly one{shown}")

    known = {_norm(lines[i]) for i in rows}
    if again:
        known |= {_was(line) for line in old if _source_of(line) == link}
    for i, fragment in strikes.items():
        before, lines[i] = lines[i], _strike(lines[i], now)
        change.struck.append(lines[i])
        change.records.append({"kind": "know", "path": rel, "before": before,
                               "after": lines[i], "fragment": fragment, "source": link})
    for fact in facts:
        if _norm(fact) in known:
            change.same += 1
            continue
        known.add(_norm(fact))
        line = f"- {fact} ([[{link}]])"
        _insert(lines, line)
        change.added += 1
        change.records.append({"kind": "know", "path": rel, "added": line})
    if change.records:
        change.text = organize._edit(text, updated=vault.stamp(now) if "updated" in meta else None,
                                     body_fn=lambda _: "\n".join(lines))
    return change


def _strike(line: str, now: datetime) -> str:
    indent = line[:len(line) - len(line.lstrip())]
    source = _SOURCE.search(line)
    content = _BULLET.sub("", _SOURCE.sub("", line)).strip()
    return (f"{indent}- ~~{content}~~ (outdated {now:%Y-%m-%d})"
            + (f" {source.group(0).strip()}" if source else ""))


def write(vault_dir: Path, changes, now: datetime) -> None:
    """Apply planned changes as one run, so a single `undo` takes all of them back."""
    run = organize._current_run(vault_dir, now)
    for change in changes:
        if change.records:
            organize._write(change.path, change.text)
            organize._journal(vault_dir, now, *change.records, run=run)


def know(vault_dir: Path, target: str, facts=(), outdated=(), source: str | None = None,
         now: datetime | None = None) -> Change:
    """Add and strike several lines of one note in one step; all of it or nothing."""
    now = now or datetime.now()
    if facts and not source:
        raise ValueError("give --source <note>, usually the session note")
    path = knowledge_target(vault_dir, target)
    link = vault.rel(_resolve(vault_dir, source, "source note"), vault_dir)[:-3] if source else ""
    change = plan(vault_dir, path, facts, outdated, link, now)
    write(vault_dir, [change], now)
    return change


def add(vault_dir: Path, target: str, fact: str, source: str,
        now: datetime | None = None) -> bool:
    """Add one sourced line to the note's Knowledge section. False if it is already there."""
    text = _plain(fact)
    return bool(know(vault_dir, target, [text] if text else [], source=source, now=now).added)


def outdate(vault_dir: Path, target: str, fragment: str, now: datetime | None = None) -> str:
    """Strike through the one Knowledge line containing `fragment`; it stays readable."""
    return know(vault_dir, target, outdated=[fragment], now=now).struck[0]


def revert(vault_dir: Path, rec: dict, now: datetime) -> bool:
    """Undo one journaled knowledge change; False if the note changed since."""
    path = vault_dir / rec["path"]
    if not path.is_file():
        return False
    text = vault.read(path)
    meta, body = frontmatter.parse(text)
    lines = body.split("\n")
    line = rec["added"] if "added" in rec else rec["after"]
    if line not in lines:
        return False
    if "added" in rec:
        # The last one: an identical line further up is the user's own.
        del lines[len(lines) - 1 - lines[::-1].index(line)]
        start, end = _section(lines)
        if start is not None and not any(l.strip() for l in lines[start + 1:end]):
            del lines[start:end]          # the section was only that line: take it out too
            while start < len(lines) and start > 0 and not lines[start].strip() \
                    and not lines[start - 1].strip():
                del lines[start]
    else:
        lines[lines.index(line)] = rec["before"]
    organize._write(path, organize._edit(
        text, updated=vault.stamp(now) if "updated" in meta else None,
        body_fn=lambda _: "\n".join(lines)))
    return True


# --- archive of outdated lines -----------------------------------------------------------------
# Struck lines pile up in a busy project's note, and every reader pays for them. They move,
# word for word, to <note>-archive.md beside it. The note's `updated` field stays: nothing
# new was learned.

ARCHIVE_SUFFIX = "-archive"


@dataclass
class Archived:
    path: Path              # the archive note
    lines: int              # lines that move
    before: int             # characters of the note, before and after
    after: int


def _movable(lines: list[str]) -> list[int]:
    """Struck lines of the section. One with indented text under it stays with that text."""
    start, end = _section(lines)
    if start is None:
        return []
    code = _in_code(lines)
    return [i for i in range(start + 1, end) if not code[i] and _STRUCK.match(lines[i])
            and not (i + 1 < end and lines[i + 1].strip() and lines[i + 1][0] in " \t")]


def _archive_note(vault_dir: Path, path: Path, body: str) -> Path:
    """The archive the note links to (it stays put when the note is moved), else a sibling."""
    name = path.stem + ARCHIVE_SUFFIX
    named = [t for _, t in mesh.extract_links(body) if t.rsplit("/", 1)[-1].lower() == name.lower()]
    hit = mesh.LinkIndex(vault_dir).resolve(named[0]) if named else None
    return hit or path.with_name(name + ".md")


def _archive_intro(rel: str) -> str:
    return (f"Outdated knowledge lines moved out of [[{rel}]], oldest first. "
            "What holds now is there.")


def _new_archive(vault_dir: Path, path: Path, meta: dict, moved: list[str], now, machine) -> str:
    ts = vault.stamp(now)
    head = {"title": f"{meta.get('title') or path.stem} archive", "created": ts, "updated": ts,
            "tags": ["archive"], "status": "archived", "type": "note",
            "machine": machine or vault.machine_name(), "client": "manual"}
    return (frontmatter.render(head) + "\n" + _archive_intro(vault.rel(path, vault_dir)[:-3])
            + "\n\n" + "\n".join(moved) + "\n")


def _missing(moved: list[str], there: list[str]) -> list[str]:
    """Lines of `moved` not in `there` yet, counting repeats: a run that stopped halfway can
    be repeated without doubling anything."""
    have = Counter(there)
    out = []
    for line in moved:
        if have[line]:
            have[line] -= 1
        else:
            out.append(line)
    return out


def _add_link(lines: list[str], target: str) -> dict:
    """Link the archive in the note's Related line; returns the lines replaced, for undo."""
    code = _in_code(lines)
    at = next((i for i, l in enumerate(lines)
               if not code[i] and l.strip().startswith("Related: [[")), None)
    if at is None:
        _, new = _put_block(lines, [f"Related: [[{target}]]"])
        return {"old": [], "new": new}
    old = lines[at]
    lines[at] = f"{old.rstrip()} [[{target}]]"
    return {"old": [old], "new": [lines[at]]}


def _refresh_area(vault_dir: Path, path: Path) -> None:
    parts = path.relative_to(vault_dir).parts
    if len(parts) > 1:
        refresh_index(vault_dir, parts[0])


def archive(vault_dir: Path, target: str, apply: bool = False, now: datetime | None = None,
            machine: str | None = None) -> Archived:
    """Move the note's struck lines to its archive note; a dry run unless `apply`. The archive
    is written first, so a crash in between leaves lines twice, never nowhere."""
    now = now or datetime.now()
    path = knowledge_target(vault_dir, target)
    text = vault.read(path)
    meta, body = frontmatter.parse(text)
    lines = body.split("\n")
    dest = _archive_note(vault_dir, path, body)
    picked = _movable(lines)
    if not picked:
        return Archived(dest, 0, len(text), len(text))
    start, _ = _section(lines)
    moved = [lines[i] for i in picked]
    record = {"kind": "archive", "path": vault.rel(path, vault_dir),
              "archive": vault.rel(dest, vault_dir), "created": not dest.exists(),
              "lines": [[i - start, lines[i]] for i in picked]}
    if record["created"]:
        record["appended"] = moved
        dest_text = _new_archive(vault_dir, path, meta, moved, now, machine)
    else:
        if not _is_archive(dest):
            raise ValueError(f"{record['archive']} exists and is not an archive made by lore; "
                             "nothing was moved")
        dest_text = vault.read(dest)
        record["appended"] = _missing(moved, dest_text.split("\n"))
        if record["appended"]:
            dest_text = organize._edit(
                dest_text, updated=vault.stamp(now),
                body_fn=lambda b: "\n".join([b.rstrip("\n"), *record["appended"]]) + "\n")
    drop = set(picked)
    lines = [l for i, l in enumerate(lines) if i not in drop]
    name = record["archive"][:-3]
    if dest.stem.lower() not in {t.rsplit("/", 1)[-1].lower() for _, t in mesh.extract_links(body)}:
        record["link"] = _add_link(lines, name)
    new = organize._edit(text, body_fn=lambda _: "\n".join(lines))
    if apply:
        if record["created"]:
            vault.write_new(dest, dest_text)
        elif record["appended"]:
            organize._write(dest, dest_text)
        organize._write(path, new)
        organize._journal(vault_dir, now, record)
        _refresh_area(vault_dir, dest)
    return Archived(dest, len(picked), len(text), len(new))


def _to_trash(vault_dir: Path, path: Path) -> None:
    """Obsidian's own bin: a note is never deleted, not even one lore made."""
    dest, n = vault_dir / ".trash" / path.name, 1
    while dest.exists():
        n += 1
        dest = dest.with_name(f"{path.stem} {n}.md")
    dest.parent.mkdir(parents=True, exist_ok=True)
    os.replace(path, dest)


def _put_back(lines: list[str], rec: dict) -> None:
    """Take the archive link out and return each moved line to its old place in the section."""
    link = rec.get("link")
    if link:
        n = len(link["new"])
        at = next((i for i in range(len(lines)) if lines[i:i + n] == link["new"]), None)
        if at is not None:
            lines[at:at + n] = link["old"]
        else:                              # the line was edited since: take out only the link
            token = f" [[{rec['archive'][:-3]}]]"
            for i, line in enumerate(lines):
                lines[i] = line.replace(token, "")
    start, end = _section(lines)
    if start is None:
        start, _ = _put_block(lines, [HEADING])
        start += 1
        end = start + 1
    back = Counter(_missing([l for _, l in rec["lines"]], lines[start + 1:end]))
    for offset, line in rec["lines"]:
        if not back[line]:
            continue
        back[line] -= 1
        at = start + offset
        if at > end:                       # the section got shorter since: below its last line
            at = end
            while at - 1 > start and not lines[at - 1].strip():
                at -= 1
        lines.insert(at, line)
        end += 1


def revert_archive(vault_dir: Path, rec: dict, now: datetime) -> bool:
    """Undo one `archive`; False if the note is gone. The note is written first, so here too
    a crash in between leaves lines twice."""
    path, dest = vault_dir / rec["path"], vault_dir / rec["archive"]
    if not path.is_file():
        return False
    left = None                            # the archive's lines without the ones moved back
    if dest.is_file():
        dest_text = vault.read(dest)
        left = frontmatter.parse(dest_text)[1].split("\n")
        for line in reversed(rec["appended"]):
            if line in left:
                del left[len(left) - 1 - left[::-1].index(line)]
    empty = bool(left is not None and rec["created"]
                 and "\n".join(left).strip() == _archive_intro(rec["path"][:-3]))
    if left is not None and rec["created"] and not empty:
        rec = {**rec, "link": None}        # someone wrote in the archive: it stays, and linked
    text = vault.read(path)
    lines = frontmatter.parse(text)[1].split("\n")
    _put_back(lines, rec)
    organize._write(path, organize._edit(text, body_fn=lambda _: "\n".join(lines)))
    if empty:
        _to_trash(vault_dir, dest)
    elif left is not None:
        organize._write(dest, organize._edit(dest_text, updated=vault.stamp(now),
                                             body_fn=lambda _: "\n".join(left)))
    _refresh_area(vault_dir, dest)
    return True


def size_hint(vault_dir: Path, path: Path) -> str:
    """One line when a long section holds outdated lines worth moving, else ""."""
    lines = frontmatter.parse(vault.read(path))[1].split("\n")
    start, end = _section(lines)
    if start is None:
        return ""
    size = len("\n".join(lines[start + 1:end]))
    picked = _movable(lines)
    if size <= BIG_SECTION or sum(len(lines[i]) for i in picked) < ARCHIVE_WORTH:
        return ""
    rel = vault.rel(path, vault_dir)[:-3]
    return (f"LONG: Knowledge of {rel} is {size:,} characters; to move its {len(picked)} outdated "
            f"lines to an archive note: {command.lore(f'know {rel} --archive')}")


# --- area index ----------------------------------------------------------------------------

def _describe(body: str) -> str:
    for line in strip_index(body).split("\n"):
        s = line.strip()
        if not s or s.startswith(("#", "Related:", "Home:", "<!--", "|", "---", "```")):
            continue
        s = _LINK.sub(lambda m: m.group(2) or m.group(1).split("/")[-1], s).lstrip("-*> ").strip()
        return guard.clip(s, DESC_CHARS)
    return ""


def _index_block(vault_dir: Path, area: str) -> str:
    rows = []
    for path in vault.iter_notes(vault_dir / area):
        if path.parent == vault_dir / area and path.stem == area:
            continue
        meta, body = frontmatter.parse(vault.read(path))
        title = str(meta.get("title") or path.stem).replace("|", "-").replace("]", ")")
        rows.append((str(meta.get("updated") or ""), vault.rel(path, vault_dir)[:-3], title,
                     _describe(body)))
    rows.sort(key=lambda r: (r[0], r[1]), reverse=True)
    items = [f"- [[{rel}|{title}]]" + (f": {desc}" if desc else "")
             for _, rel, title, desc in rows[:INDEX_MAX]]
    if len(rows) > INDEX_MAX:
        items.append(f"- ... and {len(rows) - INDEX_MAX} more")
    return "\n".join([INDEX_BEGIN, INDEX_HEADING, *(items or ["- (no notes yet)"]), INDEX_END])


def refresh_index(vault_dir: Path, area: str) -> bool:
    """Rewrite the area note's index block; True if it changed. The note's own text and its
    `updated` field stay as they are: the list is generated, not written by anyone."""
    hub = vault_dir / area / f"{area}.md"
    if not hub.is_file():
        return False
    text = vault.read(hub)
    block = _index_block(vault_dir, area)

    def put(body: str) -> str:
        if _INDEX_BLOCK.search(body):
            return _INDEX_BLOCK.sub(lambda _: block, body, count=1)
        lines = body.rstrip("\n").split("\n")
        at = next((i for i in range(len(lines) - 1, -1, -1)
                   if lines[i].strip().startswith("Home: [[")), len(lines))
        while at > 0 and not lines[at - 1].strip():
            at -= 1
        insert = ["", block]
        if at < len(lines) and lines[at].strip():
            insert.append("")
        lines[at:at] = insert
        return "\n".join(lines) + "\n"

    new = organize._edit(text, body_fn=put)
    if new == text.lstrip("﻿"):
        return False
    organize._write(hub, new)
    return True


def refresh_all(vault_dir: Path) -> list[str]:
    areas = sorted(set(vault.areas(vault_dir)) | set(vault.REQUIRED_AREAS))
    return [a for a in areas if refresh_index(vault_dir, a)]
