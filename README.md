<div align="center">

<img src="docs/images/icon.png" width="112" alt="Argos app icon" />

# Argos

**A personal AI OS that runs on your Mac: chat, tasks, calendar, memory and files in one place, with agents that can use them.**

**English** · [한국어](README.ko.md)

[![CI](https://github.com/sciencemj/argos/actions/workflows/ci.yml/badge.svg)](https://github.com/sciencemj/argos/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/sciencemj/argos?label=release&color=f08a4b)](https://github.com/sciencemj/argos/releases/latest)
![macOS](https://img.shields.io/badge/macOS-13%2B%20·%20Apple%20silicon-111118?logo=apple&logoColor=white)
![Tauri](https://img.shields.io/badge/Tauri-2-24C8DB?logo=tauri&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.13-3776AB?logo=python&logoColor=white)
![React](https://img.shields.io/badge/React-19-149ECA?logo=react&logoColor=white)
![MCP](https://img.shields.io/badge/MCP-server-6E56CF)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/en/today-dark.png" />
  <img src="docs/images/en/today.png" alt="The Today page in Argos" width="100%" />
</picture>

</div>

[![Watch the Argos intro video (92 s)](site/assets/poster-en.jpg)](https://sciencemj.github.io/argos/#video)

Latest intro video (92 s): [Watch on the intro site](https://sciencemj.github.io/argos/#video) · MP4 ([English](https://sciencemj.github.io/argos/media/argos-intro.en.mp4) · [한국어](https://sciencemj.github.io/argos/media/argos-intro.ko.mp4)) · Interactive HTML ([English](https://sciencemj.github.io/argos/media/argos-intro.en.html) · [한국어](https://sciencemj.github.io/argos/media/argos-intro.ko.html))

Argos keeps each part of your life in a space, such as a course, a project or your health notes. A space has
its own chat, tasks, events, memories and files. Tell it *"put the midterm talk on Monday at 3 and have me draft the
slides by the night before"* and the agent adds the event and the task. It can also search your files, remember what
you decide and use a web browser while you watch.

You choose the model that answers. It can run inside the app, on Ollama or another server in your network, or
in the cloud. The app listens on `127.0.0.1` only, keeps its data in `~/Library/Application Support/Argos` and
stores keys in the macOS Keychain.

The interface is in English or Korean. Choose the language during setup or in Settings.

## Features

### Your day

- **Today** opens with one sentence about what is next and how many deadlines are left, then a timeline of the day
  and your tasks. This briefing is made without a model, so it works before you connect one.
- **Spaces** have five tabs: chat, tasks (list or board), events, memories and files. Mark a space as private to
  keep its contents away from cloud models.
- **Command bar** (<kbd>⌘</kbd><kbd>K</kbd>): search everything, or type `/task`, `/event`, `/note` or `/space` and
  see what will be created before you press Enter. In the desktop app, <kbd>⌘</kbd><kbd>⇧</kbd><kbd>Space</kbd>
  opens it as a small window from anywhere.
- **Weekly review** sums up the week. **Activity** lists every change and who made it, and lets you undo it.

### Agents

- **Chat with tools**: the agent reads and edits tasks and events, searches your files, saves memories, writes
  drafts you can review side by side, schedules follow-ups and builds small interactive pages in a sandbox. You can
  attach photos and files.
- **Agent browser**: the agent opens pages, reads them, clicks and types while you watch in a side panel. Press
  "Take over" to do it yourself. It asks before it submits a form, pays or deletes something on a website,
  and it never types passwords. The browser is a separate Chromium (about 200 MB, downloaded once) with an empty
  profile, so it has none of your logins.
- **Permissions per space**: ask every time, edit automatically but ask before deleting (the default), or do
  everything automatically. The last one stays locked until you allow it in settings, because it deletes tasks and
  events without asking. You can undo those deletions in Activity.
- **Memory**: preferences, names and decisions from your chats are saved automatically and used in later answers.
  Edit or delete them in the memories tab, or have Argos ask before it saves.
- **Bots and automations**: give a bot its own instructions, then run it on a schedule or when something changes.

### Models

- **In-app models** run on Apple silicon with MLX and need no other software. You download them in settings.
  The list includes Qwen3.5 (2B, 4B), Ornith 1.5 9B, Gemma 4 12B and Qwen4-35B-A3B.
- **Qwen4-35B-A3B on a 16 GB Mac**: most of the model stays on the SSD, so it uses about 8 to 9 GB of memory. It
  reads photos, has four thinking levels and a turbo mode that answers about 1.7 times faster, and takes 32,000
  tokens of context by default (up to 64,000). It is a 34 GB download and needs about 38 GB of free disk space.
  On a 16 GB Mac, close other large apps first.
- **Other connections**: Ollama, Strata, OpenAI-compatible servers (including Gemini), Anthropic, Claude Code and
  Codex. Each is labeled as this device, your network or the cloud, and you can cap tokens and cost for cloud models.
- **Model picker**: choose the bot, model and thinking level next to the message box, or let the router pick a model
  for each message.

### Files and connections

- **File search**: upload files, link folders or connect an Obsidian vault. Argos searches PDF, Word, PowerPoint,
  Excel, Markdown and text files by keyword and by meaning, and only reads the originals.
- **iCloud Calendar** syncs both ways and writes only to calendars named `Argos`. **Canvas LMS** and **GitHub** are
  read-only: they bring in assignments, issues, review requests and notifications.
- **Notifications** arrive through macOS or Web Push and contain counts only, never your text.
- **MCP server** at `/mcp`: Claude Code, Codex and other agents can use your spaces, tasks, events, memories and files.

### Desktop app

Argos stays in the menu bar when you close the window, so syncs and automations keep running. Updates install on
their own after a signature check, and the database is backed up every day.

## Screenshots

The data is made up, and the answers in these pictures are scripted.

| Chat | Agent browser |
|---|---|
| ![The agent added an event and a task from one message](docs/images/en/chat.png) | ![The agent asks for approval before it books a room on a website](docs/images/en/browser.png) |
| **Task board** | **Model picker** |
| ![A space's tasks in four columns](docs/images/en/board.png) | ![Choosing the bot, model, thinking level and turbo mode](docs/images/en/models.png) |
| **Permissions** | **Command bar** (<kbd>⌘</kbd><kbd>K</kbd>) |
| ![The three permission modes, with full auto locked](docs/images/en/permissions.png) | ![Creating a task with /task](docs/images/en/command.png) |

## Install

You need a Mac with Apple silicon and macOS 13 or later.

1. Download `Argos_<version>_aarch64.dmg` from the [latest release](https://github.com/sciencemj/argos/releases/latest).
2. Open it and drag **Argos** into **Applications**.
3. The first time, **right-click Argos → Open**. The app is ad-hoc signed (no paid Apple developer
   certificate), so a double click shows an "unidentified developer" warning.
4. Follow the setup: choose a model, make your first space, then connect your calendar and turn on notifications if
   you want them. If you used Argos 0.3, setup offers to import your data.

Argos checks GitHub Releases every six hours, installs a new version in the background and applies it on the next
restart. You can also restart from the menu bar right away.

### Optional tools

| Tool | What it adds |
|---|---|
| [Ollama](https://ollama.com/download) | More local models |
| [Claude Code](https://docs.claude.com/en/docs/claude-code) | Answers through your Claude Code login |
| [Codex](https://github.com/openai/codex) | Answers through your Codex login |
| [Obsidian](https://obsidian.md) | Your vault in file search |

### Let other agents use Argos

With Argos running, register its MCP server once:

```bash
claude mcp add --transport http --scope user argos "http://127.0.0.1:8000/mcp?agent=claude"
codex mcp add argos --url "http://127.0.0.1:8000/mcp?agent=codex"
```

The name after `agent=` is how the agent appears in Activity. Argos treats outside agents as cloud models, so they
can't see private spaces, and every deletion they request waits for your approval.

## Privacy and security

- The server listens on `127.0.0.1:8000` only. Nothing is open to your network.
- Your data is a SQLite database in `~/Library/Application Support/Argos`. Argos keeps the last 14 daily backups.
- API keys, tokens and the iCloud app-specific password are stored in the Keychain. Claude Code and Codex use their own logins.
- Your text goes to a cloud model only when you connect one. Private spaces and content that looks sensitive stay
  with local models, even if you picked a cloud model for the chat.
- The agent browser opens public addresses only and can't download files.
- Reading the clipboard, the front app or Shortcuts is off until you turn it on.

## Development

You need [uv](https://docs.astral.sh/uv/) and [bun](https://bun.sh). The desktop app also needs Rust (rustup) and the
Xcode command-line tools.

```bash
make install      # uv sync + bun install
make dev          # backend :8100 + frontend :5273 (Vite proxies /api and /ws)
make test         # pytest + vitest
make lint         # ruff, pyright (strict), biome, tsc
make api-types    # regenerate frontend/src/api-types.ts after changing API models
make app          # desktop app → desktop/build/Argos.app and Argos.dmg
make release VERSION=x.y.z   # bump, tag and push; CI builds, signs and publishes
```

Port 8000 belongs to the installed app (agents' MCP entries point there), so the development server
uses 8100/5273 and both can run at once. Development data lives in `backend/data`.

### Architecture

```
backend/    FastAPI + async SQLAlchemy (SQLite WAL), Alembic migrations
  src/argos/
    services.py               the only write path: changes, event log, undo, WebSocket events
    main.py, supervisor.py    app assembly and background jobs
    runner.py                 chat turns: routing, streaming, saving the answer
    harness.py, tools.py      the tool loop, permissions and the tools agents use
    router.py, budgets.py     which model answers, and the limits on cloud use
    providers.py, runtime.py  model connections behind one streaming interface
    privacy.py, outgoing.py   the gate that decides what may go to a cloud model
    compaction.py             fits long conversations into the model's context
    mlx_*.py                  in-app models: chat, embeddings, voice
    knowledge.py, parsers.py  indexing files and searching them
    agent_browser.py          the agent's Chromium and its live view
    connectors.py             sync schedule for iCloud, Canvas and GitHub
    automation.py             schedules and change rules that start a bot
    mcp_server.py             the MCP server for outside agents
    desktop.py                entry point of the server inside the desktop app
frontend/   React 19 + Vite + Tailwind v4 + TanStack Query
desktop/    Tauri 2 shell: sidecar server, menu bar, quick window, updater
docs/       current design and decisions (Korean)
experiments/  why decisions were made, benchmarks and design drafts (Korean)
site/       the intro site
```

Qwen4 runs on [dotori](https://github.com/sciencemj/dotori), a separate package.

Start with the [design and roadmap](docs/ai-os-plan.md), the [current decisions](docs/decisions.md) and the
[design system](docs/design-system.md). Release notes are in the [changelog](CHANGELOG.md). Some older guides in
`docs/`, such as `PLAN.md`, `desktop.md` and `mcp-setup.md`, still describe version 0.3.
