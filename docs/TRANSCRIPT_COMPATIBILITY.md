# Claude Code transcript compatibility

Claude Code [documents the transcript directory](https://code.claude.com/docs/en/sessions#where-transcripts-are-stored) and [the layout of subagent logs](https://code.claude.com/docs/en/sub-agents). The JSONL record format is internal and can change between releases. We check what the CLI actually writes.

## Evidence from two releases

These runs used the official Claude Code Linux binaries in fresh temporary homes. A local HTTP server returned synthetic streaming responses with known token counts. Claude Code itself ran Read on an example file, started an Agent, processed its completion and wrote the logs. The test used no personal history or live model account.

| Claude Code | Main + nested agent | Visible messages | Input / output | Cache read / created | CLI smoke groups |
| --- | --- | --- | --- | --- | --- |
| 2.1.352 | 1 + 1 | 5 + 2 | 150 / 60 | 15 / 5 | 5 of 5 |
| 2.1.358 | 1 + 1 | 5 + 2 | 150 / 60 | 15 / 5 | 5 of 5 |

The explorer found all five assistant replies and both tool calls. Wrapped matched the token counts sent by the server and recorded independently by Claude Code in the parent's final `cost-state.modelUsage`. Its `total` of 210 counts input plus output, with cache tokens tracked separately. The old reader missed the nested transcript, counted a background notification as a user message and counted repeated usage on text and tool blocks twice.

## Recheck after an upgrade

From the repository root, run the optional [writer check](../scripts/check_claude_writer.py) with an installed Claude Code executable. It defaults to `claude` on PATH and accepts an explicit executable path. It uses a temporary project, a temporary config directory and a loopback model endpoint. Only Read and Agent are enabled. The test deletes the temporary files on exit.

```sh
uv run --locked python scripts/check_claude_writer.py
```

The check expects the five-response interaction above. If it fails, check whether the CLI still runs the tools and records the same events before diagnosing the parser. A change in the CLI's behavior or API protocol can also break the test.

CI uses a [reduced 2.1.358 fixture](../tests/fixtures/claude-code-2.1.358) with normalized dates and paths. Repeated metadata, environment details and large tool or prompt bodies were removed. The fixture keeps split responses, usage, tool calls and results, a task notification, unrelated events and the nested directory. The [regression tests](../tests/test_modern_transcripts.py) exercise mixed layouts, literal text, access by ID, search, export and token accounting. Hypothesis varies the number of blocks, their text and malformed field types. Replay the fixture without installing Claude Code with these commands.

```sh
uv run --locked pytest -q tests/test_modern_transcripts.py
CLAUDE_CONFIG_DIR="$PWD/tests/fixtures/claude-code-2.1.358" uv run --locked python scripts/smoketest_local_corpus.py
```

## Check your own history locally

```sh
uv run --locked python scripts/smoketest_local_corpus.py
```

Run on a quiet history directory. The [smoke test](../scripts/smoketest_local_corpus.py) reads each discovered file twice. It checks raw records for visible content independently of the parser, fails on unreadable files or unexpected empty parses, and reports aggregate counts and numeric producer versions. A resumed file can appear under multiple versions. It then tests discovery, statistics and reports across the corpus and exercises browsing, search and exports with a selected session. It needs at least one nonempty session with a timestamp in a supported Wrapped year.

The default run hides paths and messages, removes temporary exports and decodes the generated Wrapped link locally. Avoid `--keep-artifacts` unless you intend to retain private reports. A file changing between reads can cause a mismatch. The scan cannot detect an undiscovered location, every missing field or partial message loss.

## Reading rules and limits

- By default, projects live under `~/.claude/projects/`. Set `CLAUDE_CONFIG_DIR` to the directory **containing** `projects/` to use another location. Set `CLAUDE_CODE_PROJECT_DIR_NAME` for a custom project directory name.
- The explorer reads top-level `*.jsonl` sessions and `<session>/subagents/agent-*.jsonl` within a project. Both flat and nested `agent-*` transcripts count as separate agent sessions. Metadata sidecars, tool-result directories and symlinked entries below the projects root are excluded.
- Adjacent visible assistant blocks with the same nonempty message ID and matching request ID (or both request IDs absent) form one reply. The explorer keeps tool inputs, block times for activity, and the last available usage once. It does not merge arbitrary nonadjacent records or reconstruct a particular branch after rewinds or compaction.
- User text and assistant text or tool calls are visible. System-generated user notifications, tool results, thinking-only blocks, image-only blocks, invalid JSON and lines over 10 MiB including their line ending are skipped. Counts are for the visible conversation and may differ from billed usage on other histories.
