"""Session snapshots, project identity, and timeline budgets in Wrapped V3."""

import json
import subprocess
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest
from conftest import WRAPPED_WEBSITE_DIR, require_wrapped_node_deps
from hypothesis import example, given
from hypothesis import strategies as st

from claude_history_explorer import wrapped
from claude_history_explorer.models import Project, SessionInfoV3


def write_session(path, content="ok"):
    path.parent.mkdir(parents=True, exist_ok=True)
    row = {
        "type": "user",
        "message": {"content": content},
        "timestamp": "2025-01-01T00:00:00Z",
    }
    path.write_text((json.dumps(row) + "\n") * 2, encoding="utf-8")
    return path


@pytest.mark.parametrize("change", ["append", "remove"])
def test_metadata_and_fingerprint_come_from_the_same_read(
    tmp_path, monkeypatch, change
):
    path = write_session(tmp_path / "live.jsonl")
    project = Project("-work", "/work", tmp_path, [tmp_path / "gone.jsonl", path])
    monkeypatch.setattr(wrapped, "list_projects", lambda: [project])
    parse = wrapped.parse_session
    reads = []

    def mutate_after_read(file_path, project_path):
        reads.append(file_path)
        session = parse(file_path, project_path)
        if change == "append":
            with path.open("a", encoding="utf-8") as stream:
                stream.write('{"type":"user","message":{"content":"error"}}\n')
        else:
            path.unlink()
        return session

    monkeypatch.setattr(wrapped, "parse_session", mutate_after_read)
    story = wrapped.generate_wrapped_story_v3(2025)
    assert reads == project.session_files
    assert (story.s, story.m) == (1, 2)
    assert story.sf[0][1] == 2
    assert story.sf[0][6:] == [100, 0, 100, 0, 0, 0, 0, 0]


def test_repeated_stems_and_truncated_names_keep_distinct_rows(tmp_path, monkeypatch):
    # Two directories decode to one path. A third collides after truncation.
    prefix = "x" * 50
    projects = []
    for ident, suffix in [("a", "one"), ("b", "one"), ("c", "two")]:
        root = tmp_path / ident
        file = write_session(root / "s.jsonl", "error" if ident == "b" else "ok")
        projects.append(Project(f"-{ident}", f"/work/{prefix}{suffix}", root, [file]))
    monkeypatch.setattr(wrapped, "list_projects", lambda: projects)
    story = wrapped.generate_wrapped_story_v3(2025)
    assert story.p == 3
    labels = [row[0] for row in story.tp]
    assert len(set(labels)) == 3
    assert all(len(label) <= 50 and "/" not in label for label in labels)
    assert story.pc == [(0, 1, 1), (0, 2, 1), (1, 2, 1)]
    assert [row[3] for row in story.te if row[1] == 3] == [0, 1, 2]
    assert [(row[5], row[11]) for row in story.sf] == [(0, 0), (1, 100), (2, 0)]


def test_repeated_agent_stems_under_different_parents(tmp_path, monkeypatch):
    files = [
        write_session(tmp_path / parent / "subagents" / "agent-s.jsonl", text)
        for parent, text in [("main-a", "ok"), ("main-b", "error")]
    ]
    project = Project("-work", "/work", tmp_path, files)
    monkeypatch.setattr(wrapped, "list_projects", lambda: [project])
    story = wrapped.generate_wrapped_story_v3(2025)
    assert [(row[2], row[11]) for row in story.sf] == [(1, 0), (1, 100)]


def session(day, messages=1):
    stamp = datetime(2025, 1, 1, tzinfo=timezone.utc) + timedelta(days=day - 1)
    return SessionInfoV3(str(day), stamp, stamp, 0, messages, 1, False, None, "p", "/p")


@given(st.lists(st.integers(1, 365), min_size=1, max_size=30, unique=True))
@example([2, 1])
def test_first_project_day_and_tied_peak_ignore_file_order(days):
    sessions = [session(day) for day in days]
    events = wrapped.detect_timeline_events(sessions, ["p"], 2025, max_events=100)
    assert [min(days), 3, -1, 0] in events
    assert [min(days), 0, 1, -1] in events
    assert events == wrapped.detect_timeline_events(sessions[::-1], ["p"], 2025, 100)


def test_event_budget_keeps_priority_and_whole_intervals():
    sessions = [session(day, 20) for day in (1, 2, 3, 4, 5, 12)]
    # Peak, milestone, streak pair, gap pair, then new project. One spare
    # slot can fit the new project even if the next pair would overflow.
    for limit, types in enumerate(
        [
            [],
            [0],
            [0, 4],
            [0, 4, 3],
            [0, 4, 1, 2],
            [0, 4, 1, 2, 3],
            [0, 4, 1, 2, 5, 6],
            [0, 4, 1, 2, 5, 6, 3],
        ]
    ):
        events = wrapped.detect_timeline_events(sessions, ["p"], 2025, limit)
        assert sorted(row[1] for row in events) == sorted(types)
        assert [row[0] for row in events] == sorted(row[0] for row in events)


def test_worker_name_limits_match_python_code_points(tmp_path, monkeypatch):
    require_wrapped_node_deps()
    path = write_session(tmp_path / "s.jsonl")
    project = Project("-work", "/work/" + "🌍" * 51, tmp_path, [path])
    monkeypatch.setattr(wrapped, "list_projects", lambda: [project])
    story = wrapped.generate_wrapped_story_v3(2025, "🌍" * 31)
    assert story.n == "🌍" * 30
    assert story.tp[0][0] == "🌍" * 50

    # Exercise the Worker locally, including rejection just over each limit.
    cases = [
        story,
        replace(story, n=story.n + "a"),
        replace(story, tp=[[story.tp[0][0] + "a", *story.tp[0][1:]]]),
    ]
    script = """
        const app = require('./src/index.ts').default;
        Promise.all(process.argv.slice(1).map(async data =>
            (await app.request('/wrapped?d=' + data)).status
        )).then(statuses => console.log(JSON.stringify(statuses)));
    """
    result = subprocess.run(
        [
            "node",
            "--import",
            "tsx",
            "-e",
            script,
            *(wrapped.encode_wrapped_story_v3(case) for case in cases),
        ],
        cwd=WRAPPED_WEBSITE_DIR,
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    assert json.loads(result.stdout) == [200, 400, 400]
