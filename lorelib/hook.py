"""Session hook entry for Claude Code, Codex and Antigravity. Always exits 0.

The hook writes no notes: the agent records the outcome itself with `seal`.
The hook only
  - notes that the session exists in .lore/logs/sessions.jsonl (time, client, session id,
    message count; no content), and
  - on Stop, once per session, reminds the agent when there is no outcome yet and the
    session is past the size threshold. Claude Code and Codex continue on
    {"decision": "block"}, Antigravity on {"decision": "continue"}, and
  - when the context has grown past a limit, says so once per limit. Stop only notes it in
    .lore/state; UserPromptSubmit adds it to the user's next message, which costs no extra
    request. Antigravity has no such event, so there it comes with a "continue".
A session nobody typed into (a subagent's own conversation) is neither logged nor reminded.
Otherwise it prints nothing (Codex rejects plain text from Stop hooks). Outside the allow
list (lore repo + allowed_roots) it leaves no trace at all, not even a log line.
"""

from __future__ import annotations

import io
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlparse

from . import (command, config, frontmatter, guides, logbook, outcome, sessionlog, sessions, transcript,
               vault)
from .transcript import REMINDER_TAG

CLIENTS = ("claude", "codex", "antigravity")
MAX_INPUT = 1_000_000
_SESSION_ID = sessions.SESSION_ID


@dataclass
class HookInput:
    """One client's stdin, in the same shape for every client. Missing fields are empty."""
    session: str = ""
    transcript: str = ""
    cwd: str = ""
    event: str = ""
    source: str = ""  # SessionStart: startup, resume, clear or compact
    continuing: bool = False  # this turn already exists because a Stop hook asked for it
    idle: bool = True  # Antigravity: false while background tasks still run
    termination: str = ""
    error: str = ""


def _local_path(value) -> str:
    """A filesystem path from a plain path or a file:// URI; anything else is empty."""
    if not isinstance(value, str) or not value.strip():
        return ""
    value = value.strip()
    if value.lower().startswith("file:"):
        path = unquote(urlparse(value).path)
        if re.match(r"^/[A-Za-z]:", path):  # file:///C:/x -> C:/x
            path = path[1:]
        return str(Path(path))
    return value


def read_input(client: str, data: dict, event: str = "") -> HookInput:
    if client == "antigravity":
        spaces = data.get("workspacePaths")
        first = spaces[0] if isinstance(spaces, list) and spaces else ""
        return HookInput(
            session=str(data.get("conversationId") or ""),
            transcript=_local_path(data.get("transcriptPath")),
            cwd=_local_path(first),
            event=event or "Stop",  # Antigravity sends no event name; lore registers Stop only
            idle=data.get("fullyIdle") is not False,
            termination=str(data.get("terminationReason") or ""),
            error=str(data.get("error") or ""))
    return HookInput(
        session=str(data.get("session_id") or ""),
        transcript=_local_path(data.get("transcript_path")),
        cwd=data["cwd"] if isinstance(data.get("cwd"), str) else "",
        event=str(data.get("hook_event_name") or event or ""),
        source=str(data.get("source") or ""),
        continuing=data.get("stop_hook_active") is True)


def reminder_text(client: str, session_id: str) -> str:
    lore = command.lore()
    who = f"--client {client} --session {session_id}"
    return (f"{REMINDER_TAG} This session has no outcome record yet (shown once; nothing was "
            "written to memory). Small talk: finish normally. The user said it should not be "
            f"recorded: run `{lore} seal {who} --private` and write nothing. Otherwise, if you "
            "can start a background subagent (Claude Code: Agent tool, model haiku, in the "
            f"background), tell it to run `{lore} digest {who}` and follow the steps printed "
            "there; say in one line that the summary is being written, then finish. If you "
            "cannot, before your final answer write 3-8 lines yourself, in the user's language "
            "(what was done, what was decided and why, what is open, the next step), linking "
            f"the project's main note: `{lore} seal {who} --topic \"<topic>\" --link <note> "
            "--body-file -`. Never copy raw chat, reasoning, tool output, secrets or personal "
            "data.")


