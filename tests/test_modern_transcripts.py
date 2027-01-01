"""Compatibility contracts for logs written by Claude Code and mixed-version trees."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from click.testing import CliRunner
from hypothesis import given
from hypothesis import strategies as st

from claude_history_explorer.cli import main
from claude_history_explorer.models import Message
from claude_history_explorer.parser import (
    get_session_by_id,
    parse_session,
    search_sessions,
)
from claude_history_explorer.projects import find_project, list_projects
from claude_history_explorer.stats import calculate_project_stats
from claude_history_explorer.wrapped import generate_wrapped_story_v3

FIXTURE = Path(__file__).parent / "fixtures" / "claude-code-2.1.358"


def test_cli_produced_transcripts_match_recorded_usage(monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(FIXTURE))
    (project,) = list_projects()
    stats = calculate_project_stats(project)
    assert (stats.main_sessions, stats.agent_sessions) == (1, 1)
    assert (stats.total_messages, stats.total_user_messages) == (7, 2)

    parent = get_session_by_id("494c205e", project)
    assert parent.message_count == 5
    assert [m.role for m in parent.messages] == ["user"] + ["assistant"] * 4
    assert [m.content for m in parent.messages[1:]] == [
        f"Fixture reply {i} [example] 🌍" for i in (1, 2, 3, 5)
    ]
    assert parent.messages[1].tool_uses == [
        {"name": "Read", "input": {"file_path": "/work/demo/example.txt"}}
    ]
    assert parent.messages[2].tool_uses[0]["name"] == "Agent"
    child = get_session_by_id("agent-a57a", project)
    assert child.message_count == 2
    assert child.file_path.parent.name == "subagents"
    (hit,) = search_sessions("Fixture reply 4", project)
    assert hit[0].session_id == child.session_id
    assert not list(
        search_sessions("system-reminder|task-notification|Synthetic file", project)
    )

    # Claude Code's cost-state is an independent total across both transcripts.
    records = map(json.loads, parent.file_path.read_text(encoding="utf-8").splitlines())
    cost = next(r for r in records if r["type"] == "cost-state")
    (usage,) = cost["modelUsage"].values()
    wrapped = generate_wrapped_story_v3(2025)
    assert (wrapped.s, wrapped.m) == (2, 7)
    assert wrapped.tk["input"] == usage["inputTokens"] == 150
    assert wrapped.tk["output"] == usage["outputTokens"] == 60
    assert wrapped.tk["cache_read"] == usage["cacheReadInputTokens"] == 15
    assert wrapped.tk["cache_create"] == usage["cacheCreationInputTokens"] == 5
    assert wrapped.tk["total"] == 210


def test_nested_agent_show_and_export_are_machine_readable():
    runner = CliRunner(env={"CLAUDE_CONFIG_DIR": str(FIXTURE), "COLUMNS": "32"})
    raw = runner.invoke(main, ["show", "agent-a57a", "--raw"])
    exported = runner.invoke(main, ["export", "agent-a57a", "--format", "json"])
    assert raw.exit_code == exported.exit_code == 0
    rows = [json.loads(line) for line in raw.output.splitlines()]
    assert rows == json.loads(exported.output)["messages"]
    assert rows[1]["content"] == "Fixture reply 4 [example] 🌍"


def test_display_search_and_export_preserve_literal_transcript_text():
    runner = CliRunner(env={"CLAUDE_CONFIG_DIR": str(FIXTURE)})
    for command in (
        ["show", "agent-a57a"],
        ["search", "Fixture reply 4"],
        ["export", "agent-a57a", "-f", "markdown"],
        ["export", "agent-a57a", "-f", "text"],
    ):
        result = runner.invoke(main, command)
        assert result.exit_code == 0, result.exception
        assert "Fixture reply 4 [example] 🌍" in result.output


def test_mixed_layout_excludes_sidecars_and_other_nested_files(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("CLAUDE_CODE_PROJECT_DIR_NAME", "custom")
    root = tmp_path / "projects" / "custom"
    for path in (
        "old.jsonl",
        "agent-flat.jsonl",
        "old/subagents/agent-child.jsonl",
        "old/subagents/agent-child.meta.json",
        "old/subagents/other.jsonl",
        "old/tool-results/agent-artifact.jsonl",
        "old/other.jsonl",
    ):
        file = root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(
            '{"type":"user","message":{"content":"ok"}}\n', encoding="utf-8"
        )
    (project,) = list_projects()
    assert project.path == "custom"
    assert {p.stem for p in project.session_files} == {
        "old",
        "agent-flat",
        "agent-child",
    }
    stats = calculate_project_stats(project)
    assert (stats.main_sessions, stats.agent_sessions) == (1, 2)
    another = root / "second/subagents/agent-child.jsonl"
    another.parent.mkdir(parents=True)
    another.write_text(
        '{"type":"user","message":{"content":"other"}}', encoding="utf-8"
    )
    (project,) = list_projects()
    for name, expected in (("old", "ok"), ("second", "other")):
        session = get_session_by_id(f"{name}/subagents/agent-child", project)
        assert session.messages[0].content == expected
    assert get_session_by_id("old/tool-results/agent-artifact", project) is None


def test_project_lookup_prefers_exact_path_to_more_recent_prefix(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    for name in ("-work-demo", "-work-demo-old"):
        folder = tmp_path / "projects" / name
        folder.mkdir(parents=True)
    (folder / "new.jsonl").write_bytes(b"")
    assert find_project("demo").name == "-work-demo-old"
    assert find_project("/work/demo").name == "-work-demo"
    assert find_project("-work-demo").name == "-work-demo"


def test_split_response_preserves_elapsed_activity_between_blocks(tmp_path):
    path = tmp_path / "test.jsonl"
    # A single logical reply spans two 25-minute gaps, each below the idle cap.
    records = [
        {
            "type": "assistant",
            "timestamp": f"2025-01-01T12:{minute:02}:00Z",
            "message": {"id": "one", "content": "part"},
        }
        for minute in (0, 25, 50)
    ]
    path.write_text("\n".join(map(json.dumps, records)), encoding="utf-8")
    session = parse_session(path)
    assert session.message_count == 1
    assert session.active_duration_minutes == 50
    assert session.duration_str == "50m"


@given(st.lists(st.text(max_size=30), min_size=1, max_size=10))
def test_split_responses_charge_once_without_merging_different_requests(parts):
    records = [
        {
            "type": "assistant",
            "requestId": request,
            "apiBlockIndex": i,
            "message": {
                "id": "same",
                "content": [{"type": "text", "text": f"({part})"}],
                "usage": {"input_tokens": 17, "output_tokens": 3},
            },
        }
        for request in ("a", "b")
        for i, part in enumerate(parts)
    ]
    with TemporaryDirectory() as directory:
        path = Path(directory) / "test.jsonl"
        path.write_text("\n".join(map(json.dumps, records)), encoding="utf-8")
        session = parse_session(path)
    assert [msg.content for msg in session.messages] == [
        "\n".join(f"({p})" for p in parts)
    ] * 2
    assert sum(m.token_usage.total_tokens for m in session.messages) == 40


@given(
    st.one_of(
        st.none(),
        st.integers(),
        st.booleans(),
        st.lists(st.text(max_size=5), max_size=3),
    )
)
def test_malformed_nested_fields_preserve_visible_content(value):
    content = [
        {"type": "text", "text": value},
        {"type": "tool_use", "name": value, "input": value},
        {"type": "text", "text": "keep me"},
    ]
    for usage in (value, {"input_tokens": value, "output_tokens": 1}):
        message = Message.from_json(
            {
                "type": "assistant",
                "message": {"content": content, "usage": usage, "model": value},
            }
        )
        assert message.content == "keep me"
        assert message.tool_uses == [{"name": "unknown", "input": {}}]
        if isinstance(usage, dict):
            assert message.token_usage.model == ""
            assert message.token_usage.total_tokens >= 1
        else:
            assert message.token_usage is None
