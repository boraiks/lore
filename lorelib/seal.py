"""The agent records a session's outcome: a short, linked "## Outcome" block in its session note.

The agent already knows the conversation, so no model is called. seal creates the session
note or replaces the block in place; any other text already in the note stays as it is.

The body may also carry `## Knowledge` lines for the project's main note, so one command
saves everything: every request an agent makes re-reads its whole conversation.
"""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import config, frontmatter, guard, knowledge, logbook, mesh, outcome, sessions, vault
from .jot import SecretRejected, clean_link

CLIENTS = ("claude", "codex", "antigravity", "manual")
# Where a client exposes the current session id to the agent's shell commands.
# CLAUDE_CODE_SESSION_ID is observed in Claude Code; the Codex names are not documented.
ENV_KEYS = {"claude": ("CLAUDE_CODE_SESSION_ID",), "codex": ("CODEX_THREAD_ID", "CODEX_SESSION_ID")}
MIN_LINES, MAX_LINES, LINE_CHARS = 3, 8, 300
DETAIL_LINES = 25          # the optional "## Details" part of the body
# Parts after the outcome lines, in any order: "## Details", "## Knowledge",
# "## Knowledge <note>".
_PART = re.compile(r"#{2,4}\s+(?:(details)|knowledge(?:\s*:)?(?:\s+(\S.*))?)$", re.I)
SUMMARIZERS = ("agent", "subagent")
# Antigravity app data folders (App, IDE, CLI); each keeps brain/<conversationId>/...
AG_ROOTS = tuple(Path.home() / ".gemini" / d for d in ("antigravity", "antigravity-ide",
                                                        "antigravity-cli"))
AG_RECENT_SECONDS = 15 * 60


class PrivateSession(Exception):
    pass


@dataclass
class Result:
    action: str  # created | updated
    path: Path
    session_id: str
    knowledge: list[knowledge.Change] = field(default_factory=list)


def running_antigravity_conversation(roots=None, max_age: float = AG_RECENT_SECONDS) -> str:
    """The conversation whose transcript was written most recently, if that was within
    max_age: while the agent runs `seal`, its own transcript is the one being written.
    Two Antigravity conversations working at the same moment can make this pick the other
    one, so the hook's reminder passes --session explicitly."""
    newest, newest_mtime = "", 0.0
    for root in roots or AG_ROOTS:
        for path in Path(root).glob("brain/*/.system_generated/logs/transcript.jsonl"):
            try:
                mtime = path.stat().st_mtime
            except OSError:
                continue
            if mtime > newest_mtime:
                newest, newest_mtime = path.parent.parent.parent.name, mtime
    if newest and time.time() - newest_mtime <= max_age and sessions.SESSION_ID.match(newest):
        return newest
    return ""


def resolve_session(client: str, session_id: str | None, topic: str | None, env, now: datetime,
                    ag_roots=None) -> str:
    if session_id:
        return session_id
    for key in ENV_KEYS.get(client, ()):
        if env.get(key):
            return env[key]
    if client == "antigravity":
        running = running_antigravity_conversation(ag_roots)
        if running:
            return running
    if not topic:
        raise ValueError("no session id found: pass --session or --topic")
    # Clients without a session id: one record per client, day and topic.
    return f"{client}-{now:%Y%m%d}-{vault.slugify(topic, 40)}"


def _in_vault(cwd: str, notes_dir: Path) -> bool:
    """A session opened in the vault itself gets no folder tag: every one would carry it."""
    if not cwd:
        return False
    try:
        return Path(cwd).resolve() == Path(notes_dir).resolve()
    except OSError:
        return False


def mark_private(state_dir: Path, session_id: str) -> Path:
    return sessions.mark_private(state_dir, session_id)


def _split(body: str) -> tuple[str, str, list[tuple[str, list[str]]]]:
    """(outcome lines, details lines, [(knowledge note or "", its lines)])."""
    outcome_rows, detail_rows, known = [], [], []
    rows = outcome_rows
    for row in body.splitlines():
        m = _PART.match(row.strip())
        if not m:
            rows.append(row)
        elif m.group(1):
            rows = detail_rows
        else:
            rows = []
            known.append((clean_link(m.group(2) or ""), rows))
    return "\n".join(outcome_rows), "\n".join(detail_rows), known


def _plan_knowledge(notes_dir: Path, parts, links, source: str, now: datetime,
                    again: bool) -> list[knowledge.Change]:
    """Check every knowledge line and work out the new notes; writes nothing."""
    notes: dict[Path, tuple[list[str], list[str]]] = {}
    for target, rows in parts:
        facts, outdated = knowledge.parse(rows)
        if not facts and not outdated:
            continue
        path = (knowledge.knowledge_target(notes_dir, target) if target
                else knowledge.default_target(notes_dir, links))
        kept = notes.setdefault(path, ([], []))
        kept[0].extend(facts)
        kept[1].extend(outdated)
    return [knowledge.plan(notes_dir, path, facts, outdated, source, now, again=again)
            for path, (facts, outdated) in notes.items()]