def context_text(client: str, session_id: str, tokens: int) -> str:
    return (f"{REMINDER_TAG} The context of this session is at about {round(tokens, -3):,} tokens, "
            "and every request reads all of it again. This is no reason to stop: finish the task "
            "at hand first. At a natural stopping point, record the outcome "
            f"(`{command.lore()} seal --client {client} --session {session_id} --topic \"<topic>\" "
            "--link <note> --body-file -`) and suggest in one sentence, in the user's language, "
            "that they continue in a new session; lore carries the work over. Say it once.")


def stop_output(client: str, reason: str) -> str:
    """Claude Code and Codex continue on "block"; Antigravity continues on "continue" and
    reads "block" as permission to stop."""
    decision = "continue" if client == "antigravity" else "block"
    return json.dumps({"decision": decision, "reason": reason})


def _may_continue(client: str, hin: HookInput) -> bool:
    """Loop guard: only a plain Stop; never a turn a Stop hook started (stop_hook_active);
    for Antigravity only a normal, idle, error-free model stop."""
    if hin.event != "Stop" or hin.continuing:
        return False
    return client != "antigravity" or (hin.idle and hin.termination == "model_stop"
                                       and not hin.error)


def _should_remind(client: str, hin: HookInput, messages: int, has_outcome: bool, state_dir,
                   cfg) -> bool:
    """After the loop guard, at most once per session (the marker file)."""
    if not _may_continue(client, hin) or has_outcome or messages < cfg["remind_min_messages"]:
        return False
    marker = state_dir / "reminded" / f"{client}-{hin.session}"
    marker.parent.mkdir(parents=True, exist_ok=True)
    try:
        marker.touch(exist_ok=False)  # already reminded, or a concurrent Stop won
    except FileExistsError:
        return False
    return True


# --- context size: one small state file per session, {"told": tokens, "waiting": tokens} ---

def _context_file(state_dir: Path, client: str, session: str) -> Path:
    return state_dir / "context" / f"{client}-{session}.json"


def _load_context(path: Path) -> tuple[int, int]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return int(data["told"]), int(data["waiting"])
    except (OSError, ValueError, KeyError, TypeError):
        return 0, 0


def _save_context(path: Path, told: int, waiting: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps({"told": told, "waiting": waiting}), encoding="utf-8")
    os.replace(tmp, path)


