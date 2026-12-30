"""One read-only look at whether lore works: Python, vault, rules, hooks, notes, state, code.

Each check returns findings; an empty list means it is fine. A check that raises becomes a
WARN, so one broken file cannot hide what the others found. Nothing is written anywhere, no
model or network is used, and of the clients' transcripts only the file times are read.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path

from . import command, config, digest, guard, install, logbook, mesh, sessionlog, skills, vault, wire

FAIL, WARN, INFO = "FAIL", "WARN", "INFO"
BIG_NOTE = 60_000        # characters; a note an agent can no longer open cheaply
MAX_BIG = 5
MAX_NAMES = 4
QUIET_DAYS = 14          # a hook silent this long while its client kept working is suspect
LOG_DAYS = 14
LEFTOVER_MINUTES = 10    # a younger temp file may belong to a write going on right now
LEFTOVERS = (".lore-tmp", ".md.tmp")

# A bare `python <path>/lore.py`, not the tail of an interpreter's full path.
_BARE = re.compile(r"(?<![\w./\\-])python\s+[^`\n]*?lore\.py")
_CODE_SPAN = re.compile(r"`([^`\n]*lore\.py[^`\n]*)`")
# The path never runs over a space into the next path, so `<python> <lore.py>` gives lore.py.
_LORE_PATH = re.compile(r'(?:[A-Za-z]:)?/(?:(?!\s"?(?:[A-Za-z]:)?/)[^"])*?/?lore\.py')


@dataclass(frozen=True)
class Finding:
    check: str
    level: str
    text: str
    fix: str = ""


def _names(items) -> str:
    items = list(items)
    more = f" (+{len(items) - MAX_NAMES} more)" if len(items) > MAX_NAMES else ""
    return ", ".join(items[:MAX_NAMES]) + more


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}" + ("" if n == 1 else "s")


def _same(a, b) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def _has_folder(program: str) -> bool:
    return "/" in program or "\\" in program


def _run_with(cmd: str) -> str:
    return f"run `{command.lore(cmd)}`"


# --- python and the rules files ---------------------------------------------------------------

def _bare_python_works() -> bool:
    """Judged by its path only: starting the Store alias prints an advert, or opens the Store.
    A Python that really came from the Store lives in WindowsApps too, and works."""
    found = shutil.which("python")
    return bool(found) and (not command._is_store_alias(found)
                            or command._is_store_alias(sys.executable or ""))


def _rules_files(notes_dir: Path) -> list[Path]:
    files = [notes_dir / name for name in vault.AGENT_FILES]
    for target in skills.TARGETS:
        files += sorted((notes_dir / target).glob("*/SKILL.md"))
    return [p for p in files if p.is_file()]


def check_python(notes_dir: Path) -> list[Finding]:
    out = []
    if sys.version_info < (3, 9):
        out.append(Finding("python", FAIL, f"Python {sys.version.split()[0]} is too old",
                           "install Python 3.9 or newer"))
    if _bare_python_works():
        return out
    bare = [vault.rel(p, notes_dir) for p in _rules_files(notes_dir) if _BARE.search(vault.read(p))]
    if not bare:
        return out
    why = ("is only the Microsoft Store alias" if shutil.which("python") else "is not on PATH")
    # Only a file still as lore wrote it is refreshed; the user's own skills and edits are not.
    actions = {c.rel: c.action for c in install.install(notes_dir, dry_run=True)}
    ours = [rel for rel in bare if actions.get(rel) == "updated"]
    theirs = [rel for rel in bare if rel not in ours]
    if ours:
        out.append(Finding("python", WARN, f"plain `python` {why}, but "
                           f"{_count(len(ours), 'rules file')} still name it: {_names(ours)}",
                           _run_with("update --no-pull")))
    if theirs:
        out.append(Finding("python", WARN, f"plain `python` {why}, but {_count(len(theirs), 'file')} "
                           f"the user wrote or edited still name it: {_names(theirs)}",
                           f"with the user's yes, write `{command.python()}` there instead"))
    return out


def _named_command(text: str) -> tuple[str, str]:
    """(interpreter as written, path of lore.py) from the first full command in a rules file."""
    for span in _CODE_SPAN.findall(text):
        m = _LORE_PATH.search(span)
        program = span[:m.start()].rstrip().rstrip('"').rstrip() if m else ""
        if program:
            return (program + '"' if program.count('"') == 1 else program), m.group(0)
    return "", ""


def check_rules(notes_dir: Path) -> list[Finding]:
    path = notes_dir / "AGENTS.md"
    program, lore_py = _named_command(vault.read(path)) if path.is_file() else ("", "")
    refresh = _run_with("update --no-pull")
    if lore_py and not Path(lore_py).is_file():
        return [Finding("rules", FAIL, f"AGENTS.md runs {lore_py}, which does not exist", refresh)]
    if _has_folder(program) and not Path(program.strip('"')).is_file():
        return [Finding("rules", FAIL, f"AGENTS.md runs {program}, which does not exist", refresh)]
    if lore_py and not _same(Path(lore_py).parent, vault.REPO):
        return [Finding("rules", WARN, f"AGENTS.md uses another copy of lore: {lore_py}",
                        f"run doctor from that copy; to switch to this one, {refresh}")]
    # Compared with the interpreter the file names: another one that works is not outdated.
    sources = install.sources(python=program or None)
    changes = install.install(notes_dir, dry_run=True, sources=sources)
    recorded = install._load_manifest(notes_dir)
    by = {a: [c.rel for c in changes if c.action == a] for a in ("created", "updated", "kept")}
    waiting = [r for r in by["kept"] if (notes_dir / f"{r}.new").is_file()]
    newer = [r for r in by["kept"] if r not in waiting
             and recorded.get(r) != install._digest(sources[r].encode("utf-8"))]
    out = []
    for rels, what in ((by["created"], "missing"), (by["updated"], "outdated"),
                       (newer, "edited by the user, and lore has another version")):
        if rels:
            out.append(Finding("rules", WARN,
                               f"{_count(len(rels), 'file')} {what}: {_names(rels)}", refresh))
    if waiting:
        out.append(Finding("rules", WARN, f"{_count(len(waiting), 'file')} edited by the user, "
                           f"with a new version waiting: {_names(waiting)}",
                           "compare each with its .new, merge with the user's yes, remove the .new"))
    return out


# --- vault ------------------------------------------------------------------------------------

def _writable(notes_dir: Path) -> bool:
    """Opens me.md for writing without changing it: on Windows os.access ignores the ACLs."""
    if not os.access(notes_dir, os.W_OK):
        return False
    try:
        with open(notes_dir / f"{vault.ME}.md", "r+b"):
            return True
    except FileNotFoundError:
        return True
    except OSError:
        return False


def check_vault(notes_dir: Path) -> list[Finding]:
    source = vault.locate()[1]
    out = [Finding("vault", INFO, f"Vault: {notes_dir.as_posix()} (from {source})")]
    set_home = _run_with("home <folder>") + " with the user's vault folder"
    if source.startswith("default") and vault.POINTER.is_file():
        out.append(Finding("vault", WARN, f"{vault.POINTER} names no folder, so the default is used",
                           set_home))
    if not notes_dir.is_dir():
        return out + [Finding("vault", FAIL, "the vault folder does not exist", set_home)]
    missing = [f"{vault.ME}.md"] if not (notes_dir / f"{vault.ME}.md").is_file() else []
    missing += [f"{vault.hub(a)}.md" for a in vault.REQUIRED_AREAS
                if not (notes_dir / f"{vault.hub(a)}.md").is_file()]
    if missing:
        out.append(Finding("vault", FAIL, f"missing: {_names(missing)}", _run_with("seed")))
    if not _writable(notes_dir):
        out.append(Finding("vault", FAIL, "the vault is not writable",
                           "give this user write access to the folder, or close what locks it"))
    return out


# --- hooks ------------------------------------------------------------------------------------

def _on_this_computer(change: wire.Change) -> bool:
    if change.exists:
        return True
    if change.client == "antigravity":  # ~/.gemini alone may be another Google tool's
        return any(Path(r).is_dir() for r in digest.roots()["antigravity"])
    return change.path.parent.is_dir()


def _hook_commands(path: Path) -> list[tuple[str, str]]:
    """Distinct (interpreter, lore.py) pairs of the lore hooks in a client's settings."""
    found = []

    def walk(node):
        if isinstance(node, dict):
            cmd = node.get("command")
            if isinstance(cmd, str) and wire._OURS.search(cmd):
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


