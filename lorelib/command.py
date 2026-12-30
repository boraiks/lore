"""How lore spells its own command line in the text it prints for agents.

A bare `python` is not safe to print: on Windows it can be the Microsoft Store alias, which
runs nothing, while the interpreter running lore right now is known to work. So printed
commands name that interpreter by its full path.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

LORE_PY = Path(__file__).resolve().parent.parent / "lore.py"


def _is_store_alias(path: str) -> bool:
    return "windowsapps" in path.replace("\\", "/").lower().split("/")


def python(executable: str | None = None, which=shutil.which) -> str:
    """The interpreter as a shell command that works in bash and PowerShell.

    A path with a space needs quotes, and PowerShell does not run a quoted path as it is, so
    a plain `python` is used there when it is a real one."""
    exe = sys.executable if executable is None else executable
    if not exe:
        return "python"
    path = Path(exe).as_posix()
    if " " not in path:
        return path
    found = which("python")
    return "python" if found and not _is_store_alias(found) else f'"{path}"'


def lore(rest: str = "") -> str:
    """`<python> <path>/lore.py <rest>`, ready to run from any folder."""
    path = LORE_PY.as_posix()
    if " " in path:
        path = f'"{path}"'
    return f"{python()} {path}" + (f" {rest}" if rest else "")
