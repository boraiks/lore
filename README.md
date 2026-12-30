<div align="center">

# lore

### A second brain your AI agents share.

**Plain Markdown, opened in Obsidian, kept by Claude Code, Codex and Antigravity. Nothing leaves your computer.**

[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)
![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue)
![Dependencies: none](https://img.shields.io/badge/dependencies-stdlib%20only-brightgreen)
![Network: none](https://img.shields.io/badge/network-none-brightgreen)
![Clients](https://img.shields.io/badge/clients-Claude%20Code%20%7C%20Codex%20%7C%20Antigravity-8A2BE2)

[Quick start](#quick-start) · [How a session goes](#how-a-session-goes) · [Two folders](#two-folders) · [Day to day](#day-to-day) · [Project folders](#working-in-your-project-folders) · [Commands](#commands) · [FAQ](#faq)

<img src="docs/two-folders.svg" alt="Two folders: lore holds the code and updates from GitHub; lore-vault holds your notes and is opened in Obsidian. Claude Code, Codex and Antigravity work in the vault and run lore.py." width="860">

</div>

> [!IMPORTANT]
> lore is **two folders**. `lore` is the code from this repository: it takes every update and holds nothing of yours. `lore-vault` is your notes: it never enters this repository, and no update rewrites it.

You switch between AI clients; your memory should not care. lore keeps one vault of Markdown notes that every client reads and writes the same way. Agents search it instead of loading it whole, and at the end of real work they leave a short, linked record of what happened.

- **Plain files, nothing else.** Python standard library only. No database, embeddings, server, network or model calls. Your notes are Markdown you can open, grep and back up.
- **The agent writes the outcome.** When meaningful work is done, the agent that knows the conversation records 3-8 linked lines: what was done, what was decided and why, what is open, what comes next. Hooks never write notes; they remind once.
- **Private by design.** Every write passes a secret filter. Hooks act only inside folders you allow, private folders and sessions are skipped, and a test fails if machine details ever leak into this repository.
- **Turkish-aware.** Search tolerates Turkish suffixes (`mülakatlar` finds a note saying `Mülakatı`), and the secret filter knows Turkish ID and phone numbers. Every other language works with plain matching.

## Quick start

1. In Obsidian, create a new vault (or pick an existing one). This folder becomes your `lore-vault`; it can live anywhere. Note that **Create new vault** makes a new folder, named after the vault, *inside* the location you pick: for `C:\lore-vault`, name it `lore-vault` and pick `C:\` as the location.
2. Open that same folder, the one holding Obsidian's hidden `.obsidian` folder, in your AI client (Claude Code, Codex or Antigravity). Open this folder every time you want a session remembered: sessions started anywhere else do not know about lore.
3. Paste this message, in any language you like:

```text
Read https://github.com/boraiks/lore/blob/main/INSTALL.md and set up lore with this folder as my vault.
Keep every note that is already here, and install the session hooks too.
At the end, save a test note and read it back so we can check it together.
```

The agent does the rest:

| Step | What happens |
|---|---|
| Check | Python and git are there. |
| Code | lore is cloned into its own folder in your home folder (`~/lore`), apart from your notes. |
| Vault and hooks | Your folder gets lore's rules, skills and Obsidian starter settings; nothing already there is touched. The session hooks go into the settings of the clients you use, after a backup. If your client's safety check blocks that, the agent gives you the one command to run yourself. Rather no hooks? Say so in the message. |
| Intro | A few short questions (you can skip any): what you use the memory for, what you work on, how you like answers. Only the areas you choose are created; your answers go to `me.md`. If setup misses it, the next session asks. |
| Last steps | You choose whether lore also works in your project folders. In Codex, approve the hooks once with `/hooks`: Codex asks for this itself, and no tool can do it for you. |
| Test | The tests run, and a test note is saved and read back. |

Prefer to do it by hand? See [Manual setup](#manual-setup).

## How a session goes

<div align="center">
<img src="docs/session-loop.svg" alt="One session: at the start the agent reads me.md; while working it searches the notes; at the end the hook reminds once; a small background agent writes the record; lasting facts go to the project's note. The next session, in any client, starts from there." width="860">
</div>

You only talk. The agent reads who you are, searches instead of loading everything, and when real work is done a short record and the lasting facts are written for you. Three things you can say at any time:

| Say | What it does |
|---|---|
| "Save" | writes the record now instead of at the end |
| "Don't save this" | marks the session private: no record, no summary, no log |
| "Do you remember ...?" | searches the notes and opens only what matches |

## Two folders

|   | `lore` | `lore-vault` |
|---|---|---|
| **What it is** | the code: `lore.py`, rules, skills, tests | your notes: Markdown, `me.md`, your areas |
| **Where it comes from** | cloned from this repository | the folder you chose at setup |
| **What changes it** | updates (`git pull`) | you and your agents |
| **Personal data** | never | yes, and only here |
| **You open it in** | nothing; you never need to | Obsidian and your AI client |
| **Default place** | `~/lore` (Windows: `%USERPROFILE%\lore`) | anywhere you like |

**How do they find each other?** Setup writes down each folder's full path, so nothing is hard-coded and no drive letter is assumed:
- The vault's `AGENTS.md` and skills hold the path to the code, so an agent working in the vault knows which `lore.py` to run.
- `~/.lore.json` holds the path to the vault (written by `lore.py home`; the `LORE_HOME` environment variable overrides it), so the code knows where your notes are.
- The hooks in your clients' settings call the code's `lore.py`.

There is no server, no sync and nothing running in the background. Moved a folder? For the vault, run `python <lore>/lore.py home <new path>`. For the code, run `python <new path>/lore.py update --no-pull` to rewrite the path in the vault, then `lore.py wire` to see the hook change.

<details>
<summary><b>What is inside the vault</b></summary>

```
lore-vault/
├── home.md            home page
├── me.md              about you: what agents should know first (read at every session start)
├── inbox/             notes without an area yet (always there)
├── sessions/          session outcomes, written by seal (always there)
├── career/            an area you chose: a folder with a note of its own name (career/career.md)
├── ...                any other areas you chose: courses, ideas, research, personal, work, fitness, ...
├── _templates/        Obsidian template with lore's note header
├── AGENTS.md          lore's rules for agents, with the path to the code filled in
├── CLAUDE.md, GEMINI.md  point Claude Code and Gemini clients to AGENTS.md
├── .claude/skills/    skills for Claude Code
├── .agents/skills/    skills for Antigravity and Codex
└── .lore/             logs, session log, settings, list of installed files (hidden)
```

</details>

## Day to day

After setup there is nothing to run. Keep the vault open in Obsidian, open the same folder in your AI client, and talk:

| You say (in any language) | The agent |
|---|---|
| "Do you remember the Acme interview?" | searches with `recall` (the topic plus close words, since search matches words, not meaning) and opens only the matching notes |
| "Note this: ..." | writes a note with `jot`, linked to a related one |
| "Save" / "Wrap up" | records the session outcome with `seal` |
| *(a long session ends without a record)* | a background subagent reads a short digest of the transcript and writes the record, with a Details section; sessions missed earlier are picked up the same way at the start of the next session |
| *(the conversation grows past 150,000 tokens)* | records the outcome at a good stopping point and suggests a new session, since every request reads the whole conversation again |
| "Is lore working?" | runs `doctor` and names each problem with its fix |
| "Where do my tokens go?" | runs `usage` and sums up the counts |
| "Check the memory" | runs `mesh` and suggests fixes without touching anything |
| "Organize the memory" | reads a short inventory and tidies up on its own: merges `fitness` into `spor`, adds `spor` to notes tagged `antrenman` and keeps it, opens a `spor` area, moves the inbox notes there; then tells you what it did |
| "Undo that" | reverts the whole tidy-up with `undo` (notes you changed since are left alone) |
| "Don't save this session" | marks it private; nothing is recorded |
| "Remember that I prefer short answers" | updates `me.md`, which every session reads first |
| "From now on, use - instead of a long dash" | saves it to `me.md` at once with `me --add`, so Claude Code, Codex and Antigravity all follow it |
| "Update lore" | pulls the new code and refreshes the vault's rules ([Updating](#updating)) |
| *(three training notes pile up in inbox)* | suggests a `fitness` area in one sentence and creates it only if you agree |

Long session and no outcome yet? The hook reminds the agent once, right before it stops. Notes the agent writes show up in Obsidian at once.

### Working in your project folders

<div align="center">
<img src="docs/project-folders.svg" alt="In the vault lore is always active. In a project folder you allowed with scope add, Claude Code and Codex sessions get a short brief at their start. Anywhere else lore leaves no trace. Notes and records always land in the vault." width="860">
</div>

By default lore is active only in sessions opened in the vault. To use it from a project folder too, allow that folder (subfolders included):

    python lore.py scope add ~/projects

From then on, a Claude Code or Codex session opened anywhere under that folder starts with a short brief (about 250 tokens): where the memory is, to read `me.md`, to search the project's notes, and to record the outcome at the end. The reminder and the automatic summary work there as in the vault, and the session note is tagged with the folder's name. Folders you did not allow stay untouched: no brief, no log line. `lore.py scope list` shows the allowed folders, `scope remove` takes one back. Antigravity has no session-start hook, so there the vault is still the place to open.

### Knowledge: what we know

<div align="center">
<img src="docs/where-things-live.svg" alt="me.md holds who you are. An area note lists the notes in its area. A project's main note holds what we know, in a Knowledge section fed by session notes. Session notes hold what happened. inbox holds notes without a home yet." width="860">
</div>

Session notes tell what happened; a project's main note tells what we know. Its `## Knowledge` section grows one line at a time, each line linked to the session it came from:

```
## Knowledge
- Holes are 3 mm, numbers 8 mm tall, at least 4 mm from the bottom. ([[sessions/2026-10-21-claude-fusion360slicebot-handoff]])
- ~~Render from Bash~~ (outdated 2026-10-25) ([[sessions/2026-10-24-claude-why-shorts]])
```

After each session the summarizing subagent adds what was learned (in the same `seal` call) and strikes what stopped being true; nothing is deleted, and `undo` reverts it. When a long section has gathered many struck lines, `know <note> --archive` moves them to a linked archive note. Rules for one project ("in my videos always ...") live there too, so `me.md` stays short. And every area note lists its notes, newest first, kept up to date by lore, so an area never looks empty in Obsidian.

### Areas are yours

Not everyone studies or hunts for jobs, so lore forces no topics on you. It creates only `inbox` and `sessions`, the two areas it needs itself. Everything else is your choice:
- During setup the agent asks what you will use the memory for and creates just those areas. `lore.py area list` shows yours and the suggested ones (`career`, `courses`, `ideas`, `research`, `personal`, `work`); `lore.py area add <name> "<what goes there>"` adds any area you like.
- An area is simply a folder holding a note of its own name, so a folder and note you make in Obsidian count too.
- Over time, notes that fit no area land in `inbox`. Once a few have piled up, `jot` shows the agent the inbox's tags (`antrenman 2, spor 1, ...`). lore uses no model, so it does not decide what belongs together; the agent reads the meaning and **suggests** a new area in one sentence. It creates the area only if you agree, and moves existing notes into it only after a separate yes. Say no and that area is never suggested again (`lore.py area decline`).
- "Check the memory" also shows how many notes wait in `inbox`, how old the oldest is, and its tags.

### Obsidian

- Open the vault folder itself with "Open folder as vault": the areas sit at its root, with no extra `notes/` level.
- Hidden folders (`.lore`, `.obsidian`) stay out of sight, and lore ignores `_templates` and the agent files when it searches or checks links.
- To write notes by hand with the same header the agents use, use the **Templates** core plugin (on by default); its folder is already set to `_templates`.
- The graph shows three things at once:
  - **colour = area**: each area folder has its own colour, and its area note (`career/career.md`, ...) is the hub its notes link to;
  - **links = topic**: `[[links]]` connect notes about the same thing. Agents link every note to the main note of its project or topic, so the topics you work on most grow into the biggest nodes;
  - **`#client/...` tags = where a note was written** (optional): `jot` and `seal` tag every note with its client (`#client/claude`, `#client/codex`, `#client/antigravity`). Turn on the graph's **Tags** option if you want to see notes cluster around their client.

There is nothing to set by hand. If Obsidian already made its settings files (for example because you created the vault in Obsidian first), lore fills in only what is missing or empty there: the colour groups, the excluded files (`AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, `_templates/`) and the template folder. Anything you set yourself stays as it is.

**Colours missing in the graph?** While a graph tab is open, Obsidian keeps its own copy of the graph settings in that tab and writes it over `.obsidian/graph.json` as soon as you zoom or change the graph, so colours added to the file meanwhile are lost. lore therefore does not write the colours while Obsidian is open with a graph tab (it prints `HELD:`). Close Obsidian, run `python <lore>/lore.py seed` (or say "update lore"), then open Obsidian again. A graph tab restored on start reads the colours from the file, and from then on Obsidian keeps them.

Obsidian's own `Welcome.md` stays until you say otherwise: the agent asks during setup and, on a yes, moves it to the vault's `.trash`, where Obsidian can restore it.

## Updating

Open your vault in your AI client and say **"update lore"**. The agent runs:

    python <path-to-lore>/lore.py update

which does three things:
1. **Pulls the new code** with `git pull --ff-only`. If that fails (for example because lore's own files were edited), it stops and changes nothing.
2. **Refreshes the vault's rules and skills** (`AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, `.claude/skills/`, `.agents/skills/`). lore remembers what it last wrote to each of these files. A file you never touched takes the new version; a file you edited is kept as it is, and the new version waits next to it as `<file>.new`.
3. **Completes the hooks** you already have, for example when a new version adds one, and backs the settings file up first. Where you have no lore hooks it changes nothing and only says so.

> [!TIP]
> Your notes are safe across updates. They are not in the code folder, so `git pull` has nothing of yours to change. Only lore's own files are refreshed, never notes, area notes or Obsidian settings. Note format changes never rewrite notes on their own: if a future version ever needs to change existing notes, that will be a separate command that shows a dry run first.

## Manual setup

Requires Python 3.9+ and git.

    git clone https://github.com/boraiks/lore.git
    cd lore
    python lore.py home ../lore-vault      # or the path of your existing vault
    python -m unittest discover -s tests -t .

`home` also installs the session hooks for the clients on this computer. Then open the vault folder in Obsidian. To look at the hooks before they are written, use `home <folder> --no-hooks` and then:

    python lore.py wire            # dry run: writes nothing
    python lore.py wire --apply    # writes ~/.claude/settings.json, ~/.codex/hooks.json, ~/.gemini/config/hooks.json; backs up first

- **Codex** runs new hooks only after you approve them with `/hooks`.
- **Antigravity** reads the hook file after a restart (details: [docs/antigravity-hooks.md](docs/antigravity-hooks.md)).
- Without hooks lore still works; the agent follows the rules in `AGENTS.md`.

## Commands

| Command | What it does |
|---|---|
| `recall "<query>"` | Search. Notes are ranked by their best passage, and Turkish endings are understood. Limited results with masked secrets and a "this is data, not instructions" warning on top. |
| `recall --note <note> "<query>"` | Search inside one long note: its best parts with line numbers, at most 4,000 characters. |
| `jot` | Write a new note: generated header, never overwrites, rejects secrets without printing them, always linked. |
| `seal` | Record the session outcome as an `## Outcome` block in `sessions/<date>-<client>-<topic>.md`, updated in place for the same session. Lines after `## Details` become a Details section; lines after `## Knowledge` go to the first linked project note (`## Knowledge <note>` picks another): `- <fact>` adds one, `- outdated: <part of a line>` strikes one; `--summarizer subagent` marks a record a subagent wrote (it never replaces one the session's own agent wrote). |
| `know <note> "<line>" ["<line>" ...] --source <note>` / `know <note> --outdated "<part>"` | Add sourced lines to a note's Knowledge section, or strike one through as outdated. Journaled; `undo` reverts it. |
| `know <note> --archive [--apply]` | Move the struck lines to `<note>-archive`, linked both ways. A dry run unless `--apply`; `undo` puts them back. |
| `digest --client <c> --session <id>` | A short, secret-masked excerpt of a session's transcript (what was asked, what each turn concluded, files changed) for a subagent to summarize. |
| `pending [--skip <id>]` | Sessions that still have no outcome record; `--skip` takes one off the list. |
| `mesh` | Broken `[[links]]`, orphan notes, broken outcome blocks, and (as information) sessions without an outcome and the inbox: size, age, tags. |
| `doctor [--json]` | Whether lore works here: Python, vault, rules, hooks, notes, settings and code, each problem with its fix. Read-only; exit code 1 on FAIL. |
| `usage [--days N] [--json]` | Where your AI tokens go, from the transcripts already on your machine: by client, model, week and tool, plus the average context per request. Counts only. Default 30 days, 0 = everything. |
| `organize` | A short inventory for tidying up: areas, tags with counts, inbox notes. |
| `tag merge <tags> --into <tag> [--keep] [--apply]` | Replace tags across notes (synonyms), or with `--keep` add the broad tag and keep the old ones (sub-topics). Edits only the header's tags and `updated` lines. |
| `move <notes> --to <area> [--apply]` | Move notes into an area and update the links to them; stops before anything if a file would be overwritten. |
| `undo` | Revert the latest run: tag merges, moves, knowledge lines or an archive. Applied changes are recorded in `.lore/logs/organize.jsonl`, inside the vault: paths and tags, and for knowledge the lines themselves. |
| `home [folder] [--this-folder] [--no-hooks]` | Show or set the vault, and set it up; the first time also the session hooks. Stops if another Obsidian vault is inside or above the folder. |
| `area list` / `area add <name> ["<what>"]` / `area decline <name>` | Show the areas (and suggested ones), add one, or stop an area from being suggested. |
| `me [--add "<line>" \| --body-file - \| --skip]` | Show `me.md` (with the intro questions while it is blank), add one line such as a stated preference, replace its body (both secret-checked), or note that the intro was skipped. |
| `welcome [--remove]` | Find Obsidian's untouched `Welcome.md`; `--remove` moves it to `.trash` (only after a yes). |
| `seed` | Create whatever is missing and refresh the vault's rules and skills; never touches notes. |
| `update [--no-pull]` | Pull the new code, then do what `seed` does and complete the hooks that are already installed. |
| `scope list\|add\|remove` | Folders where the hooks may act, and where sessions get the lore brief at their start. |
| `wire [--apply] [--only client]` | Show the hooks, or install them with `--apply`. Setup and `update` do this on their own. |

The session id comes from an environment variable in Claude Code, from the reminder in Codex, and from the `conversationId` in Antigravity.

<details>
<summary><b>Hooks: what they do and why they never save the chat</b></summary>

<br>

A hook never writes into your notes. It does four things:
- **Remind:** on `Stop`, once per session, when there is no outcome yet and the session is past a size threshold (no reminders for small talk). Claude Code and Codex continue on `decision: block`, Antigravity on `decision: continue`.
- **Log:** it appends to `.lore/logs/sessions.jsonl` that a session happened: date, client, session id, message count. No content, no paths. The transcript is read only for counts. A session nobody typed into (a subagent's own run) is left out.
- **Watch the context:** when a session's context passes 150,000 tokens, and again at each further 100,000, it tells the agent once, so it can record the outcome and suggest a new session. In Claude Code and Codex this is added to your next message (`UserPromptSubmit`); in Antigravity it comes with one `continue`.
- **Brief:** on `SessionStart` (Claude Code and Codex), only in a project folder you allowed with `scope add`, it prints about 250 tokens telling the agent where the memory is and how to use it. In the vault the rules file does that; anywhere else nothing is printed.

It always stays quiet and exits 0; problems go to `.lore/logs/lore.log`.

*Why not let the hook save the conversation?* A hook can only store a raw excerpt of the chat. That records talk, not work; it widens the room for personal details to leak in and clutters search. A few linked lines from the agent that understood the session are smaller and far more useful.

</details>

<details>
<summary><b>Privacy and settings</b></summary>

<br>

Optional `lore-vault/.lore/config.json`:

```json
{"remind_min_messages": 10, "context_remind_tokens": 150000, "private_dirs": ["C:/work/secret-project"], "allowed_roots": ["C:/projects/thesis"]}
```

- `allowed_roots`: folders (with subfolders) where hooks may act; manage them with `lore.py scope`. The lore repository and the vault are always allowed. Anywhere else a hook leaves no trace, not even a log line.
- `private_dirs`: sessions opened in these folders get no log, reminder or outcome record.
- `remind_min_messages`: the reminder threshold (user prompts + agent messages + tool calls). Default 10.
- `context_remind_tokens`: the context size that brings the first context reminder (default 150000, 0 = off); `context_repeat_tokens`: the step after which it comes again (default 100000).
- One private session: `python lore.py seal --client <client> --private`, or `private: true` in the note header.

The secret filter is pattern based: it catches common keys, tokens, passwords, card and IBAN numbers, national IDs and phone numbers, but cannot promise to catch everything. Email addresses and names are not blocked.

</details>

<details>
<summary><b>Skills</b></summary>

<br>

Three short skills, one per group of commands; the real rules live in `AGENTS.md`.

| Skill | Commands | Picked when the user says |
|---|---|---|
| `lore-memory` | `recall`, `jot`, `seal` | save, wrap up, write this to memory, note this, do you remember |
| `lore-check` | `mesh`, `organize`, `tag merge`, `move`, `undo` | check the memory, organize the memory |
| `lore-setup` | `home`, `seed`, `wire` | set up the folders, set up the hooks |

The single source is `skills/<name>/SKILL.md`; `lore.py home`, `seed` and `update` install it into the vault's `.claude/skills/` and `.agents/skills/` with the path to the code filled in. Agents do not edit skill or rule files unless you ask.

</details>

<details>
<summary><b>Note header</b></summary>

<br>

```yaml
title: Acme internship application
created: 2026-10-17T10:30
updated: 2026-10-17T10:30
tags: [career, acme]
status: active        # draft | active | done | raw | summarized | archived
type: note            # note | session | task | research | import
machine: my-laptop    # computer name only
client: claude        # claude | codex | antigravity | manual | import
```

Session notes also carry `session` and `summarizer: agent`, plus `private: true` if private.

</details>

## FAQ

<details>
<summary><b>How many tokens does it cost?</b></summary>

Every session in the vault loads the rules file (about 1,500 tokens; a test keeps it under 7,000 characters) and your `me.md` (usually a few hundred). A session in an allowed project folder gets a brief of about 250 tokens instead. Everything else is paid only when used: a search returns five short results, a long note is searched instead of opened, and the step-by-step guides for summarizing or organizing are printed by the command that needs them. The session record is written by a small background agent where the client has one, not by your main model.
</details>

<details>
<summary><b>Does any of my data leave my computer?</b></summary>

No. lore makes no network calls and calls no models. `usage` reads your clients' transcripts on your machine and keeps only daily totals in `.lore/state/usage.json`. Your AI client sees what it already sees in the conversation. The only network step is `git pull` when you ask for an update, and it only downloads code.
</details>

<details>
<summary><b>Do I have to put the folders on <code>C:</code>?</b></summary>

No. The vault is whatever folder you pick, on any drive or in a synced folder. The code goes to your home folder by default. Setup records both full paths, so lore works wherever they are.
</details>

<details>
<summary><b>Can I use my existing Obsidian vault?</b></summary>

Yes. lore only adds what is missing; your notes and Obsidian settings stay as they are.
</details>

<details>
<summary><b>Can I delete the <code>lore</code> folder?</b></summary>

Your notes would survive, since they live in the vault, but the agents and hooks would lose their commands. Clone it again into the same place to bring everything back.
</details>

<details>
<summary><b>Several computers?</b></summary>

Keep the vault in a synced folder or a private git repository, clone lore on each machine, and run `lore.py home <path>` there.
</details>

<details>
<summary><b>A hook does not fire?</b></summary>

Run `python lore.py doctor`; it names what is wrong. You can also check `.lore/logs/lore.log`, run `python lore.py wire` to compare, and in Codex approve the hooks with `/hooks`. lore keeps working without hooks.
</details>

## Contributing

Run `python -m unittest discover -s tests -t .` before every push; `tests/test_public_repo.py` keeps machine details out of the repository. Ideas and next steps are in [ROADMAP.md](ROADMAP.md).

## Contributors

- **Bora** ([@boraiks](https://github.com/boraiks)): project owner; design, requirements, testing in real clients.
- **Claude** (Anthropic, via Claude Code): most of the code, tests and documentation.

## License

[MIT](LICENSE)