def _broken_hook(program: str, lore_py: str) -> str:
    """The part of an installed hook command that cannot run, or ""."""
    if not Path(lore_py).is_file():
        return lore_py
    if _has_folder(program):
        return "" if Path(program).is_file() else program
    found = shutil.which(program)
    if not found or (program == "python" and not _bare_python_works()):
        return f"`{program}`"
    return ""


def _check_hook(change: wire.Change) -> tuple[str, str, str] | None:
    """(level, problem, fix), without the client so that equal problems share one line."""
    rewire = _run_with("wire") + ", then again with --apply after the user's yes"
    if change.error:
        return FAIL, f"{change.path} cannot be read ({change.error})", "repair that file by hand"
    if not change.installed:
        return WARN, "not installed", rewire
    commands = _hook_commands(change.path)
    for program, lore_py in commands:
        gone = _broken_hook(program, lore_py)
        if gone:
            return FAIL, f"the hook runs {gone}, which does not work here", rewire
        if not _same(Path(lore_py).parent, vault.REPO):
            return (WARN, f"the hook uses another copy of lore: {lore_py}",
                    f"run doctor from that copy; to switch to this one, {rewire}")
    if len(commands) == 1:  # another interpreter that works is not outdated
        program, lore_py = commands[0]
        change = wire.plan(python=Path(program), lore=Path(lore_py), only=change.client)[0]
    return (WARN, "outdated", rewire) if change.changed else None