def note_context(path: Path, tokens: int, cfg: dict) -> None:
    """Leave a reminder waiting when `tokens` passed the next limit. A count well below the
    last reminder means the context was compacted, so the limits start again; a small dip
    (dropped thinking, trimmed tool output) must not bring the same reminder back."""
    first = cfg.get("context_remind_tokens", config.DEFAULTS["context_remind_tokens"])
    step = cfg.get("context_repeat_tokens", config.DEFAULTS["context_repeat_tokens"])
    if not first or not tokens:
        return
    old = told, waiting = _load_context(path)
    if told and tokens < told - step // 2:
        told = waiting = 0
    limit = max(first, first + ((told - first) // step + 1) * step) if told else first
    if tokens >= limit:
        told = waiting = tokens
    elif waiting:
        waiting = tokens  # not handed over yet: keep the number current
    if (told, waiting) != old:
        _save_context(path, told, waiting)


def take_context(path: Path) -> int:
    """The waiting reminder's token count, handed out once; 0 when none waits."""
    told, waiting = _load_context(path)
    if waiting:
        _save_context(path, told, 0)
    return waiting


def run(client: str, stdin, log_path: Path | None = None, notes_dir: Path | None = None,
        state_dir: Path | None = None, cfg: dict | None = None, event: str = "",
        session_log: Path | None = None) -> int:
    keys = None  # Antigravity: log the key names that arrived, never their values

    def log(result, **kw):
        if keys is not None:
            kw = {"keys": keys, **{k: v for k, v in kw.items() if k == "error"}}
        logbook.log("hook", log_path, client=client, result=result, **kw)

    try:
        if client not in CLIENTS:
            log("unknown-client")
            return 0
        try:
            data = json.loads(stdin.read(MAX_INPUT))
        except ValueError:
            data = None
        if not isinstance(data, dict):
            log("bad-input")
            return 0
        if client == "antigravity":
            keys = sorted(data)
        hin = read_input(client, data, event)
        cfg = cfg if cfg is not None else config.load()
        if not config.in_scope(hin.cwd, cfg):
            return 0  # outside the lore repo, vault and allowed_roots: no trace, not even a log line
        if notes_dir is None and not vault.NOTES_DIR.is_dir():
            return 0  # no vault set up yet (`lore.py home`): nothing to remind about or log into
        state_dir = state_dir or vault.STATE_DIR
        context = (_context_file(state_dir, client, hin.session)
                   if _SESSION_ID.match(hin.session) else None)
        if hin.event == "UserPromptSubmit":
            # Runs on every message: one small file, no transcript, no search in the notes.
            if context and not sessions.is_private(hin.session, hin.cwd, cfg, state_dir):
                tokens = take_context(context)
                if tokens:
                    print(json.dumps({"hookSpecificOutput": {
                        "hookEventName": hin.event,
                        "additionalContext": context_text(client, hin.session, tokens)}}))
                    log("context", event=hin.event, session=hin.session[:8])
            return 0
        if hin.event == "SessionStart":
            # The bridge: an allowed project folder outside the vault has no rules file, so
            # the agent is told about lore here. Nothing is logged at this point.
            if hin.source == "compact" and context:
                context.unlink(missing_ok=True)  # a waiting count no longer holds
            home = [str(vault.REPO), str(vault.VAULT), str(notes_dir or vault.NOTES_DIR)]
            if not config._inside(hin.cwd, home) and not config.in_private_dir(hin.cwd, cfg):
                print(guides.bridge(client, notes_dir or vault.NOTES_DIR))
            return 0
        event, session, path = hin.event, hin.session, hin.transcript
        if not _SESSION_ID.match(session):
            log("bad-session", event=event)
            return 0
        if not path or not Path(path).is_file():
            log("no-transcript", event=event, session=session[:8])
            return 0
        note = sessions.find(notes_dir or vault.NOTES_DIR, session)
        meta, body = frontmatter.parse(vault.read(note)) if note else ({}, "")
        if sessions.is_private(session, hin.cwd, cfg, state_dir, meta):
            return 0  # private: no session record, no reminder
        if not transcript.asked(Path(path)):
            log("no-prompts", event=event, session=session[:8])
            return 0  # an agent's own run: nothing to record, and it must never become pending
        if event == "Stop":  # before the full read below, which a client may cut short
            note_context(context, transcript.context_tokens(Path(path)), cfg)
        # The transcript is read only to count messages; none of its text is kept.
        messages = transcript.read(Path(path)).messages
        sessionlog.record(client, session, messages, event, path=session_log)
        log("recorded", event=event, session=session[:8])
        has_outcome = outcome.extract(body).block is not None
        reasons = []
        if _should_remind(client, hin, messages, has_outcome, state_dir, cfg):
            reasons.append(reminder_text(client, session))
            log("reminded", event=event, session=session[:8])
        if client == "antigravity" and _may_continue(client, hin):
            tokens = take_context(context)
            if tokens:
                reasons.append(context_text(client, session, tokens))
                log("context", event=event, session=session[:8])
        if reasons:
            print(stop_output(client, "\n".join(reasons)))
    except Exception as e:  # noqa: BLE001 - the hook must never fail the client
        log("error", error=f"{type(e).__name__}: {e}")
    return 0


def main(client: str, event: str = "") -> int:
    """The hook command: lore.py calls it directly, without loading the other commands."""
    stdin = sys.stdin
    if hasattr(stdin, "buffer"):  # clients send UTF-8 whatever the console code page is
        stdin = io.TextIOWrapper(stdin.buffer, encoding="utf-8", errors="replace")
    return run(client, stdin, event=event)
