"""Look for regressions of two reporting errors, using only in-memory inputs."""

from datetime import datetime, timedelta, timezone

from hypothesis import find, settings
from hypothesis import strategies as st
from hypothesis.errors import NoSuchExample

from claude_history_explorer.models import Message, SessionInfoV3
from claude_history_explorer.utils import _active_duration_minutes
from claude_history_explorer.wrapped import EVENT_TYPE_INDICES, detect_timeline_events

START = datetime(2024, 1, 1, tzinfo=timezone.utc)


def new_project_day(days):
    sessions = [
        SessionInfoV3(
            session_id=str(i),
            start_time=START + timedelta(days=day - 1),
            end_time=None,
            duration_minutes=0,
            message_count=1,
            user_message_count=1,
            is_agent=False,
            slug=None,
            project_name="demo",
        )
        for i, day in enumerate(days)
    ]
    events = detect_timeline_events(sessions, ["demo"], 2024)
    return next(
        day for day, kind, _, _ in events if kind == EVENT_TYPE_INDICES["new_project"]
    )


def active_minutes(seconds):
    return _active_duration_minutes(
        [Message("user", "ok", START + timedelta(seconds=t)) for t in seconds]
    )


def report(label, inputs, actual, expected):
    try:
        example = find(
            inputs,
            lambda data: actual(data) != expected(data),
            settings=settings(derandomize=True, max_examples=1000, deadline=None),
        )
    except NoSuchExample:
        print(f"{label} — no counterexample found within the search budget")
        return True
    else:
        print(
            f"{label} {example} — expected {expected(example)}, observed {actual(example)}"
        )
        return False


if __name__ == "__main__":
    # One project, ample event budget, arbitrary traversal order.
    days = st.lists(st.integers(1, 31), min_size=1, max_size=10)
    dates_ok = report("New project day for days", days, new_project_day, min)

    # Every possible subdivision of this one-minute span is below the idle cap.
    seconds = st.lists(st.integers(1, 59), max_size=10).map(
        lambda s: [0, *sorted(s), 60]
    )
    minutes_ok = report(
        "Active minutes for seconds", seconds, active_minutes, lambda _: 1
    )
    raise SystemExit(0 if dates_ok and minutes_ok else 1)