def check_hooks(notes_dir: Path) -> list[Finding]:
    problems: dict = {}
    for change in wire.plan():
        problem = _check_hook(change) if _on_this_computer(change) else None
        if problem:
            problems.setdefault(problem, []).append(change.client)
    return [Finding("hooks", level, f"{', '.join(who)}: {text}", fix)
            for (level, text, fix), who in problems.items()]


# --- are the hooks alive ----------------------------------------------------------------------

def _slug(folder) -> str:
    """Claude Code's folder name for a project: every other character becomes '-'."""
    return re.sub(r"[^a-z0-9]", "-", os.path.abspath(os.path.expanduser(str(folder))).lower())


def _under(name: str, slug: str) -> bool:
    return name == slug or name.startswith(slug + "-")


def _claude_folders(root: Path, cfg: dict) -> list[Path]:
    """Project folders the hook acts in. In a slug "lore-old" and "lore/old" look the same, so
    a longer name counts only when a real subfolder explains it."""
    allowed = [vault.REPO, vault.VAULT, *cfg["allowed_roots"]]
    exact = {_slug(a) for a in allowed}
    inside = [_slug(e.path) for a in allowed if os.path.isdir(a)
              for e in os.scandir(a) if e.is_dir()]
    private = [_slug(p) for p in cfg["private_dirs"]]
    out = []
    for entry in os.scandir(root) if root.is_dir() else ():
        name = entry.name.lower()
        if (name in exact or any(_under(name, s) for s in inside)) \
                and not any(_under(name, p) for p in private):
            out.append(Path(entry.path))
    return out


def _transcript_times(client: str, root: Path, cfg: dict):
    """Modification times only: no transcript is opened, however large it is."""
    if client == "antigravity":
        brain = root / "brain"
        for entry in os.scandir(brain) if brain.is_dir() else ():
            try:
                yield os.stat(os.path.join(entry.path, ".system_generated", "logs",
                                           "transcript.jsonl")).st_mtime
            except OSError:
                continue
        return
    # Claude Code keeps subagent transcripts in subfolders; the session's own file is enough.
    todo = _claude_folders(root, cfg) if client == "claude" else [root]
    while todo:
        folder = todo.pop()
        for entry in os.scandir(folder) if os.path.isdir(folder) else ():
            if entry.name.endswith(".jsonl"):
                yield entry.stat().st_mtime
            elif client != "claude" and entry.is_dir():
                todo.append(entry.path)


