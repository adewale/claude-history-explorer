# Frequently Asked Questions

## What is Claude History Explorer?

A CLI tool to explore your Claude Code conversation history stored locally at `~/.claude/projects/`. It turns raw JSONL files into searchable conversations, statistics, and insights about your coding journey.

## Is my data safe?

Yes. See [TRUST.md](TRUST.md) for the complete trust model. The short version:

| Guarantee | How It's Enforced |
|-----------|-------------------|
| **History read-only** | Never modifies `~/.claude/projects`; verified by tests |
| **No CLI network calls** | No HTTP client dependencies; works offline |
| **Auditable** | Open source Python modules plus a small Wrapped Worker |
| **Minimal deps** | `click`, `rich`, `sparklines`, `msgpack`, `pyperclip` |

Your conversation data stays on your machine unless you choose to share a Wrapped URL. Explicit `--output` options write files you request, and `wrapped` copies the URL to the clipboard unless `--no-copy` is used.

**Don't trust us—verify it yourself:**

```bash
# Check for writes to Claude history (output-file writes are explicit CLI features)
grep -r "open.*'w'" claude_history_explorer/

# Check for network libraries (should find none)
grep -r "import requests" claude_history_explorer/

# Run the read-only verification test
uv run --locked pytest tests/test_history.py -k "read_only" -v
```

## Will you support other AI coding agents?

Not at this time. We've researched the feasibility of supporting other agents:

| Agent | Location | Format | Feasibility | Data Richness |
|-------|----------|--------|-------------|---------------|
| **Claude Code** | `~/.claude/projects/` | JSONL | ✅ Supported | High (tokens, costs, tools) |
| **OpenCode** | `.opencode/` | JSON | ✅ Easy | Very High |
| **Aider** | `.aider.chat.history.md` | Markdown | ✅ Easy | Medium |
| **Continue.dev** | `~/.continue/` | JSON + SQLite | ✅ Easy | High |
| **Cline** | VS Code globalState | JSON | ⚠️ Medium | High |
| **OpenAI Codex CLI** | `~/.codex/` | TOML/JSON | ⚠️ Medium | Medium |
| **Cursor** | App data dir | Unknown | ❌ Hard | Unknown |
| **Windsurf** | App data dir | Unknown | ❌ Hard | Unknown |
| **GitHub Copilot** | Cloud primary | Proprietary | ❌ Hard | Minimal |
| **Gemini Code Assist** | Cloud only | N/A | ❌ Impossible | None |

Several agents (OpenCode, Aider, Continue.dev) would be relatively easy to add. If there's demand, we may add support in the future. Open an issue if you'd like to see a specific agent supported.

## Where does Claude Code store its history?

Claude Code stores transcripts under `~/.claude/projects/` by default. If you use `CLAUDE_CONFIG_DIR` or `CLAUDE_CODE_PROJECT_DIR_NAME`, run the explorer with the same settings. See [transcript compatibility](docs/TRANSCRIPT_COMPATIBILITY.md) for verified versions and local checks.

```
~/.claude/projects/
├── -Users-username-path-to-project1/
│   ├── session-id-1.jsonl
│   ├── session-id-1/subagents/agent-abc.jsonl
│   ├── session-id-2.jsonl
│   └── agent-xyz.jsonl
├── -Users-username-path-to-project2/
│   └── ...
```

- Project directories are named with an encoded filesystem path. Unix paths look like `-Users-username-path-to-project`, Windows drive paths like `C--Users-username-path-to-project`, and UNC paths like `--server-share-project`.
- Decoding is ambiguity-aware: when possible, the tool probes existing filesystem components to preserve dots, spaces, underscores, and hyphenated names.
- Each `.jsonl` file is a conversation session
- Files prefixed with `agent-` are sub-agent conversations

## What's the difference between "main" and "agent" sessions?

- **Main sessions**: Your direct conversations with Claude Code
- **Agent sessions**: Sub-tasks that Claude delegated to background agents

The `story` command analyzes the ratio between these to determine your "collaboration style" (e.g., "Heavy delegation" vs "Hands-on").

## What does "concurrent Claude instances" mean?

The estimate counts the largest number of sessions starting within a 30-minute window. Two short, sequential sessions can fall in the same window, so the number can overstate simultaneous use.

