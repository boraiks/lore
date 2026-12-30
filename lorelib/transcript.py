"""Reads Claude Code, Codex and Antigravity JSONL transcripts into user prompts and the
last answer.

Only plain conversation text is kept: thinking, tool calls, tool output, system and
developer messages, and text the client injects (reminders, environment context) are dropped.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .guard import clip

PROMPT_KEEP_CHARS = 2000  # per prompt, before the excerpt trims further
ANSWER_KEEP_CHARS = 6000

_REMINDER = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)
_INJECTED_PREFIXES = ("<command-", "<local-command-", "<environment_context", "<user_instructions",
                      "<permissions", "<turn_aborted", "<user_shell_command", "# AGENTS.md",
                      "Caveat: The messages below")
# Starts the lore Stop-hook reminder. Clients store that reminder as a user turn, so it is
# dropped here: it is not something the user asked.
REMINDER_TAG = "[lore-reminder]"
# A slash command the user typed. It is no prompt text, but it is the user asking.
_COMMAND = re.compile(r"<command-name>\s*(/?[^<\s]+)\s*</command-name>")
_COMMAND_ARGS = re.compile(r"<command-args>(.*?)</command-args>", re.S)
_CODEX_TOOL_ITEMS = ("function_call", "custom_tool_call", "local_shell_call", "web_search_call")
# Antigravity wraps what the user typed; the metadata block after it (open files, cursor)
# is the client's, not the user's. Long rows are cut (truncated_fields), so a block may
# open and never close: then it runs to the end of the text.
_AG_REQUEST = re.compile(r"<USER_REQUEST>(.*?)(?:</USER_REQUEST>|\Z)", re.S)
_AG_BLOCKS = re.compile(r"<(ADDITIONAL_METADATA|USER_SETTINGS_CHANGE)>.*?(?:</\1>|\Z)", re.S)


@dataclass
class Conversation:
    session_id: str = ""
    title: str = ""
    started: str = ""
    ended: str = ""
    cwd: str = ""
    prompts: list[str] = field(default_factory=list)
    answers: int = 0
    tools: int = 0
    last_answer: str = ""
    commands: int = 0       # slash commands the user typed
    subagent: bool = False  # Codex: a thread another agent started; its prompts are not the user's
    since: str = ""         # rows older than this were copied from another session
    inherited: int = 0      # messages in such rows

    @property
    def total(self) -> int:
        return len(self.prompts) + self.answers + self.tools

    @property
    def messages(self) -> int:
        """User prompts + agent messages + tool calls: the size measure for reminders. What a
        resumed or forked session brought along is left out, unless that is everything: then
        the file was only copied or restored, and its age says nothing."""
        return self.total - self.inherited if self.inherited < self.total else self.total

    @property
    def asked(self) -> bool:
        """A person asked for something here. Clients also store runs nobody typed into
        (Antigravity: every subagent is a conversation of its own)."""
        return bool(self.prompts or self.commands) and not self.subagent


def _texts(content, kinds: tuple[str, ...]) -> list[str]:
    if isinstance(content, str):
        return [content]
    if not isinstance(content, list):
        return []
    return [b.get("text", "") for b in content
            if isinstance(b, dict) and b.get("type") in kinds and isinstance(b.get("text"), str)]


def _clean_prompt(text: str) -> str:
    text = _REMINDER.sub("", text).strip()
    if not text or text.startswith(_INJECTED_PREFIXES) or REMINDER_TAG in text[:300]:
        return ""
    return clip(text, PROMPT_KEEP_CHARS)


def _command(text: str) -> str:
    """"/name arguments" from the block a client stores for a slash command, else empty."""
    text = text.strip()
    name = _COMMAND.search(text) if text.startswith("<command-") else None
    if not name:
        return ""
    args = _COMMAND_ARGS.search(text)
    return clip(f"{name.group(1)} {args.group(1).strip() if args else ''}".strip(),
                PROMPT_KEEP_CHARS)


def _add(conv: Conversation, role: str, texts: list[str], ts: str) -> None:
    if role == "user":
        for t in texts:
            t = _clean_prompt(t)
            if t:
                conv.prompts.append(t)
                conv.started = conv.started or ts
                conv.ended = ts or conv.ended
    elif role == "assistant":
        text = "\n".join(t.strip() for t in texts if t.strip())
        if text:
            conv.answers += 1
            conv.last_answer = clip(text, ANSWER_KEEP_CHARS)
            conv.ended = ts or conv.ended


def _claude_row(conv: Conversation, row: dict) -> None:
    kind = row.get("type")
    if kind == "custom-title" and isinstance(row.get("customTitle"), str):
        conv.title = row["customTitle"]
        return
    if kind not in ("user", "assistant") or row.get("isMeta") or row.get("isSidechain"):
        return
    conv.session_id = conv.session_id or str(row.get("sessionId") or "")
    conv.cwd = conv.cwd or str(row.get("cwd") or "")
    msg = row.get("message") if isinstance(row.get("message"), dict) else {}
    content, ts, before = msg.get("content"), str(row.get("timestamp") or ""), conv.total
    texts = _texts(content, ("text",))
    if kind == "assistant" and isinstance(content, list):
        conv.tools += sum(1 for b in content if isinstance(b, dict) and b.get("type") == "tool_use")
    elif kind == "user":
        conv.commands += sum(1 for t in texts if _command(t))
    _add(conv, kind, texts, ts)
    if ts and ts < conv.since:
        conv.inherited += conv.total - before


def _codex_row(conv: Conversation, row: dict) -> None:
    payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
    if row.get("type") == "session_meta":
        conv.session_id = conv.session_id or str(payload.get("id") or "")
        conv.cwd = conv.cwd or str(payload.get("cwd") or "")
        source = payload.get("source")
        conv.subagent = conv.subagent or payload.get("thread_source") == "subagent" or (
            isinstance(source, dict) and "subagent" in source)
        return
    if row.get("type") != "response_item":
        return
    if payload.get("type") in _CODEX_TOOL_ITEMS:
        conv.tools += 1
        return
    if payload.get("type") != "message":
        return
    role = payload.get("role")
    if role in ("user", "assistant"):
        _add(conv, role, _texts(payload.get("content"), ("input_text", "output_text", "text")),
             str(row.get("timestamp") or ""))


def _ag_request(content) -> str:
    if not isinstance(content, str):
        return ""
    m = _AG_REQUEST.search(content)
    return _AG_BLOCKS.sub("", m.group(1) if m else content).strip()


def _antigravity_row(conv: Conversation, row: dict) -> None:
    """USER_INPUT is the user, PLANNER_RESPONSE the agent; every other step type (tool
    results, system and history messages, types added later) is skipped."""
    kind, ts = row.get("type"), str(row.get("created_at") or "")
    if kind == "USER_INPUT":
        _add(conv, "user", [_ag_request(row.get("content"))], ts)
    elif kind == "PLANNER_RESPONSE":
        calls = row.get("tool_calls")
        if isinstance(calls, list):
            conv.tools += len(calls)
        content = row.get("content")
        _add(conv, "assistant", [content] if isinstance(content, str) else [], ts)


def _is_antigravity(row: dict) -> bool:
    kind = row.get("type")
    return "step_index" in row and isinstance(kind, str) and kind.isupper()


def rows(path: Path):
    """The file's JSON objects, one line at a time; unreadable lines are skipped, and so are
    Claude Code's tool results: most of a large file, and nothing here uses them. (Inside a
    string the quotes are escaped, so only a real content block matches.)"""
    with open(path, "rb") as f:
        for line in f:
            if b'"type":"tool_result"' in line and b'"type":"text"' not in line:
                continue
            try:
                row = json.loads(line.decode("utf-8", "replace"))
            except ValueError:
                continue
            if isinstance(row, dict):
                yield row


def _take(conv: Conversation, row: dict) -> None:
    if "payload" in row:
        _codex_row(conv, row)
    elif _is_antigravity(row):
        _antigravity_row(conv, row)
    else:
        _claude_row(conv, row)


def _created(path: Path) -> str:
    """When the file was made, as a transcript timestamp, a minute early; empty where the
    system does not tell. Claude Code gives a resumed or forked session a new file and
    copies the old rows into it under the new session id, so only their time, older than
    the file, tells them apart."""
    st = os.stat(path)
    born = getattr(st, "st_birthtime", st.st_ctime if os.name == "nt" else 0)
    if not born:
        return ""
    return datetime.fromtimestamp(born - 60, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


def read(path: Path) -> Conversation:
    path = Path(path)
    conv = Conversation(since=_created(path))
    antigravity = False
    for row in rows(path):
        antigravity = antigravity or _is_antigravity(row)
        _take(conv, row)
    # Antigravity rows carry no id; the file lives in brain/<conversationId>/.system_generated/logs/
    if antigravity and not conv.session_id and path.parent.parent.name == ".system_generated":
        conv.session_id = path.parent.parent.parent.name
    return conv


def asked(path: Path) -> bool:
    """`read(path).asked`, but stops at the first prompt, which is mostly near the top."""
    conv = Conversation()
    for row in rows(path):
        _take(conv, row)
        if conv.asked or conv.subagent:
            break
    return conv.asked


# --- context size ----------------------------------------------------------------------------

TAIL_BYTES = 256 * 1024
TAIL_MAX = 16 * 1024 * 1024  # one row with images can be megabytes long
_TOKEN_HINTS = (b'"usage"', b'_tokens"', b"compact")


def _sum(counts, *keys: str) -> int:
    if not isinstance(counts, dict):
        return 0
    return sum(counts[k] for k in keys if type(counts.get(k)) is int)


def _row_tokens(row: dict) -> int | None:
    """The context size this row reports; None when it reports none. 0 means the context was
    compacted here, so older counts no longer hold."""
    if "payload" in row:
        payload = row["payload"] if isinstance(row["payload"], dict) else {}
        if row.get("type") == "compacted":
            return 0
        info = payload.get("info") if payload.get("type") == "token_count" else None
        last = info.get("last_token_usage") if isinstance(info, dict) else None
        return _sum(last, "input_tokens") or None  # the cached part is included
    if _is_antigravity(row):
        if row["type"] != "PLANNER_RESPONSE":
            return None
        return _sum(row, "input_tokens", "cache_read_tokens") or None
    if row.get("isSidechain") or row.get("isApiErrorMessage"):
        return None
    if row.get("type") == "system" and row.get("subtype") == "compact_boundary":
        return 0
    msg = row.get("message") if row.get("type") == "assistant" else None
    return _sum(msg.get("usage") if isinstance(msg, dict) else None, "input_tokens",
                "cache_creation_input_tokens", "cache_read_input_tokens") or None


def context_tokens(path: Path) -> int:
    """Tokens the last request of the main conversation sent; 0 when unknown. Reads only the
    end of the file, more of it when the end holds no count."""
    span = TAIL_BYTES
    with open(path, "rb") as f:
        size = f.seek(0, os.SEEK_END)
        while True:
            start = max(0, size - span)
            f.seek(start)
            lines = f.read(size - start).split(b"\n")
            for line in reversed(lines[1:] if start else lines):  # the first may be cut
                if not any(hint in line for hint in _TOKEN_HINTS):
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                tokens = _row_tokens(row) if isinstance(row, dict) else None
                if tokens is not None:
                    return tokens
            if not start or span >= TAIL_MAX:
                return 0
            span *= 8