def check_alive(notes_dir: Path) -> list[Finding]:
    cfg, roots, seen, out = config.load(), digest.roots(), {}, []
    for rec in sessionlog.read().values():
        seen[rec["client"]] = max(seen.get(rec["client"], ""), rec["last"])
    for change in wire.plan():
        if not change.installed:
            continue
        who = change.client
        newest = max((t for r in roots.get(who, []) for t in _transcript_times(who, Path(r), cfg)),
                     default=0)
        # Never seen: the hook cannot be older than the last change of the file it is in.
        since = (datetime.fromisoformat(seen[who]).timestamp() if who in seen
                 else change.path.stat().st_mtime)
        if newest - since <= QUIET_DAYS * 86400:
            continue
        last = f"last seen {seen[who][:10]}" if who in seen else "never seen"
        doubt = "" if who == "claude" else " (perhaps all outside the allowed folders)"
        trust = "trust the hooks with /hooks in Codex; " if who == "codex" else ""
        out.append(Finding("alive", WARN, f"{who}: the hook is installed but {last}, while its "
                           f"sessions go on to {datetime.fromtimestamp(newest):%Y-%m-%d}{doubt}",
                           f"{trust}compare the folders you work in with `{command.lore('scope list')}`"))
    return out


# --- notes and state --------------------------------------------------------------------------

def check_notes(notes_dir: Path) -> list[Finding]:
    report = mesh.check(notes_dir, config.load()["remind_min_messages"])
    current = {os.environ.get(k) for k in digest.CURRENT_ENV}
    pending = sum(1 for m in report.missing_outcome if m[1] not in current)
    counts = (f"{_count(len(report.broken), 'broken link')}, {_count(len(report.orphans), 'orphan')}, "
              f"{_count(len(report.outcome_problems), 'outcome problem')}")
    out = [Finding("notes", INFO, f"Notes: {report.total}, {counts}, "
                   f"{_count(pending, 'pending session')}" + (" (see `mesh`)" if pending else ""))]
    if report.failed:
        out.append(Finding("notes", WARN, counts, _run_with("mesh")))
    big = []
    for path in vault.iter_notes(notes_dir):
        if path.stat().st_size > BIG_NOTE:  # bytes are never fewer than characters
            big.append((len(vault.read(path)), vault.rel(path, notes_dir)))
    big = sorted((b for b in big if b[0] > BIG_NOTE), reverse=True)
    if big:
        shown = ", ".join(f"{rel} ({size // 1000}k)" for size, rel in big[:MAX_BIG])
        out.append(Finding("notes", WARN, f"{_count(len(big), 'note')} over "
                           f"{BIG_NOTE // 1000}k characters: {shown}",
                           "with the user's yes, split them into linked notes"))
    return out


def _check_config() -> list[Finding]:
    path = config.CONFIG_PATH
    if not path.exists():
        return []
    fix = f"correct {path.as_posix()} by hand"
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as e:
        data, why = None, str(e)
    else:
        why = "the root is not a JSON object"
    if not isinstance(data, dict):
        return [Finding("state", FAIL, "config.json is broken, so private_dirs and allowed_roots "
                        f"are ignored: {why}", fix)]
    out = [Finding("state", FAIL, f"config.json: {key} is not a list, so it is ignored", fix)
           for key in ("private_dirs", "allowed_roots") if not isinstance(data.get(key, []), list)]
    return out + [Finding("state", WARN, f"allowed folder not found: {root}",
                          _run_with(f'scope remove "{root}"'))
                  for root in config.load()["allowed_roots"]
                  if not Path(root).expanduser().is_dir()]


def _hook_errors(now: datetime) -> list[str]:
    """Times of the hook errors in the recent log; the messages stay in the log."""
    since = (now - timedelta(days=LOG_DAYS)).isoformat(timespec="seconds")
    times = []
    for path in (logbook.LOG_PATH.with_suffix(".log.1"), logbook.LOG_PATH):
        if path.is_file():
            times += [line[:19] for line in vault.read(path).splitlines()
                      if " hook " in line[:26] and " result=error" in line and line[:19] >= since]
    return times


