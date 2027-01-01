"""Check reports against generated histories with known message counts."""

import json
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from hypothesis import example, given
from hypothesis import strategies as st

from claude_history_explorer.constants import CONCURRENT_WINDOW_MINUTES
from claude_history_explorer.models import Message, Project
from claude_history_explorer.stats import calculate_project_stats
from claude_history_explorer.stories import (
    generate_global_story,
    generate_project_story,
)
from claude_history_explorer.utils import _active_duration_minutes
from claude_history_explorer.wrapped import generate_wrapped_story_v3

# Cluster some starts near the window boundary. Others can fall anywhere in 2024.
WINDOW = CONCURRENT_WINDOW_MINUTES * 60
STARTS = st.one_of(
    st.sampled_from([0, 1, WINDOW - 1, WINDOW, WINDOW + 1]),
    st.integers(0, 366 * 86400 - 1),
)
SESSIONS = st.lists(
    st.tuples(STARTS, st.booleans(), st.integers(1, 8)), min_size=1, max_size=12
)


@given(SESSIONS)
@example([(WINDOW, True, 2), (0, False, 1), (0, True, 3)])
def test_reports_agree_on_a_stable_project(sessions):
    """Stats, story and Wrapped should count the same full-year corpus."""
    start = datetime(2024, 1, 1, tzinfo=timezone.utc)
    daily = Counter()
    hourly = Counter()
    monthly_sessions = Counter()
    with TemporaryDirectory() as directory:
        root = Path(directory)
        project = Project("-demo", "/demo", root)
        for index, (offset, agent, count) in enumerate(sessions):
            when = start + timedelta(seconds=offset)
            daily[when.date()] += count
            hourly[when.weekday() * 24 + when.hour] += count
            monthly_sessions[when.month] += 1
            path = root / f"{'agent-' if agent else ''}{index}.jsonl"
            row = {
                "type": "user",
                "timestamp": when.isoformat(),
                "message": {"content": "ok"},
            }
            path.write_text((json.dumps(row) + "\n") * count, encoding="utf-8")
            project.session_files.append(path)

        stats = calculate_project_stats(project)
        story = generate_project_story(project)
        with patch(
            "claude_history_explorer.wrapped.list_projects", return_value=[project]
        ):
            wrapped = generate_wrapped_story_v3(2024)

    agents = sum(agent for _, agent, _ in sessions)
    assert stats.total_sessions == wrapped.s == len(sessions)
    assert stats.agent_sessions == story.agent_sessions == agents
    assert stats.main_sessions == story.main_sessions == len(sessions) - agents
    assert (
        stats.total_messages == story.total_messages == wrapped.m == sum(daily.values())
    )
    assert story.daily_activity == daily
    assert wrapped.d == len(daily)
    assert wrapped.ms == [monthly_sessions[m] for m in range(1, 13)]
    assert wrapped.hm == [hourly[i] for i in range(168)]
    assert wrapped.ma == [
        sum(n for day, n in daily.items() if day.month == m) for m in range(1, 13)
    ]

    # Count each half-open window directly, independently of the sliding-window code.
    offsets = [offset for offset, _, _ in sessions]
    assert story.concurrent_claude_instances == max(
        sum(left <= t < left + WINDOW for t in offsets) for left in offsets
    )


@given(st.lists(st.integers(0, 60), max_size=30))
@example([6, 50])
def test_subdividing_one_minute_does_not_lose_it(seconds):
    base = datetime(2025, 1, 1, tzinfo=timezone.utc)
    messages = [
        Message("user", "ok", base + timedelta(seconds=t)) for t in [0, *seconds, 60]
    ]
    assert _active_duration_minutes(messages) == 1


def test_recent_activity_uses_one_instant_across_timezones(tmp_path):
    now = datetime(2025, 1, 8, 12, tzinfo=timezone.utc)
    projects = []
    for name, stamp in (
        ("recent", "2025-01-06T12:00:00Z"),
        ("older", "2025-01-01T14:00:00+05:00"),
    ):
        path = tmp_path / f"{name}.jsonl"
        path.write_text(
            json.dumps(
                {"type": "user", "timestamp": stamp, "message": {"content": "ok"}}
            ),
            encoding="utf-8",
        )
        projects.append(Project(f"-{name}", f"/{name}", tmp_path, [path]))
    with patch("claude_history_explorer.stories.datetime") as clock:
        clock.now.side_effect = lambda tz: now.astimezone(tz)
        for order in (projects, projects[::-1]):
            with patch(
                "claude_history_explorer.stories.list_projects", return_value=order
            ):
                assert generate_global_story().recent_activity == [
                    (now - timedelta(days=2), "Recent")
                ]
