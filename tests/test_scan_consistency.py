"""Deterministic interleavings for the HistoryScan model."""

import json
from contextlib import contextmanager
from datetime import datetime, timezone
from unittest.mock import mock_open, patch

from claude_history_explorer import parser
from claude_history_explorer.models import Project
from claude_history_explorer.stats import (
    calculate_global_stats,
    calculate_project_stats,
)

ROW = b'{"type":"user","message":{"content":"hello"}}\n'


def test_missing_session_is_excluded_from_counts_and_averages(tmp_path):
    missing = tmp_path / "agent-gone.jsonl"
    main = tmp_path / "main.jsonl"
    main.write_bytes(ROW * 3)
    empty = tmp_path / "agent-empty.jsonl"
    empty.touch()
    project = Project("-demo", "/demo", tmp_path, [missing, main, empty])
    with patch("claude_history_explorer.stats.list_projects", return_value=[project]):
        report = calculate_global_stats()

    stats = report.projects[0]
    assert stats.total_sessions == report.total_sessions == 2
    assert stats.skipped_sessions == report.skipped_sessions == 1
    assert stats.main_sessions == stats.agent_sessions == 1
    assert stats.total_size_bytes == report.total_size_bytes == 3 * len(ROW)
    assert stats.avg_messages_per_session == report.avg_messages_per_session == 1.5


def test_disappearance_at_open_does_not_abort_or_count_the_session(
    tmp_path, monkeypatch
):
    path = tmp_path / "session.jsonl"
    path.write_bytes(ROW)
    project = Project("-demo", "/demo", tmp_path, [path])

    def disappear(path, mode):
        path.unlink()
        return path.open(mode)

    monkeypatch.setattr(parser, "open", disappear, raising=False)
    stats = calculate_project_stats(project)
    assert stats.total_sessions == stats.total_size_bytes == stats.total_messages == 0
    assert stats.avg_messages_per_session == 0


def test_read_error_discards_partial_metrics(tmp_path, monkeypatch):
    path = tmp_path / "session.jsonl"
    path.write_bytes(ROW * 2)
    project = Project("-demo", "/demo", tmp_path, [path])
    broken = mock_open()
    broken.return_value.readline.side_effect = [ROW, OSError("read interrupted")]
    monkeypatch.setattr(parser, "open", broken, raising=False)
    stats = calculate_project_stats(project)
    assert stats.total_sessions == stats.total_size_bytes == stats.total_messages == 0


def test_counts_describe_exactly_the_bytes_consumed(tmp_path, monkeypatch):
    path = tmp_path / "session.jsonl"
    path.write_bytes(ROW)
    project = Project("-demo", "/demo", tmp_path, [path])
    # Include skipped records, a multi-chunk physical line and multibyte text.
    extra = (
        b"\n{bad json}\n" + b"x" * 300 + b"\n" + ROW.replace(b"hello", "🌍".encode())
    )

    @contextmanager
    def changing_file(path, mode):
        with path.open("ab") as writer:
            writer.write(extra)
        with path.open(mode) as stream:
            yield stream
        with path.open("ab") as writer:
            writer.write(ROW)

    monkeypatch.setattr(parser, "MAX_LINE_BYTES", 64)
    monkeypatch.setattr(parser, "open", changing_file, raising=False)
    stats = calculate_project_stats(project)
    assert stats.total_sessions == 1
    assert stats.total_messages == stats.total_user_messages == 2
    assert stats.total_size_bytes == len(ROW + extra)
    assert path.read_bytes() == ROW + extra + ROW


def test_missing_exact_hit_does_not_redirect_lookup_or_stop_search(tmp_path):
    missing = tmp_path / "target.jsonl"
    other = tmp_path / "target-2.jsonl"
    other.write_bytes(ROW)
    project = Project("-demo", "/demo", tmp_path, [missing, other])
    assert parser.get_session_by_id("target", project) is None
    hits = list(parser.search_sessions("hello", project))
    assert [session.session_id for session, _ in hits] == ["target-2"]


def test_json_decoder_limits_do_not_hide_later_messages(tmp_path):
    path = tmp_path / "session.jsonl"
    deep = b"[" * 2000 + b"0" + b"]" * 2000
    path.write_bytes(ROW + deep + b"\n" + b"9" * 5000 + b"\n" + ROW)
    assert parser.parse_session(path).message_count == 2


def test_session_bounds_use_timestamp_order_without_moving_messages(tmp_path):
    path = tmp_path / "session.jsonl"
    records = [
        {"slug": ["invalid"]},
        {"slug": "   "},
        {"slug": "title"},
        {"slug": "later"},
        *[
            {"type": "user", "timestamp": stamp, "message": {"content": str(i)}}
            for i, stamp in enumerate(
                ["2025-01-01T12:00:00Z", None, "2025-01-01T13:00:00+03:00"]
            )
        ],
    ]
    path.write_text("\n".join(map(json.dumps, records)), encoding="utf-8")
    session = parser.parse_session(path)
    assert session.slug == "title"
    assert session.start_time == datetime(2025, 1, 1, 10, tzinfo=timezone.utc)
    assert session.end_time == datetime(2025, 1, 1, 12, tzinfo=timezone.utc)
    assert [msg.content for msg in session.messages] == ["0", "1", "2"]