## How do I generate my "Wrapped" story?

Run:
```bash
claude-history wrapped
```

Common options:
```bash
claude-history wrapped --year 2025
claude-history wrapped --name "Alice"
claude-history wrapped --raw       # inspect raw aggregate JSON
claude-history wrapped --no-copy   # do not copy to clipboard
```

For a terminal narrative instead of a shareable Wrapped URL, use `claude-history story`.

## Can I export my conversations?

Yes. Use the `export` command:

```bash
# Export to Markdown
claude-history export <session-id> -f markdown -o session.md

# Export to JSON
claude-history export <session-id> -f json -o session.json

# Export to plain text
claude-history export <session-id> -f text
```

## How do I view messages from a specific project?

Finding and viewing messages is a three-step process:

```
┌──────────────┐      ┌──────────────┐      ┌──────────────┐
│  projects    │ ───► │  sessions    │ ───► │    show      │
│              │      │  <project>   │      │  <session>   │
│ "Find your   │      │ "List the    │      │ "View the    │
│  project"    │      │  sessions"   │      │  messages"   │
└──────────────┘      └──────────────┘      └──────────────┘
```

**Step 1: Find your project**
```bash
claude-history projects
```

**Step 2: List sessions for that project** (partial name match works)
```bash
claude-history sessions orange_garden
```

**Step 3: View messages from a session**
```bash
claude-history show <session-id> -n 5        # First 5 messages (--head is default)
claude-history show <session-id> -n 5 --tail # Last 5 messages
```

## How do I show the last 5 messages from my project?

Use the `--tail` (or `-t`) flag:

```bash
# Get the session ID first
claude-history sessions myproject

# Show last 5 messages
claude-history show <session-id> -n 5 --tail

# Or use the short form
claude-history show <session-id> -n 5 -t
```

The `show` command supports both `--head` (default) and `--tail`:

| Flag | Meaning | Example |
|------|---------|---------|
| `--head` | Show first N messages (default) | `show abc123 -n 10` |
| `--tail` / `-t` | Show last N messages | `show abc123 -n 10 --tail` |

**Tip:** Sessions are sorted by most recent first, so the first session listed in `claude-history sessions myproject` is your latest conversation.

## How do I search across all my conversations?

```bash
# Simple search
claude-history search "TODO"

# Regex search
claude-history search "error.*fix"

# Search specific project
claude-history search "bug" -p myproject

# Case-sensitive
claude-history search "APIError" --case-sensitive
```

## What do the personality traits mean?

The `story` command classifies your work style:

**Collaboration style:**
- **Heavy delegation**: High ratio of agent sessions to main sessions
- **Balanced collaboration**: Mix of direct work and delegation
- **Hands-on**: Mostly direct interaction, few delegated tasks

**Work pace:**
- **Rapid-fire development**: >30 messages/hour
- **Steady, productive flow**: 20-30 messages/hour
- **Deliberate, thoughtful work**: 10-20 messages/hour
- **Careful, methodical development**: <10 messages/hour

**Session style:**
- **Marathon sessions**: Average session >2 hours
- **Extended sessions**: Average 1-2 hours
- **Standard sessions**: Average 30min-1 hour
- **Quick sprints**: Average <30 minutes

## The tool says "No projects found"

Make sure:
1. You have Claude Code installed and have used it at least once
2. The `projects/` directory exists under `CLAUDE_CONFIG_DIR` or the default `~/.claude/`
3. You're running the command as the same user who runs Claude Code

Check with:
```bash
claude-history info
```

## How do I install it?

Using `uv` (recommended):
```bash
uv tool install claude-history-explorer
```

Using pip:
```bash
pip install claude-history-explorer
```

From source:
```bash
git clone https://github.com/adewale/claude-history-explorer
cd claude-history-explorer
uv sync
uv run claude-history --help
```

## Where are project lessons and maintenance notes kept?

See [docs/LESSONS_LEARNED.md](docs/LESSONS_LEARNED.md). It records lessons from audits, Windows compatibility work, Wrapped security hardening, cross-language tests, and real-corpus smoke testing.

## How do I get help for a specific command?

Every command has an `--example` flag:
```bash
claude-history search --example
claude-history story --example
claude-history export --example
```

Or use `--help`:
```bash
claude-history stats --help
```
