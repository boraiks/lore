<div align="center">

# lore

### A second brain your AI agents share.

**Plain Markdown notes, opened in Obsidian, kept by Claude Code, Codex and Antigravity.**

[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)
![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue)
![Dependencies: none](https://img.shields.io/badge/dependencies-none-brightgreen)
![Network: none](https://img.shields.io/badge/network-none-brightgreen)

[Quick start](#quick-start) · [What you can say](#what-you-can-say) · [FAQ](#faq) · [Full guide](docs/guide.md)

<img src="docs/session-loop.svg" alt="One session: at the start the agent reads me.md; while working it searches the notes; at the end the hook reminds once; a small background agent writes the record; lasting facts go to the project's note. The next session, in any client, starts from there." width="860">

</div>

You switch between AI clients; your memory should not care. lore keeps one folder of notes that every client reads and writes the same way. You only talk: the agent searches the notes when it needs them and leaves a short, linked record when real work is done.

- **Yours.** Markdown files on your computer. No database, no server, no network, no model calls.
- **Light.** Agents search instead of loading everything, and a long note is searched inside, not opened.
- **Private.** Every write passes a secret filter, and hooks act only in folders you allow.
- **Turkish-aware.** `mülakatlar` finds a note that says `Mülakatı`. Other languages match by word.

## Quick start

You need Python 3.9+, git and [Obsidian](https://obsidian.md).

1. Create a vault in Obsidian, or pick one you have.
2. Open that same folder in Claude Code, Codex or Antigravity.
3. Paste this, in any language:

```text
Read https://github.com/boraiks/lore/blob/main/INSTALL.md and set up lore with this folder as my vault.
Keep every note that is already here, and install the session hooks too.
At the end, save a test note and read it back so we can check it together.
```

The agent sets everything up, asks a few short questions about you, and tests it. In Codex, approve the hooks once with `/hooks`.

> [!IMPORTANT]
> Open your AI client in the vault from then on. Sessions in other folders are not remembered, unless you [allow a project folder](docs/guide.md#working-in-your-project-folders).

## What you can say

| You say | The agent |
|---|---|
| "Do you remember the Acme interview?" | searches the notes and opens only what matches |
| "Note this: ..." | writes a linked note |
| "Save" | records what was done, decided and left open |
| "Don't save this session" | records nothing |
| "From now on, keep answers short" | remembers it in every client |
| "Organize the memory" | tidies tags and folders; "undo that" takes it back |
| "Is lore working?" | checks the setup and names each fix |
| "Where do my tokens go?" | counts them by model, week and tool |
| "Update lore" | gets the new version; your notes stay as they are |

You can also say nothing. A long session without a record gets one on its own, and when a conversation grows very long, the agent suggests a fresh one.

## Two folders

| | `lore` | your vault |
|---|---|---|
| **Holds** | the code from this repository | your notes |
| **Changed by** | updates | you and your agents |
| **Personal data** | never | only here |

## FAQ

<details>
<summary><b>Does my data leave my computer?</b></summary>
<br>

Not through lore: it makes no network calls and calls no models. Your AI client still sends what it reads to its own provider, as in any conversation. An update is a `git pull` that only downloads code.
</details>

<details>
<summary><b>How many tokens does it cost?</b></summary>
<br>

Under 2,000 for the rules in each session, plus your short `me.md`. Everything else is paid only when used.
</details>

<details>
<summary><b>Can I use a vault I already have?</b></summary>
<br>

Yes. lore adds only what is missing. Your notes and Obsidian settings stay as they are.
</details>

<details>
<summary><b>Something does not work?</b></summary>
<br>

Ask "is lore working?", or run `python lore.py doctor` in the code folder. It names each problem with its fix.
</details>

Commands, settings, hooks, manual setup and everything else: **[the full guide](docs/guide.md)**.

## Contributing

Run `python -m unittest discover -s tests -t .` before every push. Next steps are in the [roadmap](ROADMAP.md).

Made by **Bora** ([@boraiks](https://github.com/boraiks)): design, requirements and testing. **Claude** (Anthropic, via Claude Code) wrote most of the code, tests and documentation. Search benchmark data: [avenoxbeyin](https://github.com/avenoxai/avenoxbeyin) (MIT).

License: [MIT](LICENSE)
