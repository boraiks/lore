#!/usr/bin/env python3
"""Entry point: python lore.py <seed|recall|jot|mesh> ..."""

import sys


def main():
    args = sys.argv[1:]
    if args[:1] == ["hook"] and len(args) in (2, 3) and not args[1].startswith("-"):
        # Runs on every message, so the other commands are not loaded.
        from lorelib import hook
        return hook.main(*args[1:])
    from lorelib import cli
    return cli.main()


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
