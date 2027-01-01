"""JSONL parsing functions for Claude Code History Explorer.

This module provides functions to parse Claude Code session files:
- parse_session(): Parse a JSONL file into a Session object
- get_session_by_id(): Retrieve a specific session by ID
- search_sessions(): Search across all conversations with regex
"""

import json
import logging
import re
from collections.abc import Iterator
from pathlib import Path

from .models import Message, Project, Session
from .projects import list_projects
from .utils import _compile_regex_safe

logger = logging.getLogger(__name__)

MAX_LINE_BYTES = 10 * 1024 * 1024  # 10 MB


def _response_key(data: dict) -> tuple[str, str] | None:
    """Identify one response split across multiple transcript records."""
    if data.get("type") != "assistant":
        return None
    message_id = data["message"].get("id")
    if not isinstance(message_id, str) or not message_id:
        return None
    request = data.get("requestId")
    return (message_id, request if isinstance(request, str) else "")


def parse_session(file_path: Path, project_path: str = "") -> Session:
    """Parse a JSONL session file into a Session object.

    Reads the file line by line, extracting messages and metadata.
    Handles malformed lines gracefully by skipping them.

    Args:
        file_path: Path to the .jsonl session file
        project_path: Optional project path for context

    Returns:
        Session object with messages, timestamps, and metadata

    Example:
        >>> session = parse_session(Path("~/.claude/projects/-foo/abc123.jsonl"))
        >>> print(f"{session.message_count} messages")
    """
    session, _ = parse_session_with_size(file_path, project_path)
    return session


def parse_session_with_size(file_path: Path, project_path: str = "") -> tuple[Session, int]:
    """Return the parsed session and bytes read, including skipped records.

    A live log may grow between stat and open, or immediately after EOF.
    Count each chunk in the same pass that collects messages.
    """
    messages: list[Message] = []
    previous_response = None
    start_time = None
    end_time = None
    slug = None

    lines_seen = 0
    bytes_read = 0
    with open(file_path, "rb") as f:
        while raw_line := f.readline(MAX_LINE_BYTES + 1):
            bytes_read += len(raw_line)
            if len(raw_line) > MAX_LINE_BYTES:
                # Discard the remainder of the oversized physical line without
                # ever allocating the whole line in memory.
                while raw_line and not raw_line.endswith(b"\n"):
                    raw_line = f.readline(MAX_LINE_BYTES + 1)
                    bytes_read += len(raw_line)
                lines_seen += 1
                if not raw_line:
                    break
                continue

            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            lines_seen += 1
            try:
                data = json.loads(line)
            except (ValueError, RecursionError):
                # Includes bad JSON, excessively long integers and deep nesting.
                continue
            if not isinstance(data, dict):
                continue

            candidate = data.get("slug")
            if slug is None and isinstance(candidate, str) and candidate.strip():
                slug = candidate

            msg = Message.from_json(data)
            if msg:
                # Claude Code writes text and tool blocks separately, repeating
                # response-level usage. Merge adjacent blocks, preserving tools.
                key = _response_key(data)
                if key is not None and key == previous_response:
                    previous = messages[-1]
                    previous.content = "\n".join(filter(None, (previous.content, msg.content)))
                    previous.tool_uses.extend(msg.tool_uses)
                    previous.token_usage = msg.token_usage or previous.token_usage
                    if msg.timestamp is not None:
                        if previous.timestamp is None:
                            previous.timestamp = msg.timestamp
                        else:
                            if previous.block_timestamps is None:
                                previous.block_timestamps = []
                            previous.block_timestamps.append(msg.timestamp)
                else:
                    messages.append(msg)
                previous_response = key
                if msg.timestamp is not None:
                    if start_time is None or msg.timestamp < start_time:
                        start_time = msg.timestamp
                    if end_time is None or msg.timestamp > end_time:
                        end_time = msg.timestamp

    if lines_seen > 0 and not messages:
        logger.debug("No valid messages in %s (%d lines skipped)", file_path, lines_seen)

    session = Session(
        session_id=file_path.stem,
        project_path=project_path,
        file_path=file_path,
        messages=messages,
        start_time=start_time,
        end_time=end_time,
        slug=slug,
    )
    return session, bytes_read


def get_session_by_id(
    session_id: str, project: Project | None = None
) -> Session | None:
    """Get a specific session by ID (supports partial matches).

    Args:
        session_id: Full or partial ID, or an exact project-relative transcript
            name without the extension to disambiguate nested agents
        project: Optional project to limit search scope

    Returns:
        Session object if found, None otherwise

    Example:
        >>> session = get_session_by_id("abc123")
        >>> session.message_count
        42
    """
    if project:
        projects = [project]
    else:
        projects = list_projects()

    exact_match = None
    prefix_match = None
    substring_match = None
    qualified = "/" in session_id
    for proj in projects:
        for session_file in proj.session_files:
            stem = session_file.stem
            if qualified:
                # Compare only against discovered files, never open a user-supplied path.
                if not session_file.is_relative_to(proj.dir_path):
                    continue
                stem = session_file.relative_to(proj.dir_path).with_suffix("").as_posix()
                if stem != session_id:
                    continue
            if stem == session_id:
                exact_match = (session_file, proj)
                break
            if stem.startswith(session_id) and prefix_match is None:
                prefix_match = (session_file, proj)
            if session_id in stem and substring_match is None:
                substring_match = (session_file, proj)
        if exact_match:
            break

    hit = exact_match or prefix_match or substring_match
    if hit:
        try:
            return parse_session(hit[0], hit[1].path)
        except OSError:
            # Never redirect a vanished match to a different conversation.
            return None
    return None


def search_sessions(
    pattern: str, project: Project | None = None, case_sensitive: bool = False
) -> Iterator[tuple[Session, list[Message]]]:
    """Search for a regex pattern across all sessions.

    Searches message content and tool inputs. Yields results as they're found
    to support streaming large result sets.

    Args:
        pattern: Regular expression pattern to search for
        project: Optional project to limit search scope
        case_sensitive: If True, search is case-sensitive (default: False)

    Yields:
        Tuples of (Session, list of matching Messages)

    Example:
        >>> for session, matches in search_sessions("TODO"):
        ...     print(f"{session.session_id}: {len(matches)} matches")
    """

    flags = 0 if case_sensitive else re.IGNORECASE
    regex = _compile_regex_safe(pattern, flags)

    if project:
        projects = [project]
    else:
        projects = list_projects()

    for proj in projects:
        for session_file in proj.session_files:
            try:
                session = parse_session(session_file, proj.path)
            except OSError:
                continue
            matching_messages: list[Message] = []

            for msg in session.messages:
                matched = bool(regex.search(msg.content))
                # Also search tool inputs, but append each message at most once.
                if not matched:
                    for tool_use in msg.tool_uses:
                        tool_input = json.dumps(tool_use.get("input", {}))
                        if regex.search(tool_input):
                            matched = True
                            break
                if matched:
                    matching_messages.append(msg)

            if matching_messages:
                yield session, matching_messages
