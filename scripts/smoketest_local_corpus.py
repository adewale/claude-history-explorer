#!/usr/bin/env python3
"""Privacy-preserving smoke test against the local Claude Code corpus.

Run from the repository root:

    uv run --locked python scripts/smoketest_local_corpus.py

The smoke test checks every transcript under the configured Claude projects
directory, prints aggregate counts and numeric producer versions, and exercises
the CLI. Command output stays private and temporary exports are removed by default.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Callable, Sequence
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from claude_history_explorer.parser import MAX_LINE_BYTES, parse_session
from claude_history_explorer.projects import list_projects

CLI = [sys.executable, "-m", "claude_history_explorer.cli"]
COMMANDS = [
    "info",
    "projects",
    "sessions",
    "show",
    "search",
    "export",
    "stats",
    "summary",
    "story",
    "wrapped",
]


class SmokeFailure(AssertionError):
    """Raised when a smoke-test check fails."""


@dataclass(frozen=True)
class CorpusSelection:
    project_path: str
    session_id: str
    wrapped_year: int
    project_count: int
    session_count: int
    message_count: int


def run_cli(args: Sequence[str], *, label: str | None = None, timeout: int = 90) -> str:
    """Run a CLI command and return stdout without echoing corpus content."""
    env = os.environ.copy()
    env.update({"PYTHONIOENCODING": "utf-8", "NO_COLOR": "1", "COLUMNS": "240"})
    result = subprocess.run(
        CLI + list(args),
        cwd=PROJECT_ROOT,
        env=env,
        capture_output=True,
        encoding="utf-8",
        timeout=timeout,
        check=False,
    )
    # Arguments and either output stream may contain private transcript data.
    if result.returncode != 0:
        command = args[0] if args and args[0] in COMMANDS else ""
        display = label or f"claude-history {command}".strip()
        raise SmokeFailure(f"{display} failed with exit {result.returncode}")
    return result.stdout


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SmokeFailure(message)


def require_nonempty_output(output: str, label: str) -> None:
    require(bool(output.strip()), f"{label} produced no output")


def require_file(path: Path, label: str) -> None:
    require(path.exists(), f"{label} did not create {path.name}")
    require(path.stat().st_size > 0, f"{label} created an empty {path.name}")


def _is_candidate(record: dict) -> bool:
    """Recognize visible text or tool calls independently of the parser."""
    role = record.get("type")
    if role not in ("user", "assistant"):
        return False
    if role == "user" and (record.get("isMeta") is True or record.get("promptSource") == "system"):
        return False
    message = record.get("message")
    if not isinstance(message, dict):
        return False
    content = message.get("content")
    if isinstance(content, str):
        return bool(content.strip())
    if not isinstance(content, list):
        return False
    for part in content:
        if isinstance(part, dict):
            if part.get("type") == "tool_use":
                return True
            if part.get("type") == "text":
                part = part.get("text")
        if isinstance(part, str) and part.strip():
            return True
    return False


def _inspect_transcript(path: Path) -> tuple[bool, set[str], int]:
    """Count versions once per file, without retaining the transcript."""
    versions = set()
    expected = False
    oversized = 0
    with path.open("rb") as stream:
        while line := stream.readline(MAX_LINE_BYTES + 1):
            if len(line) > MAX_LINE_BYTES:
                oversized += 1
                while line and not line.endswith(b"\n"):
                    line = stream.readline(MAX_LINE_BYTES + 1)
                continue
            try:
                record = json.loads(line.decode("utf-8", errors="replace"))
            except (ValueError, RecursionError):
                continue
            if not isinstance(record, dict):
                continue
            version = record.get("version")
            if isinstance(version, str) and re.fullmatch(
                r"[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,5}", version
            ):
                versions.add(version)
            expected = expected or _is_candidate(record)
    return expected, versions, oversized


def select_corpus() -> CorpusSelection:
    projects = list_projects()
    require(bool(projects), "No Claude Code projects found")

    total_sessions = sum(len(project.session_files) for project in projects)
    current_year = time.localtime().tm_year
    selected = None
    versions: Counter[str] = Counter()
    nested = expected = nonempty = dropped = unreadable = oversized = 0

    for project in projects:
        for session_file in project.session_files:
            if session_file.parent != project.dir_path and session_file.parent.name == "subagents":
                nested += 1
            try:
                candidate, producers, skipped = _inspect_transcript(session_file)
                session = parse_session(session_file, project.path)
            except OSError:
                unreadable += 1
                continue
            oversized += skipped
            versions.update(producers)
            expected += candidate
            if not session.message_count:
                dropped += candidate
                continue
            nonempty += 1
            # Prefer a small session for the CLI export checks.
            if (
                session.start_time
                and 2024 <= session.start_time.year <= current_year
                and (selected is None or session.message_count < selected.message_count)
            ):
                selected = CorpusSelection(
                    project_path=project.path,
                    session_id=session.session_id,
                    wrapped_year=session.start_time.year,
                    project_count=len(projects),
                    session_count=total_sessions,
                    message_count=session.message_count,
                )
            del session  # Release messages before parsing the next file.

    print(
        f"Projects {len(projects)}, transcripts {total_sessions}, nested agents {nested}. "
        f"Expected nonempty {expected}, parsed nonempty {nonempty}, unexpected empty {dropped}, "
        f"unreadable {unreadable}, oversized lines {oversized}."
    )
    common = ", ".join(f"{version} ({files})" for version, files in versions.most_common(5))
    print(f"Producer versions {len(versions)}. Most common by file count {common or 'none'}.")
    require(not dropped, "Parsed zero messages in transcripts containing text or tool calls")
    require(not unreadable, "Some discovered transcripts could not be read")
    if selected is None:
        raise SmokeFailure("No nonempty session with a timestamp in a supported Wrapped year")
    return selected


def check_cli_help_and_examples() -> None:
    require_nonempty_output(run_cli(["--help"]), "top-level help")
    require_nonempty_output(run_cli(["--version"]), "version")
    for command in COMMANDS:
        require_nonempty_output(run_cli([command, "--help"]), f"{command} --help")
        require_nonempty_output(run_cli([command, "--example"]), f"{command} --example")


def check_discovery_and_stats(selection: CorpusSelection) -> None:
    require_nonempty_output(run_cli(["info"]), "info")
    require_nonempty_output(run_cli(["projects", "--limit", "10"]), "projects")
    require_nonempty_output(run_cli(["stats", "--format", "table"]), "stats table")
    require_nonempty_output(run_cli(["stats", "--show-worktype"]), "stats worktype")

    stats_json = run_cli(["stats", "--format", "json"])
    stats = json.loads(stats_json)
    require(stats["total_projects"] >= selection.project_count, "stats under-reported projects")
    require(stats["total_sessions"] >= selection.session_count, "stats under-reported sessions")

    project_stats = json.loads(
        run_cli(
            [
                "stats",
                "--project",
                selection.project_path,
                "--format",
                "json",
                "--show-worktype",
            ],
            label="claude-history stats --project <selected-project> --format json --show-worktype",
        )
    )
    require(project_stats["total_sessions"] >= 1, "project stats did not include selected session")


def check_session_browsing_and_search(selection: CorpusSelection) -> None:
    project_label = "<selected-project>"
    session_label = "<selected-session>"

    require_nonempty_output(
        run_cli(
            ["sessions", "--head", "--limit", "1", selection.project_path],
            label=f"claude-history sessions --head --limit 1 {project_label}",
        ),
        "sessions --head",
    )
    require_nonempty_output(
        run_cli(
            ["sessions", "--tail", "--limit", "1", selection.project_path],
            label=f"claude-history sessions --tail --limit 1 {project_label}",
        ),
        "sessions --tail",
    )

    for mode in ("--head", "--tail"):
        require_nonempty_output(
            run_cli(
                [
                    "show",
                    selection.session_id,
                    "--project",
                    selection.project_path,
                    mode,
                    "--limit",
                    "1",
                ],
                label=f"claude-history show {session_label} --project {project_label} {mode} --limit 1",
            ),
            f"show {mode}",
        )

    raw_show = run_cli(
        [
            "show",
            selection.session_id,
            "--project",
            selection.project_path,
            "--raw",
            "--limit",
            "1",
        ],
        label=f"claude-history show {session_label} --project {project_label} --raw --limit 1",
    )
    require('"role"' in raw_show and '"content"' in raw_show, "show --raw lacked message fields")

    for extra_args, label in (
        (["--limit", "1", "--context", "20"], "search"),
        (["--case-sensitive", "--limit", "1", "--context", "0"], "search --case-sensitive"),
    ):
        output = run_cli(
            ["search", ".", "--project", selection.project_path, *extra_args],
            label=f"claude-history {label} . --project {project_label}",
        )
        require("Match Found" in output, f"{label} did not find content or a tool call")


def check_exports_summaries_and_stories(selection: CorpusSelection, workdir: Path) -> None:
    project_label = "<selected-project>"
    session_label = "<selected-session>"

    export_suffix = {"json": ".json", "markdown": ".md", "text": ".txt"}
    for output_format, suffix in export_suffix.items():
        output_path = workdir / f"session-{output_format}{suffix}"
        run_cli(
            [
                "export",
                selection.session_id,
                "--project",
                selection.project_path,
                "--format",
                output_format,
                "--output",
                str(output_path),
            ],
            label=f"claude-history export {session_label} --project {project_label} --format {output_format}",
        )
        require_file(output_path, f"export {output_format}")
        if output_format == "json":
            exported = json.loads(output_path.read_text(encoding="utf-8"))
            require(exported["session_id"] == selection.session_id, "export json session_id mismatch")
            require(len(exported["messages"]) >= selection.message_count, "export json lost messages")

    for output_format in ("text", "markdown"):
        for scope, args in (
            ("global", []),
            ("project", ["--project", selection.project_path]),
        ):
            output_path = workdir / f"summary-{scope}-{output_format}.out"
            run_cli(
                ["summary", *args, "--format", output_format, "--output", str(output_path)],
                label=f"claude-history summary {scope} --format {output_format}",
            )
            require_file(output_path, f"summary {scope} {output_format}")

    for output_format in ("brief", "detailed", "timeline"):
        for scope, args in (
            ("global", []),
            ("project", ["--project", selection.project_path]),
        ):
            output_path = workdir / f"story-{scope}-{output_format}.out"
            run_cli(
                ["story", *args, "--format", output_format, "--output", str(output_path)],
                label=f"claude-history story {scope} --format {output_format}",
            )
            require_file(output_path, f"story {scope} {output_format}")


def check_wrapped(selection: CorpusSelection) -> None:
    raw = run_cli(
        ["wrapped", "--year", str(selection.wrapped_year), "--name", "Local Smoke", "--raw"],
        label="claude-history wrapped --year <selected-year> --raw",
        timeout=120,
    )
    require("Error:" not in raw, "wrapped --raw reported an error")
    story = json.loads(raw)
    require(story["y"] == selection.wrapped_year, "wrapped raw year mismatch")
    require(story["s"] >= 1, "wrapped raw did not include sessions")

    url_output = run_cli(
        ["wrapped", "--year", str(selection.wrapped_year), "--name", "Local Smoke", "--no-copy"],
        label="claude-history wrapped --year <selected-year> --no-copy",
        timeout=120,
    )
    require("Error:" not in url_output, "wrapped URL generation reported an error")
    match = re.search(r"https://[^\s]+/wrapped\?d=([A-Za-z0-9_-]+)", url_output)
    require(match is not None, "wrapped output did not include a share URL")
    encoded = match.group(1)
    url = match.group(0)

    for decode_arg, label in ((url, "wrapped --decode <url>"), (encoded, "wrapped --decode <encoded>")):
        decoded = run_cli(["wrapped", "--decode", decode_arg], label=f"claude-history {label}")
        require("Failed to decode" not in decoded and "Error:" not in decoded, f"{label} failed")
        require(str(selection.wrapped_year) in decoded, f"{label} did not show the selected year")


def run_check(name: str, func: Callable[[], None], timings: list[tuple[str, float]]) -> None:
    start = time.perf_counter()
    func()
    elapsed = time.perf_counter() - start
    timings.append((name, elapsed))
    print(f"Passed {name} ({elapsed:.2f}s)")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--keep-artifacts",
        action="store_true",
        help="Keep temporary export/summary/story artifacts for manual inspection.",
    )
    args = parser.parse_args()

    print("Local Claude corpus smoke test")
    timings: list[tuple[str, float]] = []
    try:
        selection = select_corpus()
        prefix = "claude-history-local-smoke-"
        temp_context = (
            nullcontext(tempfile.mkdtemp(prefix=prefix))
            if args.keep_artifacts
            else tempfile.TemporaryDirectory(prefix=prefix)
        )
        with temp_context as directory:
            workdir = Path(directory)
            if args.keep_artifacts:
                print(f"Keeping exports in the system temporary directory under {workdir.name}")
            run_check("help, version, and examples", check_cli_help_and_examples, timings)
            run_check("discovery and stats", lambda: check_discovery_and_stats(selection), timings)
            run_check("sessions, show, and search", lambda: check_session_browsing_and_search(selection), timings)
            run_check(
                "export, summary, and story outputs",
                lambda: check_exports_summaries_and_stories(selection, workdir),
                timings,
            )
            run_check("wrapped generate/decode", lambda: check_wrapped(selection), timings)
    except SmokeFailure as exc:
        print(f"Smoke test failed ({exc})", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001  # pragma: no cover - defensive CLI boundary
        # The exception text can contain paths, child arguments or message content.
        print(f"Unexpected smoke test error ({type(exc).__name__})", file=sys.stderr)
        return 1

    total = sum(elapsed for _, elapsed in timings)
    print(f"All {len(timings)} smoke-test groups passed in {total:.2f}s.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
