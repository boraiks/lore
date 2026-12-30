"""Installs the session-end hooks into the user's client configs.

Machine-specific paths (python, lore.py) are generated here and written only to the
user's own config files, never to the repository. `wire` is a dry run by default; `home`
and `update` write what `auto` allows, since asking for them is asking for working hooks.
"""

from __future__ import annotations

import copy
import json
import os
import re
import shutil
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import vault

MARKER = "lore.py"
_OURS = re.compile(r'lore\.py"?\s+hook\s')
TARGETS = {"claude": Path(".claude") / "settings.json", "codex": Path(".codex") / "hooks.json",
           "antigravity": Path(".gemini") / "config" / "hooks.json"}
# event -> timeout in seconds; Codex caps SessionEnd at 3. Antigravity has no SessionEnd.
# SessionStart is the bridge: in an allowed project folder it tells the agent about lore.
# UserPromptSubmit hands over the context reminder a Stop left behind.
EVENTS = {"claude": {"Stop": 10, "SessionEnd": 10, "SessionStart": 5, "UserPromptSubmit": 5},
          "codex": {"Stop": 10, "SessionEnd": 3, "SessionStart": 5, "UserPromptSubmit": 5},
          "antigravity": {"Stop": 10}}
# Antigravity's file holds named hook sets; lore owns exactly this one.
AG_SET = "lore"


@dataclass
class Change:
    client: str
    path: Path
    command: str = ""
    changed: bool = False
    exists: bool = False
    installed: bool = False  # a lore hook is already in the file (possibly outdated)
    error: str = ""
    action: str = ""  # set by auto: install, update, absent, other copy, error
    text: str = ""
    lines: list[str] = field(default_factory=list)
    hints: list[str] = field(default_factory=list)  # suggestions only; never applied


def _home() -> Path:
    return Path.home()


def same(a, b) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def command(python: Path, lore: Path, client: str) -> str:
    def q(p: Path) -> str:
        s = Path(p).as_posix()
        return f'"{s}"' if " " in s else s
    # Antigravity sends no event name, so the command carries it.
    event = " Stop" if client == "antigravity" else ""
    return f"{q(python)} {q(lore)} hook {client}{event}"


def _merge_antigravity(data: dict, cmd: str) -> list[str]:
    """Antigravity: {"<set>": {"Stop": [handler, ...]}}; Stop takes a flat handler list.
    Only the "lore" set is replaced; every other set stays as it is."""
    timeout = EVENTS["antigravity"]["Stop"]
    data[AG_SET] = {"Stop": [{"type": "command", "command": cmd, "timeout": timeout}]}
    return [f"{AG_SET}.Stop -> {cmd} (timeout {timeout} sn)"]


def _merge(data: dict, client: str, cmd: str) -> list[str]:
    """Drop earlier lore entries, keep everything else, append the current one."""
    hooks = data.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise ValueError("'hooks' is not an object")
    lines = []
    for event, timeout in EVENTS[client].items():
        groups = hooks.get(event) or []
        if not isinstance(groups, list):
            raise ValueError(f"'hooks.{event}' is not a list")
        kept = []
        for group in groups:
            inner = group.get("hooks") if isinstance(group, dict) else None
            if not isinstance(inner, list):
                kept.append(group)
                continue
            rest = [h for h in inner
                    if not (isinstance(h, dict) and _OURS.search(str(h.get("command", ""))))]
            if rest:
                kept.append(dict(group, hooks=rest))
        kept.append({"hooks": [{"type": "command", "command": cmd, "timeout": timeout}]})
        hooks[event] = kept
        lines.append(f"{event} -> {cmd} (timeout {timeout} sn)")
    return lines


def plan(home: Path | None = None, python: Path | None = None, lore: Path | None = None,
         only: str | None = None) -> list[Change]:
    home = home or _home()
    python = python or Path(sys.executable)
    lore = lore or vault.REPO / "lore.py"
    changes = []
    for client, rel in TARGETS.items():
        if only and client != only:
            continue
        path = home / rel
        change = Change(client, path, command(python, lore, client), exists=path.is_file())
        changes.append(change)
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig")) if change.exists else {}
            if not isinstance(data, dict):
                raise ValueError("the root is not a JSON object")
            change.installed = (AG_SET in data if client == "antigravity"
                                else bool(_OURS.search(json.dumps(data))))
            new = copy.deepcopy(data)
            if client == "antigravity":
                change.lines = _merge_antigravity(new, change.command)
            else:
                change.lines = _merge(new, client, change.command)
        except (ValueError, OSError) as e:
            change.error = f"{e}; the file was not touched"
            continue
        change.changed = new != data
        change.text = json.dumps(new, indent=2, ensure_ascii=False) + "\n"
    return changes


def present(change: Change) -> bool:
    """Whether this client is used on this computer."""
    if change.exists:
        return True
    if change.client == "antigravity":  # ~/.gemini alone may be another Google tool's
        from . import digest
        return any(Path(r).is_dir() for r in digest.roots()["antigravity"])
    return change.path.parent.is_dir()


def commands_in(path: Path) -> list[tuple[str, str]]:
    """Distinct (interpreter, lore.py) pairs of the lore hooks in a client's settings."""
    found = []

    def walk(node):
        if isinstance(node, dict):
            cmd = node.get("command")
            if isinstance(cmd, str) and _OURS.search(cmd):
                parts = [quoted or plain for quoted, plain in re.findall(r'"([^"]*)"|(\S+)', cmd)]
                at = next((i for i, p in enumerate(parts) if p.endswith("lore.py")), 0)
                if at and (parts[at - 1], parts[at]) not in found:
                    found.append((parts[at - 1], parts[at]))
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(json.loads(path.read_text(encoding="utf-8-sig")))
    return found


def auto(first: bool = False) -> list[Change]:
    """What setup (`first`) and update do about each client on this computer. Only `install`
    and `update` are written. A client without lore hooks gets them at the first setup only:
    later their absence may be the user's choice. A hook that runs another copy of lore stays
    with that copy, and one whose interpreter works keeps it (Codex would ask again)."""
    out = []
    for change in plan():
        if not present(change):
            continue
        if change.error:
            change.action = "error"
        elif not change.installed:
            change.action = "install" if first else "absent"
        else:
            pairs = commands_in(change.path)
            if any(Path(lore).is_file() and not same(lore, vault.REPO / MARKER)
                   for _, lore in pairs):
                change.action = "other copy"
            else:
                works = next((Path(p) for p, _ in pairs if ("/" in p or "\\" in p)
                              and Path(p).is_file()), None)
                if works:
                    change = plan(python=works, only=change.client)[0]
                change.action = "update" if change.changed else ""
        out.append(change)
    return out


def apply(changes) -> list[Path]:
    """Write planned changes, backing up any existing file first."""
    written = []
    for c in changes:
        if c.error or not c.changed:
            continue
        c.path.parent.mkdir(parents=True, exist_ok=True)
        if c.exists:
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            shutil.copy2(c.path, c.path.with_name(f"{c.path.name}.lore-backup-{stamp}"))
        tmp = c.path.with_name(c.path.name + ".lore-tmp")
        tmp.write_text(c.text, encoding="utf-8", newline="\n")
        os.replace(tmp, c.path)
        written.append(c.path)
    return written
