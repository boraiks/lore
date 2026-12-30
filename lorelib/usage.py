"""Where the AI tokens go: counts from the clients' own transcripts, read on this machine.

Every request sends the whole conversation again, so the average context per request matters
more than any single answer. Only numbers, model names, tool names and short session ids leave
this module: no prompts, titles, paths or command text.

Counting rules, each one there because the files repeat themselves:
- A Claude Code message is written as several rows with the same id, and a resumed or forked
  session copies the old rows into its new file. An id counts once, with its largest usage, on
  the day of its first row. A tool_use id counts once too.
- Days are UTC, as in the files, so a day never changes its borders with the local time zone.
- Clients delete old transcripts, so .lore/state/usage.json keeps numbers per day, client and
  model. Any reading can miss a deleted file but never counts too much, so each number is a
  lower bound, and the larger of the saved and the new one is a lower bound as well. Taking it
  can therefore not count anything twice, however often a file is read.
"""

from __future__ import annotations

import json
import os
import re
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from concurrent.futures.process import BrokenProcessPool
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import digest, vault

DEFAULT_DAYS = 30
MAX_DAYS = 3650
MAX_PROCESSES = 6
POOL_MIN_BYTES = 64 * 1024 * 1024  # below this, starting processes takes longer than reading
TOP_TOOLS, TOP_SESSIONS, TOP_MODELS, TOP_WEEKS = 12, 5, 6, 9
STORE_VERSION = 1
FIELDS = ("requests", "input", "cache_write", "cache_read", "output")
NAMES = {"claude": "Claude Code", "codex": "Codex", "antigravity": "Antigravity"}

_DAY = re.compile(r"\d{4}-\d\d-\d\d")
_NAME = re.compile(r"[\w.:\-]{1,90}")
_SESSION = re.compile(r"[0-9a-f]{8}(?:-|$)")
_LORE = re.compile(r"\blore\.py[\"']?\s+([a-z]+)\b")
# Text piped into a command (a note body, a script) may mention lore commands without running
# them: bash heredocs, keeping the rest of their first line, and PowerShell here-strings.
_HEREDOC = re.compile(r"(<<-?\s*[\"']?(\w+)[\"']?[^\n]*\n).*?^\s*\2\b", re.S | re.M)
_HERE_STRING = re.compile(r"@([\"'])\r?\n.*?^\1@", re.S | re.M)


# --- reading one file (runs in a worker process, so it returns plain data) -------------------

