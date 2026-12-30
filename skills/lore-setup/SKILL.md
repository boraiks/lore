---
name: lore-setup
description: Set up or update lore - the vault folder, rules, skills and session hooks. Use when the user asks to set up the folders or the hooks, or to update lore, in any language.
---
<!-- Source: skills/lore-setup/SKILL.md in the lore code. `lore.py update` refreshes this copy; edits here block its updates. -->
# lore-setup

Rules and details are in AGENTS.md and the README.

- **Folders**: for the personal vault, `python {{LORE}}/lore.py home <folder>` (without a folder it shows the current one). It creates `inbox`, `sessions`, `me.md`, the rules and skills; it never touches existing notes. Areas the user wants: `python {{LORE}}/lore.py area add <name> ["<what goes there>"]`; `area list` shows existing and suggested ones.
- **Update**: `python {{LORE}}/lore.py update`. It pulls the new code and refreshes this vault's rules and skills, keeping files the user edited. If `git pull` fails, show the message and stop; never discard local changes. It also completes the hooks that are already installed; pass on its `HOOKS:` lines.
- **Hooks**: the first `home` installs them (`--no-hooks` leaves them out) and `update` keeps them complete. For a client that has none: `python {{LORE}}/lore.py wire --apply --only <client>` when the user wants them; without `--apply` it is a dry run. In Codex, new or changed hooks must be approved with `/hooks`.