def _leftovers(notes_dir: Path, now: datetime) -> list[str]:
    old = now.timestamp() - LEFTOVER_MINUTES * 60
    found = []
    for folder, dirs, files in os.walk(notes_dir):
        dirs[:] = [d for d in dirs if d not in (".git", "node_modules")]
        found += [Path(folder) / f for f in files if f.endswith(LEFTOVERS)]
    for rel in wire.TARGETS.values():
        found += (Path.home() / rel).parent.glob("*.lore-tmp")
    return [p.as_posix() for p in found if p.stat().st_mtime < old]


def check_state(notes_dir: Path) -> list[Finding]:
    now, out = datetime.now(), _check_config()
    errors = _hook_errors(now)
    if errors:
        out.append(Finding("state", WARN, f"{_count(len(errors), 'hook error')} in {LOG_DAYS} days, "
                           f"the last on {max(errors)}", f"read the result=error lines in "
                           f"{logbook.LOG_PATH.as_posix()}"))
    left = _leftovers(notes_dir, now)
    if left:
        out.append(Finding("state", WARN, f"{_count(len(left), 'file')} left by an "
                           f"interrupted write: {_names(left)}",
                           "check the file each belongs to, then delete them"))
    return out


# --- code ------------------------------------------------------------------------------------

def _git(*args) -> str | None:
    """Output of a local git command; None without git. No fetch, and no index refresh."""
    try:
        done = subprocess.run(["git", "-C", str(vault.REPO), *args], capture_output=True,
                              encoding="utf-8", errors="replace", timeout=10,
                              env=dict(os.environ, GIT_OPTIONAL_LOCKS="0"))
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def check_code(notes_dir: Path) -> list[Finding]:
    if not (vault.REPO / ".git").exists():  # a plain copy, perhaps inside someone else's clone
        return []
    out = []
    changed = _git("status", "--porcelain")
    if changed:
        out.append(Finding("code", WARN, "the lore code has "
                           f"{_count(len(changed.splitlines()), 'local change')}, which can block "
                           "an update",
                           f"ask the user about them: `git -C {vault.REPO.as_posix()} status`"))
    behind = _git("rev-list", "--count", "HEAD..@{upstream}")
    if behind and behind != "0":
        out.append(Finding("code", WARN, f"the lore code is {_count(int(behind), 'commit')} "
                           "behind the last fetch", _run_with("update")))
    return out


# --- all of it -------------------------------------------------------------------------------

CHECKS = {"python": check_python, "vault": check_vault, "rules": check_rules,
          "hooks": check_hooks, "alive": check_alive, "notes": check_notes,
          "state": check_state, "code": check_code}
_NEED_VAULT = ("rules", "alive", "notes", "state")


def _clean(f: Finding) -> Finding:
    """One line, masked. A fix keeps the home folder: `~` is not expanded in PowerShell."""
    return Finding(f.check, f.level, " ".join(logbook.scrub(f.text).split()),
                   " ".join(guard.redact(f.fix)[0].split()))


def run(notes_dir: Path) -> list[Finding]:
    findings = []
    for name, check in CHECKS.items():
        if name in _NEED_VAULT and not notes_dir.is_dir():
            continue
        try:
            findings += check(notes_dir)
        except Exception as e:  # noqa: BLE001 - the other checks still have to run
            findings.append(Finding(name, WARN, f"this check failed: {type(e).__name__}: "
                                    + guard.clip(str(e), 160)))
    return [_clean(f) for f in findings]


def failed(findings) -> bool:
    return any(f.level == FAIL for f in findings)


def format_report(findings) -> str:
    out = []
    for level in (FAIL, WARN):
        for f in findings:
            if f.level == level:
                out.append(f"{level} {f.check}: {f.text}")
                if f.fix:
                    out.append(f"  fix: {f.fix}")
    bad = {f.check for f in findings if f.level != INFO}
    if bad:
        fine = [name for name in CHECKS if name not in bad]
        if not (failed(findings) and "vault" in bad):  # without a vault some checks never ran
            out.append("OK: " + ", ".join(fine))
    else:
        out.append("OK: lore works.")
    return "\n".join(out + [f.text for f in findings if f.level == INFO])


def as_json(findings) -> str:
    return json.dumps([asdict(f) for f in findings], ensure_ascii=False)
