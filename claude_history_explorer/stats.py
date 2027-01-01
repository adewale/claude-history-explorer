"""Statistics calculation functions for Claude Code History Explorer.

This module provides functions to calculate usage statistics:
- calculate_project_stats(): Calculate detailed stats for a single project
- calculate_global_stats(): Calculate aggregated stats across all projects
"""

import re

from .constants import WORK_TYPE_PATTERNS
from .models import GlobalStats, Project, ProjectStats, is_agent_session
from .parser import parse_session_with_size
from .projects import find_project, list_projects
from .utils import format_duration


def _classify_project(path: str) -> str:
    path_lower = path.lower()
    for work_type, patterns in WORK_TYPE_PATTERNS.items():
        for pattern in patterns:
            if re.search(pattern, path_lower, re.IGNORECASE):
                return work_type
    return "coding"


def calculate_project_stats(project: Project) -> ProjectStats:
    """Calculate detailed statistics for a single project.

    Compute message counts, durations, agent usage and storage from
    successfully read session files, including empty files.

    Args:
        project: Project to analyze

    Returns:
        ProjectStats with all computed metrics

    Example:
        >>> project = find_project("myproject")
        >>> stats = calculate_project_stats(project)
        >>> print(f"{stats.total_messages} messages in {stats.total_duration_str}")
    """
    total_messages = 0
    total_user_messages = 0
    total_duration_minutes = 0
    agent_sessions = 0
    main_sessions = 0
    skipped_sessions = 0
    total_size_bytes = 0
    longest_duration_minutes = 0
    most_recent_session = None

    for session_file in project.session_files:
        # A path can disappear after discovery. Commit its metrics only once
        # the same read has yielded both the session and its byte count.
        try:
            session, bytes_read = parse_session_with_size(session_file, project.path)
        except OSError:
            skipped_sessions += 1
            continue
        total_size_bytes += bytes_read

        # Count agent vs main sessions
        if is_agent_session(session_file):
            agent_sessions += 1
        else:
            main_sessions += 1

        # Message counts
        total_messages += session.message_count
        total_user_messages += session.user_message_count

        # Duration - use active duration (gaps capped)
        duration = session.active_duration_minutes
        total_duration_minutes += duration
        longest_duration_minutes = max(longest_duration_minutes, duration)

        # Most recent session
        if session.start_time and (
            most_recent_session is None or session.start_time > most_recent_session
        ):
            most_recent_session = session.start_time

    total_sessions = main_sessions + agent_sessions
    avg_messages = total_messages / total_sessions if total_sessions else 0

    return ProjectStats(
        project=project,
        total_sessions=total_sessions,
        skipped_sessions=skipped_sessions,
        total_messages=total_messages,
        total_user_messages=total_user_messages,
        total_duration_minutes=total_duration_minutes,
        agent_sessions=agent_sessions,
        main_sessions=main_sessions,
        total_size_bytes=total_size_bytes,
        avg_messages_per_session=avg_messages,
        longest_session_duration=format_duration(longest_duration_minutes),
        most_recent_session=most_recent_session,
        work_type=_classify_project(project.path),
    )


def calculate_global_stats(project_filter: str | None = None) -> GlobalStats:
    """Calculate aggregated statistics across all projects.

    Computes per-project stats and aggregates them into global metrics.

    Args:
        project_filter: Optional project name to filter (not typically used)

    Returns:
        GlobalStats with aggregated metrics and per-project breakdown

    Raises:
        ValueError: If no projects are found

    Example:
        >>> stats = calculate_global_stats()
        >>> print(f"{stats.total_projects} projects, {stats.total_messages} messages")
    """
    if project_filter:
        project = find_project(project_filter)
        if not project:
            raise ValueError(f"No project found matching '{project_filter}'")
        projects: list[ProjectStats] = [calculate_project_stats(project)]
    else:
        all_projects = list_projects()
        projects = [calculate_project_stats(p) for p in all_projects]

    if not projects:
        raise ValueError("No projects found")

    # Aggregate totals
    total_sessions = sum(p.total_sessions for p in projects)
    total_messages = sum(p.total_messages for p in projects)
    total_user_messages = sum(p.total_user_messages for p in projects)
    total_duration_minutes = sum(p.total_duration_minutes for p in projects)
    total_size_bytes = sum(p.total_size_bytes for p in projects)

    # Find most active and largest projects
    most_active_project = max(projects, key=lambda p: p.total_messages).project.path
    largest_project = max(projects, key=lambda p: p.total_size_bytes).project.path

    # Find most recent activity
    most_recent_activity = None
    for p in projects:
        if p.most_recent_session and (
            most_recent_activity is None
            or p.most_recent_session > most_recent_activity
        ):
            most_recent_activity = p.most_recent_session

    # Calculate averages
    avg_sessions_per_project = total_sessions / len(projects)
    avg_messages_per_session = (
        total_messages / total_sessions if total_sessions > 0 else 0
    )

    return GlobalStats(
        projects=projects,
        total_projects=len(projects),
        total_sessions=total_sessions,
        total_messages=total_messages,
        total_user_messages=total_user_messages,
        total_duration_minutes=total_duration_minutes,
        total_size_bytes=total_size_bytes,
        avg_sessions_per_project=avg_sessions_per_project,
        avg_messages_per_session=avg_messages_per_session,
        most_active_project=most_active_project,
        largest_project=largest_project,
        most_recent_activity=most_recent_activity,
    )