def _details(text: str) -> list[str]:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) > DETAIL_LINES:
        raise ValueError(f"details can have at most {DETAIL_LINES} lines ({len(lines)} given)")
    long = [i for i, line in enumerate(lines, 1) if len(line) > LINE_CHARS]
    if long:
        raise ValueError(f"details line longer than {LINE_CHARS} characters: "
                         f"{', '.join(map(str, long))}")
    return lines


def _lines(body: str) -> list[str]:
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    if not MIN_LINES <= len(lines) <= MAX_LINES:
        raise ValueError(f"the outcome must be {MIN_LINES}-{MAX_LINES} lines ({len(lines)} given)")
    long = [i for i, line in enumerate(lines, 1) if len(line) > LINE_CHARS]
    if long:
        raise ValueError(f"line longer than {LINE_CHARS} characters: {', '.join(map(str, long))}")
    return lines


def seal(notes_dir: Path, client: str, body: str, links, session_id: str | None = None,
         topic: str | None = None, cwd: str = "", now: datetime | None = None,
         machine: str | None = None, state_dir: Path | None = None, cfg: dict | None = None,
         env=None, log_path: Path | None = None, ag_roots=None,
         summarizer: str = "agent") -> Result:
    """Write or replace the outcome block and add the body's knowledge lines to their notes.
    Nothing touches disk if a check fails."""
    now = now or datetime.now()
    cfg = cfg if cfg is not None else config.load()
    state_dir = state_dir or vault.STATE_DIR
    env = os.environ if env is None else env
    if client not in CLIENTS:
        raise ValueError(f"invalid client: {client}")
    if summarizer not in SUMMARIZERS:
        raise ValueError(f"invalid summarizer: {summarizer}")
    topic = " ".join((topic or "").split())
    outcome_text, details_text, known = _split(body)
    lines = _lines(outcome_text)
    details = _details(details_text)
    links = [l for l in (clean_link(x) for x in links) if l]
    if not links:
        raise ValueError("at least one --link is required (the area note, e.g. career/career, if nothing else fits)")

    findings = []
    for name, text in (("body", body), ("topic", topic), ("links", " ".join(links))):
        findings += guard.scan(text, field=name)
    if findings:
        raise SecretRejected(findings)

    session_id = resolve_session(client, session_id, topic, env, now, ag_roots)
    if not sessions.SESSION_ID.match(session_id):
        raise ValueError("invalid session id")
    if sessions.is_private(session_id, cwd, cfg, state_dir):
        raise PrivateSession(session_id)

    index = mesh.LinkIndex(notes_dir)
    missing = [l for l in links if index.resolve(l) is None]
    if missing:
        raise ValueError("link target not found: " + ", ".join(f"[[{l}]]" for l in missing)
                         + " (find an existing note with recall first)")
    block = outcome.render([guard.mask_home(line) for line in lines], links,
                           [guard.mask_home(line) for line in details])

    path = sessions.find(notes_dir, session_id)
    if path is not None:
        meta, old = frontmatter.parse(vault.read(path))
        if sessions.truthy(meta.get("private", "")):
            raise PrivateSession(session_id)
        if (summarizer == "subagent" and meta.get("summarizer") == "agent"
                and outcome.extract(old).block):
            raise ValueError("this session already has an outcome written by its own agent; "
                             "it was left as it is")
        new_body = outcome.put(old, block)
        changes = _plan_knowledge(notes_dir, known, links, vault.rel(path, notes_dir)[:-3], now,
                                  again=bool(outcome.extract(old).block))
        meta.update({"updated": vault.stamp(now), "status": "summarized", "summarizer": summarizer})
        if topic:
            meta["title"] = f"Session: {topic}"
        sessions.rewrite(path, meta, new_body)
        action = "updated"
    else:
        name = topic or lines[0]
        path = sessions.new_path(notes_dir, now, client, name)
        changes = _plan_knowledge(notes_dir, known, links, vault.rel(path, notes_dir)[:-3], now,
                                  again=False)
        vault.seed(notes_dir, now=now, machine=machine)
        project = "" if _in_vault(cwd, notes_dir) else sessions.project_tag(cwd)
        ts = vault.stamp(now)
        meta = {"title": f"Session: {guard.clip(name, 60)}", "created": ts, "updated": ts,
                "tags": ["session", f"client/{client}"] + ([project] if project else []),
                "status": "summarized", "type": "session",
                "machine": machine or vault.machine_name(), "client": client,
                "session": session_id, "summarizer": summarizer}
        vault.write_new(path, frontmatter.render(meta) + "\n" + block + "\n")
        action = "created"
    # After the session note, which the lines name as their source. If this stops halfway,
    # sealing again adds only what is missing.
    knowledge.write(notes_dir, changes, now)
    logbook.log("seal", log_path, client=client, session=session_id[:8], result=action,
                links=len(links), knowledge=sum(len(c.records) for c in changes) or "")
    return Result(action, path, session_id, changes)
