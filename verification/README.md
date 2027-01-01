# State machines in Claude History Explorer

Audited [c78e572](https://github.com/adewale/claude-history-explorer/tree/c78e572372f1c864f2cc961823bb52e79faef3e4) with [Everystate 0.4.14](https://github.com/mattzcarey/everystate) and synthetic histories. Three sub-agents independently covered history scans, report output and Wrapped. The timeline check and property tests complement those audits.

> Find implicit state machines in this codebase. Map their states and transitions, and flag any invalid states, races, or lost updates.

## Follow-up results

The findings and line links below describe the original commit. The fixes are now in this branch. The models retain the original policies so the counterexamples remain reproducible.

| Original risk | Current behavior and regression coverage |
| --- | --- |
| History overwritten or reports interleaved | [Report tests](../tests/test_output_safety.py) exercise default and configured history roots, aliases, interrupted writes, missing inputs and overlapping exports. Each writer closes a private file before replacing the destination. The last complete replacement wins. |
| Disappearing or growing sessions | [Scan tests](../tests/test_scan_consistency.py) verify that classification, counts and byte size reflect the same successful read. Statistics report unreadable files separately. There is no global snapshot across files. |
| Mixed Wrapped rows or wrong dates | [Wrapped tests](../tests/test_wrapped_consistency.py) check first-pass fingerprints paired with session metadata, colliding project labels, traversal order, whole event pairs and Unicode limits in the Worker. |
| Timing, parsing and display errors | [Activity tests](../tests/test_activity_properties.py) check exact durations and one UTC cutoff. Story labels now describe estimated concurrency. [Modern transcript tests](../tests/test_modern_transcripts.py) cover malformed fields, split responses, nested agents and literal output. See [producer checks](../docs/TRANSCRIPT_COMPATIBILITY.md). |

## Original state map

| Model | Transitions | Invariant |
| --- | --- | --- |
| [Output](Output.tla) | Each writer goes from ready to open, then published or failed. Open truncates the shared file. Independent writes start at offset zero. | After all writers stop, the file holds one complete successful output, or the old bytes if everybody failed. |
| [HistoryScan](HistoryScan.tla) | Listed → sized → reading → done. Stat failure skips to done. Open failure enters error. Each read advances the count. External appends and removals can interleave. | Every counted session has a classification. Bytes and messages describe the same read. A disappearing file does not abort the scan. |
| [Wrapped](Wrapped.tla) | Unseen → counted and indexed → selected → fingerprinted. Another scan can overwrite an index entry. Files can change between passes. | The count and fingerprint belong to the same version of the same session. |
| [Timeline](Timeline.tla) | Unseen → first day recorded → more days visited → event emitted. Each visit removes one pending day. | The reported day is the earliest day, independent of traversal order. |

## Original findings in priority order

### 1. History can become the output file

[TRUST.md](../TRUST.md#core-guarantee-history-is-read-only) promises that the CLI never modifies history. [Output path checks](https://github.com/adewale/claude-history-explorer/blob/c78e572372f1c864f2cc961823bb52e79faef3e4/claude_history_explorer/cli.py#L86-L119) restrict where relative paths resolve, but do not exclude the history directory. In a temporary project, setting the destination to the input JSONL replaced the original bytes for [export](https://github.com/adewale/claude-history-explorer/blob/c78e572372f1c864f2cc961823bb52e79faef3e4/claude_history_explorer/cli.py#L673-L679), [summary](https://github.com/adewale/claude-history-explorer/blob/c78e572372f1c864f2cc961823bb52e79faef3e4/claude_history_explorer/cli.py#L748-L757) and [story](https://github.com/adewale/claude-history-explorer/blob/c78e572372f1c864f2cc961823bb52e79faef3e4/claude_history_explorer/cli.py#L792-L801). This requires an explicit conflicting destination. Ordinary reads left the files intact.

Reject destinations under the resolved history root and existing aliases of input files before opening for write. Test this with disposable histories only. Atomic replacement alone would still replace a history path.

### 2. Two successful exports can leave invalid JSON

All three commands format the report, open the destination with `"w"`, then write and close. [Output.tla](Output.tla) models the file and each independent handle.

1. The short export opens the destination, truncating it.
2. The long export opens the same destination, writes its complete report and closes.
3. The short export writes from its original offset zero and closes. Its shorter write leaves the long report's suffix in place.

The original CLI replay checked the exact bytes against both intact reports. Everystate matched all five observations including the initial state and flagged `WholeReport` at the last one. Even one interrupted writer can leave an empty file after opening but before writing.

Publish via a private file in the destination directory, close it successfully, then replace the destination atomically. Clean up on failure. This permits the last complete writer to win. If both reports must survive, use distinct destinations or exclusive creation. The model allows one flush per writer and interruption before publication. It excludes power-loss durability.

### 3. Statistics can describe different versions of a session

[Discovery](https://github.com/adewale/claude-history-explorer/blob/c78e572372f1c864f2cc961823bb52e79faef3e4/claude_history_explorer/models.py#L269-L277) lists paths. [Statistics](https://github.com/adewale/claude-history-explorer/blob/c78e572372f1c864f2cc961823bb52e79faef3e4/claude_history_explorer/stats.py#L52-L96) collect file size separately from [opening and parsing](https://github.com/adewale/claude-history-explorer/blob/c78e572372f1c864f2cc961823bb52e79faef3e4/claude_history_explorer/parser.py#L48-L89). In [HistoryScan.tla](HistoryScan.tla) an external writer can append or remove a file between these operations.

| Interleaving on one synthetic file | Observed effect |
| --- | --- |
| List → remove → stat | Total sessions is 1. Main and agent counts are both 0. The average includes the skipped session. |
| List → stat → remove → open | An uncaught `FileNotFoundError` interrupts the report. |
| Stat → append a second 43-byte line → read both → EOF | Two messages are counted with only 43 bytes of storage. |

Count a file and its classification together after a successful parse. Keep unavailable files separate and expose a skipped count. For a consistent per-file snapshot, bound reads to the observed size of an open handle or count actual bytes consumed, including discarded records. The comparison models the second policy with one to three complete, equally sized valid records and removal only before open. It excludes replacement, partial lines and changes after EOF.

### 4. Wrapped can attach another session's data to a row

[The initial scan](https://github.com/adewale/claude-history-explorer/blob/c78e572372f1c864f2cc961823bb52e79faef3e4/claude_history_explorer/wrapped.py#L923-L937) saves counts and stores a path under the filename stem. [Fingerprint generation](https://github.com/adewale/claude-history-explorer/blob/c78e572372f1c864f2cc961823bb52e79faef3e4/claude_history_explorer/wrapped.py#L510-L536) later reopens that path. [Wrapped.tla](Wrapped.tla) checks that the row comes from the same session and version as its count.

- Appending a third message between reads left a count of two with a three-message quarter distribution of `[100, 100, 100, 0]`.
- Removing the file caused the fixed fallback fingerprint to be published as measured data.
- Two projects with the same session filename overwrote one path in the lookup. With two “ok” messages in one project and two “error” messages in the other, both rows reported 100% errors.

Compute the eight numbers from the first parse and carry them with the session metadata. This avoids retaining full transcripts or reopening paths. Use project identity and session ID together wherever a lookup remains necessary. The model covers one or two top sessions, tied scores, zero or one append or removal per file after a complete scan, and two distinguishing fingerprint values. The affected data is in the encoded payload even if the current page omits it.

### 5. Timeline dates depend on file order

[Project discovery](https://github.com/adewale/claude-history-explorer/blob/c78e572372f1c864f2cc961823bb52e79faef3e4/claude_history_explorer/models.py#L275-L277) sorts by descending modification time. [Timeline generation](https://github.com/adewale/claude-history-explorer/blob/c78e572372f1c864f2cc961823bb52e79faef3e4/claude_history_explorer/wrapped.py#L343-L351) retains the first day encountered for a project. Hypothesis reduced the problem to days `[2, 1]`, which reports day 2. Four of the six permutations of days 1, 2 and 3 give the wrong date. [Timeline.tla](Timeline.tla) checks one top project with room in the event budget. Keeping the minimum visited day works in every modeled order.

Separately, [event truncation](https://github.com/adewale/claude-history-explorer/blob/c78e572372f1c864f2cc961823bb52e79faef3e4/claude_history_explorer/wrapped.py#L406-L419) uses wire type numbers as priority. This ranks new projects above milestones, contrary to the [V3 priority order](../docs/WRAPPED_V3_SPEC.md#hard-limits). It can also split a streak or gap across the cutoff. Use an explicit priority table and decide whether paired events must survive together.

## Other transitions checked in code

| Workflow | States and observations |
| --- | --- |
| [JSONL parser](https://github.com/adewale/claude-history-explorer/blob/c78e572372f1c864f2cc961823bb52e79faef3e4/claude_history_explorer/parser.py#L43-L96) | Read → skip blank, drain oversized line, skip invalid JSON or parse object → append valid message → EOF. Nested `text: null` raises `TypeError` at [the join](https://github.com/adewale/claude-history-explorer/blob/c78e572372f1c864f2cc961823bb52e79faef3e4/claude_history_explorer/models.py#L147). Assistant `usage: 1` raises `AttributeError` at [token extraction](https://github.com/adewale/claude-history-explorer/blob/c78e572372f1c864f2cc961823bb52e79faef3e4/claude_history_explorer/models.py#L50-L60). Both prevent later valid messages from being read. Validate field shapes at the record boundary. |
| [Session timing](https://github.com/adewale/claude-history-explorer/blob/c78e572372f1c864f2cc961823bb52e79faef3e4/claude_history_explorer/utils.py#L138-L151) | First and last timestamp in file order can give start > end while sorted gaps give a positive duration. Seconds `[0, 6, 50, 60]` produce **0 minutes** because the floating-point total falls just below 1 before truncation. Sum capped timedeltas, then floor once. |
| [Story](https://github.com/adewale/claude-history-explorer/blob/c78e572372f1c864f2cc961823bb52e79faef3e4/claude_history_explorer/stories.py#L92-L109) | Sort starts → advance the left edge at 30 minutes → keep the maximum count. Two non-overlapping sessions starting two minutes apart count as two. This measures clustered starts, so label it as an estimate. [Recent activity](https://github.com/adewale/claude-history-explorer/blob/c78e572372f1c864f2cc961823bb52e79faef3e4/claude_history_explorer/stories.py#L333-L349) also changes with project order when offsets differ. Replacing the timezone of the running clock moves the cutoff. Compare to one fixed UTC instant. |
| [CLI lookup and export](https://github.com/adewale/claude-history-explorer/blob/c78e572372f1c864f2cc961823bb52e79faef3e4/claude_history_explorer/cli.py#L587-L600) | Missing session or project → diagnostic → exit 0 without updating the old report. Scripts may consume stale output. Successful JSON to stdout goes through Rich. A 700-character message at 80 columns caused an invalid newline inside the string for export and [raw show](https://github.com/adewale/claude-history-explorer/blob/c78e572372f1c864f2cc961823bb52e79faef3e4/claude_history_explorer/cli.py#L403-L412). Use a plain JSON writer and document non-success exit semantics. |
| [Wrapped generation](https://github.com/adewale/claude-history-explorer/blob/c78e572372f1c864f2cc961823bb52e79faef3e4/claude_history_explorer/wrapped.py#L985-L1002) | Filter by session start year → aggregate → select top projects → join names to details. Truncating a 51-character name before joining it to the original label dropped its only fingerprint. Keep identity separate from display strings. |
| [CLI to Worker](https://github.com/adewale/claude-history-explorer/blob/c78e572372f1c864f2cc961823bb52e79faef3e4/wrapped-website/src/index.ts#L59-L150) | Raw JSON or encoded URL → optional clipboard → request-local V3 decode, legacy defaults and validation → HTML or SVG, or error. SVG also checks the route year. No shared report store was found. Python counts code points and [TypeScript counts UTF-16 units](https://github.com/adewale/claude-history-explorer/blob/c78e572372f1c864f2cc961823bb52e79faef3e4/wrapped-website/src/decoder.ts#L645-L665). A display name of 16 emoji or project name of 26 emoji passed Python but returned HTTP 400 in the local Worker. Agree on the length unit. |

## Running the checks

From the repository root, install the existing development dependencies with `uv sync --locked --dev` and `npm ci --prefix wrapped-website`. The model checker is separate from runtime dependencies.

```sh
npx --yes everystate@0.4.14 test verification/suite.json --format human
npx --yes everystate@0.4.14 -json -config verification/Output.atomic.cfg verification/Output.tla
uv run --locked python verification/replay_output.py > output-trace.jsonl
npx --yes everystate@0.4.14 conform -json -trace output-trace.jsonl -config verification/Output.atomic.cfg verification/Output.tla
uv run --locked python verification/replay_properties.py
```

**All 13 checks matched their expectations.** Nine configurations reproduce violations of the original policies. The four corrected policies exhaust their bounded state spaces successfully. The [current CLI replay](replay_output.py) checks the actual bytes on disk as a short export overlaps a longer one. Everystate matched all five observations against `Output.atomic.cfg`. Both the atomic model and this replay exit 0. To see the old `WholeReport` failure, run `npx --yes everystate@0.4.14 -json verification/Output.tla` and expect exit 12. The Hypothesis replay exits nonzero if it finds either reporting error.

| Model | Original configurations and distinct states reached before failure | Comparison and distinct states exhausted |
| --- | --- | --- |
| HistoryScan | Default `CountsAgree` 8, open `NoAbort` 21, append `SizeAgrees` 47 | consumed 27 |
| Output | Default `WholeReport` 12, failure `WholeReport` 4 | atomic 17 |
| Wrapped | Default append 5, collision 4, missing 5, all `SameSessionAndVersion` | capture 31 |
| Timeline | Default `Earliest` 12 | minimum 8 |

Each model includes type checks and eventual completion under weak fairness of the next step. Terminal states are allowed. A safety failure stops a run before it can establish completion. In the original audit, synthetic Python traces matched the modeled failures for all four workflows. The timeline observations came from evaluating the growing prefixes of a session list. Comparisons change a policy in a bounded model. They do not prove a production implementation correct.

## Property-based testing review

The original suite had one Hypothesis property. It mixed non-object JSON with well-formed user messages. The other tests, including the cross-language fixtures, are useful examples but did not explore interleavings or shrink failing inputs. The expanded suite uses the existing Hypothesis and TypeScript dependencies.

| Test | Independent check |
| --- | --- |
| [Growing session](../tests/test_parser_properties.py) | Generate split UTF-8 writes, abandoned records, complete records at the byte limit and oversized lines with misleading suffixes. Compare every stable read to a list of completed messages and verify bytes and counts. Concurrent mutation during a scan belongs to HistoryScan. |
| [Export](../tests/test_cli_integration.py#L522-L588) | Replace a pre-created file existence check with real JSONL → CLI → parsed JSON. Preserve role, Unicode, order, duplicates and input bytes. The short stdout example now requires valid JSON at a fixed width. |
| [Activity](../tests/test_activity_properties.py) | Compare stats, story and Wrapped to known daily, monthly, agent and hourly counts. Count each half-open starts window directly, including ties and the exact cutoff. |
| [Wrapped](../tests/test_wrapped_properties.py) | Use rational rounding and independent run grouping for sparse, dense and equal-size representations. Check every decoded cell in Python and the real TypeScript decoder and validator. |

```sh
uv run --locked pytest -q --hypothesis-show-statistics
uv run --locked ruff check .
npm test --prefix wrapped-website
npm run typecheck --prefix wrapped-website
```

In a disposable copy at the time of the original audit, the properties caught all four deliberate regressions. The modified code rejected a line exactly at the limit, lost the first exported message, counted a start exactly 30 minutes later and chose compression at equal size.

The follow-up adds generated checks for response splitting, malformed fields, subdivisions of a minute and permutations of timeline dates. On Linux, 398 tests passed on both Python 3.10 and 3.13 and 55 website tests passed on Node 24. The suite includes nine `@given` properties and one rule-based state machine.