def _rows(path: Path, *needles: bytes):
    """Rows that contain one of the needles. Most lines are skipped without parsing them,
    which is what makes gigabytes readable in seconds."""
    with open(path, "rb") as f:
        for line in f:
            if needles and not any(n in line for n in needles):
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                yield row


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _blocks(content) -> list:
    return [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []


def _number(value) -> int:
    return value if isinstance(value, int) and value > 0 else 0


def _name(value) -> str:
    """A model or tool name as it is; anything that does not look like one is not shown."""
    return value if isinstance(value, str) and _NAME.fullmatch(value) else "other"


def _short_id(session: str) -> str:
    """Files are named by session id; a file someone named by hand is not shown by name."""
    return session[:8] if _SESSION.match(session) else "unnamed"


def lore_commands(command) -> tuple:
    """The word after each lore.py in a shell command; unknown words are dropped later."""
    if not isinstance(command, str) or "lore.py" not in command:
        return ()
    command = _HERE_STRING.sub("", _HEREDOC.sub(r"\1", command))
    return tuple(_LORE.findall(command))


def _text_size(content) -> int:
    """Characters of a tool result; images are left out, their data is not text."""
    if isinstance(content, str):
        return len(content)
    return sum(len(b["text"]) for b in _blocks(content)
               if b.get("type") == "text" and isinstance(b.get("text"), str))


def read_claude(path: Path) -> dict:
    path = Path(path)
    nested = "subagents" in path.parts
    session = path.parts[path.parts.index("subagents") - 1] if nested else path.stem
    requests, tools, results, last = {}, {}, {}, ""
    for row in _rows(path, b'"assistant"', b'"tool_result"'):
        message, ts = _dict(row.get("message")), str(row.get("timestamp") or "")
        last = max(last, ts)
        if row.get("type") == "user":
            for block in _blocks(message.get("content")):
                if block.get("type") == "tool_result":
                    results[str(block.get("tool_use_id"))] = (_text_size(block.get("content")),
                                                              bool(block.get("is_error")))
            continue
        if row.get("type") != "assistant" or not message.get("id"):
            continue
        mid = str(message["id"])
        usage = _dict(message.get("usage"))
        tokens = tuple(_number(usage.get(k)) for k in (
            "input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens",
            "output_tokens"))
        old = requests.get(mid)
        requests[mid] = (min(ts, old[0]) if old else ts, _name(message.get("model")),
                         max(tokens, old[2], key=sum) if old else tokens,
                         nested or bool(row.get("isSidechain")))
        for block in _blocks(message.get("content")):
            if block.get("type") == "tool_use":
                tools[str(block.get("id"))] = (
                    _name(block.get("name")), mid,
                    lore_commands(_dict(block.get("input")).get("command")))
    return {"session": session, "last": last, "requests": requests, "tools": tools,
            "results": results}


def read_codex(path: Path) -> dict:
    """Codex counts cached tokens inside input_tokens; here they are taken apart. Newer files
    have one record per response with an id; older ones only running totals, where a repeated
    total is the same response reported again."""
    path = Path(path)
    session, model = path.stem, "other"
    records, totals, tools, seen = {}, {}, [], None
    for row in _rows(path):
        payload, ts = _dict(row.get("payload")), str(row.get("timestamp") or "")
        kind = payload.get("type")
        if row.get("type") == "session_meta":
            session = str(payload.get("id") or session)
        elif row.get("type") == "turn_context":
            model = _name(payload.get("model"))
        elif row.get("type") == "token_usage_record" and payload.get("response_id"):
            records[str(payload["response_id"])] = (
                ts, _name(payload["model"]) if payload.get("model") else model,
                _codex_tokens(payload.get("usage")))
        elif kind == "token_count":
            info = _dict(payload.get("info"))
            total = _dict(info.get("total_token_usage"))
            if total and total != seen:
                seen = total
                totals[f"{session}:{len(totals)}"] = (ts, model,
                                                      _codex_tokens(info.get("last_token_usage")))
        elif row.get("type") == "response_item" and kind in (
                "function_call", "custom_tool_call", "local_shell_call", "web_search_call"):
            tools.append(ts)
    return {"session": session, "requests": records or totals, "tools": tools, "untold": []}


def _codex_tokens(usage) -> tuple:
    usage = _dict(usage)
    total, read, write = (_number(usage.get(k)) for k in (
        "input_tokens", "cached_input_tokens", "cache_write_input_tokens"))
    return max(0, total - read - write), write, read, _number(usage.get("output_tokens"))


def read_antigravity(path: Path) -> dict:
    """Newer Antigravity versions write token numbers on most answers, older ones on none; the
    answers without them are kept apart, so the report can say how much is missing. A step
    number returns after the user goes back, so the time is part of the key."""
    path = Path(path)
    session = path.parent.parent.parent.name
    requests, tools, untold = {}, [], []
    for row in _rows(path):
        ts, calls = str(row.get("created_at") or ""), row.get("tool_calls")
        if isinstance(calls, list):
            tools += [ts] * len(calls)
        if "input_tokens" in row:
            tokens = (_number(row.get("input_tokens")), 0, _number(row.get("cache_read_tokens")),
                      _number(row.get("output_tokens")))
            requests[(ts, str(row.get("step_index")), tokens)] = (
                ts, _name(row["model"]) if row.get("model") else "unnamed", tokens)
        elif row.get("type") == "PLANNER_RESPONSE":
            untold.append(ts)
    return {"session": session, "requests": requests, "tools": tools, "untold": untold}


READERS = {"claude": read_claude, "codex": read_codex, "antigravity": read_antigravity}
PATTERNS = {"claude": "**/*.jsonl", "codex": "**/rollout-*.jsonl",
            "antigravity": "brain/*/.system_generated/logs/transcript.jsonl"}


def _read(job: tuple):
    client, path = job
    try:
        return client, READERS[client](Path(path))
    except OSError:
        return client, None


# --- all files --------------------------------------------------------------------------------

def find_files(where: dict, since: str) -> list:
    """(client, path, size), largest first so no process is left with a big one at the end. A
    file last written before the range cannot hold a row in it."""
    start = datetime.fromisoformat(since + "T00:00:00+00:00").timestamp() if since else 0
    found = []
    for client, roots in where.items():
        for root in roots:
            for path in Path(root).glob(PATTERNS[client]):
                try:
                    stat = path.stat()
                except OSError:
                    continue
                if stat.st_mtime >= start:
                    found.append((client, str(path), stat.st_size))
    return sorted(found, key=lambda f: -f[2])


def processes(files: list) -> int:
    if sum(size for _, _, size in files) < POOL_MIN_BYTES:
        return 1
    return max(1, min(MAX_PROCESSES, (os.cpu_count() or 1) // 2, len(files)))


def read_all(files: list, workers: int | None = None):
    """Yields (client, data) in any order. Where processes cannot start or break off, the files
    still missing are read here instead."""
    jobs = {i: (client, path) for i, (client, path, _) in enumerate(files)}
    workers = processes(files) if workers is None else workers
    if workers > 1:
        try:
            with ProcessPoolExecutor(workers) as pool:
                futures = {pool.submit(_read, job): i for i, job in jobs.items()}
                for future in as_completed(futures):
                    result = future.result()
                    del jobs[futures.pop(future)]
                    yield result
        except (BrokenProcessPool, OSError, ImportError, RuntimeError):
            pass
    for job in list(jobs.values()):
        yield _read(job)


@dataclass
class Claude:
    """All Claude Code files merged by id."""
    requests: dict = field(default_factory=dict)  # id -> (time, model, tokens, subagent)
    owners: dict = field(default_factory=dict)    # id -> (last row of the file, session)
    tools: dict = field(default_factory=dict)     # id -> (name, request id, lore commands)
    results: dict = field(default_factory=dict)   # tool id -> (characters, error)

    def add(self, data: dict) -> None:
        owner = (data["last"], data["session"])
        for mid, new in data["requests"].items():
            old = self.requests.get(mid)
            self.requests[mid] = new if old is None else (
                min(old[0], new[0]), old[1], max(old[2], new[2], key=sum), old[3] and new[3])
            # A copied request belongs to the session that ended first: the one copied from.
            self.owners[mid] = min(owner, self.owners.get(mid, owner))
        self.tools.update(data["tools"])
        self.results.update(data["results"])


@dataclass
class Other:
    """Codex or Antigravity: sessions, tool calls, and tokens where the files hold them."""
    requests: dict = field(default_factory=dict)
    sessions: set = field(default_factory=set)
    tools: int = 0
    untold: int = 0
    untold_last: str = ""

    def add(self, data: dict, since: str) -> None:
        self.requests.update(data["requests"])
        calls = [ts for ts in data["tools"] if _in_range(ts, since)]
        untold = [ts for ts in data["untold"] if _in_range(ts, since)]
        self.tools += len(calls)
        self.untold += len(untold)
        self.untold_last = max([self.untold_last, *(ts[:10] for ts in untold)])
        if calls or untold or any(_in_range(r[0], since) for r in data["requests"].values()):
            self.sessions.add(data["session"])


def _in_range(ts: str, since: str) -> bool:
    return bool(_DAY.match(ts)) and ts[:10] >= since


# --- numbers per day, kept in the vault -------------------------------------------------------

def store_path() -> Path:
    return vault.STATE_DIR / "usage.json"


def load_store(path: Path) -> dict | None:
    """(day, client, model) -> numbers. None: the file is there but not understood, so it must
    not be overwritten."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("version") != STORE_VERSION:
        return None
    out = {}
    try:
        for day, clients in data["days"].items():
            for client, models in clients.items():
                for model, row in models.items():
                    if (len(row) != len(FIELDS) or not _DAY.fullmatch(day)
                            or any(type(n) is not int or n < 0 for n in row)):
                        return None
                    out[(day, client, model)] = tuple(row)
    except (KeyError, AttributeError, TypeError):
        return None
    return out


def save_store(path: Path, daily: dict) -> None:
    days: dict = {}
    for (day, client, model), row in sorted(daily.items()):
        days.setdefault(day, {}).setdefault(client, {})[model] = list(row)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps({"version": STORE_VERSION, "days": days}) + "\n",
                   encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def merge_daily(saved: dict, fresh: dict) -> dict:
    """The larger number of the two, never the sum; see the top of this file."""
    zero = (0,) * len(FIELDS)
    return {key: tuple(map(max, saved.get(key, zero), fresh.get(key, zero)))
            for key in saved.keys() | fresh.keys()}


def _daily(client: str, requests, since: str) -> dict:
    out: dict = {}
    for ts, model, tokens in requests:
        if _in_range(ts, since) and sum(tokens):
            _add(out, (ts[:10], client, model), (1, *tokens))
    return out


def _add(table: dict, key, row) -> None:
    table[key] = tuple(map(sum, zip(table.get(key, (0,) * len(row)), row)))


# --- the report -------------------------------------------------------------------------------

def _table(row) -> dict:
    out = dict(zip(FIELDS, row))
    out["total"] = sum(row[1:])
    out["context"] = round(sum(row[1:4]) / row[0]) if row[0] else 0
    return out


def _grouped(daily: dict, key) -> dict:
    groups: dict = {}
    for k, row in daily.items():
        _add(groups, key(*k), row)
    return {k: _table(row) for k, row in groups.items()}


def _week(day: str) -> str:
    """The Monday of that week."""
    date = datetime.strptime(day, "%Y-%m-%d")
    return (date - timedelta(days=date.weekday())).strftime("%Y-%m-%d")


def _by_total(groups: dict) -> dict:
    return dict(sorted(groups.items(), key=lambda g: (-g[1]["total"], g[0])))


def _claude_details(claude: Claude, since: str, commands) -> dict:
    """What only the files can tell: chains, sessions, tools and lore's own share."""
    chains, sessions, largest = {}, {}, Counter()
    ids = {mid: r for mid, r in claude.requests.items() if _in_range(r[0], since) and sum(r[2])}
    first = {}
    for mid, (ts, _, tokens, sub) in ids.items():
        session = claude.owners[mid][1]
        _add(chains, "subagents" if sub else "main", (1, *tokens))
        _add(sessions, session, (1, *tokens))
        first[session] = min(first.get(session, ts), ts)
        largest[session] = max(largest[session], sum(tokens[:3]))

    tools, lore, only = {}, Counter(), {}
    for tid, (name, mid, words) in claude.tools.items():
        if mid not in ids:
            continue
        size, error = claude.results.get(tid, (0, False))
        _add(tools, name, (1, size, int(error)))
        words = [w for w in words if w in commands]
        lore.update(words)
        only[mid] = only.get(mid, True) and bool(words)
    alone = [ids[mid][2] for mid, yes in only.items() if yes]
    text = sum(t[1] for t in tools.values()) or 1
    heavy = sorted(sessions, key=lambda s: (-sum(sessions[s][1:]), s))[:TOP_SESSIONS]
    return {
        "chains": {k: _table(chains[k]) for k in ("main", "subagents") if k in chains},
        "sessions": len(sessions),
        "tool_calls": sum(t[0] for t in tools.values()),
        "tool_names": len(tools),
        "tools": [{"name": n, "calls": c, "text_share": round(100 * size / text, 1), "errors": e}
                  for n, (c, size, e) in sorted(tools.items(), key=lambda t: (-t[1][0], t[0]))
                  [:TOP_TOOLS]],
        "heaviest": [{"session": _short_id(s), "started": first[s][:10], "requests": sessions[s][0],
                      "tokens": sum(sessions[s][1:]), "largest_context": largest[s]}
                     for s in heavy],
        "lore": {"commands": dict(lore.most_common()), "only_requests": len(alone),
                 "only_tokens": sum(map(sum, alone))},
    }


def collect(days: int = DEFAULT_DAYS, commands=(), where: dict | None = None,
            store: Path | None = None, now: datetime | None = None,
            workers: int | None = None) -> dict:
    """Reads the files, updates the saved daily numbers and returns the report as data."""
    today = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    since = (today - timedelta(days=min(days, MAX_DAYS) - 1)).strftime("%Y-%m-%d") if days else ""
    where, store = where or digest.roots(), store or store_path()
    claude, others = Claude(), {c: Other() for c in where if c != "claude"}
    unreadable = 0
    for client, data in read_all(find_files(where, since), workers):
        if data is None:
            unreadable += 1
        elif client == "claude":
            claude.add(data)
        else:
            others[client].add(data, since)

    fresh = _daily("claude", (r[:3] for r in claude.requests.values()), since)
    for client, other in others.items():
        fresh.update(_daily(client, other.requests.values(), since))
    saved, history = load_store(store), "saved"
    if saved is None:
        history = "unreadable"
    else:
        try:
            save_store(store, merge_daily(saved, fresh))
        except OSError:
            history = "not saved"
    daily = merge_daily({k: v for k, v in (saved or {}).items() if k[0] >= since}, fresh)

    details = _claude_details(claude, since, commands)
    clients = _grouped(daily, lambda day, client, model: client)
    for client in where:
        other = others.get(client)
        seen = details["sessions"] if other is None else len(other.sessions)
        if not seen and client not in clients:
            continue
        row = clients.setdefault(client, _table((0,) * len(FIELDS)))
        row["sessions"] = seen
        row["tool_calls"] = details["tool_calls"] if other is None else other.tools
        if other is not None and other.untold:
            row["answers_without_tokens"] = other.untold
            row["last_without_tokens"] = other.untold_last
    report = {
        "since": since or min((k[0] for k in daily), default=""),
        "until": today.strftime("%Y-%m-%d"),
        "clients": _by_total(clients),
        "models": _by_total(_grouped(daily, lambda day, client, model: model)),
        "weeks": dict(sorted(_grouped(daily, lambda day, client, model: _week(day)).items())),
        **{k: details[k] for k in ("chains", "tool_names", "tools", "heaviest", "lore")},
        "days_from_history": len({k[0] for k, row in daily.items() if row != fresh.get(k)}),
        "history": history, "unreadable_files": unreadable,
    }
    report["observations"] = observations(report)
    return report


def observations(report: dict) -> list:
    """At most two, the most useful first, and only what the numbers show."""
    out = []
    total = report["clients"].get("claude", {})
    main = report["chains"].get("main")
    if main and main["context"] >= 50_000 and total["cache_read"] > total["total"] / 2:
        out.append(f"Main sessions average {short(main['context'])} tokens per request, and "
                   f"{_share(total['cache_read'], total['total'])} of Claude Code's tokens is "
                   "conversation read again; a new session after finished work saves most.")
    heavy = report["heaviest"]
    if len(heavy) > 1 and total["total"] and heavy[0]["tokens"] > total["total"] / 5:
        out.append(f"One session ({heavy[0]['session']}) used "
                   f"{_share(heavy[0]['tokens'], total['total'])} of the Claude Code tokens.")
    top = max(report["tools"], key=lambda t: t["text_share"], default=None)
    if top and top["text_share"] >= 30:
        out.append(f"{top['name']} brings in {top['text_share']:.0f}% of all tool output, which "
                   "stays in the conversation; shorter output keeps every later request smaller.")
    return out[:2]


# --- text -------------------------------------------------------------------------------------

def short(n: int) -> str:
    for size, unit in ((1e9, "B"), (1e6, "M"), (1e3, "k")):
        if n >= size:
            return f"{n / size:.1f}{unit}"
    return str(n)


def _share(part: int, whole: int) -> str:
    return f"{100 * part / whole:.1f}%" if whole else "0%"


def _tokens(t: dict) -> str:
    return (f"{short(t['total'])} = input {short(t['input'])}, cache write "
            f"{short(t['cache_write'])}, cache read {short(t['cache_read'])}, output "
            f"{short(t['output'])}")


def _tool(name: str) -> str:
    """mcp__server__tool as server/tool."""
    return name[5:].replace("__", "/", 1) if name.startswith("mcp__") else name


def _pack(items: list, per_line: int) -> list:
    return ["  " + "; ".join(items[i:i + per_line]) for i in range(0, len(items), per_line)]


def format_report(report: dict) -> str:
    if not report["clients"]:
        return "No transcripts in this range."
    lines = [f"Token usage {report['since']} to {report['until']} (UTC days; context = tokens "
             "sent per request)"]
    for client, t in report["clients"].items():
        lines.append(f"{NAMES.get(client, client)}: {t['sessions']} sessions, "
                     f"{t['requests']:,} requests, {t['tool_calls']:,} tool calls")
        if t["total"]:
            lines.append(f"  tokens {_tokens(t)}")
        for name, c in report["chains"].items() if client == "claude" else ():
            lines.append(f"  {name}: {c['requests']:,} requests, average context "
                         f"{short(c['context'])}, tokens {short(c['total'])}")
    total = sum(t["total"] for t in report["clients"].values())
    models = list(report["models"].items())
    lines.append("Models (tokens, share, requests, average context):")
    lines += _pack([f"{name} {short(t['total'])} {_share(t['total'], total)} {t['requests']:,} "
                    f"{short(t['context'])}" for name, t in models[:TOP_MODELS]], 2)
    if len(models) > TOP_MODELS:
        lines.append(f"  +{len(models) - TOP_MODELS} more, "
                     f"{short(sum(t['total'] for _, t in models[TOP_MODELS:]))}")
    weeks = list(report["weeks"].items())[-TOP_WEEKS:]
    lines.append("Weeks from Monday (tokens, requests)"
                 + (f", last {TOP_WEEKS}:" if len(report["weeks"]) > TOP_WEEKS else ":"))
    lines += _pack([f"{day} {short(t['total'])} {t['requests']:,}" for day, t in weeks], 3)
    lines += _claude_lines(report)
    lines += _notes(report)
    lines += [f"NOTE: {text}" for text in report["observations"]]
    return "\n".join(lines)


def _claude_lines(report: dict) -> list:
    if not report["chains"]:
        return []
    lines = [f"Claude Code tools (calls, share of result text, errors), top "
             f"{len(report['tools'])} of {report['tool_names']}:"]
    lines += _pack([f"{_tool(t['name'])} {t['calls']:,} {t['text_share']}% {t['errors']:,}"
                    for t in report["tools"]], 3)
    lines.append("Heaviest sessions (start, requests, tokens, largest context):")
    lines += [f"  {s['session']} {s['started']} {s['requests']:,} {short(s['tokens'])} "
              f"{short(s['largest_context'])}" for s in report["heaviest"]]
    lore = report["lore"]
    if lore["commands"]:
        names = ", ".join(f"{name} {n}" for name, n in lore["commands"].items())
        whole = report["clients"]["claude"]["total"]
        lines += [f"lore commands: {names}",
                  f"  requests that only ran lore: {lore['only_requests']:,}, "
                  f"{short(lore['only_tokens'])} tokens "
                  f"({_share(lore['only_tokens'], whole)} of Claude Code)"]
    return lines


def _notes(report: dict) -> list:
    """What the numbers leave out."""
    lines = []
    for client, t in report["clients"].items():
        if t.get("answers_without_tokens"):
            lines.append(f"Not counted: {t['answers_without_tokens']:,} {NAMES[client]} answers "
                         f"without token numbers in their file (last {t['last_without_tokens']}).")
    lines.append("Not counted: other devices, cloud and web chats, and transcripts deleted "
                 "before the first run.")
    if report["days_from_history"]:
        lines.append(f"{report['days_from_history']} days use saved numbers for deleted "
                     "transcripts; sessions, chains and tools do not include those.")
    if report["history"] != "saved":
        lines.append(f"WARNING: the daily numbers in .lore/state/usage.json are "
                     f"{report['history']}; the file was left as it is.")
    if report["unreadable_files"]:
        lines.append(f"WARNING: {report['unreadable_files']} files could not be read.")
    return lines


def render(report: dict, as_json: bool = False) -> str:
    return json.dumps(report, ensure_ascii=False) if as_json else format_report(report)
