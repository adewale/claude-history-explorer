"""Project discovery functions for Claude Code History Explorer.

This module provides functions to locate and list Claude Code projects:
- get_claude_dir(): Get the ~/.claude directory path
- get_projects_dir(): Get the ~/.claude/projects directory path
- list_projects(): Discover all projects sorted by last modified
- find_project(): Find a specific project by name/path search
"""

import os
import re
from datetime import datetime, timezone
from pathlib import Path

from .models import Project

ENCODED_PROJECT_DIR_RE = re.compile(r"^(?:-|--|[A-Za-z]--).+")


def is_encoded_project_dir_name(name: str) -> bool:
    """Return whether a directory name has Claude Code's encoded path shape."""
    return bool(name) and not name.startswith(".") and bool(ENCODED_PROJECT_DIR_RE.match(name))


def get_claude_dir() -> Path:
    """Get the Claude Code data directory.

    Returns:
        Path to ~/.claude directory
    """
    configured = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(configured).expanduser() if configured else Path.home() / ".claude"


def get_projects_dir() -> Path:
    """Get the projects directory where conversation history is stored.

    Returns:
        Path to ~/.claude/projects directory
    """
    return get_claude_dir() / "projects"


def list_projects() -> list[Project]:
    """List all Claude Code projects, sorted by last modified.

    Returns:
        List of Project objects, most recently modified first.
        Returns empty list if ~/.claude/projects/ doesn't exist.

    Example:
        >>> projects = list_projects()
        >>> for p in projects[:3]:
        ...     print(f"{p.path}: {p.session_count} sessions")
    """
    projects_dir = get_projects_dir()
    if not projects_dir.is_dir():
        return []

    projects = []
    custom_name = os.environ.get("CLAUDE_CODE_PROJECT_DIR_NAME")
    for item in projects_dir.iterdir():
        custom = item.name == custom_name
        if not (custom or is_encoded_project_dir_name(item.name)):
            continue
        if not item.is_symlink() and item.is_dir():
            try:
                projects.append(Project.from_dir(item, custom_name=custom))
            except FileNotFoundError:
                continue  # A project may disappear after directory enumeration.

    # Sort by last modified. Project.last_modified is timezone-aware, so the
    # fallback must be aware too or mixed empty/non-empty project dirs crash.
    oldest = datetime.min.replace(tzinfo=timezone.utc)
    projects.sort(key=lambda p: p.last_modified or oldest, reverse=True)
    return projects


def find_project(search: str) -> Project | None:
    """Prefer an exact project name or path before a case-insensitive substring.

    Args:
        search: Partial match for project path or name

    Returns:
        Most recent exact match, then most recent partial match, or None

    Example:
        >>> project = find_project("myproject")
        >>> project.path
        '/Users/foo/Documents/myproject'
    """
    search_lower = search.replace("\\", "/").lower()
    partial = None
    for project in list_projects():
        names = (project.path.replace("\\", "/").lower(), project.name.lower())
        if search_lower in names:
            return project
        if partial is None and any(search_lower in name for name in names):
            partial = project
    return partial
